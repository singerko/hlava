"""Plocha Pi v admine (influencer režim): obraz cez wayvnc (127.0.0.1:5901) a ovládanie zo scenára.

Prehliadač dostane obraz cez /ws/vnc (WebSocket <-> TCP, za prihlásením) a noVNC. Scenár ovláda
plochu priamo v grafickom sedení singerko: wlrctl (myš), wtype (klávesnica), spúšťanie programov.
"""
from __future__ import annotations

import asyncio
import logging
import os
import shlex
import subprocess

from ..core.scenario import wtype_args

log = logging.getLogger("hlava.desk")

VNC = ("127.0.0.1", 5901)


def gui_env() -> dict[str, str]:
    """Prostredie grafického sedenia (labwc, Wayland + Xwayland) – aby sa programy otvorili na ploche."""
    run = f"/run/user/{os.getuid()}"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HLAVA_", "PYTHON"))}
    env.update(XDG_RUNTIME_DIR=run, WAYLAND_DISPLAY=env.get("WAYLAND_DISPLAY", "wayland-0"),
               DISPLAY=env.get("DISPLAY", ":0"), HOME=os.path.expanduser("~"))
    return env


def available() -> bool:
    return os.path.exists(f"/run/user/{os.getuid()}/wayland-0")


class Desktop:
    def __init__(self) -> None:
        self.pos: tuple[int, int] | None = None    # kde je kurzor (po prvom „resete“ do rohu)

    async def _run(self, *cmd: str) -> None:
        proc = await asyncio.create_subprocess_exec(*cmd, env=gui_env(), stdout=asyncio.subprocess.DEVNULL,
                                                    stderr=asyncio.subprocess.PIPE)
        _, err = await proc.communicate()
        if proc.returncode:
            raise RuntimeError(f"{cmd[0]}: {err.decode(errors='replace').strip() or proc.returncode}")

    def launch(self, cmdline: str) -> None:
        """Spustí program na ploche (odpojený, beží aj po skončení scenára)."""
        subprocess.Popen(shlex.split(cmdline), env=gui_env(), cwd=os.path.expanduser("~"),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

    async def move(self, x: int, y: int, ms: int = 700) -> None:
        """Plynulý presun kurzora na (x, y). wlrctl vie len relatívne, preto prvý raz do rohu."""
        if self.pos is None:
            await self._run("wlrctl", "pointer", "move", "-10000", "-10000")
            self.pos = (0, 0)
        x0, y0 = self.pos
        steps = max(1, ms // 25)
        px, py = x0, y0
        for i in range(1, steps + 1):
            t = i / steps
            t = t * t * (3 - 2 * t)                           # spomalenie na začiatku a konci
            nx, ny = round(x0 + (x - x0) * t), round(y0 + (y - y0) * t)
            if (nx, ny) != (px, py):
                await self._run("wlrctl", "pointer", "move", str(nx - px), str(ny - py))
                px, py = nx, ny
            await asyncio.sleep(ms / 1000 / steps)
        self.pos = (x, y)

    async def click(self, button: str = "left", double: bool = False) -> None:
        await self._run("wlrctl", "pointer", "click", button)
        if double:
            await asyncio.sleep(0.08)
            await self._run("wlrctl", "pointer", "click", button)

    async def type(self, text: str, cps: float = 14.0) -> None:
        await self._run("wtype", "-d", str(int(1000 / cps)), "--", text)

    async def key(self, combo: str) -> None:
        args = wtype_args(combo)
        if not args:
            raise ValueError(f"nepoznám kláves {combo}")
        await self._run("wtype", *args)

    async def close(self, app: str) -> None:
        await self._run("wlrctl", "toplevel", "close", f"app_id:{app}")

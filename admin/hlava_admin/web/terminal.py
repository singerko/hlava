"""Terminál hlavy (influencer režim): jedna spoločná relácia bash na Pi v PTY.

Beží pod používateľom služby hlava-web (singerko) v jeho domovskom adresári – hlava tak pracuje so
svojimi súbormi. Všetky okná prehliadača vidia ten istý terminál (aj históriu výpisu po pripojení),
písať doň môže prihlásený používateľ aj scenár (`terminál: ls -la`).
"""
from __future__ import annotations

import asyncio
import codecs
import contextlib
import fcntl
import logging
import os
import pty
import random
import signal
import struct
import termios
import time
from pathlib import Path

log = logging.getLogger("hlava.term")

SCROLLBACK = 200_000          # znakov výpisu pre novo pripojené okno


class Terminal:
    def __init__(self) -> None:
        self.pid: int | None = None
        self.fd: int | None = None
        self.buf = ""
        self.subs: set[asyncio.Queue[str]] = set()
        self.last_out = 0.0
        self.size = (100, 30)
        self._dec = codecs.getincrementaldecoder("utf-8")("replace")

    # ---------- proces ----------
    def alive(self) -> bool:
        if self.pid is None:
            return False
        try:
            pid, _ = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:
            return False
        return pid == 0

    def ensure(self) -> None:
        if self.alive():
            return
        self.close()
        home = str(Path.home())
        pid, fd = pty.fork()
        if pid == 0:          # dieťa: interaktívny bash v domovskom adresári
            os.chdir(home)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("HLAVA_", "PYTHON"))}
            env.update(TERM="xterm-256color", COLORTERM="truecolor", HOME=home, LANG=env.get("LANG", "C.UTF-8"))
            if os.path.exists(f"/run/user/{os.getuid()}/wayland-0"):     # programy z terminálu sa otvoria na ploche
                env.update(XDG_RUNTIME_DIR=f"/run/user/{os.getuid()}", WAYLAND_DISPLAY="wayland-0", DISPLAY=":0")
            os.execvpe("bash", ["bash", "-l"], env)
        self.pid, self.fd = pid, fd
        self._dec = codecs.getincrementaldecoder("utf-8")("replace")
        os.set_blocking(fd, False)
        self.resize(*self.size)
        asyncio.get_running_loop().add_reader(fd, self._on_read)
        log.info("terminál spustený (pid %s)", pid)

    def _on_read(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            data = b""
        if not data:                               # bash skončil (exit) – nabudúce sa spustí nový
            self._emit("\r\n[terminál skončil – ďalší príkaz spustí nový]\r\n")
            self.close()
            return
        self._emit(self._dec.decode(data))

    def _emit(self, text: str) -> None:
        if not text:
            return
        self.last_out = time.monotonic()
        self.buf = (self.buf + text)[-SCROLLBACK:]
        for q in list(self.subs):
            if q.qsize() < 2000:
                q.put_nowait(text)

    def close(self) -> None:
        if self.fd is not None:
            with contextlib.suppress(Exception):
                asyncio.get_running_loop().remove_reader(self.fd)
            with contextlib.suppress(OSError):
                os.close(self.fd)
        if self.pid is not None:
            with contextlib.suppress(ProcessLookupError):
                os.kill(self.pid, signal.SIGHUP)
            with contextlib.suppress(ChildProcessError):
                os.waitpid(self.pid, os.WNOHANG)
        self.pid = self.fd = None

    # ---------- vstup ----------
    def write(self, data: str) -> None:
        self.ensure()
        os.write(self.fd, data.encode())

    def resize(self, cols: int, rows: int) -> None:
        self.size = (max(20, min(400, int(cols))), max(5, min(200, int(rows))))
        if self.fd is not None:
            with contextlib.suppress(OSError):
                fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.size[1], self.size[0], 0, 0))

    async def type(self, text: str, enter: bool = True, cps: float = 14.0) -> None:
        """Píše ako človek (scenár): znak po znaku s malým kolísaním, potom Enter."""
        self.ensure()
        for ch in text:
            self.write(ch)
            await asyncio.sleep(random.uniform(0.6, 1.4) / cps)
        if enter:
            await asyncio.sleep(0.25)
            self.write("\r")

    async def settle(self, quiet: float = 1.2, timeout: float = 20.0) -> None:
        """Počká, kým príkaz dopíše výstup (ticho aspoň `quiet` s), najviac `timeout` s."""
        start = time.monotonic()
        await asyncio.sleep(0.3)
        while time.monotonic() - start < timeout:
            if time.monotonic() - self.last_out >= quiet:
                return
            await asyncio.sleep(0.1)

    # ---------- odber výstupu ----------
    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue()
        self.subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self.subs.discard(q)

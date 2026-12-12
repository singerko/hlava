"""Zapínanie/vypínanie zariadení a zisťovanie prítomnosti hardvéru.

Vypnuté zariadenie sa nespracúva. Zapnuté, ale nefunkčné zariadenie dostane chybu
a ďalší pokus najskôr o RETRY_S sekúnd (alebo po ručnom prepnutí).
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from ..core import config
from ..core.db import DB

RETRY_S = 30
SOUND_CARD_ID = "sndrpigooglevoi"
ARDUINO_DEV = Path("/dev/hlava-arduino")


def camera_present() -> tuple[bool, str | None]:
    if config.SIMULATE:
        return True, None
    try:
        from picamera2 import Picamera2  # type: ignore

        info = Picamera2.global_camera_info()
        if not info:
            return False, "kamera nenájdená"
        return True, info[0].get("Model")
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"[:200]


def sound_card_present() -> bool:
    if config.SIMULATE:
        return True
    try:
        return SOUND_CARD_ID in Path("/proc/asound/cards").read_text()
    except OSError:
        return False


def hardware() -> dict[str, Any]:
    cam_ok, cam_info = camera_present()
    return {
        "camera": {"ok": cam_ok, "info": cam_info},
        "sound_card": {"ok": sound_card_present()},
        "arduino": {"ok": config.SIMULATE is False and ARDUINO_DEV.exists()},
    }


# Aktivátor: async funkcia (device, enabled) -> None, pri chybe vyhodí výnimku.
Activator = Callable[[str, bool], Awaitable[None]]


class DeviceManager:
    def __init__(self, db: DB, on_change: Callable[[], Awaitable[None]]):
        self.db = db
        self.on_change = on_change
        self.state: dict[str, dict[str, Any]] = {}
        self.activators: dict[str, Activator] = {}
        self._next_retry: dict[str, float] = {}

    def load(self) -> None:
        """Načíta uložený stav (po štarte Pi sa zariadenia zapnú podľa posledného nastavenia)."""
        saved = self.db.get_devices()
        self.state = {
            name: {"enabled": saved[name]["enabled"], "active": False, "error": None,
                   "label": config.DEVICE_LABELS[name]}
            for name in config.DEVICES
        }

    def register(self, name: str, activator: Activator) -> None:
        self.activators[name] = activator

    def is_on(self, name: str) -> bool:
        s = self.state.get(name)
        return bool(s and s["enabled"] and s["active"])

    async def apply(self, name: str, force: bool = False) -> None:
        s = self.state[name]
        act = self.activators.get(name)
        if not force and s["error"] and time.time() < self._next_retry.get(name, 0):
            return
        try:
            if act is not None:
                await act(name, s["enabled"])
            # bez aktivátora (ešte neimplementované) len evidujeme stav
            s["active"] = s["enabled"]
            s["error"] = None
        except Exception as e:  # noqa: BLE001
            s["active"] = False
            s["error"] = f"{e}"[:200] or type(e).__name__
            self._next_retry[name] = time.time() + RETRY_S
        self.db.set_device_error(name, s["error"])

    async def apply_all(self) -> None:
        for name in config.DEVICES:
            await self.apply(name, force=True)
        await self.on_change()

    async def set_enabled(self, name: str, enabled: bool) -> None:
        if name not in self.state:
            raise KeyError(name)
        self.state[name]["enabled"] = enabled
        self.db.set_device_enabled(name, enabled)
        await self.apply(name, force=True)
        await self.on_change()

    async def retry_failed(self) -> None:
        changed = False
        for name, s in self.state.items():
            if s["enabled"] and s["error"] and time.time() >= self._next_retry.get(name, 0):
                await self.apply(name)
                changed = True
        if changed:
            await self.on_change()

    def snapshot(self) -> dict[str, Any]:
        return {name: dict(s) for name, s in self.state.items()}

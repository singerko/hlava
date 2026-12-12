"""Spojenie web -> senses cez Unix socket.

Upstream WebSocket na /events je otvorený len vtedy, keď je pripojený aspoň jeden
prehliadač – vďaka tomu senses vie, že má zbierať podrobný stav (inak šetrí CPU).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from typing import Any

import httpx
from websockets.asyncio.client import unix_connect

from ..core import config

log = logging.getLogger("hlava.web.senses")
UPSTREAM_SILENCE_S = 15   # bez správy zo senses tak dlho -> nové spojenie


class SensesClient:
    def __init__(self, sock: str | None = None):
        self.sock = sock or config.SENSES_SOCK
        self.http = httpx.AsyncClient(
            transport=httpx.AsyncHTTPTransport(uds=self.sock), base_url="http://senses", timeout=5
        )
        self.subscribers: set[asyncio.Queue] = set()
        self.cache: dict[str, Any] = {}   # posledné devices/history/status pre nových odberateľov
        self.ok = False
        self._task: asyncio.Task | None = None

    # ---------- HTTP ----------
    async def get_state(self) -> dict[str, Any] | None:
        try:
            r = await self.http.get("/state")
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, OSError):
            return None

    async def set_device(self, device: str, enabled: bool) -> dict[str, Any] | None:
        try:
            r = await self.http.post("/devices", json={"device": device, "enabled": enabled})
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, OSError):
            return None

    async def reload_settings(self) -> bool:
        try:
            r = await self.http.post("/settings/reload", timeout=15)
            r.raise_for_status()
            return True
        except (httpx.HTTPError, OSError):
            return False

    async def raw(self, method: str, path: str, **kw: Any) -> httpx.Response | None:
        """Priame preposlanie požiadavky na senses (učenie, obrázky). None = senses nebeží."""
        try:
            return await self.http.request(method, path, timeout=kw.pop("timeout", 15), **kw)
        except (httpx.HTTPError, OSError):
            return None

    async def scene_now(self) -> bool:
        try:
            r = await self.http.post("/scene/now")
            return r.status_code == 200
        except (httpx.HTTPError, OSError):
            return False

    async def scene(self) -> dict[str, Any] | None:
        try:
            r = await self.http.get("/scene", timeout=2)
            return r.json() if r.status_code == 200 else None
        except (httpx.HTTPError, OSError, ValueError):
            return None

    async def scene_pause(self, seconds: float) -> None:
        with contextlib.suppress(httpx.HTTPError, OSError):
            await self.http.post("/scene/pause", json={"seconds": seconds}, timeout=2)

    async def test_tone(self) -> dict[str, Any] | None:
        try:
            r = await self.http.post("/audio/test_tone")
            return r.json() if r.status_code in (200, 409) else None
        except (httpx.HTTPError, OSError):
            return None

    async def open_camera_stream(self) -> httpx.Response | None:
        """Otvorí MJPEG stream zo senses (volajúci musí zavrieť cez aclose())."""
        try:
            req = self.http.build_request("GET", "/camera.mjpg",
                                          timeout=httpx.Timeout(5, read=30))
            r = await self.http.send(req, stream=True)
            r.raise_for_status()
            return r
        except (httpx.HTTPError, OSError):
            return None

    # ---------- odber udalostí ----------
    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=200)
        self.subscribers.add(q)
        for key in ("devices", "history", "status", "detections", "camera", "scene"):
            if key in self.cache:
                q.put_nowait(self.cache[key])
        q.put_nowait({"t": "senses", "ok": self.ok})
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._upstream())
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self.subscribers.discard(q)
        if not self.subscribers and self._task:
            self._task.cancel()
            self._task = None

    def _publish(self, msg: dict[str, Any]) -> None:
        if msg.get("t") in ("devices", "history", "status", "detections", "camera", "speaking", "scene", "motion"):
            self.cache[msg["t"]] = msg
        for q in list(self.subscribers):
            if q.full():  # pomalý prehliadač – zahoď najstaršiu správu
                with contextlib.suppress(asyncio.QueueEmpty):
                    q.get_nowait()
            q.put_nowait(msg)

    def _set_ok(self, ok: bool) -> None:
        if ok != self.ok:
            self.ok = ok
            self._publish({"t": "senses", "ok": ok})

    async def _upstream(self) -> None:
        while self.subscribers:
            try:
                async with unix_connect(self.sock, "ws://senses/events") as ws:
                    self._set_ok(True)
                    while True:
                        # senses posiela stav každé 2 s; ticho = visiace spojenie -> pripoj sa znova
                        raw = await asyncio.wait_for(ws.recv(), UPSTREAM_SILENCE_S)
                        self._publish(json.loads(raw))
            except TimeoutError:
                log.warning("senses %d s nič neposlali, obnovujem spojenie", UPSTREAM_SILENCE_S)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.debug("senses nedostupné: %s", e)
            self._set_ok(False)
            await asyncio.sleep(2)

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
        await self.http.aclose()

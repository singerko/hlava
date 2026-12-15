"""Služba hlava-senses: jediný vlastník hardvéru (kamera, zvuk, Hailo).

Interné API na Unix sockete (len pre hlava-web):
  GET  /state               – zariadenia, posledný stav, história pre sparkliny
  POST /devices             – {"device": "...", "enabled": bool}
  POST /settings/reload     – znova načíta nastavenia (rotácia kamery, detekcia, …)
  GET  /camera.mjpg         – MJPEG obraz kamery
  WS   /events              – prúd udalostí (status, devices, detections, …)
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import time
from collections import deque
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from ..core import config
from ..core.db import DB
from . import devices as devmod
from .audio import Audio
from . import hailo_shared
from .camera import Camera
from . import known as knownmod
from . import scene as scenemod
from .scene import SceneDescriber
from .sysstat import SysStat, levels
from . import motion as motionmod
from . import tts as ttsmod

log = logging.getLogger("hlava.senses")

FAST_S = 2       # interval s otvoreným prehliadačom
SLOW_S = 10      # interval bez prehliadača
SEND_TIMEOUT_S = 5  # odoslanie udalosti jednému klientovi
HW_EVERY_S = 10  # ako často zisťovať prítomnosť HW
HISTORY_LEN = 300  # 10 min pri 2 s


class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.wake = asyncio.Event()

    async def broadcast(self, msg: dict[str, Any]) -> None:
        try:
            raw = json.dumps(msg, default=_jsonable)
        except Exception:  # noqa: BLE001  – chybná správa nesmie odpojiť klientov
            log.exception("správa %s sa nedá odoslať", msg.get("t"))
            return
        for ws in list(self.clients):
            try:
                await asyncio.wait_for(ws.send_text(raw), SEND_TIMEOUT_S)
            except Exception as e:  # noqa: BLE001
                # Klienta zavri, nie len vyraď zo zoznamu: inak spojenie visí otvorené, web si myslí,
                # že je pripojený, a už mu nič nepríde (stav zamrzol).
                log.warning("klient udalostí odpojený (%s: %s)", type(e).__name__, e)
                self.clients.discard(ws)
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(ws.close(code=1011), 2)


def _jsonable(o: Any) -> Any:
    """numpy čísla/polia a iné typy -> JSON."""
    if hasattr(o, "tolist"):
        return o.tolist()
    if hasattr(o, "item"):
        return o.item()
    return str(o)


class Senses:
    def __init__(self) -> None:
        config.ensure_data_dir()
        self.db = DB()
        self.hub = Hub()
        self.sys = SysStat()
        self.devices = devmod.DeviceManager(self.db, self.push_devices)
        self.last_status: dict[str, Any] = {}
        self.history: deque[dict[str, Any]] = deque(maxlen=HISTORY_LEN)
        self._hw: dict[str, Any] = {}
        self._hw_at = 0.0
        self.loop: asyncio.AbstractEventLoop | None = None
        self.camera = Camera(on_detections=self._on_detections, on_hailo_change=self._on_hailo,
                             vdevice_factory=None if config.SIMULATE else hailo_shared.vdevice)
        self._yolo_loaded: list[str] = []
        self.scene = SceneDescriber(
            get_detections=lambda: list(self.camera.detections),
            get_frame=self.camera.last_frame,
            on_result=lambda r: self._threadsafe_broadcast({"t": "scene", **r}),
            hailo_vdevice=hailo_shared.vdevice,
        )
        self.known = knownmod.KnownStore(self.db)
        self.embedder = knownmod.Embedder()
        self.recognizer = knownmod.Recognizer(self.known, self.embedder)
        self.camera.annotate = self.recognizer.annotate
        self.snapshots: dict[str, dict[str, Any]] = {}      # zmrazené snímky pre učenie
        self.learning_until = 0.0                            # okno učenia drží detektor zapnutý
        self.chat_until = 0.0                                # chat má prednosť pred popisom scény
        self.scene.paused = lambda: time.time() < max(self.learning_until, self.chat_until)
        self.scene.get_examples = lambda: self.db.prompt_examples(
            "scene", int(self.db.get_settings().get("llm_examples", 6)))
        self.devices.register("camera", self._camera_activator)
        self.audio = Audio(on_speaking=self._on_speaking)
        self.tts = ttsmod.TTS()
        for name in ("mic0", "mic1", "speaker"):
            self.devices.register(name, self._audio_activator)

    # ---------- zvuk ----------
    def _on_speaking(self, value: bool) -> None:
        self._threadsafe_broadcast({"t": "speaking", "value": value})

    def apply_audio_settings(self) -> None:
        s = self.db.get_settings()
        self.audio.set_volume(s["volume"])
        self.audio.source = s["audio_source"]

    def _pi_output(self, enabled: bool) -> bool:
        """Výstup do zosilňovača Pi sa otvára, len keď je reproduktor zapnutý A hlas ide na Pi
        (pri výstupe do prehliadača zbytočne nebeží)."""
        return enabled and self.db.get_settings().get("voice_output", "browser") == "pi"

    async def _audio_activator(self, name: str, enabled: bool) -> None:
        if name == "speaker":
            await asyncio.to_thread(self.audio.set_speaker, self._pi_output(enabled))
        else:
            await asyncio.to_thread(self.audio.set_mic, name, enabled)

    async def audio_loop(self) -> None:
        """Každých 50 ms pošli nahromadené body oscilogramov (len keď je otvorený prehliadač)."""
        while True:
            self.audio.subscribers = len(self.hub.clients)
            d = self.audio.drain()
            if d and self.hub.clients:
                await self.hub.broadcast({"t": "audio", **d})
            await asyncio.sleep(0.05)

    # ---------- kamera ----------
    def _threadsafe_broadcast(self, msg: dict[str, Any]) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(lambda: asyncio.ensure_future(self.hub.broadcast(msg)))

    def _on_detections(self, d: dict[str, Any]) -> None:
        self._threadsafe_broadcast({"t": "detections", **d})

    def _on_hailo(self, loaded: list[str]) -> None:
        self._yolo_loaded = loaded
        self._update_hailo_loaded()

    def _update_hailo_loaded(self) -> None:
        self.sys.hailo_loaded = self._yolo_loaded + (
            ["Qwen2-VL-2B (popis scény)"] if self.scene.vlm_loaded() else [])

    def update_scene(self) -> None:
        """Popis scény potrebuje bežiacu kameru; režimy basic/llm aj detektor YOLO."""
        self.scene.camera_on = self.camera.running
        self.camera.set_need_detector(self.scene.needs_detector() or self.recognizer.active()
                                      or time.time() < self.learning_until)

    def apply_recognition_settings(self) -> None:
        s = self.db.get_settings()
        r = self.recognizer
        r.enabled, r.face_thr, r.obj_thr = s["recognition"], s["face_match"], s["object_match"]

    def apply_scene_settings(self) -> None:
        s = self.db.get_settings()
        self.scene.configure(s["scene_enabled"], s["scene_engine"], s["scene_interval_s"],
                             config.llm_target(s))

    def apply_camera_settings(self) -> None:
        s = self.db.get_settings()
        self.camera.rotation = s["camera_rotation"]
        self.camera.detection = s["detection"]
        self.camera.focus = s["camera_focus"]

    async def _camera_activator(self, name: str, enabled: bool) -> None:
        if enabled:
            self.apply_camera_settings()
            await asyncio.to_thread(self.camera.start)
        else:
            await asyncio.to_thread(self.camera.stop)
        await asyncio.to_thread(self.update_scene)

    async def reload_settings(self) -> None:
        s = self.db.get_settings()
        self.audio.set_volume(s["volume"])
        await asyncio.to_thread(self.audio.set_source, s["audio_source"])
        spk = self._pi_output(self.db.get_devices()["speaker"]["enabled"])
        if spk != self.audio.speaker_enabled:
            await asyncio.to_thread(self.audio.set_speaker, spk)
        await asyncio.to_thread(self.camera.configure, s["camera_rotation"], s["detection"],
                                s["camera_focus"])
        self.apply_scene_settings()
        self.apply_recognition_settings()
        await asyncio.to_thread(self.update_scene)
        await self.hub.broadcast({"t": "camera", **self.camera_state()})

    def camera_state(self) -> dict[str, Any]:
        c = self.camera
        return {"running": c.running, "fps": c.fps, "detection": c.detection,
                "infer_ms": c.infer_ms, "error": c.error, "detection_error": c.detection_error,
                "rotation": c.rotation, "viewers": c.viewers,
                "focus": c.focus, "focus_max": c.focus_max}

    async def push_devices(self) -> None:
        await self.hub.broadcast({"t": "devices", "devices": self.devices.snapshot()})

    def _collect(self, full: bool) -> dict[str, Any]:
        st = self.sys.full() if full else self.sys.cheap()
        now = time.time()
        if now - self._hw_at >= HW_EVERY_S:
            self._hw = devmod.hardware()
            self._hw_at = now
        st["hw"] = self._hw
        self._update_hailo_loaded()
        st["camera"] = self.camera_state()
        st["scene"] = self.scene.status()
        st["recognition"] = {"enabled": self.recognizer.enabled, "known": self.known.count(),
                             "ms": self.recognizer.ms}
        st["audio"] = {"source": self.audio.source, "speaking": self.audio.speaking,
                       "volume_pct": self.db.get_settings()["volume"]}
        st["senses_ok"] = True
        th = self.db.get_settings()["thresholds"]
        st["levels"], st["alerts"] = levels(st, th)
        st["ts"] = now
        return st

    def _history_point(self, st: dict[str, Any]) -> dict[str, Any]:
        h = st.get("hailo") or {}
        return {
            "ts": round(st["ts"], 1),
            "cpu_temp": st.get("cpu_temp"),
            "cpu_pct": st.get("cpu_pct"),
            "load": (st.get("load") or [None])[0],
            "ram": (st.get("ram") or {}).get("used"),
            "watts": (st.get("power") or {}).get("watts"),
            "hailo_temp": max(h["temp"]) if h.get("temp") else None,
        }

    def _log_power(self, st: dict[str, Any]) -> None:
        """Diagnostika zamŕzania: zmena throttled hneď, inak každých 5 min napätie/teplota/load."""
        thr = (st.get("throttled") or {}).get("raw")
        now = time.time()
        if thr and thr != getattr(self, "_thr_last", "0x0"):
            log.warning("throttled %s -> %s (teraz: %s)", getattr(self, "_thr_last", "0x0"), thr,
                        ", ".join((st.get("throttled") or {}).get("now", [])) or "ok")
            self._thr_last = thr
        if now - getattr(self, "_pwr_log_at", 0) >= 300:
            self._pwr_log_at = now
            pw = st.get("power") or self.last_status.get("power") or {}
            log.info("stav: %s V, %s W, CPU %s °C, load %s, throttled %s", pw.get("ext5v"), pw.get("watts"),
                     st.get("cpu_temp"), st.get("load"), thr)

    async def status_loop(self) -> None:
        while True:
            fast = bool(self.hub.clients)
            try:
                st = await asyncio.to_thread(self._collect, True)   # teplota, load, RAM… vždy
                if fast:
                    self.last_status = st
                    self.history.append(self._history_point(st))
                    await self.hub.broadcast({"t": "status", **st})
                else:
                    self.last_status = {**self.last_status, **st}
                    for a in st["alerts"]:
                        log.warning("upozornenie: %s", a)
                self._log_power(st)
                await self.devices.retry_failed()
                await asyncio.to_thread(self.update_scene)   # auto režim sa môže zmeniť
            except Exception:  # noqa: BLE001
                log.exception("chyba pri zbere stavu")
            self.hub.wake.clear()
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.hub.wake.wait(), FAST_S if fast else SLOW_S)


senses = Senses()


def _motion_changed(snap: dict[str, Any]) -> None:
    """Z vlákna sériovej linky: pošli stav hlavy prehliadačom."""
    loop = getattr(senses, "loop", None)
    if loop and senses.hub.clients:
        asyncio.run_coroutine_threadsafe(senses.hub.broadcast({"t": "motion", **snap}), loop)


motion = motionmod.Motion(on_change=_motion_changed)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    senses.loop = asyncio.get_running_loop()
    senses.devices.load()
    senses.apply_audio_settings()
    senses.apply_scene_settings()
    senses.apply_recognition_settings()
    await senses.devices.apply_all()
    task = asyncio.create_task(senses.status_loop())
    audio_task = asyncio.create_task(senses.audio_loop())
    motion.start()
    log.info("senses beží (simulácia=%s), socket %s", config.SIMULATE, config.SENSES_SOCK)
    yield
    task.cancel()
    audio_task.cancel()
    motion.stop()
    await asyncio.to_thread(senses.scene.stop)
    await asyncio.to_thread(senses.camera.stop)
    await asyncio.to_thread(senses.audio.close)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class DeviceReq(BaseModel):
    device: str
    enabled: bool


@app.get("/state")
async def state() -> dict[str, Any]:
    return {
        "devices": senses.devices.snapshot(),
        "status": senses.last_status,
        "history": list(senses.history),
    }


@app.post("/devices")
async def set_device(req: DeviceReq) -> dict[str, Any]:
    if req.device not in config.DEVICES:
        raise HTTPException(404, "neznáme zariadenie")
    await senses.devices.set_enabled(req.device, req.enabled)
    return {"devices": senses.devices.snapshot()}


@app.post("/settings/reload")
async def settings_reload() -> dict[str, Any]:
    await senses.reload_settings()
    return {"camera": senses.camera_state()}


@app.post("/scene/now")
async def scene_now():
    senses.scene.describe_now()
    return {"ok": True}


@app.get("/scene")
async def scene_last():
    cam = bool(senses.scene.camera_on)
    names = sorted({i["name"] for i in senses.scene.get_detections() if i.get("name")}) if cam else []
    ts = senses.scene.last.get("ts")
    image = scenemod.image_quality(senses.scene.get_frame()) if cam else None
    return {**senses.scene.last, "known_visible": names, "camera_on": cam, "image": image,
            "age_s": round(time.time() - ts) if ts else None, "status": senses.scene.status()}


class PauseReq(BaseModel):
    seconds: float = 0


@app.post("/scene/pause")
async def scene_pause(req: PauseReq):
    """Chat: jazykový model (často --parallel 1) nech neprekladá scénu, kým odpovedá. 0 = koniec."""
    senses.chat_until = time.time() + max(0.0, min(req.seconds, 300.0))
    return {"ok": True}


# ---------- učenie ----------
class LearnReq(BaseModel):
    snapshot: str
    box: list[float]
    name: str
    kind: str
    cls: int | None = None


class RenameReq(BaseModel):
    name: str


def _learn_error(e: Exception) -> HTTPException:
    return HTTPException(422, str(e))


@app.post("/learn/snapshot")
async def learn_snapshot() -> dict[str, Any]:
    """Zmrazí aktuálnu snímku + detekcie (s menami), aby sa na nej dalo označovať."""
    import cv2  # type: ignore
    import secrets as _s

    if not senses.camera.running:
        raise HTTPException(409, "Kamera nebeží.")
    was_on = time.time() < senses.learning_until or senses.camera.detector_wanted()
    senses.learning_until = time.time() + 120
    await asyncio.to_thread(senses.update_scene)
    if not was_on or senses.camera.infer_ms is None:     # detektor sa práve spúšťa – počkaj na výsledky
        for _ in range(40):
            await asyncio.sleep(0.1)
            if senses.camera.infer_ms is not None:
                break
        await asyncio.sleep(0.3)
    frame = senses.camera.last_frame()
    if frame is None:
        raise HTTPException(409, "Kamera nemá snímku.")
    frame = frame.copy()
    items = [dict(i) for i in senses.camera.detections]
    ok, jpg = await asyncio.to_thread(cv2.imencode, ".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
    sid = _s.token_urlsafe(8)
    senses.snapshots[sid] = {"frame": frame, "jpeg": jpg.tobytes(), "items": items, "ts": time.time()}
    while len(senses.snapshots) > 6:                    # drž len posledných pár snímok
        senses.snapshots.pop(next(iter(senses.snapshots)))
    h, w = frame.shape[:2]
    return {"id": sid, "w": w, "h": h, "items": items, "models": senses.embedder.available()}


@app.get("/learn/snapshot/{sid}.jpg")
async def learn_snapshot_jpg(sid: str):
    from fastapi.responses import Response
    s = senses.snapshots.get(sid)
    if not s:
        raise HTTPException(404, "Snímka už neexistuje.")
    return Response(s["jpeg"], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/learn/add")
async def learn_add(req: LearnReq) -> dict[str, Any]:
    s = senses.snapshots.get(req.snapshot)
    if not s:
        raise HTTPException(404, "Snímka už neexistuje – urob novú.")
    if req.kind not in ("person", "object") or len(req.box) != 4:
        raise HTTPException(422, "Neplatná požiadavka.")
    box = [min(1.0, max(0.0, float(v))) for v in req.box]
    try:
        ex_kind, vec, jpeg = await asyncio.to_thread(knownmod.make_example, senses.embedder,
                                                     s["frame"], box, req.kind, req.cls)
        res = senses.known.add_example(req.name, req.kind, ex_kind, req.cls, vec, jpeg)
    except knownmod.LearnError as e:
        raise _learn_error(e) from None
    await asyncio.to_thread(senses.update_scene)          # prvé meno -> zapni detektor
    return res


@app.get("/known")
async def known_list(q: str = "", kind: str = "") -> dict[str, Any]:
    return {"items": senses.known.list(q, kind), "models": senses.embedder.available(),
            "recognition": senses.recognizer.enabled}


@app.get("/known/example/{ex_id}.jpg")
async def known_example_jpg(ex_id: int):
    from fastapi.responses import FileResponse
    p = senses.known.example_path(ex_id)
    if not p or not p.exists():
        raise HTTPException(404, "Neexistuje.")
    return FileResponse(p, media_type="image/jpeg")


@app.delete("/known/{item_id}")
async def known_forget(item_id: int) -> dict[str, Any]:
    if not senses.known.forget(item_id):
        raise HTTPException(404, "Neexistuje.")
    await asyncio.to_thread(senses.update_scene)
    return {"ok": True}


@app.delete("/known/example/{ex_id}")
async def known_delete_example(ex_id: int) -> dict[str, Any]:
    if not senses.known.delete_example(ex_id):
        raise HTTPException(404, "Neexistuje.")
    await asyncio.to_thread(senses.update_scene)
    return {"ok": True}


@app.post("/known/{item_id}/rename")
async def known_rename(item_id: int, req: RenameReq) -> dict[str, Any]:
    try:
        return senses.known.rename(item_id, req.name)
    except knownmod.LearnError as e:
        raise _learn_error(e) from None


# ---------- reč (TTS) ----------
class TTSReq(BaseModel):
    text: str
    output: str = "browser"      # browser = WAV späť (reproduktor počítača), pi = zosilňovač Pi


@app.post("/tts")
async def tts_say(req: TTSReq):
    text = req.text.strip()[:1000]
    if not text:
        return JSONResponse({"error": "prázdny text"}, status_code=422)
    s = senses.db.get_settings()
    if not senses.db.get_devices()["speaker"]["enabled"]:
        return JSONResponse({"error": "reproduktor je vypnutý"}, status_code=409)
    if req.output == "pi" and not senses.audio.speaker_enabled:
        return JSONResponse({"error": "výstup do zosilňovača Pi nebeží"}, status_code=409)
    try:
        t = time.time()
        pcm, sr = await asyncio.to_thread(senses.tts.synthesize, text, s.get("tts_voice") or ttsmod.DEFAULT_VOICE,
                                          float(s.get("speech_rate", 1.0)), float(s.get("voice_pitch", 1.0)))
        senses.tts.error = None
    except Exception as e:  # noqa: BLE001
        log.exception("TTS zlyhalo")
        senses.tts.error = f"{type(e).__name__}: {e}"[:200]
        return JSONResponse({"error": senses.tts.error}, status_code=500)
    ms = round((time.time() - t) * 1000)
    if req.output == "pi":
        try:
            sec = senses.audio.play(ttsmod.resample(pcm, sr, 48000))
        except RuntimeError as e:
            return JSONResponse({"error": str(e)}, status_code=409)
        return {"seconds": round(sec, 2), "ms": ms}
    return Response(ttsmod.to_wav(pcm, sr), media_type="audio/wav",
                    headers={"X-Synth-Ms": str(ms), "X-Seconds": f"{len(pcm) / sr:.2f}"})


@app.post("/tts/stop")
async def tts_stop():
    senses.audio.stop_playback()
    return {"ok": True}


@app.get("/tts")
async def tts_status():
    return {**senses.tts.status(), "available": senses.tts.available()}


@app.post("/audio/test_tone")
async def audio_test_tone():
    try:
        sec = senses.audio.test_tone()
    except RuntimeError as e:
        return JSONResponse({"error": str(e)}, status_code=409)
    return {"seconds": round(sec, 2)}


BOUNDARY = "hlavaframe"


@app.get("/camera.mjpg")
async def camera_mjpg() -> StreamingResponse:
    async def gen():
        cam = senses.camera
        cam.viewers += 1
        last_id, last_sent = -1, 0.0
        try:
            while True:
                fid, jpg = cam.frame()
                now = time.time()
                # nový snímok, alebo raz za 2 s zopakuj (zástupný obrázok pri vypnutej kamere)
                if fid != last_id or now - last_sent > 2:
                    last_id, last_sent = fid, now
                    yield (b"--" + BOUNDARY.encode() + b"\r\nContent-Type: image/jpeg\r\n"
                           b"Content-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                await asyncio.sleep(0.02)
        finally:
            cam.viewers -= 1

    return StreamingResponse(gen(), media_type=f"multipart/x-mixed-replace; boundary={BOUNDARY}",
                             headers={"Cache-Control": "no-store"})


# ---------- pohyb hlavy (Arduino) ----------
class MotionReq(BaseModel):
    cmd: str


@app.get("/motion")
async def motion_state() -> dict[str, Any]:
    return motion.snapshot()


@app.post("/motion")
async def motion_cmd(req: MotionReq) -> dict[str, Any]:
    return await asyncio.to_thread(motion.send, req.cmd)


@app.websocket("/events")
async def events(ws: WebSocket) -> None:
    await ws.accept()
    senses.hub.clients.add(ws)
    await ws.send_json({"t": "devices", "devices": senses.devices.snapshot()})
    await ws.send_json({"t": "history", "items": list(senses.history)})
    await ws.send_json({"t": "motion", **motion.snapshot()})
    senses.hub.wake.set()  # okamžite pošli čerstvý stav
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        senses.hub.clients.discard(ws)


def run() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    sock = config.SENSES_SOCK
    os.makedirs(os.path.dirname(sock), exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(sock)
    uvicorn.run(app, uds=sock, log_level="warning")


if __name__ == "__main__":
    run()

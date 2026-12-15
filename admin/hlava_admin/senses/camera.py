"""Kamera (Picamera2) + detekcia objektov YOLOv8 na Hailo-10H + MJPEG.

Vlákna:
- capture: číta snímky z kamery; JPEG kóduje len keď je pripojený aspoň 1 divák,
- detect:  berie najnovší malý snímok (640×640) a spúšťa YOLO na Hailo.
Rámčeky sa kreslia do veľkého obrazu (1280×720) podľa poslednej detekcie.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any, Callable

import numpy as np

from ..core import config

log = logging.getLogger("hlava.senses.camera")

HEF_PATH = "/usr/share/hailo-models/yolov8m_h10.hef"
MAIN_SIZE = (1280, 720)
FPS = 15
JPEG_QUALITY = 75
SCORE_MIN = 0.45
MAX_DETECTIONS = 20

# COCO triedy po slovensky (poradie podľa modelu)
LABELS_SK = [
    "osoba", "bicykel", "auto", "motorka", "lietadlo", "autobus", "vlak", "nákladné auto", "loď",
    "semafor", "hydrant", "stopka", "parkomat", "lavička", "vták", "mačka", "pes", "kôň", "ovca",
    "krava", "slon", "medveď", "zebra", "žirafa", "batoh", "dáždnik", "kabelka", "kravata", "kufor",
    "frisbee", "lyže", "snowboard", "lopta", "šarkan", "bejzbalová palica", "bejzbalová rukavica",
    "skateboard", "surf", "tenisová raketa", "fľaša", "pohár na víno", "hrnček", "vidlička", "nôž",
    "lyžica", "miska", "banán", "jablko", "sendvič", "pomaranč", "brokolica", "mrkva", "párok v rožku",
    "pizza", "šiška", "torta", "stolička", "gauč", "rastlina v kvetináči", "posteľ", "jedálenský stôl",
    "WC", "televízor", "notebook", "myš", "ovládač", "klávesnica", "mobil", "mikrovlnka", "rúra",
    "hriankovač", "drez", "chladnička", "kniha", "hodiny", "váza", "nožnice", "plyšový medveď",
    "fén", "zubná kefka",
]


def _cv2():
    import cv2  # type: ignore

    return cv2


def placeholder_jpeg(text: str) -> bytes:
    """Sivý obrázok s textom (kamera vypnutá / chyba)."""
    cv2 = _cv2()
    w, h = MAIN_SIZE
    img = np.full((h, w, 3), (33, 27, 23), np.uint8)
    cv2.circle(img, (w // 2, h // 2 - 40), 46, (59, 49, 42), 3)
    cv2.circle(img, (w // 2, h // 2 - 40), 14, (59, 49, 42), -1)
    font = cv2.FONT_HERSHEY_SIMPLEX
    (tw, _), _ = cv2.getTextSize(text, font, 1.0, 2)
    cv2.putText(img, text, ((w - tw) // 2, h // 2 + 50), font, 1.0, (163, 149, 139), 2, cv2.LINE_AA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


def parse_nms(out: list, score_min: float = SCORE_MIN) -> list[dict[str, Any]]:
    """Výstup HAILO NMS BY CLASS: zoznam (80 tried) polí [y0, x0, y1, x1, skóre], normalizované 0–1."""
    items = []
    for cls, arr in enumerate(out):
        for d in arr:
            score = float(d[4])
            if score < score_min:
                continue
            y0, x0, y1, x1 = (float(v) for v in d[:4])
            items.append({
                "label": LABELS_SK[cls] if cls < len(LABELS_SK) else str(cls),
                "cls": cls, "score": round(score, 2),
                "box": [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)],
            })
    items.sort(key=lambda i: -i["score"])
    return items[:MAX_DETECTIONS]


def ascii_label(text: str) -> str:
    """cv2.putText nevie diakritiku – do obrazu ide verzia bez nej (v UI je text s diakritikou)."""
    import unicodedata

    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


class Camera:
    def __init__(self, on_detections: Callable[[dict[str, Any]], None],
                 on_hailo_change: Callable[[list[str]], None],
                 vdevice_factory: Callable[[], Any] | None = None):
        self.on_detections = on_detections
        self.on_hailo_change = on_hailo_change
        self.vdevice_factory = vdevice_factory
        self.need_detector = False          # detektor potrebuje iná časť (popis scény, učenie)
        self.annotate: Callable[[list[dict[str, Any]], Any], list[dict[str, Any]]] | None = None
        self._last_main: np.ndarray | None = None
        self.viewers = 0
        self.rotation = 180
        self.detection = False
        self.focus = -1.0                   # -1 = auto (AfMode Continuous), inak LensPosition v dioptriach
        self.focus_max: float | None = None   # None = kamera nema ostrenie
        self.running = False
        self.error: str | None = None
        self.fps = 0.0
        self.infer_ms: float | None = None
        self.detection_error: str | None = None
        self.detections: list[dict[str, Any]] = []
        self._jpeg: bytes = placeholder_jpeg("Kamera vypnuta")
        self._jpeg_id = 0
        self._lock = threading.Lock()
        self._lores: np.ndarray | None = None
        self._lores_id = 0
        self._cam = None
        self._hailo = None
        self._stop = threading.Event()
        self.detection_stop = False
        self._threads: list[threading.Thread] = []

    # ---------- verejné API ----------
    def frame(self) -> tuple[int, bytes]:
        with self._lock:
            return self._jpeg_id, self._jpeg

    def start(self) -> None:
        """Zapne kameru (blokujúce – volať cez asyncio.to_thread). Pri chybe vyhodí výnimku."""
        if self.running:
            return
        self._stop.clear()
        if not config.SIMULATE:
            self._open_camera()
        else:
            self.focus_max = 10.0           # simulacia: posuvnik nech sa da skusit
        self.running = True
        self.error = None
        self._threads = [threading.Thread(target=self._capture_loop, name="camera", daemon=True)]
        self._threads[0].start()
        self._apply_detection()
        log.info("kamera zapnutá (rotácia %s°)", self.rotation)

    def stop(self, text: str = "Kamera vypnuta") -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=3)
        self._threads = []
        if self._cam is not None:
            try:
                self._cam.stop()
                self._cam.close()
            except Exception:  # noqa: BLE001
                log.exception("chyba pri zatváraní kamery")
            self._cam = None
        self.running = False
        self.fps = 0.0
        self.detections = []
        self._last_main = None
        with self._lock:
            self._jpeg = placeholder_jpeg(text)
            self._jpeg_id += 1
        log.info("kamera vypnutá")

    def last_frame(self) -> np.ndarray | None:
        """Posledný veľký snímok (BGR) – pre VLM."""
        return self._last_main

    def detector_wanted(self) -> bool:
        return self.detection or self.need_detector

    def set_need_detector(self, need: bool) -> None:
        if need != self.need_detector:
            self.need_detector = need
            if self.running:
                self._apply_detection()

    def configure(self, rotation: int, detection: bool, focus: float | None = None) -> None:
        """Zmena nastavení za behu (rotácia vyžaduje reštart kamery)."""
        rot_changed = rotation != self.rotation
        self.rotation = rotation
        self.detection = detection          # detection = kresliť rámčeky a ukazovať zoznam
        if focus is not None and focus != self.focus:
            self.focus = focus
            self._apply_focus()
        if self.running and rot_changed:
            self.stop()
            self.start()
        elif self.running:
            self._apply_detection()

    def _apply_focus(self) -> None:
        """Ostrenie objektivu (Camera Module 3 / imx708): auto alebo rucne LensPosition."""
        cam = self._cam
        if cam is None:
            return
        try:
            lens = cam.camera_controls.get("LensPosition")
            if not lens:
                self.focus_max = None
                return              # kamera bez motorceku ostrenia
            self.focus_max = float(lens[1])
            if self.focus < 0:
                cam.set_controls({"AfMode": 2})          # 2 = Continuous
            else:
                cam.set_controls({"AfMode": 0, "LensPosition": min(self.focus, self.focus_max)})
        except Exception:  # noqa: BLE001
            log.exception("chyba pri nastaveni ostrenia")

    # ---------- kamera ----------
    def _open_camera(self) -> None:
        from libcamera import Transform  # type: ignore
        from picamera2 import Picamera2  # type: ignore

        flip = 1 if self.rotation == 180 else 0
        cam = Picamera2()
        cfg = cam.create_video_configuration(
            # RGB888 = v pamäti B,G,R (vhodné pre cv2); BGR888 = R,G,B (vstup modelu)
            main={"size": MAIN_SIZE, "format": "RGB888"},
            lores={"size": (640, 640), "format": "BGR888"},
            controls={"FrameRate": FPS},
            transform=Transform(hflip=flip, vflip=flip),
            buffer_count=4,
        )
        cam.configure(cfg)
        cam.start()
        self._cam = cam
        self._apply_focus()

    def _grab(self) -> tuple[np.ndarray, np.ndarray | None]:
        if config.SIMULATE:
            time.sleep(1 / FPS)
            return self._sim_frame(), None
        req = self._cam.capture_request()
        try:
            main = req.make_array("main")
            lores = req.make_array("lores") if self.detector_wanted() else None
        finally:
            req.release()
        return main, lores

    def _capture_loop(self) -> None:
        cv2 = _cv2()
        n, t0 = 0, time.time()
        while not self._stop.is_set():
            try:
                main, lores = self._grab()
            except Exception as e:  # noqa: BLE001
                self.error = f"{type(e).__name__}: {e}"[:200]
                log.exception("chyba kamery")
                time.sleep(1)
                continue
            self._last_main = main
            if lores is not None:
                with self._lock:
                    self._lores = lores
                    self._lores_id += 1
            n += 1
            if time.time() - t0 >= 2:
                self.fps = round(n / (time.time() - t0), 1)
                n, t0 = 0, time.time()
            if self.viewers <= 0:
                continue  # nikto sa nepozerá – nekóduj (šetrí CPU)
            img = main
            if self.detection and self.detections:
                img = main.copy()
                self._draw(img, self.detections)
            ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            if ok:
                with self._lock:
                    self._jpeg = jpg.tobytes()
                    self._jpeg_id += 1

    @staticmethod
    def _draw(img: np.ndarray, items: list[dict[str, Any]]) -> None:
        cv2 = _cv2()
        h, w = img.shape[:2]
        for it in items:
            x, y, bw, bh = it["box"]
            p0 = (int(x * w), int(y * h))
            p1 = (int((x + bw) * w), int((y + bh) * h))
            known = bool(it.get("name"))
            color = (110, 200, 80) if known else (255, 169, 90)     # BGR: naučené = zelené
            cv2.rectangle(img, p0, p1, color, 3 if known else 2)
            if known and it.get("face_box"):
                fx, fy, fw, fh = it["face_box"]
                cv2.rectangle(img, (int(fx * w), int(fy * h)), (int((fx + fw) * w), int((fy + fh) * h)), color, 1)
            text = (f"{ascii_label(it['name'])} {int(it['sim'] * 100)}%" if known
                    else f"{ascii_label(it['label'])} {int(it['score'] * 100)}%")
            (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
            ty = max(p0[1], th + 8)
            cv2.rectangle(img, (p0[0], ty - th - 8), (p0[0] + tw + 8, ty), color, -1)
            cv2.putText(img, text, (p0[0] + 4, ty - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                        (31, 18, 6), 1, cv2.LINE_AA)

    # ---------- detekcia ----------
    def _apply_detection(self) -> None:
        if self.detector_wanted() and self.running:
            old = [t for t in self._threads if t.name == "detect" and t.is_alive()]
            if old and not self.detection_stop:
                return  # už beží
            for t in old:  # práve končí – počkaj, kým uvoľní Hailo
                t.join(timeout=5)
            self._threads = [t for t in self._threads if t.is_alive()]
            self.detection_stop = False
            t = threading.Thread(target=self._detect_loop, name="detect", daemon=True)
            self._threads.append(t)
            t.start()
        else:
            # Hailo zatvára len vlákno detekcie (nie uprostred inferencie z iného vlákna)
            self.detection_stop = True

    def _open_detector(self) -> None:
        if config.SIMULATE:
            self._hailo = "sim"
        else:
            from picamera2.devices import Hailo  # type: ignore

            if self.vdevice_factory:
                self.vdevice_factory()      # zdieľané VDevice (YOLO + VLM)
            self._hailo = Hailo(HEF_PATH)
        self.on_hailo_change(["YOLOv8m (detekcia)"])

    def _close_detector(self) -> None:
        """Volá sa len z vlákna detekcie."""
        h, self._hailo = self._hailo, None
        if h is not None and h != "sim":
            try:
                h.close()
            except Exception:  # noqa: BLE001
                log.exception("chyba pri uvoľnení Hailo")
        if h is not None:
            self.on_hailo_change([])
        self.detections = []
        self.infer_ms = None
        self.on_detections({"items": [], "active": False, "error": self.detection_error})

    def _detect_loop(self) -> None:
        try:
            self._open_detector()
            self.detection_error = None
        except Exception as e:  # noqa: BLE001
            self.detection_error = f"Hailo: {type(e).__name__}: {e}"[:200]
            log.exception("detekcia sa nespustila")
            self.on_detections({"items": [], "active": False, "error": self.detection_error})
            return
        last_id = -1
        last_sent = 0.0
        while not self._stop.is_set() and self.detector_wanted() and not self.detection_stop:
            with self._lock:
                lid, lores = self._lores_id, self._lores
            if lores is None or lid == last_id:
                time.sleep(0.01)
                continue
            last_id = lid
            t = time.time()
            try:
                items = self._sim_detect() if self._hailo == "sim" else parse_nms(self._hailo.run(lores))
            except Exception as e:  # noqa: BLE001
                self.detection_error = f"Hailo: {type(e).__name__}: {e}"[:200]
                log.exception("chyba detekcie")
                time.sleep(1)
                continue
            self.infer_ms = round((time.time() - t) * 1000)
            if self.annotate is not None:          # naučené mená (tváre / predmety)
                try:
                    items = self.annotate(items, self._last_main)
                except Exception:  # noqa: BLE001
                    log.exception("rozpoznávanie naučených")
            self.detections = items
            if time.time() - last_sent >= 0.5:
                last_sent = time.time()
                self.on_detections({"items": items, "active": True, "infer_ms": self.infer_ms,
                                    "visible": self.detection, "error": None})
        self._close_detector()

    # ---------- simulácia ----------
    def _sim_frame(self) -> np.ndarray:
        cv2 = _cv2()
        w, h = MAIN_SIZE
        t = time.time()
        x = np.linspace(0, 1, w, dtype=np.float32)
        img = np.empty((h, w, 3), np.uint8)
        img[:] = (np.stack([60 + 40 * x, 50 + 30 * x, 40 + 20 * x], -1) * 1).astype(np.uint8)
        cx = int(w / 2 + w / 3 * math.sin(t / 2))
        cv2.circle(img, (cx, h // 2), 80, (90, 180, 240), -1)
        cv2.putText(img, "SIMULACIA " + time.strftime("%H:%M:%S"), (30, 50),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.1, (230, 230, 230), 2, cv2.LINE_AA)
        if self.rotation == 180:
            img = img[::-1, ::-1].copy()
        self._sim_cx = cx
        with self._lock:
            self._lores = img
            self._lores_id += 1
        return img

    def _sim_detect(self) -> list[dict[str, Any]]:
        time.sleep(0.03)
        w, h = MAIN_SIZE
        cx = getattr(self, "_sim_cx", w // 2)
        if self.rotation == 180:
            cx = w - cx
        return [{"label": "lopta", "cls": 32, "score": 0.87,
                 "box": [(cx - 80) / w, (h / 2 - 80) / h, 160 / w, 160 / h]}]

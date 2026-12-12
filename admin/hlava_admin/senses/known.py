"""Režim učenia: naučené osoby (tváre) a predmety, ich uloženie a rozpoznávanie.

- Osoba: v rámčeku „osoba“ sa nájde tvár (YuNet), z nej odtlačok 128 čísel (SFace).
- Predmet: odtlačok výrezu 1280 čísel (MobileNetV2, predposledná vrstva).
Všetko beží na CPU (desiatky ms) – Hailo ostáva pre YOLO a VLM.
Porovnanie = kosínusová podobnosť s naučenými príkladmi; meno sa priradí len nad prahom.
"""
from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from ..core import config
from ..core.db import DB

log = logging.getLogger("hlava.senses.known")

MODELS = config.DATA_DIR / "models"
YUNET = MODELS / "face_detection_yunet_2023mar.onnx"
SFACE = MODELS / "face_recognition_sface_2021dec.onnx"
MOBILENET = MODELS / "image_classification_mobilenetv2_2022apr.onnx"
KNOWN_DIR = config.DATA_DIR / "known"
PERSON_CLS = 0
RECOG_EVERY_S = 0.4

SCHEMA = """
CREATE TABLE IF NOT EXISTS known_item (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    kind      TEXT NOT NULL,              -- person | object
    created   REAL NOT NULL,
    last_seen REAL
);
CREATE TABLE IF NOT EXISTS known_example (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id   INTEGER NOT NULL REFERENCES known_item(id) ON DELETE CASCADE,
    kind      TEXT NOT NULL,              -- face | object
    cls       INTEGER,                    -- trieda YOLO (pri predmetoch), inak NULL
    embedding BLOB NOT NULL,
    image     TEXT NOT NULL,              -- relatívna cesta v known/
    created   REAL NOT NULL
);
"""


class LearnError(ValueError):
    """Chyba pre používateľa (napr. „tvár nie je vidieť“)."""


def _cv2():
    import cv2  # type: ignore
    return cv2


def _norm(v: np.ndarray) -> np.ndarray:
    v = v.astype(np.float32).ravel()
    return v / (np.linalg.norm(v) + 1e-9)


def crop(img: np.ndarray, box: list[float], pad: float = 0.0) -> tuple[np.ndarray, tuple[int, int]]:
    """Výrez podľa normalizovaného rámčeka [x, y, w, h]; vráti aj posun (x0, y0)."""
    h, w = img.shape[:2]
    x, y, bw, bh = box
    x0 = int(max(0, (x - bw * pad) * w)); y0 = int(max(0, (y - bh * pad) * h))
    x1 = int(min(w, (x + bw * (1 + pad)) * w)); y1 = int(min(h, (y + bh * (1 + pad)) * h))
    if x1 - x0 < 8 or y1 - y0 < 8:
        raise LearnError("rámček je príliš malý")
    return img[y0:y1, x0:x1], (x0, y0)


def iou(a: list[float], b: list[float]) -> float:
    ax1, ay1, bx1, by1 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    ix = max(0.0, min(ax1, bx1) - max(a[0], b[0])); iy = max(0.0, min(ay1, by1) - max(a[1], b[1]))
    inter = ix * iy
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


# ---------------------------------------------------------------- odtlačky
class Embedder:
    def __init__(self):
        self._lock = threading.Lock()   # cv2.dnn siete nie sú bezpečné pre viac vlákien naraz
        self._det = self._rec = self._net = None

    def available(self) -> dict[str, bool]:
        return {"face": YUNET.exists() and SFACE.exists(), "object": MOBILENET.exists()}

    def _load(self) -> None:
        cv2 = _cv2()
        if self._det is None and YUNET.exists() and SFACE.exists():
            self._det = cv2.FaceDetectorYN.create(str(YUNET), "", (320, 320), 0.75)
            self._rec = cv2.FaceRecognizerSF.create(str(SFACE), "")
        if self._net is None and MOBILENET.exists():
            self._net = cv2.dnn.readNetFromONNX(str(MOBILENET))
            self._net_out = [n for n in self._net.getLayerNames() if "Reshape" in n][-1]

    def face(self, img: np.ndarray, box: list[float]) -> tuple[np.ndarray, list[float]] | None:
        """Najväčšia tvár v rámčeku -> (odtlačok, rámček tváre v súradniciach celej snímky)."""
        with self._lock:
            self._load()
            if self._det is None:
                raise LearnError("chýbajú modely tváre (YuNet/SFace)")
            region, (ox, oy) = crop(img, box, pad=0.05)
            rh, rw = region.shape[:2]
            scale = min(1.0, 480 / max(rh, rw))            # rýchlosť: max 480 px
            small = region if scale == 1.0 else _cv2().resize(region, (int(rw * scale), int(rh * scale)))
            self._det.setInputSize((small.shape[1], small.shape[0]))
            _, faces = self._det.detect(small)
            if faces is None or len(faces) == 0:
                return None
            f = max(faces, key=lambda r: r[2] * r[3]).copy()
            f[:14] /= scale                                   # späť na mierku výrezu
            aligned = self._rec.alignCrop(region, f)
            emb = _norm(self._rec.feature(aligned))
        H, W = img.shape[:2]
        fbox = [(ox + f[0]) / W, (oy + f[1]) / H, f[2] / W, f[3] / H]
        return emb, fbox

    def obj(self, img: np.ndarray, box: list[float]) -> np.ndarray:
        cv2 = _cv2()
        with self._lock:
            self._load()
            if self._net is None:
                raise LearnError("chýba model pre predmety (MobileNetV2)")
            region, _ = crop(img, box, pad=0.03)
            x = cv2.resize(region, (224, 224), interpolation=cv2.INTER_AREA)
            x = cv2.cvtColor(x, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
            x = (x - (0.485, 0.456, 0.406)) / (0.229, 0.224, 0.225)
            self._net.setInput(x.transpose(2, 0, 1)[None].astype(np.float32))
            return _norm(self._net.forward(self._net_out))


# ---------------------------------------------------------------- úložisko
class KnownStore:
    def __init__(self, db: DB, root: Path = KNOWN_DIR):
        self.db = db
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        with db._lock:
            db._conn.executescript(SCHEMA)
        self.version = 0                 # zvýši sa pri každej zmene -> rozpoznávač si obnoví matice
        self._seen: dict[int, float] = {}
        self._seen_flush = 0.0

    # ---- čítanie
    def list(self, q: str = "", kind: str = "") -> list[dict[str, Any]]:
        sql = ("SELECT i.id, i.name, i.kind, i.created, i.last_seen, COUNT(e.id) AS n "
               "FROM known_item i LEFT JOIN known_example e ON e.item_id = i.id WHERE 1=1")
        args: list[Any] = []
        if q:
            sql += " AND i.name LIKE ?"; args.append(f"%{q}%")
        if kind in ("person", "object"):
            sql += " AND i.kind = ?"; args.append(kind)
        sql += " GROUP BY i.id ORDER BY i.name COLLATE NOCASE"
        items = [dict(r) for r in self.db._q(sql, tuple(args))]
        for it in items:
            it["last_seen"] = self._seen.get(it["id"], it["last_seen"])
            it["examples"] = [dict(r) for r in self.db._q(
                "SELECT id, kind, cls, created FROM known_example WHERE item_id=? ORDER BY id", (it["id"],))]
        return items

    def count(self) -> int:
        return self.db._q("SELECT COUNT(*) AS n FROM known_item")[0]["n"]

    def example_path(self, ex_id: int) -> Path | None:
        r = self.db._q("SELECT image FROM known_example WHERE id=?", (ex_id,))
        return self.root / r[0]["image"] if r else None

    def matrices(self) -> dict[str, tuple[np.ndarray, list[int], list[int | None]]]:
        """{'face': (E[n,128], item_ids, cls), 'object': (...)}"""
        out = {}
        for kind, dim in (("face", 128), ("object", 1280)):
            rows = self.db._q("SELECT item_id, cls, embedding FROM known_example WHERE kind=?", (kind,))
            if rows:
                E = np.stack([np.frombuffer(r["embedding"], np.float32) for r in rows])
            else:
                E = np.zeros((0, dim), np.float32)
            out[kind] = (E, [r["item_id"] for r in rows], [r["cls"] for r in rows])
        return out

    def names(self) -> dict[int, tuple[str, str]]:
        return {r["id"]: (r["name"], r["kind"]) for r in self.db._q("SELECT id, name, kind FROM known_item")}

    # ---- zápis
    def add_example(self, name: str, kind: str, ex_kind: str, cls: int | None,
                    emb: np.ndarray, jpeg: bytes) -> dict[str, Any]:
        name = " ".join(name.split())[:60]
        if not name:
            raise LearnError("zadaj názov")
        r = self.db._q("SELECT id, kind FROM known_item WHERE name=?", (name,))
        if r:
            item_id = r[0]["id"]
            if r[0]["kind"] != kind:
                raise LearnError(f"„{name}“ už je naučené ako {'osoba' if r[0]['kind'] == 'person' else 'predmet'}")
        else:
            item_id = self.db._x("INSERT INTO known_item(name, kind, created) VALUES (?,?,?)",
                                 (name, kind, time.time()))
        d = self.root / str(item_id)
        d.mkdir(exist_ok=True)
        rel = f"{item_id}/{int(time.time() * 1000)}.jpg"
        (self.root / rel).write_bytes(jpeg)
        ex_id = self.db._x("INSERT INTO known_example(item_id, kind, cls, embedding, image, created) "
                           "VALUES (?,?,?,?,?,?)",
                           (item_id, ex_kind, cls, emb.astype(np.float32).tobytes(), rel, time.time()))
        self.version += 1
        n = self.db._q("SELECT COUNT(*) AS n FROM known_example WHERE item_id=?", (item_id,))[0]["n"]
        return {"item_id": item_id, "example_id": ex_id, "name": name, "examples": n}

    def forget(self, item_id: int) -> bool:
        if not self.db._q("SELECT 1 FROM known_item WHERE id=?", (item_id,)):
            return False
        self.db._x("DELETE FROM known_item WHERE id=?", (item_id,))   # príklady zmaže CASCADE
        shutil.rmtree(self.root / str(item_id), ignore_errors=True)
        self._seen.pop(item_id, None)
        self.version += 1
        return True

    def delete_example(self, ex_id: int) -> bool:
        r = self.db._q("SELECT item_id, image FROM known_example WHERE id=?", (ex_id,))
        if not r:
            return False
        self.db._x("DELETE FROM known_example WHERE id=?", (ex_id,))
        (self.root / r[0]["image"]).unlink(missing_ok=True)
        # meno bez príkladov nemá zmysel – zabudni ho celé
        if not self.db._q("SELECT 1 FROM known_example WHERE item_id=?", (r[0]["item_id"],)):
            self.forget(r[0]["item_id"])
        self.version += 1
        return True

    def rename(self, item_id: int, new_name: str) -> dict[str, Any]:
        """Premenovanie; ak cieľové meno existuje (rovnaký typ), príklady sa zlúčia."""
        new_name = " ".join(new_name.split())[:60]
        if not new_name:
            raise LearnError("zadaj názov")
        cur = self.db._q("SELECT id, kind FROM known_item WHERE id=?", (item_id,))
        if not cur:
            raise LearnError("neexistuje")
        other = self.db._q("SELECT id, kind FROM known_item WHERE name=? AND id<>?", (new_name, item_id))
        if other:
            if other[0]["kind"] != cur[0]["kind"]:
                raise LearnError("nedá sa zlúčiť osobu s predmetom")
            target = other[0]["id"]
            for r in self.db._q("SELECT id, image FROM known_example WHERE item_id=?", (item_id,)):
                (self.root / str(target)).mkdir(exist_ok=True)
                new_rel = f"{target}/{Path(r['image']).name}"
                src = self.root / r["image"]
                if src.exists():
                    src.rename(self.root / new_rel)
                self.db._x("UPDATE known_example SET item_id=?, image=? WHERE id=?", (target, new_rel, r["id"]))
            self.forget(item_id)
            return {"merged_into": target}
        self.db._x("UPDATE known_item SET name=? WHERE id=?", (new_name, item_id))
        self.version += 1
        return {"renamed": item_id}

    def mark_seen(self, ids: set[int]) -> None:
        now = time.time()
        for i in ids:
            self._seen[i] = now
        if now - self._seen_flush > 30 and self._seen:       # do DB raz za 30 s (šetrí SD)
            self._seen_flush = now
            for i, t in list(self._seen.items()):
                self.db._x("UPDATE known_item SET last_seen=? WHERE id=?", (t, i))


# ---------------------------------------------------------------- rozpoznávanie
class Recognizer:
    def __init__(self, store: KnownStore, emb: Embedder):
        self.store, self.emb = store, emb
        self.enabled = True
        self.face_thr = 0.45      # SFace kosínus: autori odporúčajú 0.363; my opatrnejšie
        self.obj_thr = 0.80
        self._ver = -1
        self._mats: dict[str, Any] = {}
        self._names: dict[int, tuple[str, str]] = {}
        self._last_t = 0.0
        self._last: list[dict[str, Any]] = []     # posledné rozpoznania (box, meno) na prenesenie
        self.ms: int | None = None

    def active(self) -> bool:
        return self.enabled and self.store.count() > 0

    def _refresh(self) -> None:
        if self._ver != self.store.version:
            self._mats = self.store.matrices()
            self._names = self.store.names()
            self._ver = self.store.version

    @staticmethod
    def _best(E: np.ndarray, ids: list[int], v: np.ndarray, mask: list[bool] | None = None):
        if len(ids) == 0:
            return None, 0.0
        sims = E @ v
        if mask is not None:
            sims = np.where(mask, sims, -1.0)
        k = int(np.argmax(sims))
        return ids[k], float(sims[k])

    def annotate(self, items: list[dict[str, Any]], frame: np.ndarray | None) -> list[dict[str, Any]]:
        """Doplní položkám 'name', 'known_id', 'sim'. Ťažké výpočty max. každých 0,4 s;
        medzitým sa mená prenesú z predchádzajúceho výsledku podľa prekrytia rámčekov."""
        if not self.enabled or frame is None or not items:
            return items
        now = time.time()
        if now - self._last_t < RECOG_EVERY_S:
            for it in items:
                best = max(self._last, key=lambda r: iou(r["box"], it["box"]) if r["cls"] == it["cls"] else 0,
                           default=None)
                if best and best["cls"] == it["cls"] and iou(best["box"], it["box"]) > 0.3:
                    it.update(name=best["name"], known_id=best["known_id"], sim=best["sim"])
            return items
        self._last_t = now
        self._refresh()
        t0 = time.time()
        faceE, faceIds, _ = self._mats.get("face", (None, [], []))
        objE, objIds, objCls = self._mats.get("object", (None, [], []))
        found: list[dict[str, Any]] = []
        seen: set[int] = set()
        for it in items:
            try:
                if it["cls"] == PERSON_CLS and faceIds:
                    r = self.emb.face(frame, it["box"])
                    if r is None:
                        continue
                    kid, sim = self._best(faceE, faceIds, r[0])
                    it["face_box"] = r[1]
                    thr = self.face_thr
                elif it["cls"] != PERSON_CLS and objIds and it["cls"] in objCls:
                    v = self.emb.obj(frame, it["box"])
                    kid, sim = self._best(objE, objIds, v, [c == it["cls"] for c in objCls])
                    thr = self.obj_thr
                else:
                    continue
            except Exception:  # noqa: BLE001
                log.exception("rozpoznávanie")
                continue
            if kid is not None and sim >= thr and kid in self._names:
                it.update(name=self._names[kid][0], known_id=kid, sim=round(sim, 2))
                found.append({"box": it["box"], "cls": it["cls"], "name": it["name"],
                              "known_id": kid, "sim": it["sim"]})
                seen.add(kid)
        self._last = found
        self.ms = round((time.time() - t0) * 1000)
        if seen:
            self.store.mark_seen(seen)
        return items


def make_example(emb: Embedder, frame: np.ndarray, box: list[float], kind: str,
                 cls: int | None) -> tuple[str, np.ndarray, bytes]:
    """Odtlačok + náhľad JPEG pre nový príklad. Vráti (ex_kind, embedding, jpeg)."""
    cv2 = _cv2()
    if kind == "person":
        r = emb.face(frame, box)
        if r is None:
            raise LearnError("v označenom rámčeku nie je vidieť tvár – otoč sa ku kamere alebo označ tvár väčšie")
        vec, fbox = r
        thumb, _ = crop(frame, fbox, pad=0.35)
        ex_kind, cls = "face", None
    else:
        vec = emb.obj(frame, box)
        thumb, _ = crop(frame, box, pad=0.03)
        ex_kind = "object"
    th, tw = thumb.shape[:2]
    s = 200 / max(th, tw)
    if s < 1:
        thumb = cv2.resize(thumb, (int(tw * s), int(th * s)), interpolation=cv2.INTER_AREA)
    ok, jpg = cv2.imencode(".jpg", thumb, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return ex_kind, vec, jpg.tobytes()

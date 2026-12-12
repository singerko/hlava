"""Popis scény – „čo kamera vidí“ – po slovensky, pravidelne každých N sekúnd.

Režimy (engine):
- basic: veta zo zoznamu detekcií YOLO (okamžite, bez ďalšieho modelu),
- llm:   prirodzený popis z detekcií cez lokálny LLM (hailo-ollama),
- vlm:   model sa pozerá priamo na obraz (Qwen2-VL-2B na Hailo-10H),
- auto:  vlm, ak je k dispozícii, inak llm, inak basic.
"""
from __future__ import annotations

import json
import re
import logging
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable

import httpx
import numpy as np

from ..core import config, llm

log = logging.getLogger("hlava.senses.scene")

OLLAMA = "http://127.0.0.1:11434"
SCENE_LLM = "qwen2.5-instruct:1.5b"
VLM_HEF = config.DATA_DIR / "models" / "Qwen2-VL-2B-Instruct.hef"
ENGINES = ("auto", "basic", "llm", "vlm")
ENGINE_LABELS = {"basic": "detekcia", "llm": "LLM z detekcií", "vlm": "VLM (obraz)", "check": "kontrola obrazu"}

# Kvalita obrazu (sivý snímok 160x90, hodnoty 0–255). Prahy overené na IMX708 – viď postup.txt.
IMG_COVERED_MEAN, IMG_COVERED_STD = 25, 12   # tma + bez kontrastu = zakrytá / úplná tma
IMG_DARK_MEAN = 40
IMG_OVER_FRAC = 0.5                           # podiel takmer bielych pixelov (> 245)
IMG_FLAT_STD = 8                              # jednoliaty obraz (napr. papier tesne pred objektívom)
IMG_BLUR_LAP = 15                             # rozptyl Laplaciánu – menej = rozmazané
IMAGE_LABELS = {
    "covered": "kamera je zakrytá alebo je úplná tma",
    "dark": "obraz je veľmi tmavý",
    "overexposed": "obraz je preexponovaný (príliš svetla)",
    "flat": "obraz je jednoliaty, bez detailov (kamera je asi zakrytá)",
    "blurry": "obraz je veľmi rozmazaný",
}


def image_quality(frame: np.ndarray | None) -> dict[str, Any]:
    """Je na snímku vôbec čo popisovať? state: ok | covered | dark | overexposed | flat | blurry."""
    import cv2  # type: ignore
    if frame is None:
        return {"state": "none", "label": "zo kamery nejde obraz"}
    g = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90), interpolation=cv2.INTER_AREA)
    mean, std = float(g.mean()), float(g.std())
    over = float((g > 245).mean())
    lap = float(cv2.Laplacian(g, cv2.CV_64F).var())
    if mean < IMG_COVERED_MEAN and std < IMG_COVERED_STD:
        state = "covered"
    elif mean < IMG_DARK_MEAN:
        state = "dark"
    elif over > IMG_OVER_FRAC:
        state = "overexposed"
    elif std < IMG_FLAT_STD:
        state = "flat"
    elif lap < IMG_BLUR_LAP:
        state = "blurry"
    else:
        state = "ok"
    return {"state": state, "label": IMAGE_LABELS.get(state, ""), "mean": round(mean, 1),
            "std": round(std, 1), "over": round(over, 3), "sharp": round(lap, 1)}

# Qwen2-VL-2B (kvantizovaný) po slovensky generuje nezmysly -> pýtame sa po anglicky a prekladáme.
VLM_PROMPT_EN = ("Describe what you see in one or two short sentences. "
                 "Mention people, what they are doing, and the most important objects.")
# Zistené 2026-12-08: na Hailo-10H beží naraz len jeden generatívny model (VLM alebo LLM)
# a hailo-ollama nedostane zariadenie, kým ho drží senses (HAILO_OUT_OF_PHYSICAL_DEVICES,
# potom SEGV). Lokálne 1.5B LLM navyše po slovensky neprekladajú. Preto zatiaľ bez prekladu
# a bez režimu „llm“ v automatike; preklad príde cez externý model (E4) alebo CPU prekladač.
LOCAL_LLM_ENABLED = False
SCENE_CHANGE_MIN = 4.0     # priem. rozdiel jasu (0–255) snímku 32x18; šum kamery ~1, pohyb osoby 3–10
SCENE_MAX_AGE_S = 300      # aj nezmenenú scénu popíš znova najneskôr po 5 min

# Slovenčina: jazykový model s API ako OpenAI (predvolene Gemma 3 4B na CPU Pi, služba hlava-llm;
# zdroj sa prepína v nastaveniach: llm_source / llm_sources – Pi, notebook, GPU stroj v sieti).
SK_SYSTEM = ("Si robotická hlava s kamerou a hovoríš po slovensky. Dostaneš anglický popis toho, "
             "čo práve vidí tvoja kamera. Povedz to vlastnými slovami spisovnou slovenčinou "
             "v prvej osobe, jednou alebo dvomi krátkymi vetami (napr. „Vidím…“). "
             "Nič si nevymýšľaj a nepíš nič iné.")
LLM_SYSTEM_SK = ("Si robotická hlava s kamerou. Dostaneš zoznam objektov, ktoré rozpoznala kamera, "
                 "s ich polohou v zábere. Napíš JEDNU krátku, prirodzenú vetu po slovensky, čo vidíš. "
                 "Nevymýšľaj si objekty, ktoré nie sú v zozname. Nepíš nič iné.")


def where(box: list[float]) -> str:
    cx = box[0] + box[2] / 2
    return "vľavo" if cx < 0.36 else "vpravo" if cx > 0.64 else "v strede"


def basic_description(items: list[dict[str, Any]]) -> str:
    """Deterministický popis zo zoznamu detekcií (zoskupené, s polohou)."""
    if not items:
        return "Nevidím nič, čo by som rozpoznal."
    counts = Counter(i.get("name") or i["label"] for i in items)
    pos: dict[str, str] = {}
    for i in items:                       # poloha najistejšej detekcie danej triedy
        pos.setdefault(i.get("name") or i["label"], where(i["box"]))
    parts = []
    for label, n in counts.most_common(6):
        parts.append(f"{label} ({pos[label]})" if n == 1 else f"{n}× {label}")
    return "V zábere je: " + ", ".join(parts) + "."


def trim_sentences(text: str, max_sentences: int = 2) -> str:
    """Najviac N viet a odrezať nedokončenú vetu (model skončí na limite tokenov)."""
    sents = re.findall(r"[^.!?]+[.!?]", text)
    return " ".join(x.strip() for x in sents[:max_sentences]) if sents else text


def detections_for_llm(items: list[dict[str, Any]]) -> str:
    counts = Counter(i["label"] for i in items)
    lines = []
    for label, n in counts.most_common(8):
        places = sorted({where(i["box"]) for i in items if i["label"] == label})
        lines.append(f"- {label}: {n}× ({', '.join(places)})")
    return "\n".join(lines) if lines else "- (nič)"


class SceneDescriber:
    def __init__(self, get_detections: Callable[[], list[dict[str, Any]]],
                 get_frame: Callable[[], np.ndarray | None],
                 on_result: Callable[[dict[str, Any]], None],
                 hailo_vdevice: Callable[[], Any]):
        self.get_detections = get_detections
        self.get_frame = get_frame
        self.on_result = on_result
        self.hailo_vdevice = hailo_vdevice
        self.enabled = False
        self.engine = "auto"
        self.interval = 10
        self.last: dict[str, Any] = {"text": None}
        self.busy = False
        self._vlm = None
        self._vlm_error: str | None = None
        self._vlm_error_at = 0.0
        self._llm_ok_until = 0.0
        self._cpu_ok_until = 0.0
        self._cpu_fail_until = 0.0
        self.llm_url = "http://127.0.0.1:8090/v1"
        self.llm_model = ""
        self.llm_key: str | None = None
        self.llm_used: str | None = None
        self.get_examples: Callable[[], list[dict[str, Any]]] | None = None
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.camera_on = False
        self._force = False
        self.paused: Callable[[], bool] = lambda: False   # napr. počas učenia (VLM brzdí proces)
        self._last_sig: tuple[np.ndarray, frozenset[str]] | None = None   # snímok + mená z posl. popisu
        self._last_desc_at = 0.0
        self.skipped = 0

    # ---------- ovládanie ----------
    def configure(self, enabled: bool, engine: str, interval: int,
                  llm_cfg: tuple[str, str, str | None] | None = None) -> None:
        self.enabled, self.engine, self.interval = enabled, engine, interval
        if llm_cfg is not None and llm_cfg != (self.llm_url, self.llm_model, self.llm_key):
            self.llm_url, self.llm_model, self.llm_key = llm_cfg
            self._cpu_ok_until = self._cpu_fail_until = 0.0
        if engine not in ("vlm", "auto"):
            self._release_vlm()
        self._ensure_thread()
        self._wake.set()

    def describe_now(self) -> None:
        self._ensure_thread()
        self._force = True
        self._wake.set()

    def needs_detector(self) -> bool:
        """basic/llm potrebujú detekcie YOLO (aj keď sa rámčeky nekreslia)."""
        return self.enabled and self.camera_on and self.resolve_engine(dry=True) in ("basic", "llm")

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=5)
        self._release_vlm()

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="scene", daemon=True)
            self._thread.start()

    # ---------- výber režimu ----------
    def vlm_available(self) -> bool:
        if self._vlm_error and time.time() - self._vlm_error_at > 60:
            self._vlm_error = None          # skúsiť znova (napr. Hailo držal iný proces)
        return VLM_HEF.exists() and self._vlm_error is None and not config.SIMULATE

    def llm_available(self) -> bool:
        if config.SIMULATE or not LOCAL_LLM_ENABLED:
            return False
        if time.time() < self._llm_ok_until:
            return True
        try:
            r = httpx.get(f"{OLLAMA}/hailo/v1/list", timeout=2)
            ok = SCENE_LLM in r.json().get("models", [])
            if ok:
                # model musí byť stiahnutý – overíme cez /api/tags (Ollama formát), ak existuje
                t = httpx.get(f"{OLLAMA}/api/tags", timeout=2)
                if t.status_code == 200:
                    names = [m.get("name") or m.get("model") for m in t.json().get("models", [])]
                    ok = SCENE_LLM in names
            if ok:
                self._llm_ok_until = time.time() + 60
            return ok
        except (httpx.HTTPError, ValueError, OSError):
            return False

    def resolve_engine(self, dry: bool = False) -> str:
        if self.engine == "llm" and not LOCAL_LLM_ENABLED:
            return "basic"
        if self.engine != "auto":
            return self.engine
        if self.vlm_available():
            return "vlm"
        if not dry and self.llm_available():
            return "llm"
        return "llm" if dry and time.time() < self._llm_ok_until else "basic"

    def vlm_loaded(self) -> bool:
        return self._vlm is not None

    def status(self) -> dict[str, Any]:
        return {"enabled": self.enabled, "engine": self.engine, "interval": self.interval,
                "sk_llm": self._cpu_ok_until > time.time(),
                "vlm_available": VLM_HEF.exists(), "vlm_error": self._vlm_error,
                "busy": self.busy, "skipped": self.skipped}

    # ---------- slučka ----------
    def _loop(self) -> None:
        next_at = 0.0
        while not self._stop.is_set():
            self._wake.wait(timeout=1)
            self._wake.clear()
            if self._stop.is_set():
                break
            now = time.time()
            if not (self.enabled and self.camera_on) or self.paused():
                continue
            if not self._force and now < next_at:
                continue
            force, self._force = self._force, False
            r = self._describe_once(force)
            if r is False:
                self._force = force         # ešte niet snímku z kamery – skús o sekundu, nie o interval
                continue
            # zlý obraz (zakrytá, tma…): kontroluj často, aby sa po náprave hneď popísalo
            next_at = time.time() + (r if isinstance(r, float) else self.interval)

    def _scene_sig(self, frame: np.ndarray) -> tuple[np.ndarray, frozenset[str]]:
        import cv2  # type: ignore
        small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (32, 18), interpolation=cv2.INTER_AREA)
        return small.astype(np.int16), frozenset(i["name"] for i in self.get_detections() if i.get("name"))

    def _unchanged(self, sig: tuple[np.ndarray, frozenset[str]]) -> bool:
        """Scéna sa od posledného popisu nezmenila → netreba znova VLM ani preklad."""
        if self._last_sig is None or time.time() - self._last_desc_at > SCENE_MAX_AGE_S:
            return False
        diff = float(np.abs(sig[0] - self._last_sig[0]).mean())
        log.debug("zmena scény %.1f", diff)
        return sig[1] == self._last_sig[1] and diff < SCENE_CHANGE_MIN

    def _describe_once(self, force: bool = False) -> bool | float | None:
        engine = self.resolve_engine()
        sig = None
        frame = self.get_frame()
        if engine == "vlm" and frame is None:
            return False                    # kamera sa ešte len rozbieha
        if frame is not None:
            q = image_quality(frame)
            if q["state"] != "ok":          # nie je čo popisovať – povedz prečo, VLM nespúšťaj
                self.last = {"text": f"Nič poriadne nevidím – {q['label']}.", "text_en": None,
                             "translated": False, "translating": False, "llm": None, "engine": "check",
                             "engine_label": ENGINE_LABELS["check"], "ms": 0, "ts": time.time(),
                             "error": None, "image": q}
                self._last_sig = None       # po náprave obrazu hneď nový popis
                self.on_result(self.last)
                return 3.0
        if engine == "vlm":
            sig = self._scene_sig(frame)
            if not force and not self.last.get("error") and self._unchanged(sig):
                self.skipped += 1
                return
        self.busy = True
        t0 = time.time()
        try:
            text_en = None
            if engine == "vlm":
                text_en = self._vlm_describe()
                vlm_ms = round((time.time() - t0) * 1000)
                sk_ok = self.cpu_llm_available()
                # anglický popis hneď, slovenský o ~10 s neskôr (nahradí ho)
                self.on_result({"text": text_en, "text_en": text_en, "translated": False,
                                "translating": sk_ok, "engine": engine,
                                "engine_label": ENGINE_LABELS[engine], "ms": vlm_ms,
                                "ts": time.time(), "error": None})
                names = ", ".join(sorted({i["name"] for i in self.get_detections() if i.get("name")}))
                text = (self._translate(text_en, names) if sk_ok else None) or text_en
            elif engine == "llm":
                text = self._llm_describe()
            else:
                text = basic_description(self.get_detections())
            res = {"text": text, "text_en": text_en, "translated": text_en is not None and text != text_en,
                   "translating": False, "llm": self.llm_used if text_en and text != text_en else None,
                   "engine": engine, "engine_label": ENGINE_LABELS[engine],
                   "ms": round((time.time() - t0) * 1000), "ts": time.time(), "error": None}
        except Exception as e:  # noqa: BLE001 – zlyhanie = záložný popis + chyba v UI
            log.exception("popis scény zlyhal (%s)", engine)
            res = {"text": basic_description(self.get_detections()), "engine": "basic",
                   "engine_label": ENGINE_LABELS["basic"], "ms": round((time.time() - t0) * 1000),
                   "ts": time.time(), "error": f"{ENGINE_LABELS[engine]}: {e}"[:200]}
        finally:
            self.busy = False
        if not res.get("error"):
            self._last_sig, self._last_desc_at = sig, time.time()
        self.last = res
        self.on_result(res)

    # ---------- preklad EN -> SK ----------
    def _ollama_chat(self, system: str, user: str, num_predict: int) -> str:
        body = {"model": SCENE_LLM, "stream": False,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "options": {"temperature": 0.2, "num_predict": num_predict}}
        r = httpx.post(f"{OLLAMA}/api/chat", json=body, timeout=60)
        r.raise_for_status()
        text = ""
        for line in r.text.splitlines():      # odpoveď môže prísť aj ako NDJSON
            try:
                j = json.loads(line)
            except json.JSONDecodeError:
                continue
            text += (j.get("message") or {}).get("content", "")
        return text.strip()

    def cpu_llm_available(self) -> bool:
        if config.SIMULATE:
            return False
        if time.time() < self._cpu_ok_until:
            return True
        if time.time() < self._cpu_fail_until:
            return False
        try:
            llm.list_models(self.llm_url, timeout=2, key=self.llm_key)
            ok = True
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            self._cpu_ok_until = time.time() + 30
        else:
            self._cpu_fail_until = time.time() + 15     # neskúšaj nedostupný server pri každom popise
        return ok

    def _translate(self, text_en: str, names: str = "") -> str | None:
        """Slovenský popis cez Gemmu na CPU (~10 s). None = nedostupné, ostane angličtina."""
        if not self.cpu_llm_available():
            return None
        user = text_en + (f"\n(Mená, ktoré poznáš: {names}.)" if names else "")
        # opravy od používateľa ako vzory (rovnaký začiatok zadania -> llama.cpp ho má v cache)
        msgs: list[dict[str, Any]] = [{"role": "system", "content": SK_SYSTEM}]
        if self.get_examples:
            for ex in self.get_examples():
                msgs += [{"role": "user", "content": ex["source"]},
                         {"role": "assistant", "content": ex["corrected"]}]
        msgs.append({"role": "user", "content": user})
        try:
            r = llm.chat(self.llm_url, self.llm_model, msgs,
                         max_tokens=90, temperature=0.3, timeout=90, key=self.llm_key)
            self.llm_used = r["model"]
            return trim_sentences(r["text"].strip('"„“')) or None
        except llm.LLMError as e:
            log.warning("slovenský popis zlyhal: %s", e)
            self._cpu_ok_until = 0
            return None

    # ---------- LLM z detekcií ----------
    def _llm_describe(self) -> str:
        items = self.get_detections()
        if not items:
            return "Nevidím nič, čo by som rozpoznal."
        text = self._ollama_chat(LLM_SYSTEM_SK, "Objekty v zábere:\n" + detections_for_llm(items), 60)
        text = text.split("\n")[0]
        if not text:
            raise RuntimeError("prázdna odpoveď LLM")
        return text

    # ---------- VLM ----------
    def _load_vlm(self) -> None:
        if self._vlm is not None:
            return
        from hailo_platform.genai import VLM  # type: ignore

        t = time.time()
        self._vlm = VLM(self.hailo_vdevice(), str(VLM_HEF))
        log.info("VLM načítaný za %.1f s, vstup %s", time.time() - t, self._vlm.input_frame_shape())

    def _release_vlm(self) -> None:
        v, self._vlm = self._vlm, None
        if v is not None:
            try:
                v.release()
            except Exception:  # noqa: BLE001
                log.exception("uvoľnenie VLM")

    def _vlm_describe(self) -> str:
        import cv2  # type: ignore

        frame = self.get_frame()
        if frame is None:
            raise RuntimeError("žiadny snímok z kamery")
        try:
            self._load_vlm()
        except Exception as e:
            self._vlm_error = f"{type(e).__name__}: {e}"[:200]
            self._vlm_error_at = time.time()
            raise
        h, w, _ = self._vlm.input_frame_shape()
        img = cv2.resize(frame, (w, h), interpolation=cv2.INTER_AREA)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB).astype(self._vlm.input_frame_format_type())
        img = np.ascontiguousarray(img)
        text = VLM_PROMPT_EN
        known = [(i["name"], where(i["box"])) for i in self.get_detections() if i.get("name")]
        if known:   # naučené mená – nech ich model použije namiesto „a man“
            pos_en = {"vľavo": "on the left", "vpravo": "on the right", "v strede": "in the middle"}
            text += " Known people/objects: " + "; ".join(f"{n} ({pos_en[p]})" for n, p in known) + \
                    ". Refer to them by these names."
        prompt = [{"role": "user", "content": [{"type": "image"}, {"type": "text", "text": text}]}]
        self._vlm.clear_context()
        # generate_all drží GIL počas celého generovania (proces zamrzne ~9 s, aj kamera);
        # streamovanie po tokenoch GIL medzi tokenmi pustí.
        # read() drží GIL, kým token nepríde (~120 ms) – kamera by sekala. Krátky timeout + sleep
        # pustí ostatné vlákna medzi pokusmi (zmerané: p95 výpadok 125 ms -> 20 ms, rýchlosť rovnaká).
        from hailo_platform.pyhailort import _pyhailort  # type: ignore
        generating = _pyhailort.LLMGeneratorCompletionStatus.GENERATING
        parts: list[str] = []
        deadline = time.time() + 60
        with self._vlm.generate(prompt=prompt, frames=[img], temperature=0.2,
                                max_generated_tokens=70) as gen:
            while gen.generation_status == generating:
                if time.time() > deadline:
                    raise TimeoutError("VLM negeneruje")
                try:
                    parts.append(gen.read(timeout_ms=15))
                except Exception:  # noqa: BLE001 – HAILO_TIMEOUT: token ešte nie je
                    time.sleep(0.005)
        return trim_sentences("".join(parts).replace("<|im_end|>", "").strip())

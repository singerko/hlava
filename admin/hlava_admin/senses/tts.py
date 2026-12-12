"""Reč (TTS): Piper lokálne na CPU Pi. Hlasy = súbory .onnx + .onnx.json v DATA_DIR/voices.

Výstup: WAV pre prehliadač (reproduktor počítača) alebo priamo do zosilňovača Pi (audio.play,
s oscilogramom hlasu). Syntéza ide po vetách – hlava začne hovoriť po prvej vete.
"""
from __future__ import annotations

import io
import logging
import threading
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

from ..core import config

log = logging.getLogger("hlava.senses.tts")

VOICES_DIR = config.DATA_DIR / "voices"
DEFAULT_VOICE = "sk_SK-lili-medium"


def _piper():
    try:
        import piper_tts as p  # type: ignore   # nový názov balíka (piper-tts ≥ 1.9)
    except ImportError:
        import piper as p  # type: ignore
    return p


def list_voices(voices_dir: Path = VOICES_DIR) -> list[str]:
    if not voices_dir.is_dir():
        return []
    return sorted(p.stem for p in voices_dir.glob("*.onnx") if p.with_suffix(".onnx.json").exists())


def to_wav(pcm: np.ndarray, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(np.asarray(pcm, dtype=np.int16).tobytes())
    return buf.getvalue()


def resample(pcm: np.ndarray, rate: int, target: int) -> np.ndarray:
    """int16 mono -> float32 -1..1 v cieľovej frekvencii (lineárna interpolácia, na reč stačí)."""
    x = np.asarray(pcm, dtype=np.float32) / 32768.0
    if rate == target or not len(x):
        return x
    n = int(round(len(x) * target / rate))
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


class TTS:
    def __init__(self, voices_dir: Path = VOICES_DIR):
        self.voices_dir = voices_dir
        self._voice = None
        self._voice_id: str | None = None
        self._lock = threading.Lock()          # syntéza naraz len jedna (CPU)
        self.error: str | None = None

    def available(self) -> bool:
        try:
            _piper()
        except ImportError:
            return False
        return bool(list_voices(self.voices_dir))

    def _load(self, voice_id: str):
        if self._voice is not None and self._voice_id == voice_id:
            return self._voice
        PiperVoice = _piper().PiperVoice
        path = self.voices_dir / f"{voice_id}.onnx"
        if not path.exists():
            raise RuntimeError(f"hlas {voice_id} nie je v {self.voices_dir}")
        t = time.time()
        self._voice = PiperVoice.load(str(path))
        self._voice_id = voice_id
        log.info("hlas %s načítaný za %.1f s", voice_id, time.time() - t)
        return self._voice

    def synthesize(self, text: str, voice_id: str = DEFAULT_VOICE, rate: float = 1.0,
                   pitch: float = 1.0) -> tuple[np.ndarray, int]:
        """Vráti (int16 mono, frekvencia). rate > 1 = rýchlejšia reč; pitch < 1 = hlbší hlas.
        Výška: Piper hovorí rýchlejšie (length_scale × pitch) a výsledok sa prehrá pomalšie
        (frekvencia × pitch) – dĺžka ostane, hlas (aj farba) klesne ako u väčšieho človeka."""
        pitch = max(0.6, min(1.4, pitch))
        SynthesisConfig = _piper().SynthesisConfig
        with self._lock:
            voice = self._load(voice_id)
            cfg = SynthesisConfig(length_scale=pitch / max(0.5, min(2.0, rate)))
            chunks = [c.audio_int16_array for c in voice.synthesize(text, syn_config=cfg)]
            sr = int(round(voice.config.sample_rate * pitch))
        pcm = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)
        return pcm, sr

    def status(self) -> dict[str, Any]:
        return {"voices": list_voices(self.voices_dir), "loaded": self._voice_id, "error": self.error}

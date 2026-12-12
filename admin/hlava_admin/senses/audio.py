"""Zvuk: vstup z 2 mikrofónov INMP441 a výstup na MAX98357A cez I2S kartu (ALSA, 48 kHz, S32).

- Vstupný stream beží len keď je zapnutý aspoň jeden mikrofón (alebo zdroj „generátor“).
- Výstupný stream beží len keď je zapnutý reproduktor.
- Pre oscilogramy sa z každých 10 ms (480 vzoriek) počíta min/max -> 100 bodov/s na kanál,
  do prehliadača ide balík 20× za sekundu. Výstupný oscilogram sa počíta z presne tých
  vzoriek, ktoré idú do zosilňovača.
"""
from __future__ import annotations

import logging
import math
import queue
import threading
import time
from collections import deque
from typing import Any, Callable

import numpy as np

from ..core import config

log = logging.getLogger("hlava.senses.audio")

RATE = 48000
BLOCK = 480                  # 10 ms -> 1 bod oscilogramu
POINTS_PER_MSG = 5           # 5 bodov = 50 ms -> 20 správ/s
FULL = float(2 ** 31)
SILENCE_DB = -70.0
CLIP = 0.99
CARD_MATCH = "googlevoicehat"


def db(x: float) -> float:
    return round(20 * math.log10(x), 1) if x > 1e-9 else -120.0


class Meter:
    """Zhromažďuje body oscilogramu a úrovne pre jeden zdroj (mic0, mic1, out)."""

    def __init__(self) -> None:
        self.mins: list[float] = []
        self.maxs: list[float] = []
        self.sq = 0.0
        self.n = 0
        self.peak = 0.0
        self.clip = False

    def add(self, x: np.ndarray) -> None:
        """x = float32 v rozsahu -1..1, dĺžka BLOCK."""
        self.mins.append(round(float(x.min()), 4))
        self.maxs.append(round(float(x.max()), 4))
        self.sq += float(np.dot(x, x))
        self.n += x.size
        p = float(np.abs(x).max()) if x.size else 0.0
        self.peak = max(self.peak, p)
        self.clip = self.clip or p >= CLIP

    def ready(self) -> bool:
        return len(self.mins) >= POINTS_PER_MSG

    def take(self) -> dict[str, Any]:
        rms = math.sqrt(self.sq / self.n) if self.n else 0.0
        out = {"min": self.mins, "max": self.maxs, "rms_db": db(rms),
               "peak_db": db(self.peak), "clip": self.clip}
        self.__init__()
        return out


def find_device() -> int:
    import sounddevice as sd  # type: ignore

    for i, d in enumerate(sd.query_devices()):
        if CARD_MATCH in d["name"]:
            return i
    raise RuntimeError("zvuková karta I2S (googlevoicehat) nenájdená")


class Audio:
    def __init__(self, on_speaking: Callable[[bool], None]):
        self.on_speaking = on_speaking      # volá sa z audio vlákna
        self.mic_enabled = {"mic0": False, "mic1": False}
        self.speaker_enabled = False
        self.source = "mic"                 # "mic" | "generator"
        self.volume = 0.3
        self.subscribers = 0                # koľko prehliadačov chce oscilogramy
        self._in = None
        self._out = None
        self._gen_thread: threading.Thread | None = None
        self._gen_stop = threading.Event()
        self._out_sim_thread: threading.Thread | None = None
        self._meters = {"mic0": Meter(), "mic1": Meter(), "out": Meter()}
        self._lock = threading.Lock()
        self._play: deque[np.ndarray] = deque()   # float32 (N, 2)
        self._play_pos = 0
        self.speaking = False
        self._silent_blocks = 0
        self._pending: dict[str, list[dict[str, Any]]] = {}
        self._plock = threading.Lock()
        self.input_error: str | None = None
        # posledné sekundy vstupu pre STT (E6)
        self.recent = deque(maxlen=int(RATE / BLOCK * 30))

    # ---------- ovládanie ----------
    def set_volume(self, percent: int) -> None:
        self.volume = max(0.0, min(1.0, (percent / 100) ** 2))   # približne logaritmicky

    def set_mic(self, name: str, enabled: bool) -> None:
        self.mic_enabled[name] = enabled
        self._update_input()

    def set_source(self, source: str) -> None:
        if source != self.source:
            self.source = source
            self._close_input()
            self._update_input()

    def _need_input(self) -> bool:
        return any(self.mic_enabled.values())

    def _update_input(self) -> None:
        if self._need_input():
            self._open_input()
        else:
            self._close_input()

    def _open_input(self) -> None:
        if self._in is not None or (self._gen_thread and self._gen_thread.is_alive()):
            return
        if self.source == "generator" or config.SIMULATE:
            self._gen_stop.clear()
            self._gen_thread = threading.Thread(target=self._generator_loop, name="audio-gen", daemon=True)
            self._gen_thread.start()
            log.info("vstup: generátor")
            return
        import sounddevice as sd  # type: ignore

        self._in = sd.InputStream(device=find_device(), channels=2, samplerate=RATE, dtype="int32",
                                  blocksize=BLOCK, callback=self._in_cb)
        self._in.start()
        log.info("vstup: mikrofóny (I2S)")

    def _close_input(self) -> None:
        if self._in is not None:
            try:
                self._in.stop()
                self._in.close()
            except Exception:  # noqa: BLE001
                log.exception("chyba pri zatváraní vstupu")
            self._in = None
        if self._gen_thread is not None:
            self._gen_stop.set()
            self._gen_thread.join(timeout=2)
            self._gen_thread = None

    def set_speaker(self, enabled: bool) -> None:
        self.speaker_enabled = enabled
        if enabled:
            self._open_output()
        else:
            self._close_output()

    def _open_output(self) -> None:
        if self._out is not None or (self._out_sim_thread and self._out_sim_thread.is_alive()):
            return
        if config.SIMULATE:
            self._gen_stop.clear()
            self._out_sim_thread = threading.Thread(target=self._out_sim_loop, name="audio-out-sim", daemon=True)
            self._out_sim_thread.start()
            return
        import sounddevice as sd  # type: ignore

        self._out = sd.OutputStream(device=find_device(), channels=2, samplerate=RATE, dtype="int32",
                                    blocksize=BLOCK, callback=self._out_cb)
        self._out.start()
        log.info("výstup: reproduktor (I2S)")

    def _close_output(self) -> None:
        with self._lock:
            self._play.clear()
            self._play_pos = 0
        if self._out is not None:
            try:
                self._out.stop()
                self._out.close()
            except Exception:  # noqa: BLE001
                log.exception("chyba pri zatváraní výstupu")
            self._out = None
        if self._out_sim_thread is not None:
            t, self._out_sim_thread = self._out_sim_thread, None
            t.join(timeout=2)
        self._set_speaking(False)

    def close(self) -> None:
        self._close_input()
        self._close_output()

    # ---------- prehrávanie ----------
    def play(self, samples: np.ndarray) -> float:
        """Zaradí zvuk na prehranie. samples: float32 -1..1, mono (N,) alebo stereo (N, 2), 48 kHz.
        Vráti dĺžku v sekundách. Pri vypnutom reproduktore vyhodí výnimku."""
        if not self.speaker_enabled:
            raise RuntimeError("reproduktor je vypnutý")
        s = np.asarray(samples, dtype=np.float32)
        if s.ndim == 1:
            s = np.repeat(s[:, None], 2, axis=1)
        with self._lock:
            self._play.append(s)
        return len(s) / RATE

    def stop_playback(self) -> None:
        with self._lock:
            self._play.clear()
            self._play_pos = 0

    def test_tone(self, seconds: float = 1.5, freq: float = 440.0) -> float:
        t = np.arange(int(RATE * seconds), dtype=np.float32) / RATE
        env = np.minimum(1, np.minimum(t / 0.05, (seconds - t) / 0.05))   # bez lupnutí
        tone = 0.5 * np.sin(2 * np.pi * freq * t) * env * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
        return self.play(tone)

    def _next_block(self, frames: int) -> np.ndarray:
        out = np.zeros((frames, 2), np.float32)
        filled = 0
        with self._lock:
            while filled < frames and self._play:
                cur = self._play[0]
                take = min(frames - filled, len(cur) - self._play_pos)
                out[filled:filled + take] = cur[self._play_pos:self._play_pos + take]
                filled += take
                self._play_pos += take
                if self._play_pos >= len(cur):
                    self._play.popleft()
                    self._play_pos = 0
        return out * self.volume

    def _out_cb(self, outdata, frames, time_info, status) -> None:  # noqa: ANN001
        block = self._next_block(frames)
        outdata[:] = (np.clip(block, -1, 1) * (FULL - 1)).astype(np.int32)
        self._process_out(block)

    def _out_sim_loop(self) -> None:
        nxt = time.monotonic()
        while self.speaker_enabled and not self._gen_stop.is_set():
            self._process_out(self._next_block(BLOCK))
            nxt += BLOCK / RATE
            time.sleep(max(0, nxt - time.monotonic()))

    def _process_out(self, block: np.ndarray) -> None:
        mono = block.mean(axis=1)
        active = bool(np.abs(mono).max() > 1e-4)
        if active:
            self._silent_blocks = 0
            if not self.speaking:
                self._set_speaking(True)
        else:
            self._silent_blocks += 1
            if self.speaking and self._silent_blocks > 30:   # 300 ms ticha = dohovoril
                self._set_speaking(False)
        self._meter("out", mono)

    def _set_speaking(self, value: bool) -> None:
        self.speaking = value
        try:
            self.on_speaking(value)
        except Exception:  # noqa: BLE001
            log.exception("on_speaking")

    # ---------- vstup ----------
    def _in_cb(self, indata, frames, time_info, status) -> None:  # noqa: ANN001
        if status:
            self.input_error = str(status)
        x = indata.astype(np.float32) / FULL
        self._process_in(x)

    def _process_in(self, x: np.ndarray) -> None:
        self.recent.append(x.copy())   # posledných 30 s pre rozpoznávanie reči (E6)
        for ch, name in enumerate(("mic0", "mic1")):
            if self.mic_enabled[name]:      # vypnutý kanál sa nespracúva
                self._meter(name, x[:, ch])

    def _generator_loop(self) -> None:
        """Testovací zdroj bez mikrofónov: ľavý = „reč“ (modulovaný šum), pravý = sínus s obálkou."""
        rng = np.random.default_rng()
        k = 0
        nxt = time.monotonic()
        while not self._gen_stop.is_set():
            t = (k * BLOCK + np.arange(BLOCK)) / RATE
            syll = np.clip(np.sin(2 * np.pi * 2.5 * t) * np.sin(2 * np.pi * 0.31 * t + 1), 0, None)
            left = rng.normal(0, 0.25, BLOCK) * syll + 0.002 * rng.normal(size=BLOCK)
            right = 0.4 * np.sin(2 * np.pi * 220 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.5 * t))
            self._process_in(np.stack([left, right], 1).astype(np.float32))
            k += 1
            nxt += BLOCK / RATE
            time.sleep(max(0, nxt - time.monotonic()))

    # ---------- merače -> prehliadač ----------
    def _meter(self, name: str, x: np.ndarray) -> None:
        m = self._meters[name]
        m.add(x)
        if m.ready():
            data = m.take()
            if self.subscribers > 0:
                with self._plock:
                    self._pending.setdefault(name, []).append(data)

    def drain(self) -> dict[str, Any] | None:
        """Volá asyncio slučka každých 50 ms: zlúči nahromadené balíky po zdrojoch."""
        with self._plock:
            pending, self._pending = self._pending, {}
        if not pending:
            return None
        out = {}
        for name, chunks in pending.items():
            out[name] = {
                "min": [v for c in chunks for v in c["min"]],
                "max": [v for c in chunks for v in c["max"]],
                "rms_db": chunks[-1]["rms_db"],
                "peak_db": max(c["peak_db"] for c in chunks),
                "clip": any(c["clip"] for c in chunks),
            }
        return {"sources": out, "source": self.source, "speaking": self.speaking}

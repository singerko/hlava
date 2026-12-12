#!/usr/bin/env python3
"""RMS po kanáloch z WAV nahrávky (S32_LE, 2 kanály) – overí, že oba mikrofóny (L aj R) dávajú signál."""
import sys, wave
import numpy as np

path = sys.argv[1] if len(sys.argv) > 1 else "/home/" + __import__("getpass").getuser() + "/hlava/test/mic.wav"
with wave.open(path) as w:
    ch, sw, n = w.getnchannels(), w.getsampwidth(), w.getnframes()
    data = np.frombuffer(w.readframes(n), dtype={2: np.int16, 4: np.int32}[sw]).reshape(-1, ch)
full = float(2 ** (8 * sw - 1))
for i, name in enumerate(["ľavý", "pravý"][:ch]):
    x = data[:, i].astype(np.float64) / full
    rms = np.sqrt(np.mean(x ** 2))
    db = 20 * np.log10(rms) if rms > 0 else -np.inf
    print(f"kanál {i} ({name}): RMS {rms:.6f} = {db:.1f} dBFS  {'OK' if db > -70 else 'TICHO – skontroluj zapojenie'}")

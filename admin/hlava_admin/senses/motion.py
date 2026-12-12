"""Ovládanie hlavy: Arduino UNO (program ../ovladanie_hlavy.ino v projekte hlava) cez sériovú linku 115200 Bd.

Port drží otvorený len tento proces (jediný vlastník). Otvorenie portu Arduino resetne (DTR),
preto sa port neotvára zbytočne a po otvorení sa vypne HUPCL – ďalšie otvorenia (reštart služby)
už DTR nepreklopia a Arduino neresetnú.

Protokol: jeden príkaz na riadok, odpoveď „OK“ alebo „ERR …“; ostatné riadky sú výpisy (log).
"""
from __future__ import annotations

import collections
import logging
import os
import re
import threading
import time
from typing import Any, Callable

log = logging.getLogger("hlava.motion")

PORTS = ("/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0", "/dev/ttyUSB0", "/dev/ttyACM0")
BAUD = 115200
RETRY_S = 3.0
REPLY_TIMEOUT = 3.0           # „K 4“ a „A“ zapínajú serva krku s pauzami 400 ms
AXES = ("Y", "N", "T", "E", "LR", "LL")

# povolené príkazy (to isté kontroluje aj web) – nič iné sa do Arduina nepošle
CMD_RE = re.compile(
    r"^(?:[YTE] -?\d{1,3}|N \d{1,3}|L[LR]? \d{1,3}|P(?: -?\d{1,3}){5}|B[LR]?|[ARGCH?]|K [0-4]|S \d{1,3}"
    r"|W \d{1,5}|D [01]|X [1-7](?: \d{1,3})?|U [1-7] \d{1,4})$")


def valid_cmd(cmd: str) -> bool:
    return bool(CMD_RE.match(cmd))


class Motion:
    def __init__(self, on_change: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.on_change = on_change or (lambda s: None)
        self.ser = None
        self.port: str | None = None
        self.connected = False
        self.ready = False
        self.error: str | None = None
        self.targets = {a: 0.0 for a in AXES}
        self.neck = [False, False, False]          # servo 1–3 (otáčanie, krk A, krk B) dostáva signál
        self.busy_seq: str | None = None            # beží ukážka / rozhliadnutie
        self.blink = {"n": 0, "cmd": ""}            # posledné žmurknutie (pre animáciu na webe)
        self.log: collections.deque[str] = collections.deque(maxlen=40)
        self._wlock = threading.Lock()
        self._reply = threading.Event()
        self._reply_text = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ---------- životný cyklus ----------
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="motion", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._close()

    def _find_port(self) -> str | None:
        return next((p for p in PORTS if os.path.exists(p)), None)

    def _open(self, port: str) -> None:
        import serial
        import termios
        s = serial.Serial()
        s.port, s.baudrate, s.timeout = port, BAUD, 0.3
        s.open()
        try:                                         # pri zatvorení nepreklápaj DTR = ďalšie otvorenie neresetne
            attrs = termios.tcgetattr(s.fd)
            attrs[2] &= ~termios.HUPCL
            termios.tcsetattr(s.fd, termios.TCSANOW, attrs)
        except Exception:  # noqa: BLE001
            log.debug("HUPCL sa nepodarilo vypnúť", exc_info=True)
        self.ser, self.port, self.connected, self.error = s, port, True, None

    def _close(self) -> None:
        s, self.ser = self.ser, None
        if s:
            try:
                s.close()
            except Exception:  # noqa: BLE001
                pass
        if self.connected:
            self.connected = False
            self._changed()

    def _run(self) -> None:
        while not self._stop.is_set():
            port = self._find_port()
            if not port:
                if self.error != "Arduino nie je pripojené":
                    self.error = "Arduino nie je pripojené"
                    self._changed()
                self._stop.wait(RETRY_S)
                continue
            try:
                self._open(port)
                log.info("Arduino pripojené na %s", port)
                self._changed()
                threading.Thread(target=self._initial_status, daemon=True).start()
                self._read_loop()
            except Exception as e:  # noqa: BLE001
                self.error = f"sériová linka: {e}"
                log.warning("Arduino: %s", e)
            self._close()
            self._stop.wait(RETRY_S)

    def _initial_status(self) -> None:
        time.sleep(2.5)                              # ak sa Arduino práve resetlo, počkaj na READY
        self.send("?")

    def _read_loop(self) -> None:
        buf = b""
        while not self._stop.is_set() and self.ser:
            chunk = self.ser.read(256)
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").rstrip("\r")
                if line.strip():
                    self._line(line)

    # ---------- spracovanie výpisov ----------
    def _line(self, line: str) -> None:
        s = line.strip()
        changed = False
        if s == "OK" or s.startswith("ERR"):
            self._reply_text = s
            self._reply.set()
            if s.startswith("ERR"):
                self.log.append(s)
                changed = True
            if changed:
                self._changed()
            return
        self.log.append(s)
        if s.startswith("Inicializacia"):            # Arduino sa resetlo
            self.ready = False
            self.neck = [False, False, False]
            self.targets = {a: 0.0 for a in AXES}
            self.busy_seq = None
        elif s.startswith("READY"):
            self.ready = True
        elif m := re.match(r"zapnute servo ([123]) ", s):
            self.neck[int(m.group(1)) - 1] = True
        elif s.startswith("serva krku vypnute"):
            self.neck = [False, False, False]
            self.busy_seq = None
        elif s.startswith("ciel"):
            for k, v in re.findall(r"(\w+)=(-?\d+)", s):
                if k in self.targets:
                    self.targets[k] = float(v)
            self.ready = True
        elif m := re.match(r"servo ([123]) D\d+ .*?: (vypnute|\d+ us)", s):
            self.neck[int(m.group(1)) - 1] = m.group(2) != "vypnute"
        elif s.endswith(" start") and ("ukazka" in s or "otacania" in s or "rozhliadnutie" in s):
            self.busy_seq = s.replace(" start", "")
        elif s in ("hotovo", "ukazka zastavena") or s.startswith("CASOVAC"):
            self.busy_seq = None
            if s.startswith("CASOVAC"):
                self.targets = {a: 0.0 for a in AXES}
        self._changed()

    def _track(self, cmd: str) -> None:
        """Po „OK“ si zapamätaj cieľ osí (posuvníky v prehliadači ukazujú, kde hlava je)."""
        parts = cmd.split()
        c = parts[0]
        try:
            if c in ("Y", "N", "T", "E") and len(parts) == 2:
                self.targets[c] = float(parts[1])
            elif c in ("L", "LL", "LR") and len(parts) == 2:
                for a in (("LR", "LL") if c == "L" else (c,)):
                    self.targets[a] = float(parts[1])
            elif c == "P" and len(parts) == 6:
                y, n, t, e, lid = map(float, parts[1:])
                self.targets.update({"Y": y, "N": n, "T": t, "E": e, "LR": lid, "LL": lid})
            elif c == "C":
                self.targets = {a: 0.0 for a in AXES}
        except ValueError:
            pass

    # ---------- príkazy ----------
    def send(self, cmd: str) -> dict[str, Any]:
        cmd = " ".join(cmd.split())
        if not valid_cmd(cmd):
            return {"ok": False, "reply": "ERR nepovolený príkaz"}
        if not self.connected or not self.ser:
            return {"ok": False, "reply": self.error or "Arduino nie je pripojené"}
        with self._wlock:
            self._reply.clear()
            try:
                self.ser.write((cmd + "\n").encode())
                self.ser.flush()
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "reply": f"zápis zlyhal: {e}"}
            # ? a H vypíšu stav/nápovedu bez „OK“
            if cmd in ("?", "H"):
                time.sleep(0.15)
                return {"ok": True, "reply": ""}
            if not self._reply.wait(REPLY_TIMEOUT):
                return {"ok": False, "reply": "Arduino neodpovedá"}
            reply = self._reply_text
        ok = reply == "OK"
        if ok:
            self._track(cmd)
            if cmd in ("B", "BL", "BR"):
                self.blink = {"n": self.blink["n"] + 1, "cmd": cmd}
            self._changed()
        return {"ok": ok, "reply": reply}

    # ---------- stav ----------
    def snapshot(self) -> dict[str, Any]:
        return {"connected": self.connected, "ready": self.ready, "port": self.port, "error": self.error,
                "targets": dict(self.targets), "neck": list(self.neck), "seq": self.busy_seq, "blink": dict(self.blink),
                "log": list(self.log)[-12:]}

    def _changed(self) -> None:
        try:
            self.on_change(self.snapshot())
        except Exception:  # noqa: BLE001
            log.debug("on_change zlyhal", exc_info=True)

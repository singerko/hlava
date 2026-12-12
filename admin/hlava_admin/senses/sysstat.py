"""Zber stavu Raspberry Pi 5 a AI HAT+ 2 (Hailo-10H).

Parsovacie funkcie sú čisté (testovateľné na PC), čítanie HW je oddelené.
"""
from __future__ import annotations

import math
import os
import random
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import psutil

from ..core import config

THROTTLE_BITS = {
    0: "podpätie", 1: "obmedzená frekvencia", 2: "throttling", 3: "teplotný limit",
}


def parse_throttled(text: str) -> dict[str, list[str]]:
    """'throttled=0x50005' -> {'now': [...], 'since_boot': [...]}"""
    m = re.search(r"0x([0-9a-fA-F]+)", text)
    val = int(m.group(1), 16) if m else 0
    now = [name for bit, name in THROTTLE_BITS.items() if val & (1 << bit)]
    since = [name for bit, name in THROTTLE_BITS.items() if val & (1 << (bit + 16))]
    return {"now": now, "since_boot": since, "raw": hex(val)}


def parse_pmic(text: str) -> dict[str, float | None]:
    """Výstup `vcgencmd pmic_read_adc` -> napätie EXT5V a odhad príkonu (súčet U*I po vetvách)."""
    amps: dict[str, float] = {}
    volts: dict[str, float] = {}
    for line in text.splitlines():
        m = re.match(r"\s*(\S+)_([AV])\s+\w+\(\d+\)=([\d.]+)", line)
        if not m:
            continue
        name, kind, val = m.group(1), m.group(2), float(m.group(3))
        (amps if kind == "A" else volts)[name] = val
    watts = sum(a * volts[n] for n, a in amps.items() if n in volts)
    return {
        "ext5v": round(volts["EXT5V"], 3) if "EXT5V" in volts else None,
        "watts": round(watts, 2) if amps else None,
    }


def parse_clock(text: str) -> int | None:
    m = re.search(r"=(\d+)", text)
    return int(int(m.group(1)) / 1_000_000) if m else None


def parse_wireless(text: str, iface: str = "wlan0") -> int | None:
    """/proc/net/wireless -> úroveň signálu v dBm."""
    for line in text.splitlines():
        if line.strip().startswith(iface + ":"):
            parts = line.split()
            try:
                return int(float(parts[3].rstrip(".")))
            except (IndexError, ValueError):
                return None
    return None


def _vcgencmd(*args: str) -> str:
    exe = shutil.which("vcgencmd")
    if not exe:
        return ""
    try:
        return subprocess.run([exe, *args], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _cpu_temp() -> float | None:
    try:
        return round(int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1)
    except (OSError, ValueError):
        return None


def _ip_address() -> str | None:
    for iface, addrs in psutil.net_if_addrs().items():
        if iface == "lo":
            continue
        for a in addrs:
            if a.family == socket.AF_INET and not a.address.startswith("169.254"):
                return a.address
    return None


class HailoProbe:
    """Teplota a identita Hailo-10H cez HailoRT. Zariadenie sa otvára len na chvíľu."""

    def __init__(self) -> None:
        self.fw: str | None = None
        self.arch: str | None = None
        self.error: str | None = None
        self._next_try = 0.0

    def read(self) -> dict[str, Any]:
        if time.time() < self._next_try:
            return {"ok": False, "temp": None, "fw": self.fw, "arch": self.arch, "error": self.error}
        try:
            from hailo_platform import Device  # type: ignore

            ids = Device.scan()
            if not ids:
                raise RuntimeError("Hailo nenájdené (lspci)")
            dev = Device(ids[0])
            try:
                t = dev.control.get_chip_temperature()
                if self.fw is None:
                    ident = dev.control.identify()
                    self.fw = str(getattr(ident, "firmware_version", "")) or None
                    arch = getattr(ident, "device_architecture", None)
                    self.arch = getattr(arch, "name", str(arch)) if arch is not None else None
            finally:
                dev.release()
            self.error = None
            return {
                "ok": True,
                "temp": [round(t.ts0_temperature, 1), round(t.ts1_temperature, 1)],
                "fw": self.fw, "arch": self.arch, "error": None,
            }
        except Exception as e:  # noqa: BLE001 – akákoľvek chyba HailoRT = stav v UI
            self.error = f"{type(e).__name__}: {e}"[:200]
            self._next_try = time.time() + 30
            return {"ok": False, "temp": None, "fw": self.fw, "arch": self.arch, "error": self.error}


class SysStat:
    def __init__(self) -> None:
        self.hailo = HailoProbe()
        self.hailo_loaded: list[str] = []   # plní správca Hailo (E2/E4)
        psutil.cpu_percent(percpu=True)     # prvé volanie inicializuje meranie
        self._t0 = time.time()

    def cheap(self) -> dict[str, Any]:
        """Lacné hodnoty – zbierajú sa stále (ochrana pred prehriatím)."""
        if config.SIMULATE:
            return self._sim_cheap()
        return {
            "cpu_temp": _cpu_temp(),
            "throttled": parse_throttled(_vcgencmd("get_throttled")),
            "hailo": {**self.hailo.read(), "loaded": list(self.hailo_loaded)},
        }

    def full(self) -> dict[str, Any]:
        """Všetko pre panel stavu (každé 2 s, keď je otvorený prehliadač)."""
        out = self.cheap()
        per_core = psutil.cpu_percent(percpu=True)
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        du = psutil.disk_usage("/")
        load = os.getloadavg()
        out.update({
            "cpu_pct": round(sum(per_core) / max(len(per_core), 1), 1),
            "per_core": [round(x) for x in per_core],
            "load": [round(x, 2) for x in load],
            "ram": {"used": round((vm.total - vm.available) / 2**30, 2),
                    "total": round(vm.total / 2**30, 2),
                    "swap": round(sw.used / 2**30, 2)},
            "disk_free_gb": round(du.free / 2**30, 1),
            "uptime_s": int(time.time() - psutil.boot_time()),
            "ip": _ip_address(),
        })
        if config.SIMULATE:
            out.update(self._sim_full())
        else:
            out["freq_mhz"] = parse_clock(_vcgencmd("measure_clock", "arm"))
            out["power"] = parse_pmic(_vcgencmd("pmic_read_adc"))
            try:
                out["wifi_dbm"] = parse_wireless(Path("/proc/net/wireless").read_text())
            except OSError:
                out["wifi_dbm"] = None
        return out

    # ---------- simulácia ----------
    def _sim_cheap(self) -> dict[str, Any]:
        t = time.time() - self._t0
        return {
            "cpu_temp": round(48 + 6 * math.sin(t / 60) + random.uniform(-0.5, 0.5), 1),
            "throttled": {"now": [], "since_boot": [], "raw": "0x0"},
            "hailo": {"ok": True, "temp": [round(46 + 3 * math.sin(t / 90), 1)] * 2,
                      "fw": "5.1.1 (sim)", "arch": "HAILO10H", "error": None,
                      "loaded": list(self.hailo_loaded)},
        }

    def _sim_full(self) -> dict[str, Any]:
        return {"freq_mhz": 2400, "power": {"ext5v": round(5.05 + random.uniform(-0.03, 0.03), 2),
                                            "watts": round(2.8 + random.uniform(-0.3, 0.6), 2)},
                "wifi_dbm": -52}


def levels(st: dict[str, Any], th: dict[str, float]) -> tuple[dict[str, str], list[str]]:
    """Farby (ok/warn/crit) pre hodnoty a zoznam textových upozornení."""
    lv: dict[str, str] = {}
    alerts: list[str] = []

    def grade(key: str, val: float | None, warn: float, crit: float | None, label: str, unit: str):
        if val is None:
            return
        if crit is not None and val >= crit:
            lv[key] = "crit"
            alerts.append(f"{label}: {val}{unit}")
        elif val >= warn:
            lv[key] = "warn"
        else:
            lv[key] = "ok"

    grade("cpu_temp", st.get("cpu_temp"), th["cpu_temp_warn"], th["cpu_temp_crit"],
          "Vysoká teplota CPU", " °C")
    h = st.get("hailo") or {}
    if h.get("temp"):
        grade("hailo_temp", max(h["temp"]), th["hailo_temp_warn"], th["hailo_temp_crit"],
              "Vysoká teplota Hailo", " °C")
    if st.get("load"):
        grade("load", st["load"][0], th["load_warn"], None, "", "")
    pw = (st.get("power") or {}).get("ext5v")
    if pw is not None:
        if pw < th["ext5v_warn"]:
            lv["ext5v"] = "warn"
            alerts.append(f"Nízke napájacie napätie: {pw} V (slabá powerbanka?)")
        else:
            lv["ext5v"] = "ok"
    now = (st.get("throttled") or {}).get("now") or []
    lv["throttled"] = "crit" if now else "ok"
    if now:
        alerts.append("Raspberry Pi práve: " + ", ".join(now))
    return lv, alerts

"""Validácia nastavení prichádzajúcich z prehliadača."""
from __future__ import annotations

import re

from typing import Any

from ..core import config


class SettingError(ValueError):
    pass


def _num(v: Any, lo: float, hi: float, integer: bool = False) -> float | int:
    if isinstance(v, bool):
        raise SettingError("očakávané číslo")
    try:
        x = int(v) if integer else float(v)
    except (TypeError, ValueError):
        raise SettingError("očakávané číslo") from None
    if not lo <= x <= hi:
        raise SettingError(f"povolený rozsah {lo}–{hi}")
    return x


def _bool(v: Any) -> bool:
    if not isinstance(v, bool):
        raise SettingError("očakávané áno/nie")
    return v


THRESHOLD_RANGES = {
    "cpu_temp_warn": (40, 85), "cpu_temp_crit": (45, 90),
    "hailo_temp_warn": (40, 100), "hailo_temp_crit": (45, 110),
    "load_warn": (0.5, 16), "ext5v_warn": (4.5, 5.2),
}


def validate(key: str, value: Any) -> Any:
    if key not in config.DEFAULT_SETTINGS:
        raise SettingError("neznáme nastavenie")
    if key == "system_prompt":
        if not isinstance(value, str) or len(value) > 4000:
            raise SettingError("text najviac 4000 znakov")
        return value.strip()
    if key in ("head_name", "user_name"):
        if not isinstance(value, str) or len(value.strip()) > 40:
            raise SettingError("meno najviac 40 znakov")
        if key == "head_name" and not value.strip():
            raise SettingError("hlava musí mať meno")
        return " ".join(value.split())
    if key == "voice_output":
        if value not in ("browser", "pi"):
            raise SettingError("povolené: browser, pi")
        return value
    if key == "tts_voice":
        if not isinstance(value, str) or not value or len(value) > 100 or "/" in value or value.startswith("."):
            raise SettingError("neplatný názov hlasu")
        return value
    if key == "volume":
        return _num(value, 0, 100, integer=True)
    if key == "voice_pitch":
        return round(float(_num(value, 0.6, 1.4)), 2)
    if key == "speech_rate":
        return round(float(_num(value, 0.5, 2.0)), 2)
    if key == "camera_rotation":
        v = _num(value, 0, 180, integer=True)
        if v not in (0, 180):
            raise SettingError("povolené 0 alebo 180")
        return v
    if key == "camera_focus":
        v = round(float(_num(value, -1, 15)), 2)
        return -1.0 if v < 0 else v       # zaporne = automaticke ostrenie
    if key == "scene_engine":
        if value not in ("auto", "basic", "llm", "vlm"):
            raise SettingError("povolené: auto, basic, llm, vlm")
        return value
    if key == "scene_interval_s":
        return _num(value, 3, 300, integer=True)
    if key == "llm_examples":
        return _num(value, 0, 20, integer=True)
    if key == "llm_source":
        if value not in config.DEFAULT_SETTINGS["llm_sources"]:
            raise SettingError("neznámy zdroj")
        return value
    if key == "llm_sources":
        if not isinstance(value, dict):
            raise SettingError("očakávaný objekt")
        out = {}
        for sid, src in value.items():
            if sid not in config.DEFAULT_SETTINGS["llm_sources"] or not isinstance(src, dict):
                raise SettingError(f"neznámy zdroj {sid}")
            o = {}
            for k, v in src.items():
                if k not in ("name", "url", "model") or not isinstance(v, str):
                    raise SettingError(f"neznáma položka {k}")
                v = v.strip()
                if k == "url" and v:
                    v = v.rstrip("/")
                    if not v.startswith(("http://", "https://")) or len(v) > 200 or " " in v:
                        raise SettingError("adresa musí začínať http:// alebo https:// (napr. http://192.168.0.22:8090/v1)")
                if len(v) > 200:
                    raise SettingError("najviac 200 znakov")
                o[k] = v
            out[sid] = o
        return out
    if key == "face_match":
        return round(float(_num(value, 0.30, 0.70)), 2)
    if key == "object_match":
        return round(float(_num(value, 0.50, 0.95)), 2)
    if key in ("detection", "speak", "scene_enabled", "recognition", "internet"):
        return _bool(value)
    if key == "motion_flip":
        if not isinstance(value, dict) or set(value) - {"Y", "E", "T", "lids"}:
            raise SettingError("neplatné nastavenie smerov")
        base = dict(config.DEFAULT_SETTINGS["motion_flip"])
        return {**base, **{k: _bool(v) for k, v in value.items()}}
    if key == "tools":
        if not isinstance(value, dict) or set(value) - set(config.DEFAULT_SETTINGS["tools"]):
            raise SettingError("neznámy zdroj")
        return {k: _bool(v) for k, v in value.items()}
    if key == "openai_model":
        if not isinstance(value, str) or not re.fullmatch(r"[\w.\-:]{1,60}", value.strip()):
            raise SettingError("názov modelu: písmená, čísla, bodka, pomlčka (najviac 60 znakov)")
        return value.strip()
    if key == "home_location":
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
            raise SettingError("miesto 1–80 znakov")
        return " ".join(value.split())
    if key == "context_turns":
        return _num(value, 1, 50, integer=True)
    if key == "audio_source":
        if value not in ("mic", "generator"):
            raise SettingError("povolené: mic, generator")
        return value
    if key == "osc_window_s":
        return _num(value, 1, 30, integer=True)
    if key == "thresholds":
        if not isinstance(value, dict):
            raise SettingError("očakávaný objekt")
        out = {}
        for k, v in value.items():
            if k not in THRESHOLD_RANGES:
                raise SettingError(f"neznámy prah {k}")
            out[k] = round(float(_num(v, *THRESHOLD_RANGES[k])), 2)
        return out
    raise SettingError("nastavenie nemá validátor")

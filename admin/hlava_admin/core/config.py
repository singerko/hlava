"""Cesty a prepínače prostredia. Všetko sa dá prepísať premennými prostredia."""
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("HLAVA_DATA", Path.home() / "projekt" / "hlava_admin_data"))
DB_PATH = DATA_DIR / "hlava.db"
SECRETS_PATH = DATA_DIR / "secrets.env"
# internet v chate (čítanie odkazov, hľadanie cez OpenAI alebo Brave API s kľúčom); zapína sa v chate
INTERNET_FEATURE = True
SECRET_KEY_PATH = DATA_DIR / "session.key"
VOICES_DIR = DATA_DIR / "voices"

# Režim simulácie: bez kamery, zvuku, Hailo a vcgencmd (vývoj na PC)
SIMULATE = os.environ.get("HLAVA_SIMULATE", "0") == "1"

# Beží za HTTPS proxy (Caddy) – session cookie len cez HTTPS
HTTPS = os.environ.get("HLAVA_HTTPS", "0") == "1"
# Koreňový certifikát lokálnej CA (kopíruje ho install_pi.sh z Caddy)
CA_CERT_PATH = DATA_DIR / "hlava-ca.crt"

def read_secrets() -> dict[str, str]:
    """secrets.env: riadky KĽÚČ=hodnota (chmod 600). Do prehliadača sa nikdy neposielajú."""
    out: dict[str, str] = {}
    try:
        for line in SECRETS_PATH.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    except FileNotFoundError:
        pass
    return out


def write_secret(key: str, value: str | None) -> None:
    data = read_secrets()
    if value:
        data[key] = value
    else:
        data.pop(key, None)
    SECRETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = SECRETS_PATH.with_suffix(".tmp")
    tmp.touch(mode=0o600)
    tmp.write_text("".join(f"{k}={v}\n" for k, v in data.items()))
    os.chmod(tmp, 0o600)
    tmp.replace(SECRETS_PATH)


def llm_target(settings: dict) -> tuple[str, str, str | None]:
    """(url, model, api_key) aktívneho zdroja jazykového modelu."""
    sid = settings.get("llm_source", "pi")
    src = settings.get("llm_sources", {}).get(sid) or {}
    sec = read_secrets()
    key = sec.get(f"LLM_API_KEY_{sid.upper()}") or None
    return src.get("url", ""), src.get("model", ""), key


# Unix socket služby senses
SENSES_SOCK = os.environ.get("HLAVA_SENSES_SOCK", "/run/hlava/senses.sock")

DEVICES = ("camera", "mic0", "mic1", "speaker")
DEVICE_LABELS = {
    "camera": "Kamera",
    "mic0": "Mikrofón 1 (ľavý)",
    "mic1": "Mikrofón 2 (pravý)",
    "speaker": "Reproduktor",
}
# Predvolené pri prvom spustení: kamera zapnutá, zvuk vypnutý (zatiaľ nepripojený)
DEFAULT_DEVICES = {"camera": True, "mic0": False, "mic1": False, "speaker": False}

DEFAULT_SETTINGS = {
    "head_name": "Hlava",       # meno hlavy (pozná ho, zobrazuje sa v chate)
    "user_name": "",            # meno používateľa v chate (prázdne = „Ty“)
    "system_prompt": (
        "Si priateľská animatronická robotická hlava. Odpovedáš vždy po slovensky, "
        "stručne (najviac 2–3 vety), prirodzene a zrozumiteľne, lebo tvoje odpovede sa čítajú nahlas."
    ),
    "volume": 30,               # %, softvol „Hlava“
    "speech_rate": 1.0,
    "camera_rotation": 180,     # 0 alebo 180
    "detection": False,
    "camera_focus": -1.0,       # ostrenie kamery: -1 = auto, inak dioptrie (0 = nekonecno, 10 = 10 cm)
    "scene_enabled": True,      # box „Čo kamera vidí“
    "scene_engine": "auto",     # auto | basic | llm | vlm
    "scene_interval_s": 10,
    # Zdroje jazykového modelu (API ako OpenAI); prepína sa llm_source. Prázdna adresa = nenastavený.
    # API kľúč zdroja je v secrets.env ako LLM_API_KEY_<ID> (napr. LLM_API_KEY_NOTEBOOK).
    "llm_sources": {
        "pi": {"name": "Raspberry Pi (Gemma 3 4B, CPU)", "url": "http://127.0.0.1:8090/v1", "model": ""},
        "notebook": {"name": "Notebook", "url": "", "model": ""},
        "gpu": {"name": "GPU stroj (RTX 5080)", "url": "", "model": ""},
    },
    "llm_source": "pi",
    "llm_examples": 6,                       # koľko opráv dať modelu ako vzor (0 = žiadne)
    "recognition": True,        # rozpoznávanie naučených osôb a predmetov
    "face_match": 0.45,         # prah podobnosti tváre (SFace kosínus)
    "object_match": 0.80,       # prah podobnosti predmetu (MobileNetV2 kosínus)
    "speak": False,             # chat: odpovedať aj nahlas
    "internet": False,          # chat: smie čítať odkazy a hľadať na internete (zapína sa v chate)
    # hľadanie na internete cez OpenAI (Responses API + web_search); kľúč v secrets.env ako OPENAI_API_KEY
    # gpt-5.4-mini: najlacnejší nezastaraný model s web_search (gpt-5.4-nano je lacnejší, ale „Deprecated“)
    "openai_model": "gpt-5.4-mini",
    # ovládanie hlavy z pohľadu človeka oproti hlave: True = os sa posiela opačne (nastaví sa vo widgete)
    "motion_flip": {"Y": False, "E": False, "T": False, "lids": False},
    # zdroje informácií cez MCP (core/tools.py REGISTRY): zapnuté/vypnuté; domov = miesto pre „aké je počasie“
    "tools": {"pocasie": True, "rodina": True},
    "home_location": "Bratislava",
    "voice_output": "browser",  # browser = reproduktor počítača (prehliadač), pi = zosilňovač Pi
    "voice_pitch": 1.0,         # výška hlasu (< 1 hlbší), 0.6–1.4
    "tts_voice": "sk_SK-lili-medium",   # hlas Piper (súbory v DATA_DIR/voices)
    "context_turns": 10,
    "osc_window_s": 5,
    "audio_source": "mic",      # "mic" = mikrofóny, "generator" = testovací signál
    "thresholds": {
        "cpu_temp_warn": 70, "cpu_temp_crit": 80,
        "hailo_temp_warn": 75, "hailo_temp_crit": 90,
        "load_warn": 4.0,
        "ext5v_warn": 4.8,
    },
}


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    try:
        DATA_DIR.chmod(0o700)
    except OSError:
        pass

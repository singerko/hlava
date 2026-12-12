"""Scenár (napr. pre video): textový súbor, jeden krok na riadok. Hlava ho vykoná krok po kroku.

    # komentár
    nový rozhovor                     – čistý chat (starý ostane v Histórii)
    povedz: Viem žmurknúť.            – hlava to povie (a ukáže v chate); počká, kým dohovorí
    povedz: Pozri! [pohyb: žmurkni]   – pohyb v [ ] začne súčasne s rečou
    pohyb: nakloň hlavu doľava        – pohyb (viac: „pozri vľavo, žmurkni“)
    kamera: zapni | vypni
    spýtaj sa: Aký je práve čas?      – otázka ako od používateľa (napíše sa do chatu), hlava odpovie ako v chate
    ty: mám                           – to isté (čas, počasie, recept, navigácia…)
    ukáž: kamera 3                    – farebný štvorec nad prvkom na Prehľade (3 s; aj [ukáž: hlasitosť] vo vete)
    nastav: hlasitosť 60              – zvýrazní a nastaví prvok (posuvník na číslo, prepínač zapni/vypni)
    režim: influencer | normálny      – rozloženie Prehľadu (influencer: veľký terminál, malá kamera)
    terminál: ls -la                  – hlava napíše príkaz do terminálu na Pi, Enter, počká na výstup
    píš: echo ahoj                    – napíše text do terminálu bez Enter
    kláves: ctrl+c                    – kláves do terminálu (enter, tab, esc, hore, dole, q, ctrl+c…)
    plocha: spusti lxterminal         – plocha Pi (influencer režim): spusti PROGRAM | klikni X Y |
            dvojklik X Y | pravý klik X Y | presuň X Y | píš TEXT | kláves ctrl+alt+t | zavri APP | zobraz
    pauza: 2                          – sekundy
    čakaj                             – počká na tlačidlo „Ďalej“

Kľúčové slová sa dajú písať aj bez diakritiky (povedz/pohyb/kamera/spytaj sa/ty/pauza/cakaj).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_STEPS = 300
MAX_PAUSE = 120.0


@dataclass
class Step:
    kind: str          # new | say | move | camera | ask | user | pause | wait | show | set | mode | term | type | key
    arg: str = ""
    line: int = 0
    text: str = ""     # pôvodný riadok (pre panel)


def _f(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


_KEYS = [   # (vzor kľúčového slova bez diakritiky, druh)
    (r"povedz|hovor|say", "say"),
    (r"pohyb|urob|move", "move"),
    (r"kamera|camera", "camera"),
    (r"spytaj sa|opytaj sa|spytaj|otazka hlavy", "ask"),
    (r"ty|ja|otazka|pouzivatel|user", "user"),
    (r"pauza|pockaj|sleep", "pause"),
    (r"ukaz|ukaz mi|zvyrazni|show", "show"),
    (r"nastav|set", "set"),
    (r"rezim|mod|mode", "mode"),
    (r"terminal|prikaz|cmd", "term"),
    (r"pis|napis|type", "type"),
    (r"klaves|stlac|key", "key"),
    (r"plocha|desktop", "desk"),
]
INLINE = re.compile(r"\[\s*(pohyb|gesto|kamera|ukáž|ukaz|ukáz|ukaž|nastav)\s*:\s*([^\]]+)\]", re.I)


def show_arg(arg: str) -> tuple[str, float]:
    """„kamera 3“ -> („kamera“, 3.0); bez čísla 2.5 s."""
    m = re.match(r"(.+?)\s+(\d+(?:[.,]\d+)?)\s*s?$", arg.strip())
    if m:
        return m.group(1).strip(), min(30.0, float(m.group(2).replace(",", ".")))
    return arg.strip(), 2.5


def set_arg(arg: str) -> tuple[str, str]:
    """„hlasitosť 60“ -> („hlasitosť“, „60“); „detekcia zapni“ -> („detekcia“, „on“)."""
    m = re.match(r"(.+?)\s+(\S+)$", arg.strip())
    if not m:
        raise ScenarioError(f"nastav: chýba hodnota („{arg}“ – napr. hlasitosť 60, detekcia zapni)")
    name, val = m.group(1).strip(), _f(m.group(2))
    if re.fullmatch(r"-?\d+", val):
        return name, val
    if re.match(r"zapn|on|ano", val):
        return name, "on"
    if re.match(r"vypn|off|nie", val):
        return name, "off"
    raise ScenarioError(f"nastav: hodnota „{m.group(2)}“ – číslo alebo zapni/vypni")


class ScenarioError(ValueError):
    pass


def parse(text: str) -> list[Step]:
    steps: list[Step] = []
    errors: list[str] = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        low = _f(line)
        if re.fullmatch(r"(novy rozhovor|nova konverzacia|new)\.?", low):
            steps.append(Step("new", line=n, text=line))
            continue
        if re.fullmatch(r"(cakaj|dalej|wait)\.?", low):
            steps.append(Step("wait", line=n, text=line))
            continue
        m = re.match(r"([^:]{1,30}):\s*(.*)$", line)
        kind = None
        if m:
            key = _f(m.group(1)).strip()
            kind = next((k for pat, k in _KEYS if re.fullmatch(pat, key)), None)
        if not kind:
            errors.append(f"riadok {n}: nepoznám „{line[:40]}“ (začni napr. povedz:, pohyb:, spýtaj sa:)")
            continue
        arg = m.group(2).strip()
        if kind == "pause" and re.match(r"(na\s+)?pripomien|(na\s+)?upozorn", _f(arg)):
            arg = "pripomienka"                   # počká, kým zaznie naplánovaná pripomienka
        elif kind == "pause":
            try:
                arg = str(min(MAX_PAUSE, max(0.0, float(arg.replace(",", ".").rstrip("s ")))))
            except ValueError:
                errors.append(f"riadok {n}: pauza potrebuje číslo sekúnd")
                continue
        elif kind == "camera":
            v = _f(arg)
            if re.search(r"zapn|pust|on\b|ano", v):
                arg = "on"
            elif re.search(r"vypn|zastav|off\b|nie", v):
                arg = "off"
            else:
                errors.append(f"riadok {n}: kamera: zapni alebo vypni")
                continue
        elif not arg:
            errors.append(f"riadok {n}: chýba text za dvojbodkou")
            continue
        elif kind == "mode":
            v = _f(arg)
            if v.startswith("influ"):
                arg = "influencer"
            elif re.match(r"norm|bezn|klasick|zakladn", v):
                arg = "normal"
            else:
                errors.append(f"riadok {n}: režim: influencer alebo normálny")
                continue
        elif kind == "desk":
            try:
                desk_arg(arg)
            except ValueError as e:
                errors.append(f"riadok {n}: {e}")
                continue
        elif kind == "key":
            if key_seq(arg) is None:
                errors.append(f"riadok {n}: nepoznám kláves „{arg}“ (napr. enter, tab, esc, hore, q, ctrl+c)")
                continue
        elif kind == "set":
            try:
                set_arg(arg)
            except ScenarioError as e:
                errors.append(f"riadok {n}: {e}")
                continue
        steps.append(Step(kind, arg, n, line))
    if errors:
        raise ScenarioError("; ".join(errors[:5]))
    if not steps:
        raise ScenarioError("scenár je prázdny")
    if len(steps) > MAX_STEPS:
        raise ScenarioError(f"najviac {MAX_STEPS} krokov")
    return steps


def split_inline_timed(text: str) -> tuple[str, list[tuple[str, str, float]]]:
    """Ako split_inline, ale pri každej akcii aj kde vo vete stojí (0 = začiatok, 1 = koniec) –
    gesto v strede vety sa urobí, keď hlas dôjde približne tam."""
    clean = " ".join(INLINE.sub(" ", text).split())
    out, plain = [], 0
    last = 0
    for m in INLINE.finditer(text):
        plain += len(" ".join(text[last:m.start()].split()))
        last = m.end()
        tail = INLINE.sub("", text[m.end():]).strip()
        out.append((_f(m.group(1)), m.group(2).strip(), 1.0 if not tail else min(1.0, plain / max(1, len(clean)))))
    return clean, out


def split_inline(text: str) -> tuple[str, list[tuple[str, str]]]:
    """„Pozri! [pohyb: žmurkni]“ -> („Pozri!“, [("pohyb", "žmurkni")])."""
    acts = [(_f(m.group(1)), m.group(2).strip()) for m in INLINE.finditer(text)]
    return " ".join(INLINE.sub(" ", text).split()), acts


KEYS = {   # kláves: … v scenári
    "enter": "\r", "tab": "\t", "esc": "\x1b", "escape": "\x1b", "backspace": "\x7f", "space": " ",
    "hore": "\x1b[A", "dole": "\x1b[B", "vpravo": "\x1b[C", "vlavo": "\x1b[D", "up": "\x1b[A", "down": "\x1b[B",
    "pgup": "\x1b[5~", "pgdn": "\x1b[6~", "home": "\x1b[H", "end": "\x1b[F",
}


def key_seq(name: str) -> str | None:
    """„ctrl+c“ -> \\x03, „q“ -> q, „enter“ -> \\r. Neznámy kláves -> None."""
    n = _f(name).strip().replace(" ", "")
    if n.startswith(("ctrl+", "ctrl-")) and len(n) == 6 and n[5].isalpha():
        return chr(ord(n[5]) - 96)
    if n in KEYS:
        return KEYS[n]
    if len(name.strip()) == 1:
        return name.strip()
    return None


_XKEY = {"enter": "Return", "tab": "Tab", "esc": "Escape", "escape": "Escape", "backspace": "BackSpace",
         "space": "space", "medzernik": "space", "hore": "Up", "dole": "Down", "vlavo": "Left", "vpravo": "Right",
         "up": "Up", "down": "Down", "left": "Left", "right": "Right", "pgup": "Prior", "pgdn": "Next",
         "home": "Home", "end": "End", "delete": "Delete", "del": "Delete", "super": "Super_L",
         **{f"f{i}": f"F{i}" for i in range(1, 13)}}
_MODS = {"ctrl": "ctrl", "alt": "alt", "shift": "shift", "super": "logo", "win": "logo"}


def wtype_args(combo: str) -> list[str] | None:
    """„ctrl+alt+t“ -> argumenty pre wtype; neznámy kláves -> None."""
    parts = [x for x in _f(combo).replace(" ", "").split("+") if x]
    if not parts:
        return None
    *mods, key = parts
    if any(m not in _MODS for m in mods):
        return None
    if key in _XKEY:
        k = _XKEY[key]
    elif len(key) == 1:
        k = key
    else:
        return None
    args: list[str] = []
    for m in mods:
        args += ["-M", _MODS[m]]
    args += ["-k", k]
    for m in reversed(mods):
        args += ["-m", _MODS[m]]
    return args


_DESK = [  # (vzor po zložení diakritiky, akcia)
    (r"spust|otvor|run", "run"), (r"dvojklik|dvoj", "double"), (r"prav\w* ?klik", "right"),
    (r"klik", "click"), (r"presun|posun|mys|move", "move"), (r"pis|napis|type", "type"),
    (r"klaves|stlac|key", "key"), (r"zavri|zatvor|close", "close"), (r"zobraz|ukaz|show", "show"),
]


def desk_arg(arg: str) -> tuple[str, object]:
    """„klikni 400 300“ -> ("click", (400, 300)); „spusti lxterminal“ -> ("run", "lxterminal")."""
    folded = _f(arg).strip()
    for pat, act in _DESK:
        m = re.match(rf"(?:{pat})\w*\s*", folded)
        if not m:
            continue
        rest = arg.strip()[m.end():].strip()       # pôvodný text (s diakritikou) za slovom akcie
        if act in ("click", "double", "right", "move"):
            nums = re.fullmatch(r"(\d{1,4})\s*[ ,x]\s*(\d{1,4})", rest)
            if not nums:
                raise ValueError(f"plocha: {act} potrebuje súradnice X Y (napr. klikni 400 300)")
            return act, (int(nums[1]), int(nums[2]))
        if act == "key" and wtype_args(rest) is None:
            raise ValueError(f"plocha: nepoznám kláves „{rest}“ (napr. enter, ctrl+alt+t, alt+f4)")
        if act in ("run", "type", "close") and not rest:
            raise ValueError(f"plocha: {act} potrebuje text za akciou")
        return act, rest
    raise ValueError("plocha: spusti / klikni / dvojklik / pravý klik / presuň / píš / kláves / zavri / zobraz")

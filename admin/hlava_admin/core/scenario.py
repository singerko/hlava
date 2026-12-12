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
    kind: str          # new | say | move | camera | ask | user | pause | wait | show | set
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
]
INLINE = re.compile(r"\[\s*(pohyb|kamera|ukáž|ukaz|ukáz|ukaž|nastav)\s*:\s*([^\]]+)\]", re.I)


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
        if kind == "pause":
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


def split_inline(text: str) -> tuple[str, list[tuple[str, str]]]:
    """„Pozri! [pohyb: žmurkni]“ -> („Pozri!“, [("pohyb", "žmurkni")])."""
    acts = [(_f(m.group(1)), m.group(2).strip()) for m in INLINE.finditer(text)]
    return " ".join(INLINE.sub(" ", text).split()), acts

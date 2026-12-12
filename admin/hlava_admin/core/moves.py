"""Pohyby hlavy z chatu: model vyberie akcie z pevného zoznamu (JSON), tu sa preložia na príkazy Arduina.

Smery: akcie z parsera sa prevrátia (head) a potom sa použije to isté nastavenie ⇄ (motion_flip) ako
vo widgete. S nastavením overeným na hlave (2026-12-10: E a T ⇄) vychádza „pozri vľavo“ z pohľadu
človeka oproti hlave – rovnako ako widget (◀ = ľavá človeka). Nemeniť bez overenia na hlave.
"""
from __future__ import annotations

import json
import re
from typing import Any

# otázka vôbec môže byť o pohybe (inak sa parser nevolá)
MOTION_ASK = re.compile(
    r"pozri|pozr|otoč|otoc|žmurk|zmurk|mrkn|prižm|prizm|zatvor|zavri|otvor|vycentr|centr|stred|kývn|kyvn|"
    r"prikývn|prikyvn|nakloň|naklon|rozhliad|\bhore\b|\bdole\b|vľavo|vlavo|vpravo|doľava|dolava|doprava|"
    r"hlavou|\boči\b|\boci\b|ukážk|ukazk|pokrúť|pokrut|zavrť|zavrt|sklop|zdvihni|zodvihni", re.I)

AMOUNT = {"trochu": (40, 0), "normalne": (60, 40), "naplno": (85, 90)}   # (oči E, krk Y) z pohľadu hlavy

_SYS = (
    "Si parser pohybov robotickej hlavy. Z vety používateľa vyber pohyby, ktoré má hlava urobiť TERAZ. "
    "Odpovedz IBA JSON objektom {\"akcie\": [...]} (prázdny zoznam, ak veta nežiada pohyb). Akcie:\n"
    "{\"typ\":\"pozri\",\"vodorovne\":\"vlavo|vpravo|stred\",\"zvisle\":\"hore|dole|stred\",\"miera\":\"trochu|normalne|naplno\"}\n"
    "{\"typ\":\"zmurkni\",\"oko\":\"obe|lave|prave\"}\n"
    "{\"typ\":\"vieka\",\"stav\":\"otvor|prizmur|zatvor\"}\n"
    "{\"typ\":\"naklon\",\"smer\":\"vlavo|vpravo|rovno\"}\n"
    "{\"typ\":\"prikyvni\"}  (áno)   {\"typ\":\"pokrut\"}  (nie)\n"
    "{\"typ\":\"stred\"}  (všetko do stredu)   {\"typ\":\"rozhliadni\"}   {\"typ\":\"ukazka\"}\n"
    "Strany sú z pohľadu hlavy. Chýbajúci smer daj \"stred\", chýbajúcu mieru \"normalne\"."
)
_SHOTS = [
    ("pozri vľavo hore", {"akcie": [{"typ": "pozri", "vodorovne": "vlavo", "zvisle": "hore", "miera": "normalne"}]}),
    ("pozri sa trochu doprava a žmurkni", {"akcie": [
        {"typ": "pozri", "vodorovne": "vpravo", "zvisle": "stred", "miera": "trochu"}, {"typ": "zmurkni", "oko": "obe"}]}),
    ("prižmúr oči", {"akcie": [{"typ": "vieka", "stav": "prizmur"}]}),
    ("vycentruj sa", {"akcie": [{"typ": "stred"}]}),
    ("pozri dole", {"akcie": [{"typ": "pozri", "vodorovne": "stred", "zvisle": "dole", "miera": "normalne"}]}),
    ("ako sa máš? je vonku hore slnko?", {"akcie": []}),
]


def wants_motion(question: str) -> bool:
    return bool(MOTION_ASK.search(question))


def extract_messages(question: str) -> list[dict[str, str]]:
    msgs = [{"role": "system", "content": _SYS}]
    for q, a in _SHOTS:
        msgs += [{"role": "user", "content": q}, {"role": "assistant", "content": json.dumps(a, ensure_ascii=False)}]
    return msgs + [{"role": "user", "content": question}]


def parse_actions(text: str) -> list[dict[str, Any]]:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return []
    acts = data.get("akcie") if isinstance(data, dict) else None
    return [a for a in acts if isinstance(a, dict) and isinstance(a.get("typ"), str)][:6] if isinstance(acts, list) else []


def to_commands(actions: list[dict[str, Any]], flip: dict[str, bool]) -> list[tuple[str, float]]:
    """[(príkaz, pauza po ňom v s)]. Hodnoty z pohľadu hlavy -> pohľad človeka (zrkadlo) -> ⇄ (flip)."""
    def head(ax: str, v: float) -> int:
        viewer = -v                                   # ľavá hlavy = pravá človeka oproti nej
        return round(-viewer if flip.get(ax) else viewer)

    cmds: list[tuple[str, float]] = []
    for a in actions:
        t = a.get("typ")
        if t == "pozri":
            eye, yaw = AMOUNT.get(a.get("miera"), AMOUNT["normalne"])
            side = {"vlavo": 1, "vpravo": -1}.get(a.get("vodorovne"), 0)   # +1 = ľavá hlavy
            down, up = a.get("zvisle") == "dole", a.get("zvisle") == "hore"
            if (down or up) and side:
                # vľavo/vpravo dole: noha na tej strane sa zohne, druhá ostane rovno (náklon ako v ukážke A);
                # vľavo/vpravo hore: naopak – zohne sa noha na opačnej strane
                tilt = 60 if a.get("miera") == "trochu" else 100
                nod, t_val = 0, head('T', (side if down else -side) * tilt)
            else:
                nod, t_val = (100 if down else 0), 0                      # dole = obe nohy naplno (N 100)
            # jeden príkaz P = všetky osy naraz -> serva idú plynulo spolu; {L} = aktuálne viečka (doplní server)
            cmds.append((f"P {head('Y', side * yaw)} {nod} {t_val} {head('E', side * eye)} {{L}}", 1.0))
        elif t == "oci":
            side = {"vlavo": 1, "vpravo": -1}.get(a.get("smer"), 0)
            cmds.append((f"E {head('E', side * (40 if a.get('miera') == 'trochu' else 85))}", 0.8))
        elif t == "zmurkni":
            oko = a.get("oko")
            if oko in ("lave", "prave"):
                # ľavé oko hlavy = oko na pravej strane človeka (BR vo widgete); ⇄ oči ich vymení
                viewer_right = oko == "lave"
                if flip.get("lids"):
                    viewer_right = not viewer_right
                cmds.append(("BR" if viewer_right else "BL", 0.5))
            else:
                cmds.append(("B", 0.5))
        elif t == "vieka":
            cmds.append((f"L {({'otvor': 0, 'prizmur': 55, 'zatvor': 100}).get(a.get('stav'), 0)}", 0.4))
        elif t == "naklon":
            side = {"vlavo": 1, "vpravo": -1}.get(a.get("smer"), 0)
            cmds.append((f"T {head('T', side * 60)}", 1.0))
        elif t == "prikyvni":
            cmds += [("N 70", 0.55), ("N 0", 0.55), ("N 70", 0.55), ("N 0", 0.4)]   # N 35 bolo málo výrazné
        elif t == "pokrut":
            cmds += [(f"Y {head('Y', 35)}", 0.45), (f"Y {head('Y', -35)}", 0.6), (f"Y {head('Y', 35)}", 0.6),
                     ("Y 0", 0.3)]
        elif t == "stred":
            cmds.append(("C", 0.3))
        elif t == "rozhliadni":
            cmds.append(("G", 0.0))
        elif t == "ukazka":
            cmds.append(("A", 0.0))
    return cmds[:16]


def describe(actions: list[dict[str, Any]]) -> str:
    """Krátky popis pre tooltip v chate."""
    names = {"pozri": "pozri", "zmurkni": "žmurk", "vieka": "viečka", "naklon": "náklon", "prikyvni": "prikývnutie",
             "pokrut": "pokrútenie", "stred": "stred", "rozhliadni": "rozhliadnutie", "ukazka": "ukážka", "oci": "oči"}
    out = []
    for a in actions:
        extra = " ".join(str(a[k]) for k in ("vodorovne", "zvisle", "oko", "stav", "smer") if a.get(k) and a[k] != "stred")
        out.append((names.get(a["typ"], a["typ"]) + (" " + extra if extra else "")).strip())
    return ", ".join(out)



# ---------- pohyb z textu bez modelu (scenár: „žmurkni“, „nakloň hlavu doľava“, „pozri trochu vpravo hore“) ----------
def _f(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s.lower()) if unicodedata.category(c) != "Mn")


def _side(t: str) -> str:
    if re.search(r"\b(vlavo|dolava|lav)", t):
        return "vlavo"
    if re.search(r"\b(vpravo|doprava|prav)", t):
        return "vpravo"
    return "stred"


def parse_simple(text: str) -> list[dict[str, Any]]:
    """Pevné tvary pohybov (bez modelu). Viac pohybov oddeľ čiarkou alebo „a“. Nič nepoznané -> []
    (vtedy sa použije parser s modelom). Strany sú z pohľadu hlavy, rovnako ako v chate."""
    out: list[dict[str, Any]] = []
    for part in re.split(r",|;|\ba potom\b|\bpotom\b|\sa\s", _f(text)):
        t = part.strip()
        if not t:
            continue
        if re.search(r"zmurk|mrkn", t):
            out.append({"typ": "zmurkni", "oko": {"vlavo": "lave", "vpravo": "prave"}.get(_side(t), "obe")})
        elif re.search(r"prizmur", t):
            out.append({"typ": "vieka", "stav": "prizmur"})
        elif re.search(r"(zatvor|zavri|zavr)", t) and "oc" in t:
            out.append({"typ": "vieka", "stav": "zatvor"})
        elif re.search(r"otvor", t) and "oc" in t:
            out.append({"typ": "vieka", "stav": "otvor"})
        elif re.search(r"naklon", t):
            s = _side(t)
            out.append({"typ": "naklon", "smer": "rovno" if s == "stred" else s})
        elif re.search(r"prikyvn|kyvn|prikyvni", t):
            out.append({"typ": "prikyvni"})
        elif re.search(r"pokrut|zavrt|nesuhlas", t):
            out.append({"typ": "pokrut"})
        elif re.search(r"rozhliad", t):
            out.append({"typ": "rozhliadni"})
        elif re.search(r"ukazk", t):
            out.append({"typ": "ukazka"})
        elif re.search(r"ocami|zrenic|zrenk|panenk", t):          # len oči, krk sa nehýbe
            out.append({"typ": "oci", "smer": _side(t), "miera": "trochu" if "troch" in t else "normalne"})
        elif re.search(r"vycentr|\bstred|\brovno\b|zakladn", t):
            out.append({"typ": "stred"})
        elif re.search(r"pozri|otoc|pohlad|vlavo|vpravo|dolava|doprava|\bhore\b|\bdole\b", t):
            out.append({"typ": "pozri", "vodorovne": _side(t),
                        "zvisle": "hore" if re.search(r"\bhore|nahor", t) else "dole" if re.search(r"\bdole|nadol", t)
                        else "stred",
                        "miera": "trochu" if "troch" in t else "naplno" if re.search(r"naplno|uplne|celkom", t)
                        else "normalne"})
        else:
            return []          # neznámy kúsok – nech to rieši model, nech sa nič nevynechá
    return out[:6]

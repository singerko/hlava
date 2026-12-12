"""Navigácia podľa receptu či návodu: hlava hovorí krok po kroku, používateľ hovorí „mám / ďalej“.

Postup sa vezme z poslednej podrobnej odpovede v rozhovore (suroviny + očíslované kroky). Riadenie
(„naviguj ma“, „hotovo“, „zopakuj“, „späť“, „koniec“) je bez jazykového modelu – rýchle a spoľahlivé.
Iná otázka počas navigácie ide modelu s blokom [Návod …], aby vedel, pri ktorom kroku používateľ je.

Postup sa ukladá do DB (tabuľka guide), takže recept na viac dní (cesto cez noc v chladničke) pokračuje
aj na druhý deň, po reštarte Pi aj v novom rozhovore: „robím tú tortu, cesto už mám odležané“ ->
model určí, kde pokračovať, alebo sa spýta („Máš už plnku, alebo ju ideme robiť?“).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

_W = r"(?<![\wáäčďéíĺľňóôŕšťúýž])"

START_RE = re.compile(_W + r"(naviguj|veď\s+ma|ved\s+ma|prever?ď\s+ma|preved\s+ma|poďme\s+na\s+to|podme\s+na\s+to|"
                      r"poďme\s+variť|podme\s+varit|krok\s+po\s+kroku|krok\s+za\s+krokom|začnime|zacnime|"
                      r"môžeme\s+začať|mozeme\s+zacat|ideme\s+na\s+to)", re.I)
NEXT_RE = re.compile(r"^\W*(mám|mam|hotovo|hotové|hotove|ďalej|dalej|ďalší|dalsi|čo\s+ďalej|co\s+dalej|a\s+ďalej|"
                     r"a\s+dalej|ok|okej|dobre|jasné|jasne|áno|ano|už|uz|spravené|spravene|urobené|urobene|"
                     r"môžeme|mozeme|pokračuj|pokracuj|ďalší\s+krok|dalsi\s+krok|next|super|výborne|vyborne|"
                     r"je\s+to|mám\s+to|mam\s+to|už\s+to\s+mám|uz\s+to\s+mam)\b", re.I)
REPEAT_RE = re.compile(_W + r"(zopakuj|ešte\s+raz|este\s+raz|znova|nerozumel|nepočul|nepocul|čo\s+mám\s+robiť|"
                       r"co\s+mam\s+robit|kde\s+sme|ktorý\s+krok|ktory\s+krok)", re.I)
BACK_RE = re.compile(_W + r"(späť|spat|naspäť|naspat|predchádzajúc|predchadzajuc|predošl|predosl|krok\s+späť)", re.I)
STOP_RE = re.compile(_W + r"(koniec|skonči|skonci|ukonči|ukonci|stop\b|zruš|zrus|stačí|staci|nechaj\s+to|"
                     r"prestaň|prestan)", re.I)

# návrat k rozrobenému postupu (často na druhý deň)
RESUME_RE = re.compile(_W + r"(pokračuj|pokracuj|pokračujeme|pokracujeme|pokračujme|pokracujme|nadviaž|nadviaz|"
                       r"robím|robim|robíme|robime|už\s+mám|uz\s+mam|mám\s+už|mam\s+uz|odležan|odlezan|odpočinut|"
                       r"vychladnut|včera|vcera|kde\s+sme\s+skončili|kde\s+sme\s+skoncili|vraciam|vrátil|vratil)", re.I)
# krok s dlhým čakaním – hlava povie, ako pokračovať neskôr
WAIT_RE = re.compile(r"cez\s+noc|do\s+rána|do\s+rana|na\s+noc|do\s+zajtra|\d+\s*(?:–|-|až)?\s*\d*\s*hod|"
                     r"aspoň\s+(?:jednu\s+)?hodin|niekoľko\s+hodín|celý\s+deň|24\s*h", re.I)
IDLE_RESUME_S = 30 * 60   # po takejto prestávke „hotovo/pokračuj“ neznamená slepo ďalší krok, ale nadviazanie

_HEAD = re.compile(r"^\s*(suroviny|ingrediencie|budeš\s+potrebovať|budes\s+potrebovat|potrebuješ|potrebujes|"
                   r"pomôcky|pomocky|postup|príprava|priprava|kroky|tipy|varianty|tip|poznámka|poznamka)"
                   r"[^:\n]{0,40}:\s*$", re.I)
_STEP = re.compile(r"^\s*(\d{1,2})[.)]\s+(.+)")
_ITEM = re.compile(r"^\s*[-•*–]\s+(.+)")


def _clean(s: str) -> str:
    return " ".join(s.replace("**", "").replace("__", "").split()).strip()


def _unflatten(text: str) -> str:
    """Staršie odpovede boli uložené v jednom riadku – vráť zalomenia pred nadpisy, položky a kroky."""
    if text.count("\n") >= 3:
        return text
    t = re.sub(r"\s+(?=(?:Suroviny|Ingrediencie|Pomôcky|Postup|Príprava|Tipy|Varianty)[^:]{0,30}:)", "\n", text)
    t = re.sub(r"(?<=:)\s+(?=[-•–] )", "\n", t)
    t = re.sub(r"\s+(?=[-•–] \S)", "\n", t)
    t = re.sub(r"(?<=[.!:)])\s+(?=\d{1,2}[.)]\s+[A-ZÁÄČĎÉÍĹĽŇÓÔŔŠŤÚÝŽ])", "\n", t)
    return re.sub(r"(?<=:)\s+(?=\d{1,2}[.)]\s)", "\n", t)


def parse_steps(text: str) -> tuple[list[str], list[str]]:
    """Text podrobnej odpovede -> (suroviny/pomôcky, kroky). Tipy a varianty sa vynechajú."""
    text = _unflatten(text or "")
    items: list[str] = []
    steps: list[str] = []
    section = ""
    for line in (text or "").splitlines():
        h = _HEAD.match(_clean(line))
        if h:
            word = h.group(1).lower()
            section = ("items" if word[:4] in ("suro", "ingr", "bude", "potr", "pomô", "pomo")
                       else "steps" if word[:4] in ("post", "príp", "prip", "krok") else "skip")
            continue
        m = _STEP.match(line)
        if m and section != "skip":
            steps.append(_clean(m.group(2)))
            continue
        m = _ITEM.match(line)
        if m and section == "items":
            # „(varný typ A, napr. Hera)“ – príklady v zátvorke model rád vymyslí (Hera je maslo), nečítaj ich
            items.append(re.sub(r"\s*\([^)]*\bnapr\b[^)]*\)", "", _clean(m.group(1))))
    return items, steps


_TITLE_FILLER = re.compile(
    r"(?<!\w)(povedz|daj|poraď|porad|napíš|napis|prosím|prosim|mi|nejak\w*|dobr\w*|najlepš\w*|chutn\w*|"
    r"jednoduch\w*|podrobn\w*|recept\w*|postup|návod|navod|na|ako|sa|by|som|chcel\w*)(?!\w)", re.I)


def title_of(question: str) -> str:
    t = " ".join(_TITLE_FILLER.sub(" ", question).replace("?", " ").replace("!", " ").split())
    return (t or question.strip())[:80]


def find_plan(history: list[dict[str, Any]]) -> tuple[str, list[str], list[str]] | None:
    """Posledná odpoveď hlavy s aspoň 2 krokmi -> (názov podľa otázky, suroviny, kroky)."""
    for n in range(len(history) - 1, -1, -1):
        m = history[n]
        if m["role"] == "assistant":
            items, steps = parse_steps(m["text"])
            if len(steps) >= 2:
                q = next((h["text"] for h in reversed(history[:n]) if h["role"] == "user"), "postup")
                return title_of(q), items, steps
    return None


@dataclass
class Guide:
    items: list[str]
    steps: list[str]
    i: int = -1                       # -1 = suroviny naraz, -2-k = k-ta surovina po jednej, 0… = kroky
    done: bool = False
    title: str = ""
    id: int | None = None
    awaiting: bool = False            # hlava sa spýtala a čaká na odpoveď
    question: str | None = None
    updated: float = field(default_factory=time.time)
    notes: list[str] = field(default_factory=list)   # čo chýba / čím sa nahradilo – model to pozná pri krokoch
    source_steps: list[str] | None = None             # pôvodné kroky z odpovede (na spoznanie receptu)

    @classmethod
    def from_row(cls, r: dict[str, Any]) -> "Guide":
        return cls(items=r["items"], steps=r["steps"], i=r["pos"], done=bool(r["done"]), title=r["title"],
                   id=r["id"], awaiting=bool(r["awaiting"]), question=r.get("question"), updated=r["updated"],
                   notes=json.loads(r.get("notes") or "[]"),
                   source_steps=json.loads(r["source"]) if r.get("source") else None)

    @property
    def item_k(self) -> int | None:
        """Index suroviny v režime „po jednej“, inak None."""
        return -2 - self.i if self.i <= -2 else None

    def begin_items(self, slow: bool = False) -> str:
        self.i, self.awaiting, self.question = -2, False, None
        intro = ("Dobre, pomalšie. Po každej surovine mi potvrď, že ju máš. " if slow
                 else f"Dobre, pôjdeme po jednej, je ich {len(self.items)}. ")
        return intro + self.say()

    @property
    def start_index(self) -> int:
        return -1 if self.items else 0

    def say(self) -> str:
        k = self.item_k
        if k is not None:
            label = "Prvá" if k == 0 else "A posledná" if k == len(self.items) - 1 else "Ďalej"
            return f"{label}: {self.items[k]}. Máš?"
        if self.i < 0:
            return (f"Najprv si priprav: {', '.join(self.items)}. "
                    "Keď to budeš mať, povedz hotovo.")
        n = len(self.steps)
        step = self.steps[self.i].rstrip()
        if step and step[-1] not in ".!?":
            step += "."
        head = "Začnime: " if self.i == 0 else "A posledný krok: " if self.i == n - 1 else ""
        if self.i == n - 1:
            tail = " Povedz, keď budeš hotový."
        elif WAIT_RE.search(step):
            tail = " Teraz sa čaká. Keď budeš pokračovať, aj neskôr alebo zajtra, povedz pokračujeme."
        else:
            tail = " Povedz, keď to budeš mať."
        return f"{head}{step}{tail}"

    def begin(self) -> str:
        n = len(self.steps)
        count = f"{n} kroky" if 2 <= n <= 4 else f"{n} krokov"
        if len(self.items) > 4:                     # dlhý zoznam sa nečíta naraz – po jednej
            self.i, self.awaiting, self.question = -2, False, None
            return (f"Dobre, poďme na to, postup má {count}. Najprv suroviny, po jednej. Ak máš všetko, "
                    "povedz mám všetko. " + self.say())
        self.i = self.start_index
        return f"Dobre, poďme na to, postup má {count}. " + self.say()

    def skip_items(self) -> str:
        self.i, self.awaiting, self.question = 0, False, None
        return self.say()

    def next(self) -> str:
        k = self.item_k
        if k is not None:
            self.awaiting, self.question = False, None
            if k + 1 < len(self.items):
                self.i -= 1
                return self.say()
            self.i = -1
            miss = f" Chýba: {', '.join(n.split(':')[0] for n in self.notes)}." if self.notes else ""
            return f"Suroviny máme prejdené.{miss} Keď chceš začať, povedz hotovo a poviem prvý krok."
        if self.i >= len(self.steps) - 1:
            self.done = True
            return "Hotovo, všetky kroky sú za nami. Dobrú chuť!"
        self.i += 1
        return self.say()

    def back(self) -> str:
        k = self.item_k
        if k is not None:
            if k == 0:
                return "Sme pri prvej surovine. " + self.say()
            self.i += 1
            return self.say()
        if self.i <= self.start_index:
            return "Sme na začiatku. " + self.say()
        self.i -= 1
        return self.say()

    def current(self) -> str:
        if self.item_k is not None:
            return f"prechádzanie surovín po jednej, teraz: {self.items[self.item_k]}"
        if self.i < 0:
            return "príprava surovín: " + ", ".join(self.items)
        return f"krok {self.i + 1} z {len(self.steps)}: {self.steps[self.i]}"


# „čo ďalej“ kdekoľvek vo vete = ďalší krok („omáčka mi vrie, čo ďalej?“)
NEXT_ANY_RE = re.compile(_W + r"(čo\s+ďalej|co\s+dalej|a\s+ďalej|a\s+dalej|ďalší\s+krok|dalsi\s+krok|ďalej\s*\?|"
                         r"dalej\s*\?|pokračuj|pokracuj|pokračujme|pokracujme|môžeme\s+ďalej|mozeme\s+dalej|"
                         r"ideme\s+ďalej|ideme\s+dalej)", re.I)
# skutočná otázka (ide modelu s celým postupom), nie povel
ASK_RE = re.compile(_W + r"(ešte|este|bolo|boli|koľko|kolko|ako\b|prečo|preco|kde|ktor|treba|môžem|mozem|musím|musim|"
                    r"čím|cim|namiesto|nahradi|nemám|nemam|chýba|chyba|zabudol|zabudla|čo\s+ak|co\s+ak|čo\s+je|"
                    r"co\s+je|čo\s+to|co\s+to|len\b|iba\b|viem|použiť|pouzit|použijem|pouzijem|náhrad|nahrad)", re.I)


# „hovor mi suroviny postupne / po jednej“
ITEMS_RE = re.compile(r"(surovin|ingredienc|pomôck|pomock)[^.?!]{0,40}(postupne|po\s+jedn|jednu\s+po|jeden\s+po|"
                      r"pomaly)|(postupne|po\s+jedn)[^.?!]{0,40}(surovin|ingredienc|pomôck|pomock)", re.I)
NO_RE = re.compile(r"^\W*(nemám|nemam|nie\b|chýba|chyba|došl|dosl|došiel|dosiel|nemáme|nemame|mám\s+len|mam\s+len|"
                   r"mám\s+iba|mam\s+iba|len\s+\w+|iba\s+\w+|namiesto|nemám\s+to)", re.I)
YES_RE = re.compile(r"^\W*(mám|mam|áno|ano|hej|jasné|jasne|ok|okej|dobre|už|uz|máme|mame|je|sú|su|super)\b", re.I)


DONE_RE = re.compile(_W + r"(mám|mam|už|uz|hotov|spravil|urobil|upiek|uvaril|vychladl|odležal|odlezal|vrie|"
                     r"je\s+(?:to\s+)?(?:upečen|uvaren|hotov)|sú\s+hotov|máme|mame)", re.I)


# „pomalšie“ – keď hlava číta suroviny/recept naraz: po jednej položke, s potvrdením „mám“
SLOW_RE = re.compile(_W + r"(pomalšie|pomalsie|pomaly|pomaličky|pomalicky|spomaľ|spomal|nie\s+tak\s+rýchlo|"
                     r"nie\s+tak\s+rychlo|po\s+jednom|po\s+jednej|jedno\s+po\s+druhom)", re.I)


# nepochopil, čo sa hlava pýta („čo či mám?“, „čo myslíš?“, „ako prosím?“) – zopakuje s vysvetlením
CONFUSED_RE = re.compile(r"^\W*(?:a\s+)?(?:čo|co)\s*(?:(?:či|ci|ti|že|ze|to|mi|že\s+mám|vlastne)\s*)*"
                         r"(?:mám|mam|máš|mas|myslíš|myslis|hovoríš|hovoris|chceš|chces|sa\s+pýtaš|sa\s+pytas|"
                         r"máš\s+na\s+mysli|mas\s+na\s+mysli)?\W*$"
                         r"|^\W*(ako\s+prosím|ako\s+prosim|prosím\?|nerozumiem|nerozumel\w*|nechápem|nechapem|"
                         r"čože|coze|hm+|hä|ha)\W*$", re.I)


def clarify(guide: "Guide") -> str:
    k = guide.item_k
    if k is not None:
        return f"Pýtam sa, či máš doma: {guide.items[k]}. Povedz mám, alebo nemám."
    if guide.i < 0:
        return f"Pýtam sa, či máš pripravené suroviny: {', '.join(guide.items)}. Povedz hotovo, alebo čo chýba."
    return f"Teraz je krok {guide.i + 1}: {guide.steps[guide.i]} Povedz, keď to budeš mať."


ALL_RE = re.compile(_W + r"(mám\s+všetk|mam\s+vsetk|všetko\s+mám|vsetko\s+mam|všetky\s+mám|vsetky\s+mam|"
                    r"všetko\s+(?:je\s+)?priprav|vsetko\s+(?:je\s+)?priprav|všetko\s+máme|vsetko\s+mame)", re.I)


def slow_target(history: list[dict[str, Any]]) -> str:
    """Čo hlava práve čítala: 'steps' (postup) alebo 'items' (suroviny / celý recept)."""
    for m in reversed(history):
        if m["role"] == "assistant":
            t = m["text"]
            return "steps" if t.startswith(("🔊 Čítam postup", "Krok ")) else "items"
    return "items"


_STOP = {"bude", "budú", "budu", "kedy", "keďž", "kedz", "ktor", "alebo", "potom", "ešte", "este", "môže", "moze",
         "môže", "treba", "tak", "takt", "aspo", "teda", "kým", "kym", "ako", "však", "vsak", "len", "iba", "veľm",
         "velm", "troc", "dobr", "potr", "nové", "nove", "naje", "naoz", "tiež", "tiez", "všet", "vset", "toto",
         "tieto", "tých", "tych", "mám", "mam", "máš", "mas", "chce", "pros", "ozaj", "vlas", "inak"}


def _stems(text: str) -> set[str]:
    return {w[:4].lower() for w in re.findall(r"[^\W\d_]{4,}", text)} - _STOP


def pick_guide(question: str, guides: list[Guide]) -> Guide | None:
    """Postup, ktorého názov používateľ spomenul („robím tú tortu“), alebo „prvý / druhý“."""
    q = question.lower()
    for word, n in (("prv", 0), ("druh", 1), ("tret", 2)):
        if re.search(r"(?<!\w)" + word, q) and n < len(guides) and len(q.split()) <= 4:
            return guides[n]
    hits = [g for g in guides if _stems(g.title) & _stems(question)]
    return hits[0] if len(hits) == 1 else None


def where_text(g: Guide) -> str:
    if g.item_k is not None or g.i < 0:
        return "suroviny"
    return f"krok {g.i + 1} z {len(g.steps)}"


def choose_question(guides: list[Guide]) -> str:
    opts = [f"{g.title} ({where_text(g)})" for g in guides[:3]]
    return "Ktorý recept teraz robíme: " + ", alebo ".join([", ".join(opts[:-1]), opts[-1]]
                                                          if len(opts) > 2 else opts) + "?"


# počas odbočky (rozhovor o filme…) tieto slová NEposúvajú recept – sú to reakcie v rozhovore
WEAK_RE = re.compile(r"^\W*(ok|okej|dobre|jasné|jasne|super|výborne|vyborne|áno|ano|hej|aha|fajn|zaujímavé|"
                     r"zaujimave|chápem|chapem|ďakujem|dakujem|vďaka|vdaka|pekné|pekne|wow|no\s+jo|je\s+to)\W*$",
                     re.I)
# návrat k receptu po odbočke
BACK_TO_RE = re.compile(_W + r"(späť\s+k\s+(?:receptu|vareniu|pečeniu|postupu)|spat\s+k\s+(?:receptu|vareniu|peceniu|"
                        r"postupu)|vráťme\s+sa|vratme\s+sa|kde\s+sme\s+(?:boli|skončili|skoncili)|"
                        r"ideme\s+ďalej\s+variť|pokračujme\s+vo\s+varení|pokracujme\s+vo\s+vareni)", re.I)


def control(question: str, guide: Guide | None, now: float | None = None, diverted: bool = False) -> str | None:
    """Riadiaci povel: start / next / repeat / back / stop / position (nadviazať podľa vety – rozhodne model),
    inak None (otázka pre model)."""
    q = question.strip()
    if ITEMS_RE.search(q) and len(q) < 120:
        return "items"
    if SLOW_RE.search(q) and len(q) < 60:
        return "slow"
    if guide is None or guide.done:
        return "start" if START_RE.search(q) else None
    short = len(q) < 60
    idle = (now or time.time()) - guide.updated
    if BACK_TO_RE.search(q) and len(q) < 80:
        return "back_to"
    if diverted and WEAK_RE.search(q):           # „ok“ k filmu neposunie recept
        return None
    if CONFUSED_RE.search(q) and not guide.awaiting and not diverted:
        return "clarify"
    if ALL_RE.search(q) and guide.i < 0 and len(q) < 60:
        return "skip_items"
    if START_RE.search(q) and short and idle < IDLE_RESUME_S:   # „ideme na to“ počas navigácie
        return "go"
    if guide.item_k is not None and idle < IDLE_RESUME_S:   # suroviny po jednej
        if STOP_RE.search(q) and short:
            return "stop"
        if guide.awaiting:                                  # rozhovor o chýbajúcej surovine
            return "next" if NEXT_ANY_RE.search(q) and short else "item_reply"
        if NO_RE.search(q):
            return "item_reply"
        if BACK_RE.search(q) and short:
            return "back"
        if REPEAT_RE.search(q) and short:
            return "repeat"
        if (YES_RE.search(q) or NEXT_RE.search(q) or NEXT_ANY_RE.search(q)) and "?" not in q and len(q.split()) <= 6:
            return "next"
        return None
    if guide.awaiting and not (STOP_RE.search(q) and short):
        return "position"                          # odpoveď na otázku hlavy („máš už plnku?“)
    if RESUME_RE.search(q) and (idle > IDLE_RESUME_S or len(q.split()) > 3):
        return "position"
    if STOP_RE.search(q) and short:
        return "stop"
    if BACK_RE.search(q) and short:
        return "back"
    if REPEAT_RE.search(q) and short:
        return "repeat"
    if START_RE.search(q) and short:
        return "start"
    if ASK_RE.search(q):
        return None
    nextish = (NEXT_ANY_RE.search(q) and len(q) < 120) or (NEXT_RE.search(q) and len(q.split()) <= 5 and "?" not in q)
    if nextish:
        # „mám cesto a plnku, čo ďalej?“ – opis, čo má hotové, môže preskočiť viac krokov: rozhodne model
        described = len(re.findall(r"\w+", q)) > 3 and DONE_RE.search(q)
        return "position" if idle > IDLE_RESUME_S or described else "next"
    return None


def item_messages(guide: Guide, question: str) -> list[dict[str, str]]:
    """Zadanie pre model: používateľ nemá surovinu (alebo odpovedá na otázku o náhrade)."""
    item = guide.items[guide.item_k]
    if not guide.awaiting:      # prvá reakcia na „nemám“: náhrady a otázka (len voliteľnú rovno vynechaj)
        task = (
            "Ak používateľ rovno povedal, čo má namiesto toho (napr. „mám len ementál“), posúď, či sa to dá použiť, "
            "koľko a ako to zmení výsledok (vyriesene=true).\n"
            "Ak je surovina len voliteľná (na posypanie, na ozdobu, podľa chuti, „voliteľné“), povedz, že sa dá "
            "vynechať (vyriesene=true).\n"
            "Inak NEROZHODUJ za neho: navrhni 1–2 bežné náhrady a spýtaj sa, či má niečo z toho alebo niečo podobné. "
            "Odpoveď MUSÍ končiť otázkou (vyriesene=false).")
    else:
        task = (
            "Hlava už navrhla náhrady a používateľ odpovedá. Ak má náhradu alebo niečo podobné, povedz, či sa dá "
            "použiť, koľko a ako to zmení výsledok. Ak nemá nič také, povedz, či sa to dá uvariť aj bez tejto "
            "suroviny a čo to zmení; ak je nevyhnutná, povedz, že ju treba kúpiť. (vyriesene=true)")
    sys_msg = (
        f"Pomáhaš pri recepte „{guide.title}“. Prechádzate suroviny po jednej a používateľ teraz nemá: {item}.\n"
        f"Všetky suroviny: {'; '.join(guide.items)}\nPostup: {' '.join(guide.steps)[:1500]}\n\n"
        "Odpovedz LEN jedným JSON objektom {\"odpoved\": \"…\", \"vyriesene\": true/false, \"poznamka\": \"…\"}.\n"
        + task +
        "\nodpoved: 1–2 krátke vety po slovensky, hovorová reč, bez zoznamov. poznamka: pár slov na neskôr, "
        "napr. „parmezán: nahradený ementálom“ alebo „parmezán: bez neho“."
    )
    user = (f"Hlava povedala: {guide.question}\n" if guide.awaiting and guide.question else "") + \
        f"Používateľ: {question}"
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def parse_item_reply(text: str) -> tuple[str, bool, str]:
    """JSON od modelu -> (odpoveď, vyriešené, poznámka). Bez JSON-u: celý text ako odpoveď, vyriešené."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        j = {}
    ans = j.get("odpoved") if isinstance(j.get("odpoved"), str) else ""
    if not ans.strip():
        plain = re.sub(r"\{.*\}", "", text or "", flags=re.S).strip()
        return (" ".join(plain.split())[:400], True, "")
    note = j.get("poznamka") if isinstance(j.get("poznamka"), str) else ""
    return " ".join(ans.split())[:400], j.get("vyriesene") is not False, " ".join(note.split())[:120]


def position_messages(guide: Guide, question: str) -> list[dict[str, str]]:
    """Zadanie pre model: od ktorého kroku pokračovať podľa vety používateľa (alebo sa spýtať)."""
    steps = "\n".join(f"{n + 1}. {st}" for n, st in enumerate(guide.steps))
    last = ("ešte len chystal suroviny" if guide.i < 0 else f"bol pri kroku {guide.i + 1}")
    sys_msg = (
        "Pomáhaš používateľovi pokračovať v rozrobenom recepte alebo návode, často na druhý deň. Podľa jeho vety "
        "urči, ktorý krok má urobiť TERAZ (prvý, ktorý ešte nemá hotový). Odpovedz LEN jedným JSON objektom:\n"
        '{"krok": číslo, "otazka": null}  alebo  {"krok": null, "otazka": "jedna krátka otázka po slovensky"}\n'
        "Otázku polož len vtedy, keď z vety naozaj nevieš, čo má hotové (napr. či už má plnku alebo krém). "
        "Ponúkni v nej možnosti, napr. „Máš už plnku, alebo ju ideme robiť?“.\n\n"
        f"Postup „{guide.title}“:\n{steps}\n\nNaposledy {last}."
    )
    user = (f"Hlava sa spýtala: {guide.question}\n" if guide.awaiting and guide.question else "") + \
        f"Používateľ: {question}"
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def parse_position(text: str, guide: Guide) -> tuple[int | None, str | None]:
    """JSON od modelu -> (index kroku 0…, otázka). Nečitateľné -> (None, None)."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None, None
    try:
        j = json.loads(m.group(0))
    except ValueError:
        return None, None
    k = j.get("krok")
    if isinstance(k, str) and k.strip().isdigit():
        k = int(k)
    if isinstance(k, int) and 1 <= k <= len(guide.steps):
        return k - 1, None
    q = j.get("otazka")
    return None, (" ".join(q.split())[:200] if isinstance(q, str) and q.strip() else None)


def resume_text(guide: Guide) -> str:
    if guide.i == -1 and len(guide.items) > 4:      # suroviny ešte nepotvrdené – po jednej, nie celý zoznam
        guide.i = -2
        return (f"Dobre, pokračujeme: {guide.title}. Najprv suroviny, po jednej. Ak máš všetko, povedz mám "
                "všetko. " + guide.say())
    return f"Dobre, pokračujeme: {guide.title}. " + guide.say()


def spoken_messages(question: str, recipe_items: list[str], steps: list[str]) -> list[dict[str, str]]:
    """Zadanie pre model: názov receptu + kroky ako krátke hovorené pokyny (hlava ich hovorí nahlas)."""
    numbered = "\n".join(f"{n + 1}. {s}" for n, s in enumerate(steps))
    sys_msg = (
        "Prepíš postup na krátke pokyny, ktoré niekto hovorí nahlas kamarátovi pri varení. Odpovedz LEN jedným "
        'JSON objektom {"nazov": "…", "kroky": ["…", …]}.\n'
        "nazov: názov jedla alebo návodu v 1–4 slovách, v nominatíve (napr. „majonézový šalát“).\n"
        f"kroky: presne {len(steps)} položiek, v rovnakom poradí, každá 1–2 krátke vety v 2. osobe "
        "(napr. „Daj variť zemiaky v šupke, asi 20 minút.“ alebo „Do misky daj múku, cukor a prášok do pečiva.“). Zachovaj všetky časy, teploty a množstvá, nič "
        "nepridávaj ani nevynechávaj. Bez číslovania a bez Markdownu."
    )
    user = f"Otázka: {question}\nSuroviny: {'; '.join(recipe_items)}\nPostup:\n{numbered}"
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def parse_spoken(text: str, steps: list[str]) -> tuple[str | None, list[str]]:
    """(názov alebo None, kroky) – kroky sa vymenia len pri rovnakom počte, inak ostanú pôvodné."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        j = {}
    name = j.get("nazov")
    name = " ".join(name.split())[:60] if isinstance(name, str) and 0 < len(name.split()) <= 6 else None
    new = j.get("kroky")
    if (isinstance(new, list) and len(new) == len(steps)
            and all(isinstance(x, str) and 3 <= len(x.strip()) <= 400 for x in new)):
        steps = [_clean(re.sub(r"^\s*\d{1,2}[.)]\s*", "", x)) for x in new]
    return name, steps


_COOK_RE = re.compile(r"recept|surovin|krok|postup|varen|varí|vari\b|pečen|pečie|piec|rúr|rur|panvic|hrnc|hrniec|"
                      r"misk|soľ|sol\b|cukor|cukr|korenie|minút|minut|stup|teplot|nahrad|náhrad|namiesto|cesto|"
                      r"omáčk|omack|vrie|mäkk|makk|nemám|nemam|chýba|chyba|koľko|kolko|ako\s+dlho|hotov|"
                      r"pripáli|pripali|zhorel|riedk|husté|huste|dochut|ochut", re.I)


_OFFTOPIC_RE = re.compile(r"film|seriál|serial|kino|kín|zápas|zapas|futbal|hokej|počasie|pocasie|správy|spravy|"
                          r"politik|hudb|pesnič|pesnic|internet|webe|zisti|over\b|avenger", re.I)


def relevant(question: str, guide: Guide, on_topic: bool = False) -> bool:
    """Týka sa otázka receptu? (inak je to odbočka – film, počasie… – a recept modelu nepletie odpoveď).
    on_topic: predošlá výmena bola o recepte – krátka doplňujúca otázka („krystálový alebo práškový?“) patrí k nemu."""
    if _COOK_RE.search(question):
        return True
    if on_topic and len(question.split()) <= 8 and not _OFFTOPIC_RE.search(question):
        return True
    words = _stems(" ".join([guide.title, *guide.items, *guide.steps]))
    return bool(words & _stems(question))


def topic_messages(guide: Guide, question: str, last: tuple[str, str] | None) -> list[dict[str, str]]:
    """Zadanie pre model: o čom je otázka (predmet), patrí k rozrobenému receptu? + samostatné znenie otázky."""
    step = (guide.steps[guide.i] if 0 <= guide.i < len(guide.steps) else
            (guide.items[guide.item_k] if guide.item_k is not None else "suroviny"))
    sys_msg = (
        "Používateľ popri rozhovore robí podľa receptu/návodu. Urči, o čom je jeho nová otázka. Odpovedz LEN "
        'jedným JSON objektom {"predmet": "…", "k_receptu": true/false, "otazka": "…"}.\n'
        "predmet: o čom sa pýta (1–3 slová), pri krátkej doplňujúcej otázke ho vezmi z predošlej výmeny "
        "(„krystalový alebo práškový?“ po otázke na cukor -> „cukor“).\n"
        "k_receptu: true, ak sa predmet vyskytuje v recepte/návode alebo súvisí s aktuálnym krokom; false, ak je "
        "to iná téma (film, šport, zváranie, práca…), aj keď tam náhodou padne podobné slovo.\n"
        "otazka: otázka prepísaná tak, aby sa dala pochopiť aj bez predošlej výmeny (napr. „Má byť cukor do "
        "majonézového šalátu kryštálový alebo práškový?“).\n\n"
        f"Recept/návod „{guide.title}“. Suroviny: {'; '.join(guide.items)[:600]}\n"
        f"Kroky: {' | '.join(guide.steps)[:1200]}\nAktuálny krok: {step}"
    )
    user = (f"Predošlá otázka: {last[0][:200]}\nPredošlá odpoveď: {last[1][:200]}\n" if last else "") + \
        f"Nová otázka: {question}"
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def parse_topic(text: str) -> tuple[bool | None, str, str]:
    """JSON od modelu -> (k receptu? / None = nevedno, predmet, samostatná otázka)."""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        j = json.loads(m.group(0)) if m else {}
    except ValueError:
        j = {}
    k = j.get("k_receptu")
    on = k if isinstance(k, bool) else None
    subj = j.get("predmet") if isinstance(j.get("predmet"), str) else ""
    q = j.get("otazka") if isinstance(j.get("otazka"), str) else ""
    return on, " ".join(subj.split())[:60], " ".join(q.split())[:300]


def meaning_note(subject: str, standalone: str) -> str:
    if not standalone:
        return ""
    return f"[Pokyn: otázka znamená: „{standalone}“" + (f" (predmet: {subject})" if subject else "") + \
        ". Odpovedz na toto znenie, vecne a podľa overených znalostí, nevymýšľaj.]"


def side_note(guide: Guide) -> str:
    return (f"[Návod: používateľ popri rozhovore varí/robí „{guide.title}“, recept teraz počká. Normálne sa "
            "rozprávaj o tom, na čo sa pýta, recept ani kroky nespomínaj, neodmietaj inú tému. K receptu sa vráti "
            "sám (povie hotovo alebo vráťme sa k receptu).]")


def context(guide: Guide, last: tuple[str, str] | None = None) -> str:
    """Celý postup s označeným aktuálnym krokom – model odpovie aj na „čo ešte tam bolo?“."""
    lines = []
    if guide.items:
        lines.append("Suroviny/pomôcky: " + "; ".join(guide.items))
    for n, st in enumerate(guide.steps):
        mark = "  <- TERAZ" if n == guide.i else ""
        lines.append(f"{n + 1}. {st}{mark}")
    if guide.notes:
        lines.append("Zmeny surovín: " + "; ".join(guide.notes))
    if guide.item_k is not None:
        lines.append(f"Práve sa prechádzajú suroviny po jednej, hlava sa spýtala na: {guide.items[guide.item_k]}")
    if last:
        lines.append(f"Predošlá otázka používateľa: „{last[0][:200]}“ – tvoja odpoveď: „{last[1][:200]}“. "
                     "Krátka doplňujúca otázka nadväzuje na ňu (napr. „krystálový alebo práškový?“ po otázke na "
                     "cukor znamená druh cukru).")
    where = "ešte len chystá suroviny" if guide.i < 0 else f"je pri kroku {guide.i + 1} z {len(guide.steps)}"
    return (f"[Návod: používateľ varí/robí podľa tvojho postupu a {where}. Celý postup:\n" + "\n".join(lines) +
            "\nKrátka otázka („krystálový alebo práškový?“, „koľko?“) sa týka aktuálneho kroku – odpovedz vecne podľa receptu a tradičnej kuchyne, nevymýšľaj. Ak sa otázka tohto postupu netýka (aj keď chce iný recept), blok ignoruj, odpovedz normálne a o tomto recepte nehovor. Inak odpovedz krátko (1–3 vety) podľa tohto postupu (aj čím niečo nahradiť). Keď vymenúva, čo už má, povedz, "
            "čo z toho zoznamu ešte chýba. Nikdy sám neohlasuj ďalšiu surovinu ani krok (žiadne „Ďalej: …“, „Krok …“) – to robí program. Keď niečo nemá, poraď, čím to nahradiť – "
            "a ak má len niečo nie celkom vhodné, povedz, či sa to dá použiť a ako to zmení výsledok (nezamietaj). Ďalší krok mu povieš, keď povie „hotovo“ alebo „čo ďalej“.]")


# „prečítaj mi suroviny / recept / postup / to“ – dlhá odpoveď je len na obrazovke, nahlas na požiadanie
READ_RE = re.compile(_W + r"(prečítaj|precitaj|čítaj|citaj|povedz\s+(?:mi\s+)?(?:to\s+)?nahlas|predčítaj|predcitaj)", re.I)
_READ_ITEMS = re.compile(r"surovin|ingredienc|pomôck|pomock|čo\s+treba|co\s+treba|nákup|nakup", re.I)
_READ_STEPS = re.compile(r"postup|krok|recept|návod|navod", re.I)


def read_request(question: str) -> str | None:
    """None = nie je to žiadosť o čítanie; inak 'items' / 'steps' / 'all'."""
    q = question.strip()
    if len(q) > 80 or not READ_RE.search(q):
        return None
    if _READ_ITEMS.search(q):
        return "items"
    if _READ_STEPS.search(q):
        return "steps"
    return "all"


def read_text(history: list[dict[str, Any]], what: str) -> tuple[str, str] | None:
    """(krátky popis na obrazovku, text na čítanie) z poslednej dlhej odpovede, alebo None."""
    from .chat import is_written, speakable
    for m in reversed(history):
        if m["role"] != "assistant" or m.get("model") == "navigácia" or not is_written(m["text"]):
            continue
        items, steps = parse_steps(m["text"])
        if what == "items" and items:
            return "Čítam suroviny.", "Suroviny: " + ", ".join(items) + "."
        if what == "steps" and steps:
            return (f"Čítam postup ({len(steps)} krokov).",
                    " ".join(f"Krok {n + 1}: {s}" for n, s in enumerate(steps)))
        if what in ("items", "steps"):
            return None
        text = re.sub(r"```\w*\n?", "", m["text"])
        return "Čítam odpoveď.", speakable(text.replace("\n", ". ").replace(":. ", ": ").replace("..", "."))
    return None


SPOKEN_HINT = ("Postup máš na obrazovke. Keď chceš, povedz naviguj ma a prevediem ťa ním krok po kroku.")

"""Zdroje informácií pre chat cez MCP (Model Context Protocol).

Každý zdroj je MCP server – vlastný proces cez stdio (hlava_admin/mcp_servers, command + args v REGISTRY)
alebo cudzí server v sieti cez Streamable HTTP (url v REGISTRY, napr. rodinný dashboard na NAS).

Postup pri otázke v chate:
1. `candidates()` – rýchly predvýber podľa kľúčových slov zdroja (bez modelu, aby bežné otázky nečakali).
2. `plan()` – krátka otázka jazykovému modelu: ktorý nástroj a s akými argumentmi (JSON). Model nemusí
   podporovať natívne volanie nástrojov (Gemma ho nemá), stačí mu text.
3. `Hub.call()` – zavolá nástroj MCP servera; výsledok ide k otázke ako blok [Údaje …].
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from datetime import date, datetime, timedelta
from typing import Any, Callable

log = logging.getLogger("hlava.tools")

CALL_TIMEOUT = 25          # s – nástroj (sieť) aj so spustením servera
LIST_TIMEOUT = 20

APP_ROOT = Path(__file__).resolve().parents[2]   # adresár s balíkom hlava_admin (cwd pre servery)
_W = r"(?<![\wáäčďéíĺľňóôŕšťúýž])"   # začiatok slova (aj s diakritikou)


@dataclass
class Source:
    id: str
    name: str                       # pre Nastavenia
    about: str                      # čo vie (Nastavenia, zadanie routera)
    hint: re.Pattern                # predvýber otázok
    command: str = sys.executable
    args: list[str] = field(default_factory=list)
    label: str = "🔧"               # ikona v chate pri volaní
    url: str | None = None          # MCP server v sieti (Streamable HTTP) namiesto procesu
    only: tuple[str, ...] = ()      # ponúknuť modelu len tieto nástroje (prázdne = všetky)
    note: str = ""                  # pokyn k údajom pre odpoveď
    names_tool: str | None = None   # nástroj s JSON {"children": [{"name": …}]} – mená pre predvýber
    names: list[str] = field(default_factory=list)   # naučené mená (deti) z names_tool – ako ich pozná dashboard
    aliases: dict[str, list[str]] = field(default_factory=dict)   # meno -> ďalšie tvary (celé meno z EduPage)
    focus: Callable[[datetime, str], str] | None = None   # pokyn podľa času a otázky (čo je teraz podstatné)


REGISTRY: dict[str, Source] = {
    "pocasie": Source(
        id="pocasie",
        name="Počasie (Open-Meteo)",
        about="aktuálne počasie a predpoveď na 16 dní pre ľubovoľné miesto na svete",
        hint=re.compile(
            _W + r"(počas|pocas|predpove|teplot|stup[ňn]|prš|prs[íi]|pršať|dážd|dazd|dažď|sneh|sneži|snez|mrz|"
            r"mráz|mraz|zima\b|zime\b|teplo|horúc|horuc|slnk|slneč|slnec|oblač|oblac|zamrač|vietor|vietr|veter|"
            r"búrk|burk|dáždnik|dazdnik|bunda|bundu|hmla|hmlu|vlhk|obliect|obliec|oblečiem|oblecie)", re.I),
        args=["-m", "hlava_admin.mcp_servers.pocasie"],
        label="🌤",
    ),
    "rodina": Source(
        id="rodina",
        name="Rodinný prehľad (NAS)",
        about="dnešný prehľad rodiny z dashboardu na NAS: škola detí (absencie, úlohy na dobehnutie, známky, DÚ, "
              "oznamy, rozvrh, krúžky a družina na najbližší školský deň), rodinný kalendár na 3 dni a počasie; "
              "akákoľvek otázka o deťoch a škole",
        hint=re.compile(
            _W + r"(škol|skol|úloh|uloh|domáci|domaci|domácu|domacu|dú\b|známk|znamk|písomk|pisomk|previerk|"
            r"rozvrh|krúž|kruz|družin|druzin|kalendár|kalendar|udalost|oznam|chýbal|chybal|absenc|ospravedl|dobehn|edupage|"
            r"rodin|det[ií]\b|deťom|detom|dcér|dcer|syn|prehľad|prehlad|zhr[ňn]|sumariz|čo je (dnes )?nové|"
            r"co je (dnes )?nove|čo nové|co nove)", re.I),
        url=os.environ.get("HLAVA_RODINA_MCP", "http://192.168.0.35:8081/mcp"),
        only=("get_today_summary",),
        note=("Prehľad je pre rodiča. Odpovedz hovorenou rečou, stručne (najviac 5 viet), bez zoznamov a "
              "nadpisov, a nič nepridávaj, čo v údajoch nie je. Na konkrétnu otázku (napr. či má úlohy) odpovedz "
              "len k nej – oznamy školy, kalendár ani počasie vtedy nespomínaj. Na stav v škole: či dnes chýbal, "
              "známky, čo treba dobehnúť alebo odovzdať a do kedy. Na celý deň (prehľad, zhrnutie, aktivity) "
              "vyber podľa času otázky – pokyn nižšie. Rodinný kalendár je spoločný – "
              "udalosti nepriraďuj dieťaťu. Triedu dieťaťa nespomínaj. Známky hovor slovom a bez bodov "
              "(Martin dostal jednotku z matematiky). Keď sa pýta na podrobnosti, ktoré v údajoch nie sú "
              "(napr. aký krúžok), povedz, čo tam je (odkiaľ a kedy), a že viac v údajoch nie je. Rovnaký oznam pri viacerých deťoch spomeň raz. Dátumy hovor slovami "
              "(v pondelok 14. decembra)."),
        names_tool="get_today_data",
        focus=lambda now, q: family_focus(now, q),
        label="👪",
    ),
}


# ---------- spojenia na MCP servery ----------
class _Conn:
    """Jedno trvalé spojenie: server sa spustí pri prvom použití a beží, kým web beží."""

    def __init__(self, src: Source):
        self.src = src
        self.client = None
        self.tools: list[dict[str, Any]] = []
        self._ready: asyncio.Future | None = None
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def _run(self) -> None:
        from mcp import Client, StdioServerParameters

        params = self.src.url or StdioServerParameters(command=self.src.command, args=self.src.args,
                                                       cwd=str(APP_ROOT))
        try:
            async with Client(params) as c:
                tl = await c.list_tools()
                self.tools = [{"name": t.name, "description": t.description or "", "schema": t.input_schema}
                              for t in tl.tools if not self.src.only or t.name in self.src.only]
                if self.src.names_tool:
                    await self._learn_names(c)
                self.client = c
                log.info("MCP %s pripojený, nástroje: %s", self.src.id, [t["name"] for t in self.tools])
                if not self._ready.done():
                    self._ready.set_result(True)
                await self._stop.wait()
        except Exception as e:  # noqa: BLE001
            log.warning("MCP %s: %s: %s", self.src.id, type(e).__name__, e)
            if not self._ready.done():
                self._ready.set_exception(ToolError(f"zdroj {self.src.name} sa nespustil"))
        finally:
            self.client = None

    async def _learn_names(self, c: Any) -> None:
        """Mená detí z dashboardu – aby „čo má Martin na zajtra?“ prešlo predvýberom aj bez slova škola."""
        try:
            r = await asyncio.wait_for(c.call_tool(self.src.names_tool, {}), CALL_TIMEOUT)
            text = "".join(getattr(b, "text", "") for b in r.content)
            kids = [ch for ch in json.loads(text).get("children", []) if ch.get("name")]
            self.src.names = [ch["name"] for ch in kids]
            # prezývka (Maťko) aj krstné meno z EduPage (Martin Spevák -> Martin)
            self.src.aliases = {ch["name"]: [ch["name"]] + [ch["full_name"].split()[0]] * bool(ch.get("full_name"))
                                for ch in kids}
        except Exception as e:  # noqa: BLE001 – mená sú len pomôcka
            log.info("MCP %s: mená sa nenačítali: %s", self.src.id, e)

    async def ensure(self) -> None:
        if self.client is not None and self._task and not self._task.done():
            return
        if self._task is None or self._task.done():
            self._ready = asyncio.get_running_loop().create_future()
            self._stop = asyncio.Event()
            self._task = asyncio.create_task(self._run())
        await asyncio.wait_for(asyncio.shield(self._ready), LIST_TIMEOUT)

    async def call(self, name: str, args: dict[str, Any]) -> str:
        await self.ensure()
        try:
            r = await asyncio.wait_for(self.client.call_tool(name, args), CALL_TIMEOUT)
        except Exception as e:  # noqa: BLE001 – spojenie mohlo spadnúť, nabudúce sa spustí znova
            await self.close()
            raise ToolError(f"{self.src.name}: {type(e).__name__}") from None
        text = "\n".join(getattr(b, "text", "") for b in r.content if getattr(b, "text", "")).strip()
        if r.is_error:
            raise ToolError(text or f"{self.src.name}: chyba nástroja")
        return text

    async def close(self) -> None:
        self._stop.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, 5)
            except (asyncio.TimeoutError, Exception):  # noqa: BLE001
                self._task.cancel()
        self._task, self.client = None, None


class ToolError(RuntimeError):
    pass


class Hub:
    def __init__(self) -> None:
        self.conns: dict[str, _Conn] = {}

    def conn(self, sid: str) -> _Conn:
        if sid not in self.conns:
            self.conns[sid] = _Conn(REGISTRY[sid])
        return self.conns[sid]

    async def tools(self, sid: str) -> list[dict[str, Any]]:
        c = self.conn(sid)
        await c.ensure()
        return c.tools

    async def call(self, sid: str, name: str, args: dict[str, Any]) -> str:
        return await self.conn(sid).call(name, args)

    async def start(self, enabled: dict[str, bool]) -> None:
        """Spustí zapnuté zdroje hneď pri štarte webu (po reštarte Pi bežia bez čakania na prvú otázku).
        Chyba zdroja web nezhodí – skúsi sa znova pri prvej otázke."""
        for sid in REGISTRY:
            if enabled.get(sid, True):
                try:
                    await self.tools(sid)
                except Exception as e:  # noqa: BLE001
                    log.warning("zdroj %s sa pri štarte nespustil: %s", sid, e)

    async def close(self) -> None:
        for c in self.conns.values():
            await c.close()


# ---------- výber zdroja a argumentov ----------
_FOLLOW = re.compile(_W + r"(a\s|a čo|a co|ešte|este|tam|potom|zajtra|pozajtra|víkend|vikend|"
                     r"pondel|utor|stred|štvrt|stvrt|piat|sobot|nedeľ|nedel)", re.I)


def candidates(question: str, history: list[dict[str, Any]], enabled: dict[str, bool]) -> list[str]:
    """Zdroje, ktoré otázka asi potrebuje. Doplňujúca otázka („a zajtra?“, „a v Paríži?“) dedí zdroj
    z predošlej otázky."""
    out = [sid for sid, s in REGISTRY.items() if enabled.get(sid, True) and _hit(s, question)]
    if out or len(question) > 80:
        return out
    prev = next((m["text"] for m in reversed(history) if m["role"] == "user"), "")
    if prev and _FOLLOW.search(question):
        out = [sid for sid, s in REGISTRY.items() if enabled.get(sid, True) and _hit(s, prev)]
    return out


def _hit(src: Source, text: str) -> bool:
    if src.hint.search(text):
        return True
    words = {w[:4] for w in re.findall(r"\w+", _fold(text).lower()) if len(w) >= 4}
    return any(_fold(a).lower()[:4] in words for n in src.names for a in src.aliases.get(n, [n]) if len(a) >= 4)


def match_name(value: Any, names: list[str], aliases: dict[str, list[str]] | None = None) -> str | None:
    """Meno z otázky (aj skloňované / domácke: Martinovi, Katky, Matko) -> meno z dashboardu, inak None.
    aliases: meno -> ďalšie tvary (Maťko -> [Maťko, Martin])."""
    v = _fold(str(value or "")).strip().lower()
    if len(v) < 2:
        return None
    for k in (3, 2):   # Katky -> Kat(arína); Matko -> Ma(ťko/rtin), keď je jediné dieťa na „Ma“
        hits = {n for n in names for a in (aliases or {}).get(n, [n]) if _fold(a).lower()[:k] == v[:k]}
        if len(hits) == 1:
            return hits.pop()
    return None


DAYS = ("pondelok", "utorok", "streda", "stvrtok", "piatok", "sobota", "nedela")
# Čo smie model povedať v „kedy“ – dátumy z toho počíta kód (malý model sa v kalendári mýli).
WHEN = ("dnes", "zajtra", "pozajtra", "vikend", "tento_tyzden", "buduci_tyzden", "najblizsie_dni") + DAYS


def _fold(s: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def resolve_when(when: Any, today: date) -> tuple[date, date] | None:
    """„kedy“ od modelu -> (od, do); None = dnes / neznáme (nástroj dá aktuálny stav)."""
    if not isinstance(when, str) or not when.strip():
        return None
    w = _fold(when.strip().lower()).replace(" ", "_").replace("-", "_")
    iso = re.findall(r"\d{4}_\d{2}_\d{2}", w)
    if iso:
        ds = [date.fromisoformat(x.replace("_", "-")) for x in iso[:2]]
        return ds[0], ds[-1]
    if w in ("dnes", "teraz"):
        return None
    if w in ("zajtra", "pozajtra"):
        d = today + timedelta(days=1 if w == "zajtra" else 2)
        return d, d
    if w.startswith("vikend") or w.endswith("vikend"):
        if today.weekday() == 6:
            return today, today
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
        return sat, sat + timedelta(days=1)
    if w == "tento_tyzden":
        return today, today + timedelta(days=6 - today.weekday())
    if w.startswith("buduc") and "tyzd" in w:
        mon = today + timedelta(days=7 - today.weekday())
        return mon, mon + timedelta(days=6)
    if w == "najblizsie_dni":
        return today, today + timedelta(days=6)
    for i, name in enumerate(DAYS):
        if w.startswith(name[:4]):
            d = today + timedelta(days=(i - today.weekday()) % 7)
            return d, d
    return None


_WHEN_TEXT = [   # (vzor v otázke, kedy) – v poradí; prvá zhoda vyhráva
    (r"budúc\w* týž|buduc\w* tyz|na budúci týždeň|budúci týždeň", "buduci_tyzden"),
    (r"tento týž|tento tyz|tohto týž|do konca týž", "tento_tyzden"),
    (r"víkend|vikend", "vikend"),
    (r"pozajtra", "pozajtra"),
    (r"zajtra", "zajtra"),
    (r"najbližš\w* dn|najblizs\w* dn|na týždeň|na tyzden|celý týždeň", "najblizsie_dni"),
    (r"pondel", "pondelok"), (r"utor", "utorok"), (r"\bv? ?stred[uay]\b", "streda"),
    (r"štvrt|stvrt", "stvrtok"), (r"piat[ok]", "piatok"), (r"sobot", "sobota"), (r"nedeľ|nedel", "nedela"),
    (r"\bdnes|\bteraz|\bpráve\b", "dnes"),
]


def when_from_text(question: str) -> str | None:
    """Jednoznačné určenie dňa priamo z otázky (spoľahlivejšie ako model)."""
    q = question.lower()
    for pat, w in _WHEN_TEXT:
        if re.search(pat, q):
            return w
    return None


def _dated(t: dict[str, Any]) -> bool:
    props = t["schema"].get("properties", {})
    return "od" in props and "do" in props


def plan_messages(question: str, history: list[dict[str, Any]], tools: list[tuple[str, dict[str, Any]]],
                  home: str, now: datetime | None = None) -> list[dict[str, str]]:
    """Zadanie pre model: vyber nástroj a argumenty. tools = [(id_zdroja, nástroj)].
    Nástroje s argumentmi od/do (dátumy) dostanú namiesto nich „kedy“ – dátumy dopočíta resolve_when."""
    now = now or datetime.now()
    rows, kids = [], []
    for sid, t in tools:
        if "child" in t["schema"].get("properties", {}) and REGISTRY.get(sid) and REGISTRY[sid].names:
            al = REGISTRY[sid].aliases
            kids = [n + (f" ({', '.join(a for a in al.get(n, []) if a != n)})" if len(al.get(n, [])) > 1 else "")
                    for n in REGISTRY[sid].names]
        props = {k: v for k, v in t["schema"].get("properties", {}).items()
                 if not (_dated(t) and k in ("od", "do"))}
        args = ", ".join(sorted(props)) + (", kedy" if _dated(t) else "")
        about = f" Zdroj vie: {REGISTRY[sid].about}." if sid in REGISTRY else ""
        rows.append(f"- {sid}.{t['name']}: {' '.join(t['description'].split()[:30])}{about} (argumenty: {args})")
    prev = [m for m in history if m["role"] == "user"][-1:]
    sys_msg = (
        "Vyberáš nástroj na zistenie údajov. Odpovedz LEN jedným JSON objektom, bez vysvetlenia:\n"
        '{"nastroj": "zdroj.nazov", "argumenty": {"miesto": "…", "kedy": "…"}}  alebo  {"nastroj": null}\n\n'
        "Nástroje:\n" + "\n".join(rows) + "\n\n"
        f"Pravidlá:\n- Nástroj použi len vtedy, keď sa otázka naozaj pýta na tieto údaje (napr. „je mi zima“ nie je "
        f"otázka na počasie -> null).\n- Keď otázka nespomína miesto, použi „{home}“. Miesto píš v 1. páde "
        "(v Paríži -> Paríž, v Londýne -> Londýn, vo Viedni -> Viedeň).\n"
        "- kedy je jedno z: " + ", ".join(WHEN) + " (dnes = aj „teraz“ alebo bez určenia dňa; vikend = „cez "
        "víkend“; pondelok…nedela = najbližší taký deň).\n"
        "- Doplňujúca otázka (napr. „a zajtra?“, „a vo Viedni?“) preberá ostatné údaje z predošlej otázky.\n"
        + (f"- child: len keď sa otázka pýta na jedno dieťa; deti sú: {', '.join(kids)} (aj domácke mená, napr. "
           "Matko, Katka – napíš meno, ako ho otázka povie). Inak child vynechaj.\n"
           if kids else "") +
        f"Dnes je {DAYS[now.weekday()]}."
    )
    user = (f"Predošlá otázka: {prev[0]['text']}\n" if prev else "") + f"Otázka: {question}"
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": user}]


def parse_plan(text: str, tools: list[tuple[str, dict[str, Any]]],
               today: date | None = None, question: str = "") -> tuple[str, str, dict[str, Any]] | None:
    """JSON od modelu -> (id_zdroja, nástroj, argumenty) alebo None. „kedy“ sa prevedie na od/do;
    keď otázka deň jasne hovorí („cez víkend“, „zajtra“), platí ten z otázky."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        j = json.loads(m.group(0))
    except ValueError:
        return None
    name = j.get("nastroj") or j.get("tool")
    if not name or not isinstance(name, str):
        return None
    args = j.get("argumenty") or j.get("arguments") or {}
    if not isinstance(args, dict):
        return None
    for sid, t in tools:
        if name in (f"{sid}.{t['name']}", t["name"]):
            allowed = set(t["schema"].get("properties", {}))
            out = {k: v for k, v in args.items() if k in allowed and v not in (None, "")}
            if "child" in out and REGISTRY.get(sid) and REGISTRY[sid].names:
                if not (kid := match_name(out["child"], REGISTRY[sid].names, REGISTRY[sid].aliases)):
                    out.pop("child")   # neznáme meno -> celý prehľad (dashboard by vrátil prázdno)
                else:
                    out["child"] = kid
            if _dated(t):
                out.pop("od", None), out.pop("do", None)
                when = when_from_text(question) or args.get("kedy") or j.get("kedy")
                rng = resolve_when(when, today or date.today())
                if rng:
                    out["od"], out["do"] = rng[0].isoformat(), rng[1].isoformat()
            return sid, t["name"], out
    return None


_DAY_NAME = ("pondelok", "utorok", "streda", "štvrtok", "piatok", "sobota", "nedeľa")
_DAY_ACC = ("v pondelok", "v utorok", "v stredu", "vo štvrtok", "v piatok", "v sobotu", "v nedeľu")
# konkrétna otázka (úlohy, známky, rozvrh…) – odpovedá sa len na ňu, prehľad podľa času sa nepridáva
_SPECIFIC = re.compile(_W + r"(úloh|uloh|domác|domac|dú\b|známk|znamk|písomk|pisomk|previerk|rozvrh|hodin|"
                       r"chýbal|chybal|absenc|oznam|správ|sprav|kalendár|kalendar|počas|pocas|priniesť|priniest|"
                       r"krúž|kruz|družin|druzin)", re.I)


def next_workday(now: datetime) -> str:
    """„zajtra“ alebo „v pondelok“ – najbližší pracovný deň po dnešku (sviatky nerieši)."""
    d = now.date() + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return "zajtra" if d == now.date() + timedelta(days=1) else _DAY_ACC[d.weekday()]


def family_focus(now: datetime, question: str = "") -> str:
    """Čo rodiča zaujíma podľa času otázky: ráno dnešok (počasie, kalendár, čo priniesť), poobede a večer
    známky, úlohy a najbližší pracovný deň. Na konkrétnu otázku len odpoveď na ňu."""
    if question and _SPECIFIC.search(question):
        return ("Je to konkrétna otázka: odpovedz len na ňu. Počasie, oznamy, kalendár ani rozvrh nepridávaj, "
                "keď sa na ne nepýta.")
    when = f"{_DAY_NAME[now.weekday()]} {now.hour}:{now.minute:02d}"
    if 4 <= now.hour < 12:
        return (f"Teraz je {when}, ráno. Povedz: aké bude dnes počasie (a čo si obliecť), čo je dnes v kalendári (keď dnes nič, "
                "povedz najbližšiu udalosť aj s dňom), či deti majú dnes niečo priniesť alebo odovzdať a oznamy zo školy na dnes. Úlohy a známky len "
                "s termínom dnes alebo zajtra.")
    nxt = next_workday(now)
    part = "poobede" if 12 <= now.hour < 17 else "večer"
    return (f"Teraz je {when}, {part}. Dnešné počasie nespomínaj; zo školských oznamov len tie o budúcich dňoch "
            f"(voľno, prázdniny). Povedz: nové známky, úlohy s najbližším termínom, čo treba pripraviť alebo "
            f"priniesť do školy {nxt}, čo deti čaká {nxt} (rozvrh v údajoch je na najbližší školský deň; "
            f"poobedné aktivity ako krúžok) a nadchádzajúce udalosti z kalendára. Každú vec priraď len dieťaťu, "
            f"pod ktorým je v údajoch.")


_GRADE_WORD = {"1": "jednotka", "2": "dvojka", "3": "trojka", "4": "štvorka", "5": "päťka"}
_GRADE_LINE = re.compile(r"^(\s*-\s*\*\*[^*]+\*\*:)\s*(?:\S*\s*→\s*)?([1-5])\s*([+\-−]?)\s*(.*)$")


def family_text(text: str) -> str:
    """Úprava prehľadu pre hovorenú odpoveď: bez triedy (5.B) – rodič ju pozná; známky slovom
    („9/9 → 1“ -> „jednotka“), aby model nepovedal „bola známka 9 z 9, čo je 1“."""
    text = re.sub(r"^(##\s.+?)\s*\(\d+\.\s?[A-ZÁ-Ž]\)\s*$", r"\1", text, flags=re.M)
    text = re.sub(r"^(##\s.+?),\s*\d+\.\s?[A-ZÁ-Ž]\)\s*$", r"\1)", text, flags=re.M)
    out, grades = [], False
    for line in text.splitlines():
        if line.startswith("#"):
            grades = "známk" in line.lower()
        elif grades and (m := _GRADE_LINE.match(line)):
            sign = {"+": " s plusom", "-": " s mínusom", "−": " s mínusom"}.get(m.group(3), "")
            line = f"{m.group(1)} {_GRADE_WORD[m.group(2)]}{sign}" + (f" ({m.group(4).strip('() ')})" if m.group(4) else "")
        out.append(line)
    return "\n".join(out)


# téma konkrétnej otázky -> časti prehľadu (podľa nadpisu „### …“ alebo začiatku riadku), ktoré model dostane
_TOPICS: list[tuple[re.Pattern, tuple[str, ...]]] = [
    (re.compile(_W + r"(známk|znamk|písomk|pisomk|previerk)", re.I), ("známky",)),
    (re.compile(_W + r"(úloh|uloh|domác|domac|dú\b|dobehn|odovzd|priniesť|priniest)", re.I),
     ("úlohy", "dobehnutie")),
    (re.compile(_W + r"(rozvrh|hodin|krúž|kruz|družin|druzin)", re.I), ("rozvrh",)),
    (re.compile(_W + r"(chýbal|chybal|absenc|ospravedl)", re.I), ("**dnes chýbal", "absencie", "dobehnutie")),
    (re.compile(_W + r"(oznam|správ|sprav)", re.I), ("správy",)),
]
_CAL_RE = re.compile(_W + r"(kalendár|kalendar|udalost|plán|plan|aktivit|prehľad|prehlad|zhr[ňn]|sumariz)", re.I)
_WEATHER_RE = re.compile(_W + r"(počas|pocas|obliec|teplot|prší|prsi)", re.I)


def family_filter(text: str, question: str) -> str:
    """Pri konkrétnej otázke (známky, úlohy, rozvrh…) nechá z prehľadu len príslušné časti – model potom
    nemá odkiaľ pridávať, čo nepotrebuješ. Všeobecná otázka dostane všetko."""
    keys = [k for rx, ks in _TOPICS if rx.search(question) for k in ks]
    if not keys:
        return text
    want_cal, want_weather = bool(_CAL_RE.search(question)), bool(_WEATHER_RE.search(question))
    out: list[str] = []
    keep = True
    for line in text.splitlines():
        low = line.lower()
        if line.startswith("# "):
            keep = True
        elif line.startswith("## "):
            keep = want_cal if "kalendár" in low else True
        elif line.startswith("### "):
            keep = any(k in low for k in keys)
        elif line.startswith("**"):   # samostatný riadok (počasie, „Dnes chýbal…“)
            if low.startswith("**počasie"):
                if want_weather:
                    out.append(line)
                continue
            if any(low.startswith(k) for k in keys if k.startswith("**")):
                out.append(line)
            continue
        if keep:
            out.append(line)
    return "\n".join(out)


def context_block(src: Source, text: str, now: datetime | None = None, question: str = "") -> str:
    if src.id == "rodina":
        text = family_filter(family_text(text), question)
        text = text.replace("## Rodinný kalendár", "## Spoločný rodinný kalendár (udalosti celej rodiny, "
                                                   "nie konkrétneho dieťaťa)")
    focus = src.focus(now or datetime.now(), question) if src.focus else ""
    note = "\n".join(x for x in (src.note, focus) if x)
    note = f"\n{note}" if note else ""
    return f"[Údaje – {src.name}, aktuálne; odpovedz z nich:{note}\n{text}\n]"


def error_block(src: Source, err: str) -> str:
    return f"[Údaje – {src.name}: nepodarilo sa ich zistiť ({err}). Povedz to jednou vetou, nič si nevymýšľaj.]"

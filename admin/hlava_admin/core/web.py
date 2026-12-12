"""Čítanie stránok z internetu pre chat (len keď je v nastaveniach povolený internet).

Bezpečnosť: len http/https, len verejné adresy (žiadna domáca sieť, localhost ani Pi samotné –
kontroluje sa každé presmerovanie), časový limit, obmedzená veľkosť. Text stránky je pre model len podklad.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

URL_RE = re.compile(r"https?://[^\s<>\"'«»“”]+", re.I)
MAX_BYTES = 3_000_000
MAX_CHARS = 8000            # ~2–3 tisíc tokenov – zmestí sa do kontextu 8192
MAX_REDIRECTS = 4
TIMEOUT = 12.0
CACHE_S = 600
UA = "hlava-admin/1.0 (domaci robot-asistent, osobne nekomercne pouzitie)"   # poctivo, nie ako prehliadač
_cache: dict[str, tuple[float, dict]] = {}


class WebError(Exception):
    pass


def find_url(text: str) -> str | None:
    m = URL_RE.search(text or "")
    return m.group(0).rstrip(".,;:!?)]}") if m else None


def _public_host(host: str) -> None:
    """Povoľ len adresy, ktoré sú verejné (inak by sa cez chat dalo čítať zariadenia v LAN)."""
    if not host:
        raise WebError("chýba adresa servera")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise WebError(f"server {host} neexistuje") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise WebError("adresy v domácej sieti sa nečítajú")


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg", "button",
            "figure", "iframe", "template"}
    BLOCK = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "pre", "br", "div", "section", "article", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title, self.in_title, self.skip = "", False, 0
        self.parts: list[str] = []          # (všetko)
        self.article: list[str] = []        # len vnútri <article>/<main>
        self.in_article = 0
        self.para: list[str] = []
        self.keep = 0                       # nadpisy, položky zoznamov (suroviny) – aj krátke

    KEEP = {"h1", "h2", "h3", "h4", "li", "td", "th"}

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag in ("article", "main"):
            self.in_article += 1
        if tag in self.BLOCK:
            self._flush()
        if tag in self.KEEP:
            self.keep += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self.in_title = False
        elif tag in ("article", "main") and self.in_article:
            self._flush()
            self.in_article -= 1
        if tag in self.BLOCK or tag in self.KEEP:
            self._flush()
        if tag in self.KEEP and self.keep:
            self.keep -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.para.append(data)

    def _flush(self):
        t = " ".join("".join(self.para).split())
        self.para = []
        if len(t) >= 25 or (t and t[-1:] in ".!?:") or ((self.keep or t[:1] in "–-•*·" or t[:1].isdigit()) and len(t) >= 3):   # bez menu, tlačidiel
            self.parts.append(t)
            if self.in_article:
                self.article.append(t)


def html_to_text(html: str) -> tuple[str, str]:
    p = _Text()
    p.feed(html)
    p.close()
    p._flush()
    body = p.article if sum(map(len, p.article)) > 400 else p.parts
    seen, out = set(), []
    for t in body:                      # bez opakovaní (napr. perex 2×)
        if t not in seen:
            seen.add(t)
            out.append(t)
    return " ".join(p.title.split()), "\n\n".join(out)


async def fetch_page(url: str) -> dict:
    """{url, title, text, truncated}. Chyby ako WebError s textom pre používateľa."""
    now = time.time()
    hit = _cache.get(url)
    if hit and now - hit[0] < CACHE_S:
        return hit[1]
    cur = url
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False,
                                 headers={"User-Agent": UA, "Accept-Language": "sk,cs;q=0.8,en;q=0.5"}) as c:
        for _ in range(MAX_REDIRECTS + 1):
            u = urlparse(cur)
            if u.scheme not in ("http", "https"):
                raise WebError("podporujem len http/https odkazy")
            await asyncio.to_thread(_public_host, u.hostname or "")
            try:
                async with c.stream("GET", cur) as r:
                    if r.is_redirect and r.headers.get("location"):
                        cur = urljoin(cur, r.headers["location"])
                        continue
                    if r.status_code in (401, 403, 429):
                        raise WebError("stránka nepovoľuje automatické čítanie (ochrana proti robotom)")
                    if r.status_code >= 400:
                        raise WebError(f"stránka vrátila chybu {r.status_code}")
                    ctype = r.headers.get("content-type", "")
                    if not any(t in ctype for t in ("text/html", "text/plain", "xhtml")):
                        raise WebError(f"nie je to textová stránka ({ctype.split(';')[0] or 'neznámy typ'})")
                    data = b""
                    async for chunk in r.aiter_bytes():
                        data += chunk
                        if len(data) > MAX_BYTES:
                            break
                    enc = r.encoding or "utf-8"
            except httpx.TimeoutException:
                raise WebError("stránka neodpovedá (časový limit)") from None
            except httpx.HTTPError as e:
                raise WebError(f"stránku sa nepodarilo načítať ({type(e).__name__})") from None
            break
        else:
            raise WebError("priveľa presmerovaní")
    html = data.decode(enc, errors="replace")
    title, text = html_to_text(html) if "html" in ctype else ("", html)
    if len(text) < 80:
        raise WebError("na stránke som nenašla čitateľný text (možno ho načítava až JavaScript alebo je za "
                       "platenou bránou)")
    page = {"url": cur, "title": title, "text": text[:MAX_CHARS], "truncated": len(text) > MAX_CHARS}
    _cache[url] = (now, page)
    return page


# ---------- vyhľadávanie (DuckDuckGo HTML, bez kľúča) ----------
SEARCH_URL = "https://html.duckduckgo.com/html/"
ASKS_SEARCH = re.compile(r"n[aá]jd|vyhľad|vyhlad|pohľad|pohlad|googl|internet|na\s+webe|na\s+nete|zisti|"
                         r"\bonline\b|vygoogl", re.I)


class _Results(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self.field: str | None = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "a" and "result__a" in cls:
            href = a.get("href") or ""
            if "uddg=" in href:                       # presmerovanie DuckDuckGo -> cieľová adresa
                from urllib.parse import parse_qs, unquote
                href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
            self.items.append({"url": href, "title": "", "snippet": ""})
            self.field = "title"
        elif "result__snippet" in cls and self.items:
            self.field = "snippet"

    def handle_endtag(self, tag):
        if tag in ("a", "td", "div"):
            self.field = None

    def handle_data(self, data):
        if self.field and self.items:
            self.items[-1][self.field] += data


BRAVE_URL = "https://api.search.brave.com/res/v1/web/search"


async def search_brave(query: str, key: str, limit: int = 6) -> list[dict]:
    """Oficiálne Brave Search API (kľúč z secrets.env). [{url, title, snippet}]."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(BRAVE_URL, params={"q": query, "count": limit, "country": "SK", "search_lang": "sk",
                                               "safesearch": "moderate", "extra_snippets": "true"},
                            headers={"X-Subscription-Token": key, "Accept": "application/json", "User-Agent": UA})
    except httpx.HTTPError as e:
        raise WebError(f"vyhľadávanie zlyhalo ({type(e).__name__})") from None
    if r.status_code in (401, 403):
        raise WebError("kľúč k Brave Search nie je platný (Nastavenia → Internet)")
    if r.status_code == 429:
        raise WebError("vyčerpaný limit dotazov Brave Search")
    if r.status_code == 422 and "country" in r.text:          # niektoré plány nepoznajú SK – skús bez krajiny
        async with httpx.AsyncClient(timeout=TIMEOUT) as c:
            r = await c.get(BRAVE_URL, params={"q": query, "count": limit, "search_lang": "sk"},
                            headers={"X-Subscription-Token": key, "Accept": "application/json", "User-Agent": UA})
    if r.status_code >= 400:
        raise WebError(f"vyhľadávač vrátil chybu {r.status_code}")
    tag = re.compile(r"<[^>]+>")
    out = []
    for it in (r.json().get("web") or {}).get("results", [])[:limit]:
        snip = " ".join([it.get("description") or ""] + (it.get("extra_snippets") or [])[:2])
        out.append({"url": it.get("url", ""), "title": tag.sub("", it.get("title") or ""),
                    "snippet": " ".join(tag.sub("", snip).split())[:600]})
    return [x for x in out if x["url"].startswith(("http://", "https://"))]


OPENAI_URL = "https://api.openai.com/v1/responses"
_MD_LINK = re.compile(r"\s*\(\s*\[([^\]]*)\]\([^)]*\)\s*\)|\[([^\]]*)\]\(https?://[^)]*\)")


async def search_openai(query: str, key: str, model: str, city: str | None = None,
                        timeout: float = 90.0, verify: bool = False) -> dict:
    """Hľadanie cez OpenAI Responses API s nástrojom web_search (oficiálne API, platí sa podľa použitia).
    Posiela sa len dotaz, nie rozhovor. Vráti {"text": odpoveď, "sources": [{url, title}]}."""
    loc = {"type": "approximate", "country": "SK", **({"city": city} if city else {})}
    body = {"model": model, "tool_choice": "required",
            "tools": [{"type": "web_search", "search_context_size": "low", "user_location": loc}],
            **({"reasoning": {"effort": "low"}} if model.startswith(("gpt-5", "o")) else {}),
            "input": (f"Over na internete, či je pravdivé tvrdenie: {query}\nOdpovedz po slovensky: najprv áno, nie "
                      "alebo čiastočne, potom 2–4 vety s konkrétnymi faktami a dátumami." if verify else
                      "Vyhľadaj na internete aktuálne informácie a odpovedz po slovensky vecne, 3–6 viet, "
                      f"s konkrétnymi faktami a dátumami. Otázka: {query}")}
    try:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(OPENAI_URL, json=body, headers={"Authorization": f"Bearer {key}"})
    except httpx.HTTPError as e:
        raise WebError(f"OpenAI nedostupné ({type(e).__name__})") from None
    if r.status_code == 401:
        raise WebError("OpenAI odmietlo kľúč (neplatný alebo zrušený API kľúč)")
    if r.status_code >= 400:
        try:
            err = r.json().get("error") or {}
        except ValueError:
            err = {}
        msg, code = err.get("message") or "", err.get("code") or err.get("type") or ""
        if r.status_code == 429:
            raise WebError("OpenAI: na účte nie je kredit (insufficient_quota) – dobi kredit v Billing"
                           if code == "insufficient_quota" else
                           f"OpenAI: príliš veľa požiadaviek, skús o chvíľu ({code or 'rate limit'})")
        msg = re.sub(r"sk-[\w*\-]+", "sk-…", msg)[:160]          # nikdy nie kúsok kľúča do logu či chatu
        raise WebError(f"OpenAI vrátilo chybu {r.status_code}" + (f": {msg}" if msg else ""))
    data = r.json()
    texts, sources, seen = [], [], set()
    for item in data.get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") != "output_text":
                continue
            texts.append(part.get("text") or "")
            for a in part.get("annotations") or []:
                u = a.get("url")
                if a.get("type") == "url_citation" and u and u not in seen:
                    seen.add(u)
                    sources.append({"url": u.replace("?utm_source=openai", "").replace("&utm_source=openai", ""),
                                    "title": (a.get("title") or "")[:120]})
    text = _MD_LINK.sub(lambda m: "" if m.group(1) is not None else m.group(2), "\n".join(texts)).strip()
    if not text:
        raise WebError("OpenAI nevrátilo odpoveď")
    return {"text": text[:MAX_CHARS], "sources": sources[:5]}


async def search(query: str, limit: int = 6, key: str | None = None) -> list[dict]:
    """Brave Search API (oficiálne, s kľúčom). Bez kľúča sa nehľadá – žiadne sťahovanie stránok vyhľadávača."""
    if key:
        return await search_brave(query, key, limit)
    raise WebError("hľadanie nie je nastavené – zadaj kľúč OpenAI alebo Brave v Nastaveniach (Internet)")
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, headers={"User-Agent": UA, "Accept-Language": "sk"}) as c:
            r = await c.post(SEARCH_URL, data={"q": query, "kl": "sk-sk"})
    except httpx.HTTPError as e:
        raise WebError(f"vyhľadávanie zlyhalo ({type(e).__name__})") from None
    if r.status_code >= 400:
        raise WebError(f"vyhľadávač vrátil chybu {r.status_code}")
    if "result__a" not in r.text and ("anomaly" in r.text.lower() or "captcha" in r.text.lower()):
        raise WebError("vyhľadávač teraz blokuje automatické dotazy (ochrana proti robotom)")
    p = _Results()
    p.feed(r.text)
    out = []
    for it in p.items:
        u = urlparse(it["url"])
        if u.scheme not in ("http", "https") or "duckduckgo.com" in (u.hostname or ""):
            continue
        out.append({k: " ".join(v.split()) for k, v in it.items()})
        if len(out) >= limit:
            break
    return out

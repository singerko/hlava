"""MCP server: počasie z Open-Meteo (https://open-meteo.com) – bezplatné, bez kľúča, celý svet.

Nástroj `predpoved(miesto, od, do)`: aktuálne počasie a predpoveď po dňoch (najviac 16 dní dopredu).
Spustenie: python -m hlava_admin.mcp_servers.pocasie  (stdio; spúšťa ho chat sám)
"""
from __future__ import annotations

import unicodedata
from datetime import date, timedelta
from typing import Any

import httpx

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
MAX_DAYS = 16
TIMEOUT = 10

DAYS = ("pondelok", "utorok", "streda", "štvrtok", "piatok", "sobota", "nedeľa")

# WMO kódy počasia (Open-Meteo) -> slovenský popis
WMO = {
    0: "jasno", 1: "prevažne jasno", 2: "polojasno", 3: "zamračené",
    45: "hmla", 48: "hmla s námrazou",
    51: "slabé mrholenie", 53: "mrholenie", 55: "silné mrholenie",
    56: "slabé mrznúce mrholenie", 57: "mrznúce mrholenie",
    61: "slabý dážď", 63: "dážď", 65: "silný dážď",
    66: "slabý mrznúci dážď", 67: "mrznúci dážď",
    71: "slabé sneženie", 73: "sneženie", 75: "silné sneženie", 77: "snehové zrná",
    80: "slabé prehánky", 81: "prehánky", 82: "silné prehánky",
    85: "snehové prehánky", 86: "silné snehové prehánky",
    95: "búrka", 96: "búrka s krupobitím", 99: "silná búrka s krupobitím",
}


class WeatherError(RuntimeError):
    pass


def describe(code: Any) -> str:
    try:
        return WMO.get(int(code), "neznáme počasie")
    except (TypeError, ValueError):
        return "neznáme počasie"


def _fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def parse_day(s: str | None, today: date) -> date | None:
    """ISO dátum, alebo slová dnes/zajtra/pozajtra (model občas pošle slovo)."""
    if not s:
        return None
    s = s.strip().lower()
    words = {"dnes": 0, "zajtra": 1, "pozajtra": 2}
    if _fold(s) in words:
        return today + timedelta(days=words[_fold(s)])
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        raise WeatherError(f"neplatný dátum „{s}“ (čakám RRRR-MM-DD)") from None


def day_range(od: str | None, do: str | None, today: date) -> tuple[date, date]:
    start = parse_day(od, today) or today
    end = parse_day(do, today) or start
    if end < start:
        start, end = end, start
    if start < today:
        raise WeatherError("viem len aktuálne počasie a predpoveď, nie minulé dni")
    last = today + timedelta(days=MAX_DAYS - 1)
    if start > last:
        raise WeatherError(f"predpoveď je len na {MAX_DAYS} dní dopredu (do {last.day}. {last.month}.)")
    return start, min(end, last)


def _num(x: Any, nd: int = 0) -> str:
    if x is None:
        return "?"
    v = round(float(x), nd)
    return (f"{v:.{nd}f}" if nd else str(int(v))).replace(".", ",").replace("-", "−")


def place_name(p: dict[str, Any]) -> str:
    parts = [p.get("name") or "?"]
    if p.get("admin1") and p["admin1"] != p.get("name"):
        parts.append(p["admin1"])
    if p.get("country"):
        parts.append(p["country"])
    return ", ".join(parts)


def format_forecast(place: dict[str, Any], data: dict[str, Any], start: date, end: date, today: date) -> str:
    """Odpoveď Open-Meteo -> stručný slovenský text pre jazykový model."""
    lines = [f"Miesto: {place_name(place)}."]
    cur = data.get("current") or {}
    if start == today and cur:
        lines.append(
            f"Teraz ({str(cur.get('time', ''))[11:16]}): {_num(cur.get('temperature_2m'))} °C "
            f"(pocitovo {_num(cur.get('apparent_temperature'))} °C), {describe(cur.get('weather_code'))}, "
            f"vietor {_num(cur.get('wind_speed_10m'))} km/h, vlhkosť {_num(cur.get('relative_humidity_2m'))} %"
            + (f", zrážky {_num(cur.get('precipitation'), 1)} mm" if cur.get("precipitation") else "") + "."
        )
    d = data.get("daily") or {}
    times = d.get("time") or []
    for i, t in enumerate(times):
        day = date.fromisoformat(t)
        if not start <= day <= end:
            continue
        rel = {0: "dnes", 1: "zajtra", 2: "pozajtra"}.get((day - today).days)
        head = f"{DAYS[day.weekday()]} {day.day}. {day.month}." + (f" ({rel})" if rel else "")

        def g(key: str) -> Any:
            vals = d.get(key) or []
            return vals[i] if i < len(vals) else None

        txt = (f"{head}: {describe(g('weather_code'))}, {_num(g('temperature_2m_min'))} až "
               f"{_num(g('temperature_2m_max'))} °C")
        rain, prob = g("precipitation_sum"), g("precipitation_probability_max")
        if rain:
            txt += f", zrážky {_num(rain, 1)} mm"
        if prob is not None:
            txt += f" (pravdepodobnosť {_num(prob)} %)"
        if g("wind_speed_10m_max") is not None:
            txt += f", vietor do {_num(g('wind_speed_10m_max'))} km/h"
        lines.append(txt + ".")
    if len(lines) == 1:
        lines.append("Pre zvolené dni nie sú údaje.")
    return "\n".join(lines)


async def geocode(client: httpx.AsyncClient, name: str) -> dict[str, Any]:
    name = " ".join((name or "").split())
    if not name:
        raise WeatherError("chýba miesto")
    tries = [(name, "sk")]
    city = name.split(",")[0].strip()
    if city != name:
        tries.append((city, "sk"))
    tries += [(_fold(city), "sk"), (city, "en")]
    for q, lang in tries:
        r = await client.get(GEO_URL, params={"name": q, "count": 1, "language": lang, "format": "json"})
        r.raise_for_status()
        res = r.json().get("results") or []
        if res:
            return res[0]
    raise WeatherError(f"miesto „{name}“ som nenašiel")


async def forecast(miesto: str, od: str | None = None, do: str | None = None,
                   today: date | None = None) -> str:
    today = today or date.today()
    start, end = day_range(od, do, today)
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            place = await geocode(client, miesto)
            r = await client.get(FORECAST_URL, params={
                "latitude": place["latitude"], "longitude": place["longitude"], "timezone": "auto",
                "forecast_days": MAX_DAYS,
                "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,"
                           "relative_humidity_2m,precipitation",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,"
                         "precipitation_probability_max,wind_speed_10m_max",
            })
            r.raise_for_status()
            data = r.json()
    except httpx.HTTPError as e:
        raise WeatherError(f"služba počasia neodpovedá ({type(e).__name__})") from None
    # „dnes“ podľa časového pásma miesta (Tokio môže mať už zajtra)
    local_today = date.fromisoformat((data.get("current") or {}).get("time", today.isoformat())[:10])
    if local_today != today and od is None:
        start = end = local_today
    return format_forecast(place, data, start, end, local_today)


def build_server():
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("pocasie", instructions="Počasie z Open-Meteo: aktuálne a predpoveď na 16 dní.")

    @server.tool()
    async def predpoved(miesto: str, od: str | None = None, do: str | None = None) -> str:
        """Aktuálne počasie a predpoveď počasia pre mesto alebo miesto kdekoľvek na svete.

        miesto: názov mesta v 1. páde, napr. „Bratislava“, „Paríž“, „New York“.
        od, do: prvý a posledný deň vo formáte RRRR-MM-DD (najviac 16 dní dopredu);
        bez nich = dnes (aj s aktuálnym stavom).
        """
        try:
            return await forecast(miesto, od, do)
        except WeatherError as e:
            return f"Počasie sa nepodarilo zistiť: {e}."

    return server


if __name__ == "__main__":
    build_server().run()

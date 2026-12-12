"""Klient jazykového modelu cez API kompatibilné s OpenAI (/v1/chat/completions).

Funguje s llama.cpp (llama-server), Ollama (/v1), vLLM, LM Studio… – model môže bežať
na Pi (predvolene Gemma 3 4B na 127.0.0.1:8090) alebo na inom stroji v sieti (GPU).
Zdroje (Pi / notebook / GPU) sú v nastaveniach (llm_sources, llm_source), kľúče v secrets.env (LLM_API_KEY_<ID>).
"""
from __future__ import annotations

import time
from typing import Any

import httpx

class LLMError(RuntimeError):
    pass


def _headers(key: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"} if key else {}


def list_models(base: str, timeout: float = 3, key: str | None = None) -> list[str]:
    if not base:
        raise LLMError("zdroj nemá nastavenú adresu")
    r = httpx.get(f"{base}/models", headers=_headers(key), timeout=timeout)
    r.raise_for_status()
    return [m.get("id") for m in r.json().get("data", []) if m.get("id")]


def chat(base: str, model: str, messages: list[dict[str, Any]], max_tokens: int = 200,
         temperature: float = 0.3, timeout: float = 120, key: str | None = None) -> dict[str, Any]:
    if not base:
        raise LLMError("zdroj nemá nastavenú adresu")
    body: dict[str, Any] = {"messages": messages, "max_tokens": max_tokens, "temperature": temperature}
    if model:
        body["model"] = model
    t = time.time()
    try:
        r = httpx.post(f"{base}/chat/completions", json=body, headers=_headers(key), timeout=timeout)
        r.raise_for_status()
        j = r.json()
        text = j["choices"][0]["message"]["content"]
    except httpx.HTTPStatusError as e:
        raise LLMError(f"HTTP {e.response.status_code}: {e.response.text[:150]}") from None
    except (httpx.HTTPError, OSError) as e:
        raise LLMError(f"nedostupný ({type(e).__name__})") from None
    except (KeyError, IndexError, ValueError):
        raise LLMError("neočakávaná odpoveď servera") from None
    return {"text": (text or "").strip(), "ms": round((time.time() - t) * 1000),
            "model": j.get("model") or model}


def is_external(base: str) -> bool:
    """Adresa mimo LAN/Pi = obsah odchádza von (UI to musí ukázať)."""
    import ipaddress
    from urllib.parse import urlsplit

    host = urlsplit(base).hostname or ""
    if host in ("localhost", "") or host.endswith((".local", ".lan")):
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return True            # verejné meno (api.openai.com…)
    return not (ip.is_private or ip.is_loopback or ip.is_link_local)


def looping(text: str, times: int = 4) -> bool:
    """Model sa zacyklil: na konci textu sa to isté slovo (alebo 2–4 slová) opakuje `times`-krát za sebou
    („čierny čierny čierny čierny…“). V bežnom texte sa to nestáva."""
    w = text.split()[-4 * times * 2:]
    return any(len(w) >= p * times and w[-p:] * times == w[-p * times:] for p in range(1, 5))


async def stream_chat(base: str, model: str, messages: list[dict[str, Any]], max_tokens: int = 400,
                      temperature: float = 0.6, timeout: float = 120, key: str | None = None):
    """Priebežná odpoveď (SSE, stream=true): yield kúsky textu. Chyby ako LLMError."""
    import json

    if not base:
        raise LLMError("zdroj nemá nastavenú adresu")
    body: dict[str, Any] = {"messages": messages, "max_tokens": max_tokens,
                            "temperature": temperature, "stream": True}
    if model:
        body["model"] = model
    t = httpx.Timeout(timeout, connect=5)
    got = ""
    try:
        async with httpx.AsyncClient(timeout=t) as client:
            async with client.stream("POST", f"{base}/chat/completions", json=body,
                                     headers=_headers(key)) as r:
                if r.status_code >= 400:
                    txt = (await r.aread()).decode(errors="replace")
                    raise LLMError(f"HTTP {r.status_code}: {txt[:150]}")
                async for line in r.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        j = json.loads(data)
                        delta = j["choices"][0].get("delta") or {}
                    except (ValueError, KeyError, IndexError):
                        continue
                    if delta.get("content"):
                        yield delta["content"]
                        got = (got + delta["content"])[-400:]
                        if looping(got):          # zacyklený model – ďalej by len míňal tokeny
                            break
    except httpx.TimeoutException:
        raise LLMError("model neodpovedá (časový limit)") from None
    except (httpx.HTTPError, OSError) as e:
        raise LLMError(f"nedostupný ({type(e).__name__})") from None

"""Služba hlava-web: FastAPI, prihlásenie, dashboard, API a WebSocket pre prehliadač."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
from urllib.parse import urlparse
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI, Form, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from ..core import chat as chatmod
from ..core import guide as guidemod
from ..core import moves
from ..core import scenario as scenariomod
from ..core import tools as toolsmod
from ..core import web as webmod
from ..core import config, llm
from ..core.auth import hash_password, session_secret, verify_password
from ..core.db import DB
from .senses_client import SensesClient
from . import desktop as deskmod
from .terminal import Terminal
from .settings_schema import SettingError, validate

log = logging.getLogger("hlava.web")
HERE = Path(__file__).parent
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

config.ensure_data_dir()
db = DB()
senses = SensesClient()
toolhub = toolsmod.Hub()          # MCP zdroje informácií (počasie, …)
term = Terminal()                 # terminál hlavy (influencer režim), bash pod používateľom služby
desk = deskmod.Desktop()          # plocha Pi (wayvnc + wlrctl/wtype)
templates = Jinja2Templates(directory=HERE / "templates")
# verzia v adresách /static/…?v= – po nasadení prehliadač načíta nové CSS/JS, nie staré z cache
templates.env.globals["v"] = str(int(max(f.stat().st_mtime for f in (HERE / "static").rglob("*") if f.is_file())))


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if not db.has_users():
        log.warning("Nie je nastavené heslo! Spusti: python -m hlava_admin.cli set-password")
    restore_reminders()
    _bg(toolhub.start(db.get_settings()["tools"]))   # MCP servery naštartujú hneď so službou
    yield
    await toolhub.close()
    term.close()
    await senses.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


# ---------- ochrana proti CSRF: zmeny len z vlastnej stránky ----------
def _same_origin(headers, host: str | None) -> bool:
    origin = headers.get("origin") or headers.get("referer")
    if not origin or not host:
        return False
    return urlsplit(origin).netloc == host


@app.middleware("http")
async def csrf_guard(request: Request, call_next):
    if request.method not in SAFE_METHODS and not _same_origin(request.headers, request.headers.get("host")):
        return JSONResponse({"detail": "Požiadavka z cudzej stránky bola odmietnutá."}, status_code=403)
    return await call_next(request)


# SessionMiddleware musí byť pridaný po csrf_guard (Starlette ho tak obalí zvonka)
app.add_middleware(
    SessionMiddleware, secret_key=session_secret(), session_cookie="hlava_session",
    max_age=30 * 24 * 3600, same_site="strict", https_only=config.HTTPS,
)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")


# ---------- prihlásenie ----------
class LoginRequired(Exception):
    pass


@app.exception_handler(LoginRequired)
async def _login_redirect(request: Request, exc: LoginRequired):
    return RedirectResponse("/login", status_code=303)


def page_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise LoginRequired()
    return user


def api_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "Neprihlásený.")
    return user


def _login_ctx(error: str | None = None) -> dict[str, Any]:
    return {"error": error, "no_users": not db.has_users(), "has_ca": config.CA_CERT_PATH.exists()}


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request, "login.html", _login_ctx())


@app.get("/ca.crt")
async def ca_cert():
    """Koreňový certifikát lokálnej CA – verejný (nie je tajný), na import do prehliadača/OS."""
    if not config.CA_CERT_PATH.exists():
        raise HTTPException(404, "Certifikát nie je k dispozícii.")
    return FileResponse(config.CA_CERT_PATH, media_type="application/x-x509-ca-cert",
                        filename="hlava-ca.crt")


@app.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    if verify_password(password, db.get_password_hash(username)):
        request.session.clear()
        request.session["user"] = username
        return RedirectResponse("/", status_code=303)
    await asyncio.sleep(1)  # spomalí hádanie hesla
    return templates.TemplateResponse(
        request, "login.html", _login_ctx("Nesprávne meno alebo heslo."), status_code=401
    )


@app.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


# ---------- stránky ----------
def _ctx(user: str, **kw: Any) -> dict[str, Any]:
    return {"user": user, "labels": config.DEVICE_LABELS, "simulate": config.SIMULATE,
            "internet_feature": config.INTERNET_FEATURE, **kw}


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request, user: str = Depends(page_user)):
    return templates.TemplateResponse(
        request, "dashboard.html",
        _ctx(user, settings=db.get_settings(), devices=db.get_devices(), page="dashboard"),
    )


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request, user: str = Depends(page_user)):
    return templates.TemplateResponse(
        request, "settings.html", _ctx(user, settings=db.get_settings(), page="settings",
                                       llm_keys={sid: bool(config.read_secrets().get(f"LLM_API_KEY_{sid.upper()}"))
                                                 for sid in config.DEFAULT_SETTINGS["llm_sources"]},
                                       brave_key=bool(config.read_secrets().get("BRAVE_API_KEY")),
                                       openai_key=bool(config.read_secrets().get("OPENAI_API_KEY")),
                                       tool_sources=toolsmod.REGISTRY)
    )


@app.get("/history", response_class=HTMLResponse)
async def history_page(request: Request, user: str = Depends(page_user)):
    return templates.TemplateResponse(request, "history.html", _ctx(user, page="history", settings=db.get_settings()))


@app.get("/learn", response_class=HTMLResponse)
async def learn_page(request: Request, user: str = Depends(page_user)):
    return templates.TemplateResponse(request, "learn.html", _ctx(user, settings=db.get_settings(), page="learn"))


# ---------- API ----------
@app.get("/api/status")
async def api_status(user: str = Depends(api_user)):
    st = await senses.get_state()
    if st is None:
        return {"senses_ok": False}
    return {"senses_ok": True, **st}


@app.get("/api/devices")
async def api_devices(user: str = Depends(api_user)):
    st = await senses.get_state()
    if st is None:
        return {"senses_ok": False, "devices": db.get_devices()}
    return {"senses_ok": True, "devices": st["devices"]}


class DeviceReq(BaseModel):
    device: str
    enabled: bool


@app.post("/api/devices")
async def api_set_device(req: DeviceReq, user: str = Depends(api_user)):
    if req.device not in config.DEVICES:
        raise HTTPException(404, "Neznáme zariadenie.")
    db.set_device_enabled(req.device, req.enabled)  # uloží sa vždy, aj keď senses nebeží
    res = await senses.set_device(req.device, req.enabled)
    if res is None:
        return {"senses_ok": False, "devices": db.get_devices(),
                "warning": "Služba senses nebeží – nastavenie je uložené a použije sa po jej štarte."}
    return {"senses_ok": True, **res}


@app.get("/api/settings")
async def api_settings(user: str = Depends(api_user)):
    return db.get_settings()


@app.put("/api/settings")
async def api_put_settings(body: dict[str, Any], user: str = Depends(api_user)):
    errors: dict[str, str] = {}
    clean: dict[str, Any] = {}
    for key, value in body.items():
        try:
            clean[key] = validate(key, value)
        except SettingError as e:
            errors[key] = str(e)
    if errors:
        return JSONResponse({"errors": errors}, status_code=422)
    current = db.get_settings()
    for key, value in clean.items():
        if key == "thresholds":
            value = {**current["thresholds"], **value}
        if key == "tools":
            value = {**current["tools"], **value}
        if key == "llm_sources":
            value = {sid: {**current["llm_sources"][sid], **value.get(sid, {})} for sid in current["llm_sources"]}
        db.set_setting(key, value)
    if LIVE_KEYS & clean.keys():
        await senses.reload_settings()  # senses aplikuje zmenu hneď (rotácia, detekcia, …)
    return db.get_settings()


@app.get("/stream/camera.mjpg")
async def camera_stream(user: str = Depends(api_user)):
    upstream = await senses.open_camera_stream()
    if upstream is None:
        return Response(status_code=503)

    async def gen():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    return StreamingResponse(gen(), media_type=upstream.headers.get("content-type"),
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@app.post("/api/scene/now")
async def api_scene_now(user: str = Depends(api_user)):
    if not await senses.scene_now():
        raise HTTPException(503, "Služba senses nebeží.")
    return {"ok": True}


# ---------- učenie (preposiela sa na senses) ----------
async def _relay(method: str, path: str, **kw: Any) -> Response:
    r = await senses.raw(method, path, **kw)
    if r is None:
        raise HTTPException(503, "Služba senses nebeží.")
    if r.headers.get("content-type", "").startswith("application/json"):
        if r.status_code >= 400:
            raise HTTPException(r.status_code, r.json().get("detail", "Chyba."))
        return JSONResponse(r.json(), status_code=r.status_code)
    if r.status_code >= 400:
        raise HTTPException(r.status_code, "Chyba.")
    return Response(r.content, media_type=r.headers.get("content-type"),
                    headers={"Cache-Control": r.headers.get("cache-control", "private, max-age=3600")})


@app.post("/api/learn/snapshot")
async def api_learn_snapshot(user: str = Depends(api_user)):
    return await _relay("POST", "/learn/snapshot")


@app.get("/api/learn/snapshot/{sid}.jpg")
async def api_learn_snapshot_jpg(sid: str, user: str = Depends(api_user)):
    return await _relay("GET", f"/learn/snapshot/{quote(sid)}.jpg")


@app.post("/api/learn/add")
async def api_learn_add(body: dict[str, Any], user: str = Depends(api_user)):
    return await _relay("POST", "/learn/add", json=body, timeout=30)


@app.get("/api/known")
async def api_known(q: str = "", kind: str = "", user: str = Depends(api_user)):
    return await _relay("GET", "/known", params={"q": q, "kind": kind})


@app.get("/api/known/example/{ex_id}.jpg")
async def api_known_example(ex_id: int, user: str = Depends(api_user)):
    return await _relay("GET", f"/known/example/{ex_id}.jpg")


@app.delete("/api/known/{item_id}")
async def api_known_forget(item_id: int, user: str = Depends(api_user)):
    return await _relay("DELETE", f"/known/{item_id}")


@app.delete("/api/known/example/{ex_id}")
async def api_known_delete_example(ex_id: int, user: str = Depends(api_user)):
    return await _relay("DELETE", f"/known/example/{ex_id}")


@app.post("/api/known/{item_id}/rename")
async def api_known_rename(item_id: int, body: dict[str, Any], user: str = Depends(api_user)):
    return await _relay("POST", f"/known/{item_id}/rename", json=body)


# ---------- jazykový model ----------
@app.post("/api/llm/test")
async def api_llm_test(body: dict[str, Any] | None = None, user: str = Depends(api_user)):
    """Overí nastavený server: zoznam modelov + krátka odpoveď po slovensky (meria čas)."""
    from ..core import llm
    s = db.get_settings()
    sid = body.get("source") if body and body.get("source") in s["llm_sources"] else s["llm_source"]
    url, model, key = config.llm_target({**s, "llm_source": sid})
    out: dict[str, Any] = {"source": sid, "url": url, "models": [], "ok": False}
    try:
        out["models"] = await asyncio.to_thread(llm.list_models, url, 3, key)
    except Exception as e:  # noqa: BLE001
        out["error"] = f"Zoznam modelov: {e}" if isinstance(e, llm.LLMError) else f"Zoznam modelov: {type(e).__name__}"
    try:
        r = await asyncio.to_thread(llm.chat, url, model,
                                    [{"role": "user", "content": "Pozdrav ma jednou krátkou vetou po slovensky."}],
                                    40, 0.3, 120, key)
        out.update(ok=True, reply=r["text"], ms=r["ms"], model=r["model"], error=None)
    except llm.LLMError as e:
        out["error"] = str(e)
    return out


# ---------- opravy jazyka ----------
@app.post("/api/corrections")
async def api_add_correction(body: dict[str, Any], user: str = Depends(api_user)):
    corrected = str(body.get("corrected", "")).strip()
    model_text = str(body.get("model_text", "")).strip()
    if not corrected or len(corrected) > 2000 or len(model_text) > 2000:
        raise HTTPException(422, "Zadaj opravený text (najviac 2000 znakov).")
    if corrected == model_text:
        raise HTTPException(422, "Text sa nezmenil.")
    kind = body.get("kind") if body.get("kind") in ("scene", "chat") else "scene"
    cid = db.add_correction(kind, str(body.get("source", ""))[:2000], model_text, corrected,
                            str(body.get("model") or "")[:200] or None)
    changed = 0
    if kind == "chat" and isinstance(body.get("message_id"), int):
        changed = db.correct_answers(body["message_id"], model_text, corrected)   # aj história rozhovoru
    return {"id": cid, "examples_in_prompt": db.get_settings()["llm_examples"], "messages_changed": changed}


@app.get("/api/corrections")
async def api_corrections(q: str = "", user: str = Depends(api_user)):
    return {"items": db.list_corrections(q=q), "examples": db.get_settings()["llm_examples"]}


@app.patch("/api/corrections/{cid}")
async def api_correction_prompt(cid: int, body: dict[str, Any], user: str = Depends(api_user)):
    if not db.set_correction_prompt(cid, bool(body.get("use_prompt"))):
        raise HTTPException(404, "Neexistuje.")
    return {"ok": True}


@app.delete("/api/corrections/{cid}")
async def api_delete_correction(cid: int, user: str = Depends(api_user)):
    if not db.delete_correction(cid):
        raise HTTPException(404, "Neexistuje.")
    return {"ok": True}


@app.get("/api/corrections/export.jsonl")
async def api_corrections_export(user: str = Depends(api_user)):
    """Dataset na dotrénovanie (SFT: messages; DPO: chosen/rejected) – jeden riadok JSON na opravu."""
    import json as _json
    from ..senses.scene import SK_SYSTEM
    lines = []
    for c in reversed(db.list_corrections()):
        system = SK_SYSTEM if c["kind"] == "scene" else db.get_settings()["system_prompt"]
        prompt = [{"role": "system", "content": system}, {"role": "user", "content": c["source"]}]
        lines.append(_json.dumps({
            "messages": prompt + [{"role": "assistant", "content": c["corrected"]}],
            "prompt": prompt, "chosen": c["corrected"], "rejected": c["model_text"],
            "kind": c["kind"], "model": c["model"], "created": c["created"]}, ensure_ascii=False))
    return Response("\n".join(lines) + ("\n" if lines else ""), media_type="application/x-ndjson",
                    headers={"Content-Disposition": 'attachment; filename="hlava-opravy.jsonl"'})


@app.put("/api/secrets/llm_key/{sid}")
async def api_llm_key(sid: str, body: dict[str, Any], user: str = Depends(api_user)):
    if sid not in config.DEFAULT_SETTINGS["llm_sources"]:
        raise HTTPException(404, "Neznámy zdroj.")
    v = body.get("value")
    if v is not None and (not isinstance(v, str) or len(v) > 300 or "\n" in v):
        raise HTTPException(422, "Neplatný kľúč.")
    config.write_secret(f"LLM_API_KEY_{sid.upper()}", (v or "").strip() or None)
    await senses.reload_settings()
    return {"set": bool((v or "").strip())}


# ---------- pohyb hlavy (Arduino cez senses) ----------
@app.get("/api/motion")
async def api_motion(user: str = Depends(api_user)):
    r = await senses.raw("GET", "/motion")
    if r is None:
        raise HTTPException(503, "Služba senses nebeží.")
    return r.json()


@app.post("/api/motion")
async def api_motion_cmd(body: dict[str, Any], user: str = Depends(api_user)):
    from ..senses.motion import valid_cmd
    cmd = " ".join(str(body.get("cmd", "")).upper().split())[:40]
    if not valid_cmd(cmd):
        raise HTTPException(422, "Nepovolený príkaz (H = nápoveda).")
    r = await senses.raw("POST", "/motion", json={"cmd": cmd}, timeout=6)
    if r is None:
        raise HTTPException(503, "Služba senses nebeží.")
    return r.json()


@app.put("/api/secrets/brave_key")
async def api_brave_key(body: dict[str, Any], user: str = Depends(api_user)):
    v = body.get("value")
    if v is not None and (not isinstance(v, str) or len(v) > 200 or not re.fullmatch(r"[\w\-]*", v.strip())):
        raise HTTPException(422, "Neplatný kľúč.")
    config.write_secret("BRAVE_API_KEY", (v or "").strip() or None)
    return {"set": bool((v or "").strip())}


@app.put("/api/secrets/openai_key")
async def api_openai_key(body: dict[str, Any], user: str = Depends(api_user)):
    v = body.get("value")
    if v is not None and (not isinstance(v, str) or len(v) > 300 or not re.fullmatch(r"[\w\-]*", v.strip())):
        raise HTTPException(422, "Neplatný kľúč.")
    config.write_secret("OPENAI_API_KEY", (v or "").strip() or None)
    return {"set": bool((v or "").strip())}


@app.post("/api/internet/test")
async def api_internet_test(user: str = Depends(api_user)):
    okey = config.read_secrets().get("OPENAI_API_KEY")
    if okey:
        st = db.get_settings()
        try:
            res = await webmod.search_openai("Aké je dnes počasie v Bratislave?", okey, st["openai_model"],
                                             st["home_location"])
        except webmod.WebError as e:
            raise HTTPException(502, str(e)) from None
        return {"engine": f"OpenAI ({st['openai_model']})", "results": [res["text"][:200]]}
    key = config.read_secrets().get("BRAVE_API_KEY")
    try:
        res = await webmod.search("Bratislava", limit=3, key=key)
    except webmod.WebError as e:
        raise HTTPException(502, str(e)) from None
    if not res:
        raise HTTPException(502, "vyhľadávač nič nevrátil")
    return {"engine": "Brave Search API" if key else "DuckDuckGo", "results": [r["title"] for r in res]}


@app.post("/api/tools/{sid}/test")
async def api_tools_test(sid: str, user: str = Depends(api_user)):
    """Skúška zdroja: spustí MCP server a zavolá jeho prvý nástroj pre domovské miesto."""
    if sid not in toolsmod.REGISTRY:
        raise HTTPException(404, "neznámy zdroj")
    try:
        tl = await toolhub.tools(sid)
        props = tl[0]["schema"].get("properties", {}) if tl else {}
        args = {"miesto": db.get_settings()["home_location"]} if "miesto" in props else {}
        text = await toolhub.call(sid, tl[0]["name"], args)
    except (toolsmod.ToolError, asyncio.TimeoutError, IndexError) as e:
        raise HTTPException(502, str(e) or "zdroj neodpovedá") from None
    return {"tools": [t["name"] for t in tl], "text": text}


# ---------- reč (TTS) ----------
@app.get("/api/tts")
async def api_tts(user: str = Depends(api_user)):
    r = await senses.raw("GET", "/tts")
    if r is None:
        raise HTTPException(503, "Služba senses nebeží.")
    return r.json()


@app.post("/api/tts/test")
async def api_tts_test(body: dict[str, Any], user: str = Depends(api_user)):
    import base64
    text = chatmod.speakable(str(body.get("text", "")))[:300] or "Ahoj."
    if not db.get_devices()["speaker"]["enabled"]:
        raise HTTPException(409, "Reproduktor je vypnutý – zapni ho v Zariadeniach (Prehľad).")
    out = db.get_settings()["voice_output"]
    r = await senses.raw("POST", "/tts", json={"text": text, "output": out}, timeout=60)
    if r is None:
        raise HTTPException(503, "Služba senses nebeží.")
    if r.status_code != 200:
        raise HTTPException(r.status_code, r.json().get("error", "TTS zlyhalo"))
    if out == "pi":
        return r.json()
    return {"wav": base64.b64encode(r.content).decode(), "ms": int(r.headers.get("x-synth-ms", 0)),
            "seconds": float(r.headers.get("x-seconds", 0))}


@app.post("/api/audio/test_tone")
async def api_test_tone(user: str = Depends(api_user)):
    res = await senses.test_tone()
    if res is None:
        raise HTTPException(503, "Služba senses nebeží.")
    if "error" in res:
        raise HTTPException(409, res["error"])
    return res


# nastavenia, ktoré senses aplikuje za behu
LIVE_KEYS = {"camera_rotation", "detection", "camera_focus", "volume", "audio_source", "voice_output",
             "scene_enabled", "scene_engine", "scene_interval_s",
             "recognition", "face_match", "object_match", "llm_source", "llm_sources"}


class PasswordReq(BaseModel):
    old: str
    new: str


@app.post("/api/password")
async def api_password(req: PasswordReq, user: str = Depends(api_user)):
    if not verify_password(req.old, db.get_password_hash(user)):
        await asyncio.sleep(1)
        raise HTTPException(403, "Pôvodné heslo nesedí.")
    if len(req.new) < 8:
        raise HTTPException(422, "Nové heslo musí mať aspoň 8 znakov.")
    db.set_password_hash(user, hash_password(req.new))
    return {"ok": True}


# ---------- chat: história ----------
def _msg_out(m: dict[str, Any]) -> dict[str, Any]:
    out = {k: m[k] for k in ("id", "role", "text", "model", "latency_ms", "created")} | \
        {"external": bool(m["external"])}
    if m["role"] == "assistant":
        from datetime import datetime
        made = datetime.fromtimestamp(m["created"])
        out["text"], items = chatmod.extract_reminders(m["text"], made)   # značky sú len pre model
        out["sources"] = json.loads(m["sources"]) if m.get("sources") else []
        out["remind_at"] = [f"{t.tm_hour}:{t.tm_min:02d}"
                            for t in (time.localtime(m["created"] + sec) for sec, _ in items)]
    return out


@app.get("/api/chat")
async def api_chat_current(user: str = Depends(api_user)):
    cid = db.current_conversation()
    return {"conversation": cid, "messages": [_msg_out(m) for m in db.messages(cid, limit=100)]}


@app.post("/api/chat/new")
async def api_chat_new(user: str = Depends(api_user)):
    return {"conversation": db.new_conversation(), "messages": []}


@app.get("/api/chat/conversations")
async def api_chat_conversations(q: str = "", user: str = Depends(api_user)):
    return {"items": db.list_conversations(q.strip()[:100]), "current": db.current_conversation()}


@app.get("/api/chat/conversations/{cid}")
async def api_chat_conversation(cid: int, user: str = Depends(api_user)):
    return {"conversation": cid, "messages": [_msg_out(m) for m in db.messages(cid)]}


@app.delete("/api/chat/conversations/{cid}")
async def api_chat_delete(cid: int, user: str = Depends(api_user)):
    if not db.delete_conversation(cid):
        raise HTTPException(404, "Konverzácia neexistuje.")
    return {"ok": True}


# ---------- pripomienky: prehľad a správa ----------
@app.get("/reminders", response_class=HTMLResponse)
async def reminders_page(request: Request, user: str = Depends(page_user)):
    return templates.TemplateResponse(request, "reminders.html", _ctx(user, page="reminders"))


@app.get("/api/reminders")
async def api_reminders(user: str = Depends(api_user)):
    d = db.list_reminders()
    dup = set(db.duplicate_reminders())
    for r in d["pending"]:
        r["duplicate"] = r["id"] in dup
    return {**d, "duplicates": len(dup), "now": time.time()}


@app.delete("/api/reminders/{rid}")
async def api_reminder_delete(rid: int, user: str = Depends(api_user)):
    if not cancel_reminder(rid):
        raise HTTPException(404, "Pripomienka neexistuje.")
    return {"ok": True}


@app.post("/api/reminders/dedupe")
async def api_reminders_dedupe(user: str = Depends(api_user)):
    ids = db.duplicate_reminders()
    for rid in ids:
        cancel_reminder(rid)
    return {"removed": len(ids)}


@app.delete("/api/reminders")
async def api_reminders_clear_done(user: str = Depends(api_user)):
    for r in db.list_reminders(done_limit=100000)["done"]:
        db.delete_reminder(r["id"])
    return {"ok": True}


# ---------- chat: WebSocket ----------
CHAT_CLIENTS: set[WebSocket] = set()        # otvorené chaty (pripomienky idú do všetkých)
_REMINDERS: dict[int, asyncio.Task] = {}       # id pripomienky -> čakajúca úloha


async def _say_everywhere(text: str) -> None:
    """Pripomienka nahlas: podľa „nahlas“ a reproduktora, do prehliadačov alebo na zosilňovač Pi."""
    st = db.get_settings()
    if not st["speak"] or not db.get_devices()["speaker"]["enabled"]:
        return
    targets = [None] if st["voice_output"] == "pi" else list(CHAT_CLIENTS)
    for ws in targets:
        sp = _Speaker(ws, st["voice_output"])
        sp.feed(text, final=True)
        with contextlib.suppress(Exception):
            await sp.task


async def _reminder(rid: int, due: float, body: str) -> None:
    try:
        await asyncio.sleep(max(0.0, due - time.time()))
        for _ in range(30):                   # po reštarte sa prehliadač pripojí o pár sekúnd neskôr
            if CHAT_CLIENTS:
                break
            await asyncio.sleep(1)
        db.finish_reminder(rid)
        text = chatmod.fill_time(body)
        mid = db.add_message(db.current_conversation(), "assistant", text, model="pripomienka")
        for ws in list(CHAT_CLIENTS):
            with contextlib.suppress(Exception):
                await ws.send_json({"t": "push", "id": mid, "text": text})
        await _say_everywhere(text)
    except asyncio.CancelledError:
        pass
    except Exception:  # noqa: BLE001
        log.exception("pripomienka zlyhala")


def _start_reminder(rid: int, due: float, body: str) -> None:
    t = asyncio.create_task(_reminder(rid, due, body))
    _REMINDERS[rid] = t
    t.add_done_callback(lambda _t: _REMINDERS.pop(rid, None))


def cancel_reminder(rid: int) -> bool:
    t = _REMINDERS.pop(rid, None)
    if t:
        t.cancel()
    return db.delete_reminder(rid)


def schedule_reminders(items: list[tuple[int, str]]) -> None:
    """Uloží do DB (prežije reštart aj nasadenie) a naplánuje."""
    for sec, body in items:
        due = time.time() + sec
        log.info("pripomienka o %d s: %s", sec, body[:60])
        _start_reminder(db.add_reminder(due, body), due, body)


def restore_reminders() -> None:
    """Po štarte: čakajúce pripomienky znova naplánuj; zmeškané (Pi bolo vypnuté) povie hneď."""
    for r in db.pending_reminders():
        _start_reminder(r["id"], r["due"], r["text"])
    if _REMINDERS:
        log.info("obnovené pripomienky: %d", len(_REMINDERS))


_PLAY_UNTIL: dict[int, float] = {}     # id(ws) -> monotonic čas, keď dohrá posledná veta


class _Speaker:
    """Nahlas: vety z priebežnej odpovede -> TTS na Pi -> WAV do prehliadača alebo zosilňovač Pi."""

    def __init__(self, ws: WebSocket, output: str):
        self.ws, self.output = ws, output
        self.buf = ""
        self.q: asyncio.Queue[str | None] = asyncio.Queue()
        self.seq = 0
        self.closed = False
        self.failed = False
        self.task = asyncio.create_task(self._run())

    def feed(self, tok: str, final: bool = False) -> None:
        if self.closed:
            return
        self.buf += tok
        sentences, self.buf = chatmod.take_sentences(self.buf, final)
        for snt in sentences:
            if chatmod.speakable(snt):
                self.q.put_nowait(snt)
        if final:
            self.closed = True
            self.q.put_nowait(None)

    async def _run(self) -> None:
        import base64
        while (snt := await self.q.get()) is not None:
            if self.ws is None and self.output != "pi":
                continue
            r = await senses.raw("POST", "/tts", json={"text": chatmod.speakable(snt), "output": self.output},
                                 timeout=60)
            if r is None or r.status_code != 200:
                err = "služba senses nebeží" if r is None else (r.json().get("error") if r.headers.get(
                    "content-type", "").startswith("application/json") else f"HTTP {r.status_code}")
                self.failed = True
                if self.ws is not None:
                    await self.ws.send_json({"t": "audio_error", "msg": f"Reč: {err}"})
                return
            try:   # dokedy bude hlava hovoriť (scenár čaká, kým dohovorí)
                sec = float(r.headers.get("X-Seconds") or 0) if self.output == "browser" else \
                    float(r.json().get("seconds") or 0)
            except ValueError:
                sec = 0.0
            key = id(self.ws)
            _PLAY_UNTIL[key] = max(time.monotonic() + 0.2, _PLAY_UNTIL.get(key, 0.0)) + sec
            if self.output == "browser" and self.ws is not None:
                self.seq += 1
                await self.ws.send_json({"t": "audio", "seq": self.seq, "text": snt,
                                         "wav": base64.b64encode(r.content).decode()})

    async def stop(self) -> None:
        _PLAY_UNTIL.pop(id(self.ws), None)
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await self.task
        if self.output == "pi":
            await senses.raw("POST", "/tts/stop")


async def _web_context(ws: WebSocket, question: str, history: list[dict[str, Any]], st: dict[str, Any],
                       url: str, model: str, key: str | None) -> tuple[str, list[dict[str, str]]]:
    """Internet pre chat: odkaz v otázke prečíta, „nájdi…“ vyhľadá. Vráti (kontext pre model, zdroje)."""
    link = webmod.find_url(question)
    if not link and chatmod.refers_back(question):          # doplňujúca otázka k predošlej stránke
        for m in reversed(history[-6:]):
            if m["role"] == "user" and (link := webmod.find_url(m["text"])):
                break
            if m["role"] == "assistant" and m.get("sources"):
                link = json.loads(m["sources"])[0]["url"]
                break
    # hľadá sa len na výslovnú žiadosť („na internete“, „over…“, „zisti…“); „zisti počasie“ rieši zdroj počasia
    searching = not webmod.find_url(question) and chatmod.STRONG_SEARCH.search(question) and (
        chatmod.EXPLICIT_NET.search(question) or not toolsmod.candidates(question, history, st["tools"]))
    if not link and not searching:
        return "", []
    if not config.INTERNET_FEATURE:          # funkcia zatiaľ vypnutá: len nevymýšľať obsah odkazov
        return chatmod.web_off_context("obsah odkazu" if link else "výsledky hľadania", feature=False), []
    if not st["internet"]:
        return chatmod.web_off_context("obsah odkazu" if link else "výsledky hľadania"), []
    if searching:
        try:
            prev_q = next((m["text"] for m in reversed(history) if m["role"] == "user"), "") \
                if len(question.split()) <= 6 else ""
            q = "".join([t async for t in llm.stream_chat(url, model, chatmod.search_query_messages(question,
                                                                                                    context=prev_q),
                                                          max_tokens=30, temperature=0.0, timeout=20, key=key)])
        except llm.LLMError:
            q = question
        q = " ".join(q.replace('"', "").split())[:120]
        if q.upper().startswith("ZIADN") or not q:
            # výslovné „nájdi / vyhľadaj / na internete“ – hľadaj vždy, aj keď model dotaz nevyrobil
            q = chatmod.fallback_query(question) if chatmod.STRONG_SEARCH.search(question) else ""
        claim = chatmod.verify_claim(question, history)
        if claim:                                   # „over, že …“ – overí sa samotné tvrdenie
            q = claim
        if q and (okey := config.read_secrets().get("OPENAI_API_KEY")):   # OpenAI: hľadá aj zhrnie
            await ws.send_json({"t": "web", "msg": f"🌐 {'overujem' if claim else 'hľadám'} cez OpenAI: {q}"})
            try:
                res = await webmod.search_openai(q, okey, st["openai_model"], st["home_location"],
                                                 verify=bool(claim))
            except webmod.WebError as e:
                return chatmod.web_error_context(q, str(e)), []
            log.info("internet (OpenAI): %s -> %d zdrojov", q, len(res["sources"]))
            return chatmod.web_answer_context(q, res["text"]), \
                [{**s, "via": "openai"} for s in res["sources"]] or [{"url": "https://openai.com", "title": "OpenAI",
                                                                       "via": "openai"}]
        if q:
            await ws.send_json({"t": "web", "msg": f"🔎 hľadám: {q}"})
            try:
                results = await webmod.search(q, key=config.read_secrets().get("BRAVE_API_KEY"))
            except webmod.WebError as e:
                return chatmod.web_error_context(q, str(e)), []
            if not results:
                return chatmod.web_error_context(q, "vyhľadávač nič nenašiel"), []
            page = None
            for r in results[:3]:                 # prvý výsledok, ktorý sa dá prečítať
                await ws.send_json({"t": "web", "msg": f"🔗 čítam {urlparse(r['url']).hostname}"})
                try:
                    page = await webmod.fetch_page(r["url"])
                    break
                except webmod.WebError as e:
                    log.info("výsledok %s sa nedá čítať: %s", r["url"], e)
            sources = ([{"url": page["url"], "title": page["title"]}] if page else []) + \
                [{"url": r["url"], "title": r["title"]} for r in results[:4] if not page or r["url"] != page["url"]]
            return chatmod.web_search_context(q, results[:5], page), sources[:4]
        if not link:
            return "", []
    await ws.send_json({"t": "web", "msg": f"🔗 čítam {urlparse(link).hostname}"})
    try:
        page = await webmod.fetch_page(link)
    except webmod.WebError as e:
        return chatmod.web_error_context(link, str(e)), []
    return chatmod.web_page_context(page), [{"url": page["url"], "title": page["title"]}]


async def _tool_context(ws: WebSocket, question: str, history: list[dict[str, Any]], st: dict[str, Any],
                        url: str, model: str, key: str | None) -> str:
    """MCP zdroje: keď otázka potrebuje údaje (počasie…), model vyberie nástroj, zavolá sa a výsledok
    ide k otázke ako blok [Údaje …]. Bežné otázky neprejdú predvýberom a nečakajú."""
    sids = toolsmod.candidates(question, history, st["tools"])
    if not sids:
        return ""
    avail: list[tuple[str, dict[str, Any]]] = []
    for sid in sids:
        try:
            avail += [(sid, t) for t in await toolhub.tools(sid)]
        except (toolsmod.ToolError, asyncio.TimeoutError) as e:
            log.warning("zdroj %s nedostupný: %s", sid, e)
            return toolsmod.error_block(toolsmod.REGISTRY[sid], "zdroj sa nespustil")
    try:
        txt = "".join([t async for t in llm.stream_chat(
            url, model, toolsmod.plan_messages(question, history, avail, st["home_location"]),
            max_tokens=150, temperature=0.0, timeout=20, key=key)])
    except llm.LLMError as e:
        log.warning("výber nástroja zlyhal: %s", e)
        return ""
    plan = toolsmod.parse_plan(txt, avail, question=question)
    log.info("nástroj pre „%s“: %s", question[:60], plan or txt.strip()[:120])
    if not plan:
        return ""
    sid, name, args = plan
    src = toolsmod.REGISTRY[sid]
    if "miesto" in {k for s_, t in avail if t["name"] == name for k in t["schema"].get("properties", {})}:
        args.setdefault("miesto", st["home_location"])
    await ws.send_json({"t": "web", "msg": f"{src.label} {src.name.split(' (')[0].lower()}: "
                                           f"{args.get('miesto') or args.get('child') or ''}".rstrip(": ")})
    try:
        text = await toolhub.call(sid, name, args)
    except (toolsmod.ToolError, asyncio.TimeoutError) as e:
        log.warning("nástroj %s.%s zlyhal: %s", sid, name, e)
        return toolsmod.error_block(src, str(e) or "časový limit")
    return toolsmod.context_block(src, text, question=question)


async def _reply_direct(ws: WebSocket, conv: int, question: str, text: str, speak: bool, st: dict[str, Any],
                        spoken: str | None = None) -> None:
    """Odpoveď bez jazykového modelu (navigácia): rovnaký priebeh správ ako pri bežnej odpovedi."""
    qid = db.add_message(conv, "user", question)
    await ws.send_json({"t": "start", "conversation": conv, "question_id": qid, "source": "navigácia",
                        "external": False})
    await ws.send_json({"t": "token", "text": text})
    mid = db.add_message(conv, "assistant", text, "navigácia", False, 0)
    await ws.send_json({"t": "done", "id": mid, "model": "navigácia", "external": False, "ms": 0, "first_ms": 0,
                        "stopped": False, "sources": []})
    if not speak:
        return
    if db.get_devices()["speaker"]["enabled"]:
        sp = _Speaker(ws, st["voice_output"])
        sp.feed(spoken or text, final=True)
        try:
            await sp.task
        except asyncio.CancelledError:
            await sp.stop()
            raise
    with contextlib.suppress(Exception):
        await ws.send_json({"t": "speech_done"})


_DIVERTED: set[int] = set()            # rozhovor odbočil od receptu (film…) – „ok“ neposúva krok
_MEANING: dict[int, str] = {}          # rozhovor -> [Pokyn: otázka znamená …] pre túto otázku (určil model)
_CHOOSING: dict[int, list[int]] = {}   # rozhovor -> id postupov, medzi ktorými sa hlava pýta „ktorý recept?“


_FRESH: dict[int, float] = {}          # rozhovor zo scenára („nový rozhovor“) -> od kedy; staršie recepty nevidí


def _visible(g: guidemod.Guide | None) -> bool:
    start = _FRESH.get(db.current_conversation())
    return g is not None and (start is None or g.updated >= start)


def _open_guides() -> list[guidemod.Guide]:
    return [g for g in (guidemod.Guide.from_row(r) for r in db.open_guides()) if _visible(g)]


async def _guide_from_history(g: guidemod.Guide | None, history: list[dict[str, Any]], llm_args: tuple,
                              need_items: bool = False) -> guidemod.Guide | None:
    """Recept z tohto rozhovoru (ak je iný než rozrobený, založí sa nový postup), inak rozrobený.
    Nový postup: model určí názov a prepíše kroky na krátke hovorené pokyny („Daj variť zemiaky…“)."""
    plan = guidemod.find_plan(history)
    if plan and (plan[1] or not need_items):
        opened = _open_guides()
        for og in opened:
            if og.steps == plan[2] or og.source_steps == plan[2]:
                return og
        title, items, steps = plan
        url, model, key = llm_args
        if url:
            q = next((m["text"] for m in reversed(history) if m["role"] == "user"), title)
            try:
                txt = "".join([t async for t in llm.stream_chat(
                    url, model, guidemod.spoken_messages(q, items, steps), max_tokens=900, temperature=0.2,
                    timeout=40, key=key)])
                name, steps = guidemod.parse_spoken(txt, steps)
                title = name or title
                log.info("navigácia – nový postup „%s“, %d krokov", title, len(steps))
            except llm.LLMError as e:
                log.warning("navigácia: prepis krokov zlyhal: %s", e)
        for og in opened:                          # rovnaký recept rozrobený predtým – starý sa uzavrie
            if og.title.lower() == title.lower():
                og.done = True
                _save_guide(og)
        ng = guidemod.Guide(items, steps, title=title)
        ng.id = db.save_guide({"title": title, "items": items, "steps": steps, "source": plan[2]})
        return ng
    return g if g and not g.done and (g.items or not need_items) else None


def _active_guide() -> guidemod.Guide | None:
    r = db.active_guide()
    g = guidemod.Guide.from_row(r) if r else None
    return g if _visible(g) else None


def _save_guide(g: guidemod.Guide) -> None:
    db.update_guide(g.id, g.i, awaiting=g.awaiting, question=g.question, done=g.done, notes=g.notes)


async def _guide_step(ws: WebSocket, conv: int, question: str, history: list[dict[str, Any]], speak: bool,
                      st: dict[str, Any], url: str, model: str, key: str | None) -> bool:
    """Navigácia podľa receptu/návodu („naviguj ma“, „hotovo“, „zopakuj“, „späť“, „koniec“, „robím tú tortu,
    cesto už mám“). Stav je v DB – pokračuje sa aj na druhý deň. True = vybavené bez bežnej odpovede."""
    if (what := guidemod.read_request(question)) is not None:    # „prečítaj mi suroviny / recept / to“
        got = guidemod.read_text(history, what)
        if not got:
            await _reply_direct(ws, conv, question, "Nemám tu žiadnu dlhšiu odpoveď, ktorú by som ti prečítal."
                                if what == "all" else "V poslednej odpovedi také niečo nemám.", speak, st)
            return True
        note, text = got
        voiced = speak and db.get_devices()["speaker"]["enabled"]
        await _reply_direct(ws, conv, question, f"🔊 {note}" if voiced else text, speak, st, spoken=text)
        return True
    llm_args = (url, model, key)
    guides = _open_guides()
    g = guides[0] if guides else None
    if conv in _CHOOSING:                           # odpoveď na „ktorý recept teraz robíme?“
        ids = _CHOOSING.pop(conv)
        pick = guidemod.pick_guide(question, [x for x in guides if x.id in ids])
        if pick:
            await _reply_direct(ws, conv, question, guidemod.resume_text(pick), speak, st)
            _save_guide(pick)                       # naposledy použitý = aktívny
            return True
    named = guidemod.pick_guide(question, guides[1:]) if len(guides) > 1 and len(question.split()) > 1 else None
    if named and guidemod.RESUME_RE.search(question):   # „robím tú tortu…“ – iný rozrobený recept
        g = named
        _save_guide(g)
    cmd = guidemod.control(question, g, diverted=conv in _DIVERTED)
    if not cmd:
        _MEANING.pop(conv, None)
        if g and not g.done and time.time() - g.updated < 12 * 3600:   # k receptu, alebo iná téma (recept počká)
            last = ((history[-2]["text"], history[-1]["text"])
                    if len(history) >= 2 and history[-1]["role"] == "assistant" else None)
            on = None
            if url:   # model najprv pochopí otázku: o čom je (predmet) a či patrí k receptu
                try:
                    txt = "".join([t async for t in llm.stream_chat(
                        url, model, guidemod.topic_messages(g, question, last), max_tokens=160, temperature=0.0,
                        timeout=15, key=key)])
                    on, subj, standalone = guidemod.parse_topic(txt)
                    log.info("navigácia – téma: %s", txt.strip()[:160])
                    if note := guidemod.meaning_note(subj, standalone):
                        _MEANING[conv] = note
                except llm.LLMError as e:
                    log.warning("navigácia: určenie témy zlyhalo: %s", e)
            if on is None:                          # záloha bez modelu: kľúčové slová
                on = guidemod.relevant(question, g, on_topic=conv not in _DIVERTED)
            if on:
                _DIVERTED.discard(conv)
            else:
                _DIVERTED.add(conv)
        return False
    _DIVERTED.discard(conv)
    if named and cmd in ("next", "position"):
        cmd = "position"
    elif (cmd == "position" or (cmd == "start" and not guidemod.find_plan(history))) and len(guides) > 1 \
            and not named and time.time() - g.updated > guidemod.IDLE_RESUME_S:
        _CHOOSING[conv] = [x.id for x in guides[:3]]    # viac rozrobených receptov – spýtaj sa
        await _reply_direct(ws, conv, question, guidemod.choose_question(guides), speak, st)
        return True
    if cmd == "slow":                               # „pomalšie“ – po jednej položke s potvrdením
        if guidemod.slow_target(history) == "steps" and (sg := await _guide_from_history(g, history, llm_args)):
            g = sg
            g.i, g.awaiting, g.question = 0, False, None
            reply = "Dobre, pomalšie, po jednom kroku. Po každom mi povedz hotovo. " + g.say()
            _save_guide(g)
        elif (sg := await _guide_from_history(g, history, llm_args, need_items=True)):
            g = sg
            reply = g.begin_items(slow=True)
            _save_guide(g)
        else:
            return False
    elif cmd == "items":                            # suroviny po jednej („máš?“ – „mám / nemám“)
        g = await _guide_from_history(g, history, llm_args, need_items=True)
        if g:
            reply = g.begin_items()
            _save_guide(g)
        else:
            reply = "Nemám recept so surovinami. Vypýtaj si najprv recept a potom povedz hovor mi suroviny po jednej."
    elif cmd == "item_reply":                       # „nemám parmezán“ / „nemám nič také“ – poradí model
        ans, solved, note = "", True, ""
        if url:
            try:
                txt = "".join([t async for t in llm.stream_chat(
                    url, model, guidemod.item_messages(g, question), max_tokens=220, temperature=0.2,
                    timeout=25, key=key)])
                ans, solved, note = guidemod.parse_item_reply(txt)
                log.info("navigácia – surovina: %s", txt.strip()[:160])
            except llm.LLMError as e:
                log.warning("navigácia: model nedostupný: %s", e)
        if not ans:
            ans, solved = "Skús to bez toho alebo niečím podobným.", True
        item = g.items[g.item_k]
        if not g.awaiting and not solved and "?" not in ans:   # model sa nespýtal – nečakaj na odpoveď
            solved = True
        if solved:
            g.notes = [n for n in g.notes if not n.startswith(item.split()[0])] + [note or f"{item}: chýba"]
            reply = f"{ans} {g.next()}"
        else:
            g.awaiting, g.question = True, ans
            reply = ans
        _save_guide(g)
    elif cmd == "start":
        plan = guidemod.find_plan(history)
        if plan:
            g = await _guide_from_history(g, history, llm_args)
            reply = g.begin()
            _save_guide(g)
        elif g and not g.done:                      # recept je z iného rozhovoru (napr. včera)
            reply = guidemod.resume_text(g)
            _save_guide(g)
        else:
            reply = ("Zatiaľ nemám recept ani návod, podľa ktorého by som ťa viedol. Vypýtaj si ho, napríklad "
                     "recept na bolonské špagety, a potom povedz naviguj ma.")
    elif cmd == "position":                         # návrat k postupu: kde pokračovať, rozhodne model
        pos, ask = None, None
        if url:
            try:
                txt = "".join([t async for t in llm.stream_chat(
                    url, model, guidemod.position_messages(g, question), max_tokens=120, temperature=0.0,
                    timeout=20, key=key)])
                pos, ask = guidemod.parse_position(txt, g)
                log.info("navigácia – kde pokračovať: %s", txt.strip()[:120])
            except llm.LLMError as e:
                log.warning("navigácia: model nedostupný: %s", e)
        if pos is not None:
            fresh = time.time() - g.updated < guidemod.IDLE_RESUME_S
            g.i, g.awaiting, g.question = pos, False, None
            reply = g.say() if fresh else guidemod.resume_text(g)
        elif ask:
            g.awaiting, g.question = True, ask
            reply = ask
        else:
            g.awaiting, g.question = False, None
            reply = guidemod.resume_text(g)
        _save_guide(g)
    elif cmd == "next":
        reply = g.next()
        _save_guide(g)
    elif cmd == "back":
        reply = g.back()
        _save_guide(g)
    elif cmd == "skip_items":                       # „mám všetko“
        reply = g.skip_items()
        _save_guide(g)
    elif cmd == "go":                               # „ideme na to“ počas navigácie: od surovín ku krokom
        if (p := guidemod.find_plan(history)) and p[2] != g.steps and g.source_steps != p[2]:
            g = await _guide_from_history(g, history, llm_args)
            reply = g.begin()
        else:
            reply = g.skip_items() if g.i < 0 else g.say()
        _save_guide(g)
    elif cmd == "back_to":                          # „vráťme sa k receptu“
        reply = f"Dobre, späť k receptu {g.title}. " + (guidemod.clarify(g) if g.i >= 0 or g.item_k is not None
                                                         else g.say())
        _save_guide(g)
    elif cmd == "clarify":                          # „čo či mám?“ – vysvetli, na čo sa hlava pýta
        reply = guidemod.clarify(g)
    elif cmd == "repeat":
        reply = g.say()
        _save_guide(g)
    else:
        g.done = True
        _save_guide(g)
        reply = "Dobre, navigáciu končím."
    log.info("navigácia %s: %s", cmd, reply[:80])
    await _reply_direct(ws, conv, question, reply, speak, st)
    return True


_BG: set[asyncio.Task] = set()


def _bg(coro) -> None:
    """Úloha na pozadí, ktorá dobehne aj po odpovedi (drží sa referencia, aby ju GC nezrušil)."""
    t = asyncio.create_task(coro)
    _BG.add(t)
    t.add_done_callback(_BG.discard)


async def _plan_motion(question: str, url: str, model: str, key: str | None
                       ) -> tuple[list[dict[str, Any]], list[tuple[str, float]]]:
    """Pohyb z chatu: krátka otázka modelu len na akcie (JSON) -> príkazy Arduina."""
    try:
        txt = "".join([t async for t in llm.stream_chat(url, model, moves.extract_messages(question),
                                                        max_tokens=200, temperature=0.0, timeout=20, key=key)])
    except llm.LLMError as e:
        log.warning("parser pohybov zlyhal: %s", e)
        return [], []
    actions = moves.parse_actions(txt)
    cmds = moves.to_commands(actions, db.get_settings()["motion_flip"])
    if cmds:                                  # hneď, nečaká sa na dopísanie odpovede
        log.info("pohyb z chatu: %s -> %s", moves.describe(actions), [c for c, _ in cmds])
        _bg(_run_motion(cmds))
    return actions, cmds


async def _run_motion(cmds: list[tuple[str, float]]) -> bool:
    for cmd, pause in cmds:
        if "{L}" in cmd:                       # P nastavuje aj viečka – nechaj ich, kde sú
            r = await senses.raw("GET", "/motion", timeout=3)
            lid = round((r.json().get("targets") or {}).get("LR", 0)) if r is not None else 0
            cmd = cmd.replace("{L}", str(lid))
        r = await senses.raw("POST", "/motion", json={"cmd": cmd}, timeout=6)
        if r is None or not r.json().get("ok"):
            log.warning("pohyb %s zlyhal: %s", cmd, r.json() if r is not None else "senses nebeží")
            return False
        if pause:
            await asyncio.sleep(pause)
    return True


async def _answer(ws: WebSocket, question: str, speak: bool = False, voice_output: str | None = None) -> None:
    """Jedna odpoveď: uloží otázku, streamuje tokeny (a vety do reči), uloží odpoveď (aj prerušenú)."""
    st = db.get_settings()
    url, model, key = config.llm_target(st)
    src = st["llm_sources"].get(st["llm_source"], {})
    external = llm.is_external(url) if url else False
    conv = db.current_conversation()
    history = db.messages(conv, limit=2 * int(st["context_turns"]) + 2)
    scene = await senses.scene()
    examples = db.prompt_examples("chat", int(st["llm_examples"]))
    if await _guide_step(ws, conv, question, history, speak, st, url, model, key):
        return
    web_ctx, sources = ("", [])
    if url:
        try:
            web_ctx, sources = await _web_context(ws, question, history, st, url, model, key)
            if any(s.get("via") == "openai" for s in sources):   # otázka odišla mimo domácej siete
                external = True
        except Exception:  # noqa: BLE001 – internet nesmie zhodiť chat
            log.exception("internet zlyhal")
        try:
            tool_ctx = await _tool_context(ws, question, history, st, url, model, key)
            web_ctx = "\n".join(x for x in (web_ctx, tool_ctx) if x)
            if tool_ctx:   # otázka na údaje (škola, počasie…) nepatrí k receptu – recept len počká
                _DIVERTED.add(conv)
                _MEANING.pop(conv, None)
        except Exception:  # noqa: BLE001 – zdroj údajov nesmie zhodiť chat
            log.exception("zdroj údajov zlyhal")
    ag = _active_guide()
    if ag is not None and time.time() - ag.updated < 12 * 3600 and not chatmod.wants_detail(question):   # otázka počas navigácie – celý postup a krok
        last = None
        if len(question.split()) <= 8 and len(history) >= 2 and history[-1]["role"] == "assistant":
            last = (history[-2]["text"], history[-1]["text"])
        gctx = guidemod.side_note(ag) if conv in _DIVERTED else guidemod.context(ag, last)
        if conv in _MEANING:
            gctx += "\n" + _MEANING.pop(conv)
        web_ctx = "\n".join(x for x in (web_ctx, gctx) if x)
    detailed = chatmod.wants_detail(question)     # recept/návod: celý postup + odkaz na hľadanie s obrázkami
    if detailed and not sources and (link := chatmod.search_link(question)):
        sources = [link]
    can_move, motion_task = None, None
    mr = await senses.raw("GET", "/motion", timeout=3)
    if mr is not None:
        ms = mr.json()
        can_move = bool(ms.get("connected") and ms.get("ready"))
        if can_move and url and moves.wants_motion(question):     # beží súbežne s odpoveďou
            motion_task = asyncio.create_task(_plan_motion(question, url, model, key))
    msgs = chatmod.build_messages(st["system_prompt"], history, question, scene, int(st["context_turns"]), examples,
                                  head_name=st["head_name"], user_name=st["user_name"], web=web_ctx,
                                  internet=bool(st["internet"]) and config.INTERNET_FEATURE, can_move=can_move,
                                  detail=chatmod.detail_hint(question) if detailed else "")
    qid = db.add_message(conv, "user", question)
    await ws.send_json({"t": "start", "conversation": conv, "question_id": qid,
                        "source": src.get("name") or st["llm_source"], "external": external})
    if not url:
        await ws.send_json({"t": "error", "msg": f"Zdroj „{src.get('name')}“ nemá nastavenú adresu (Nastavenia → Jazykový model)."})
        return
    parts: list[str] = []
    sent = ""
    reminders_ok = None
    t0 = asyncio.get_running_loop().time()
    first_ms = None
    stopped = False
    if speak and not db.get_devices()["speaker"]["enabled"]:
        speak = False                     # reproduktor vypnutý = hlava ticho nehovorí (ani cez prehliadač)
        await ws.send_json({"t": "speech_done"})   # bez hlášky, len nech prehliadač nečaká na reč
    speaker = _Speaker(ws, voice_output or st["voice_output"]) if speak else None
    await senses.scene_pause(max(180, 300 * _SCENE_HOLD))
    try:
        async for tok in llm.stream_chat(url, model, msgs, key=key, max_tokens=1500 if detailed else 400,
                                         temperature=0.3 if detailed else 0.6):   # recept: menej vymýšľania
            if first_ms is None:
                first_ms = round((asyncio.get_running_loop().time() - t0) * 1000)
            parts.append(tok)
            vis = chatmod.visible_text("".join(parts))        # značky <pripomienka> sa neukazujú
            vis = chatmod.drop_intro(vis, st["head_name"], question)   # „Som Hlava, …“ bez otázky na meno
            if vis.startswith(sent) and len(vis) > len(sent):
                delta, sent = vis[len(sent):], vis
                await ws.send_json({"t": "token", "text": delta})
                if speaker and not detailed:          # dlhý postup/kód sa nečíta celý (pozri koniec)
                    if chatmod.is_written(vis):       # nečakane dlhá odpoveď – zvyšok len na obrazovku
                        detailed = True
                    else:
                        speaker.feed(delta)
        clean, reminders = chatmod.extract_reminders("".join(parts))
        clean = chatmod.drop_intro(clean, st["head_name"], question) or clean
        if clean.startswith(sent.strip()) and len(clean) > len(sent.strip()):   # zadržaný koniec („3 < 5“)
            rest = clean[len(sent.strip()):]
            await ws.send_json({"t": "token", "text": rest})
            if speaker and not detailed:
                speaker.feed(rest)
        if chatmod.wants_reminder(question):
            # spoľahlivejšie: samostatná krátka otázka len na pripomienku (chat model značku občas vynechá)
            try:
                tag = "".join([t async for t in llm.stream_chat(
                    url, model, chatmod.reminder_extract_messages(question), max_tokens=80,
                    temperature=0.0, timeout=20, key=key)]).strip()
                found = chatmod.extract_reminders(tag)[1]
                if found:
                    if not reminders:
                        log.info("pripomienka doplnená parserom: %s", found)
                    # do histórie s presnou značkou z parsera (model ju vidí; ⏰ v chate sa z nej počíta)
                    parts[:] = [chatmod.REMINDER_RE.sub("", "".join(parts)).rstrip(),
                                " " + chatmod.REMINDER_RE.search(tag).group(0)]
                    reminders = found
            except llm.LLMError as e:
                log.warning("parser pripomienok zlyhal: %s", e)
        elif reminders:
            log.info("pripomienka zahodená (otázka nežiada nič neskôr): %s", reminders)
            reminders, reminders_ok = [], False
        if motion_task:
            actions, cmds = await motion_task
            motion_task = None
            if cmds:
                await ws.send_json({"t": "motion_set", "desc": moves.describe(actions)})
        schedule_reminders(reminders)
        for sec, _ in reminders:              # spätná väzba: kedy sa hlava ozve
            at = time.localtime(time.time() + sec)
            await ws.send_json({"t": "reminder_set", "in_s": sec, "at": f"{at.tm_hour}:{at.tm_min:02d}"})
        if speaker:
            if detailed:   # recept/kód/dlhý text: nahlas len krátka veta, celé je na obrazovke
                speaker.feed(chatmod.spoken_hint(clean) if chatmod.is_written(clean) else clean)
            speaker.feed("", final=True)
    except asyncio.CancelledError:
        stopped = True
    except llm.LLMError as e:
        await ws.send_json({"t": "error", "msg": f"{src.get('name') or 'Model'}: {e}"})
    except Exception as e:  # noqa: BLE001 – chyba nesmie zhodiť chat
        log.exception("chat zlyhal")
        with contextlib.suppress(Exception):
            await ws.send_json({"t": "error", "msg": f"Chyba: {type(e).__name__}"})
    finally:
        await senses.scene_pause(300 if _SCENE_HOLD else 0)    # počas scenára ostáva popis scény vypnutý
    raw = "".join(parts).strip()
    raw = chatmod.drop_intro(raw, st["head_name"], question) or raw
    looped = chatmod.collapse_repeats(raw) != raw
    raw = chatmod.collapse_repeats(raw)   # zacyklenie („čierny čierny…“) sa do histórie neuloží
    text = chatmod.extract_reminders(raw)[0].strip()
    if reminders_ok is False:                 # zahodená pripomienka – neukladaj ani značku
        raw = text
    ms = round((asyncio.get_running_loop().time() - t0) * 1000)
    if text:
        # do DB s presnou značkou <pripomienka> (model v histórii vidí, ako to robí správne);
        # prehliadaču ide vždy bez nej (_msg_out)
        mid = db.add_message(conv, "assistant", (raw if not stopped else text + " …"), model or src.get("name"),
                             external, ms, sources=sources)
        with contextlib.suppress(Exception):   # prehliadač mohol medzitým odísť
            await ws.send_json({"t": "done", "id": mid, "model": model or src.get("name"), "external": external,
                                "ms": ms, "first_ms": first_ms, "stopped": stopped, "sources": sources,
                                **({"text": text} if looped else {})})   # prehliadač nahradí zacyklený text
    elif stopped:
        with contextlib.suppress(Exception):
            await ws.send_json({"t": "done", "id": None, "stopped": True, "ms": ms})
    if speaker:
        if stopped or not text:
            await speaker.stop()
        else:
            speaker.feed("", final=True)      # aj po chybe modelu: dohovor, čo prišlo
            try:
                await speaker.task            # dohovorí (Stop ho preruší cez cancel)
            except asyncio.CancelledError:
                await speaker.stop()
                raise
            except Exception:  # noqa: BLE001
                log.exception("reč zlyhala")
        with contextlib.suppress(Exception):
            await ws.send_json({"t": "speech_done"})
    if stopped:
        raise asyncio.CancelledError


# ---------- scenár (video): povedz / pohyb / kamera / spýtaj sa … krok po kroku ----------
async def _wait_speech(ws: WebSocket, spoke: bool, text: str = "") -> None:
    """Počká, kým hlava dohovorí; bez reči nechá čas na prečítanie textu v chate."""
    await asyncio.sleep(0.2)
    while (left := _PLAY_UNTIL.get(id(ws), 0.0) - time.monotonic()) > 0:
        await asyncio.sleep(min(left, 0.5))
    if not spoke and text:
        await asyncio.sleep(min(8.0, max(1.5, len(text) * 0.05)))


async def _speak_only(ws: WebSocket, text: str, st: dict[str, Any]) -> bool:
    if not db.get_devices()["speaker"]["enabled"]:
        return False
    sp = _Speaker(ws, st["voice_output"])
    sp.feed(text, final=True)
    try:
        await sp.task
    except asyncio.CancelledError:
        await sp.stop()
        raise
    return not sp.failed          # reč zlyhala -> scenár nechá čas na prečítanie


async def _scenario_move(text: str, st: dict[str, Any], ws: Any = None) -> str:
    """Pohyb zo scenára: pevné tvary bez modelu, inak parser s modelom. Vráti chybu alebo ""."""
    actions = moves.parse_simple(text)
    if not actions:
        url, model, key = config.llm_target(st)
        if url:
            try:
                txt = "".join([t async for t in llm.stream_chat(url, model, moves.extract_messages(text),
                                                                max_tokens=200, temperature=0.0, timeout=20,
                                                                key=key)])
                actions = moves.parse_actions(txt)
            except llm.LLMError as e:
                log.warning("scenár – parser pohybov zlyhal: %s", e)
    cmds = moves.to_commands(actions, st["motion_flip"])
    if not cmds:
        return f"pohyb „{text}“ nepoznám"
    if ws is not None:                   # ukáž ovládač pohybu (posuvník / tlačidlo), ktorý sa práve použije
        for a in actions[:1]:
            if a.get("typ") in _MOVE_SPOTS:
                await _show(ws, _MOVE_SPOTS[a["typ"]], max(1.5, sum(p for _, p in cmds) + 0.5))
    r = await senses.raw("GET", "/motion", timeout=3)
    if r is None or not (r.json().get("connected") and r.json().get("ready")):
        return "ovládanie pohybu nie je pripojené"
    log.info("scenár – pohyb: %s -> %s", moves.describe(actions), [c for c, _ in cmds])
    return "" if await _run_motion(cmds) else "pohyb zlyhal"


_MOVE_SPOTS = {"zmurkni": "žmurk", "naklon": "náklon", "pozri": "otočenie", "prikyvni": "sklon",
               "pokrut": "otočenie", "vieka": "viečka", "stred": "stred", "rozhliadni": "rozhliadni",
               "ukazka": "ukážka", "oci": "oči"}


async def _show(ws: Any, what: str, sec: float) -> None:
    """Farebný štvorec nad prvkom na Prehľade (prehliadač ho nájde podľa mena)."""
    await ws.send_json({"t": "scenario_show", "what": what, "ms": round(sec * 1000)})


async def _scenario_camera(ws: WebSocket, on: bool) -> str:
    await _show(ws, "kamera", 2.0)       # ukáže, kde sa kamera zapína – a „stlačí“ to
    await asyncio.sleep(1.0)
    db.set_device_enabled("camera", on)
    res = await senses.set_device("camera", on)
    await ws.send_json({"t": "scenario_camera", "on": on})
    return "" if res is not None else "služba senses nebeží"


async def _scenario_set(ws: Any, arg: str) -> str:
    try:
        what, val = scenariomod.set_arg(arg)
    except scenariomod.ScenarioError as e:
        return str(e)
    await _show(ws, what, 2.2)
    await asyncio.sleep(0.6)
    await ws.send_json({"t": "scenario_set", "what": what, "value": val})
    await asyncio.sleep(1.4)
    return ""


async def _scenario_action(ws: Any, kind: str, arg: str, st: dict[str, Any], delay: float = 0.0) -> str:
    if delay:
        await asyncio.sleep(delay)
    if kind == "gesto":                  # prirodzený pohyb počas reči – bez zvýraznenia ovládača
        return await _scenario_move(arg, st)
    if kind == "kamera":
        v = scenariomod._f(arg)
        return await _scenario_camera(ws, not re.search(r"vypn|zastav|off|nie", v))
    if kind in ("ukaz", "ukaž", "ukáž", "ukáz"):
        what, sec = scenariomod.show_arg(arg)
        await _show(ws, what, sec)
        return ""
    if kind == "nastav":
        return await _scenario_set(ws, arg)
    return await _scenario_move(arg, st, ws)


class _Fan:
    """Scenár spustený z konzoly: hrá sa v otvorenom chate prehliadača (video), konzola dostáva priebeh."""

    def __init__(self, primary: WebSocket, mirrors: list[WebSocket]):
        self.primary, self.mirrors = primary, mirrors

    async def send_json(self, m: dict[str, Any]) -> None:
        await self.primary.send_json(m)
        if m.get("t") != "audio":
            for w in self.mirrors:
                with contextlib.suppress(Exception):
                    await w.send_json(m)


_SCN: dict[str, Any] = {"task": None, "next": asyncio.Event(), "owner": None}   # jeden scenár naraz


async def _start_scenario(ws: WebSocket, text: str, from_cli: bool) -> None:
    try:
        steps = scenariomod.parse(text[:100_000])
    except scenariomod.ScenarioError as e:
        await ws.send_json({"t": "scenario_end", "ok": False, "msg": str(e)})
        return
    await _stop_scenario()
    voice = None
    target: Any = ws
    if from_cli:
        browsers = [w for w in CHAT_CLIENTS if w is not ws]
        if browsers:   # posledný otvorený chat v prehliadači – tam sa scenár ukáže aj zahrá
            target = _Fan(browsers[-1], [ws])
            await ws.send_json({"t": "scenario_info", "msg": "hrá sa v otvorenom chate v prehliadači – zvuk ide "
                                "z počítača; ak nič nepočuť, klikni raz do stránky Prehľad (prehliadač bez "
                                "kliknutia zvuk blokuje)"})
        else:          # bez prehliadača: reč do zosilňovača Pi
            voice = "pi"
            await ws.send_json({"t": "scenario_info", "msg": "prehliadač nie je otvorený – reč ide do reproduktora Pi (ak je zapojený); otvor Prehľad, ak chceš scenár vidieť v chate"})
    _SCN["next"] = asyncio.Event()
    _SCN["owner"] = ws
    _SCN["task"] = asyncio.create_task(_run_scenario(target, steps, _SCN["next"], voice))


async def _stop_scenario() -> None:
    t = _SCN.get("task")
    if t and not t.done():
        t.cancel()
        with contextlib.suppress(BaseException):
            await t
    _SCN["task"] = None


async def _scenario_desk(ws: Any, arg: str) -> str:
    """Krok „plocha: …“ – prehliadač prepne na plochu, ukáže miesto kliknutia, hlava ovláda myš/klávesnicu."""
    act, val = scenariomod.desk_arg(arg)
    await ws.send_json({"t": "scenario_view", "view": "desk"})
    if not deskmod.available():
        return "plocha nebeží (grafické sedenie Pi)"
    try:
        if act == "show":
            await asyncio.sleep(0.8)
        elif act == "run":
            desk.launch(val)
            await asyncio.sleep(2.5)                     # kým sa okno otvorí
        elif act in ("click", "double", "right", "move"):
            x, y = val
            await ws.send_json({"t": "scenario_point", "x": x, "y": y, "ms": 1600})
            await desk.move(x, y)
            if act != "move":
                await asyncio.sleep(0.25)
                await desk.click("right" if act == "right" else "left", double=act == "double")
            await asyncio.sleep(0.6)
        elif act == "type":
            await desk.type(val)
            await asyncio.sleep(0.4)
        elif act == "key":
            await desk.key(val)
            await asyncio.sleep(0.6)
        elif act == "close":
            await desk.close(val)
            await asyncio.sleep(0.6)
    except (OSError, RuntimeError, ValueError) as e:
        return f"plocha: {e}"[:200]
    return ""


_SCENE_HOLD = 0      # beží scenár: popis scény (VLM) stojí – jeho načítanie (~30 s) zamrazí senses aj reč


async def _hold_scene() -> None:
    while True:
        await senses.scene_pause(300)
        await asyncio.sleep(120)


async def _run_scenario(ws: Any, steps: list[scenariomod.Step], next_evt: asyncio.Event,
                        voice: str | None = None) -> None:
    global _SCENE_HOLD
    _SCENE_HOLD += 1
    holder = asyncio.create_task(_hold_scene())
    try:
        await _run_scenario_steps(ws, steps, next_evt, voice)
    finally:
        holder.cancel()
        _SCENE_HOLD -= 1
        if not _SCENE_HOLD:
            with contextlib.suppress(Exception):
                await senses.scene_pause(0)


async def _run_scenario_steps(ws: Any, steps: list[scenariomod.Step], next_evt: asyncio.Event,
                              voice: str | None = None) -> None:
    st = db.get_settings()
    if voice:
        st = {**st, "voice_output": voice}
    conv = db.current_conversation()
    warn, warns = "", []
    try:
        for i, step in enumerate(steps):
            await ws.send_json({"t": "scenario_step", "i": i, "n": len(steps), "line": step.line,
                                "text": step.text})
            warn = ""
            if step.kind == "new":
                conv = db.new_conversation()
                _FRESH[conv] = time.time()   # video začína načisto – rozrobené recepty sa nepripletú
                await ws.send_json({"t": "scenario_new"})
            elif step.kind == "say":
                text, acts = scenariomod.split_inline_timed(step.arg)
                est = len(text) * 0.07 if db.get_devices()["speaker"]["enabled"] else 0.0   # ~ dĺžka reči v s
                # akcia v strede vety -> keď tam hlas dôjde; na konci: gesto ku koncu vety, ostatné (box,
                # kamera, nastav) hneď na začiatku, aby sprevádzali celú vetu
                # gesto na konci vety ide až podľa skutočnej reči (odhad z dĺžky textu býval priskoro)
                tail = [(k, a) for k, a, f in acts if k == "gesto" and f >= 1.0]
                side = [asyncio.create_task(_scenario_action(
                            ws, k, a, st, delay=0.4 + f * est if f < 1.0 else 0.0))
                        for k, a, f in acts if not (k == "gesto" and f >= 1.0)]
                await ws.send_json({"t": "scenario_say"})
                # v chate ako bežná odpoveď hlavy (nič neprezrádza, že ide o scenár)
                src_name = st["llm_sources"].get(st["llm_source"], {}).get("name") or st["llm_source"]
                model_name = config.llm_target(st)[1] or src_name
                await ws.send_json({"t": "start", "conversation": conv, "source": src_name, "external": False})
                speech = asyncio.create_task(_speak_only(ws, text, st))
                t0 = time.monotonic()
                await asyncio.sleep(0.4)
                for w in re.findall(r"\S+\s*", text):     # text pribúda po slovách ako pri modeli
                    await ws.send_json({"t": "token", "text": w})
                    await asyncio.sleep(0.04)
                ms = round((time.monotonic() - t0) * 1000)
                mid = db.add_message(conv, "assistant", text, model_name, False, ms)
                await ws.send_json({"t": "done", "id": mid, "model": model_name, "external": False, "ms": ms,
                                    "first_ms": 400, "stopped": False, "sources": []})
                try:
                    spoke = await speech
                except asyncio.CancelledError:
                    speech.cancel()
                    raise
                await ws.send_json({"t": "speech_done"})
                if tail:     # tesne pred koncom poslednej vety (prehliadač už nahlásil dĺžky všetkých viet)
                    await asyncio.sleep(0.2)
                    while (left := _PLAY_UNTIL.get(id(ws), 0.0) - time.monotonic()) > 0.25:
                        await asyncio.sleep(min(left - 0.25, 0.5))
                    side += [asyncio.create_task(_scenario_action(ws, k, a, st)) for k, a in tail]
                await _wait_speech(ws, spoke, text)
                warn = "; ".join(e for e in await asyncio.gather(*side) if e)
            elif step.kind == "move":
                warn = await _scenario_move(step.arg, st, ws)
            elif step.kind == "mode":
                await ws.send_json({"t": "scenario_mode", "mode": step.arg})
                await asyncio.sleep(0.8)
            elif step.kind == "term":
                await ws.send_json({"t": "scenario_term"})        # prehliadač zobrazí terminál, ak je skrytý
                await term.type(step.arg)
                await term.settle()
            elif step.kind == "type":
                await ws.send_json({"t": "scenario_term"})
                await term.type(step.arg, enter=False)
            elif step.kind == "key":
                term.write(scenariomod.key_seq(step.arg) or "")
                await term.settle(quiet=0.8, timeout=5)
            elif step.kind == "desk":
                warn = await _scenario_desk(ws, step.arg)
            elif step.kind == "show":
                what, sec = scenariomod.show_arg(step.arg)
                await _show(ws, what, sec)
                await asyncio.sleep(sec)
            elif step.kind == "set":
                warn = await _scenario_set(ws, step.arg)
            elif step.kind == "camera":
                warn = await _scenario_camera(ws, step.arg == "on")
            elif step.kind in ("ask", "user"):
                # vyzerá ako otázka používateľa: prehliadač ju „napíše“ do poľa a odošle, potom odpovie hlava
                typing = min(4000, 400 + 45 * len(step.arg))
                await ws.send_json({"t": "scenario_ask", "text": step.arg, "ms": typing})
                await asyncio.sleep(typing / 1000 + 0.3)
                await _answer(ws, step.arg, True, st["voice_output"])
                await _wait_speech(ws, db.get_devices()["speaker"]["enabled"],
                                   (db.messages(db.current_conversation(), limit=1) or [{"text": ""}])[-1]["text"])
                await asyncio.sleep(1.0)          # sekunda ticha po odpovedi, potom ďalší krok
            elif step.kind == "pause" and step.arg == "pripomienka":
                pending = list(_REMINDERS.values())     # čaká, kým hlava pripomienku povie (najviac 2 min)
                if pending:
                    await asyncio.wait(pending, timeout=scenariomod.MAX_PAUSE)
                    await asyncio.sleep(0.2)
                    while (left := max(_PLAY_UNTIL.get(id(ws), 0.0), _PLAY_UNTIL.get(id(None), 0.0))
                           - time.monotonic()) > 0:
                        await asyncio.sleep(min(left, 0.5))
                    await asyncio.sleep(0.8)
                else:
                    warn = "žiadna pripomienka nečaká"
            elif step.kind == "pause":
                await asyncio.sleep(float(step.arg))
            elif step.kind == "wait":
                next_evt.clear()
                await ws.send_json({"t": "scenario_wait"})
                await next_evt.wait()
            if warn:
                warns.append(f"riadok {step.line}: {warn}")
                await ws.send_json({"t": "scenario_warn", "line": step.line, "msg": warn})
        await ws.send_json({"t": "scenario_end", "ok": True, "warn": "; ".join(warns[:3])})
    except asyncio.CancelledError:
        with contextlib.suppress(Exception):
            await ws.send_json({"t": "scenario_end", "ok": False, "msg": "zastavený"})
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("scenár zlyhal")
        with contextlib.suppress(Exception):
            await ws.send_json({"t": "scenario_end", "ok": False, "msg": f"{type(e).__name__}: {e}"[:200]})
    finally:
        _PLAY_UNTIL.pop(id(ws), None)


@app.websocket("/ws/chat")
async def ws_chat(ws: WebSocket):
    if not ws.session.get("user") or not _same_origin(ws.headers, ws.headers.get("host")):
        await ws.close(code=4401)
        return
    await ws.accept()
    cli = ws.query_params.get("cli") == "1"      # spusti_scenar z konzoly – nie je to chat v prehliadači
    if not cli:
        CHAT_CLIENTS.add(ws)
    await ws.send_json({"t": "hello", "v": templates.env.globals["v"]})   # verzia JS/CSS na serveri
    task: asyncio.Task | None = None
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("t") if isinstance(msg, dict) else None
            if kind == "scenario":
                if task and not task.done():
                    task.cancel()
                    with contextlib.suppress(BaseException):
                        await task
                await _start_scenario(ws, str(msg.get("text", "")), cli)
            elif kind == "scenario_next":
                _SCN["next"].set()
            elif kind == "ask":
                text = str(msg.get("text", "")).strip()
                if not text or len(text) > chatmod.MAX_QUESTION:
                    await ws.send_json({"t": "error", "msg": "Napíš otázku (najviac 2000 znakov)."})
                else:
                    if task and not task.done():    # skočil hlave do reči („pomalšie“) – staré sa zruší
                        task.cancel()
                        with contextlib.suppress(BaseException):
                            await task
                    task = asyncio.create_task(_answer(ws, text, bool(msg.get("speak"))))
            elif kind == "stop":
                if task and not task.done():
                    task.cancel()
                await _stop_scenario()
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        CHAT_CLIENTS.discard(ws)
        _PLAY_UNTIL.pop(id(ws), None)
        if _SCN.get("owner") is ws:              # konzola skončila (Ctrl+C) alebo zavrela stránku – scenár stop
            await _stop_scenario()
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task


@app.websocket("/ws/vnc")
async def ws_vnc(ws: WebSocket):
    """Plocha Pi pre noVNC: WebSocket <-> wayvnc na 127.0.0.1:5901 (len pre prihláseného)."""
    if not ws.session.get("user") or not _same_origin(ws.headers, ws.headers.get("host")):
        await ws.close(code=4401)
        return
    sub = "binary" if "binary" in ws.scope.get("subprotocols", []) else None
    try:
        reader, writer = await asyncio.open_connection(*deskmod.VNC)
    except OSError:
        await ws.accept(subprotocol=sub)
        await ws.close(code=4503, reason="plocha nebeží")
        return
    await ws.accept(subprotocol=sub)

    async def down() -> None:
        while data := await reader.read(65536):
            await ws.send_bytes(data)

    task = asyncio.create_task(down())
    try:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            if msg.get("bytes"):
                writer.write(msg["bytes"])
                await writer.drain()
            if task.done():
                break
    except (WebSocketDisconnect, ConnectionError, RuntimeError):
        pass
    finally:
        task.cancel()
        writer.close()
        with contextlib.suppress(Exception):
            await ws.close()


@app.websocket("/ws/term")
async def ws_term(ws: WebSocket):
    """Terminál hlavy: výstup PTY do xterm.js, vstup z klávesnice prihláseného používateľa."""
    if not ws.session.get("user") or not _same_origin(ws.headers, ws.headers.get("host")):
        await ws.close(code=4401)
        return
    await ws.accept()
    term.ensure()
    q = term.subscribe()
    await ws.send_json({"t": "out", "d": term.buf})

    async def pump() -> None:
        while True:
            chunk = await q.get()
            while not q.empty() and len(chunk) < 65536:     # zlúč, čo sa nazbieralo
                chunk += q.get_nowait()
            await ws.send_json({"t": "out", "d": chunk})

    sender = asyncio.create_task(pump())
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("t") if isinstance(msg, dict) else None
            if kind == "in" and isinstance(msg.get("d"), str):
                term.write(msg["d"][:4096])
            elif kind == "resize":
                with contextlib.suppress(TypeError, ValueError):
                    term.resize(msg.get("cols"), msg.get("rows"))
    except (WebSocketDisconnect, ValueError):
        pass
    finally:
        sender.cancel()
        term.unsubscribe(q)


# ---------- WebSocket pre prehliadač ----------
@app.websocket("/ws/live")
async def ws_live(ws: WebSocket):
    if not ws.session.get("user") or not _same_origin(ws.headers, ws.headers.get("host")):
        await ws.close(code=4401)
        return
    await ws.accept()
    q = senses.subscribe()

    async def pump():
        while True:
            await ws.send_json(await q.get())

    sender = asyncio.create_task(pump())
    try:
        while True:
            await ws.receive_text()  # klient posiela len ping
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        senses.unsubscribe(q)

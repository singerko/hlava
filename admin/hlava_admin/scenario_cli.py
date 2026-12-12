"""Spustenie scenára z konzoly (na Pi):  ./spusti_scenar < scenar.txt   alebo   ./spusti_scenar scenar.txt

Pripojí sa na chat bežiacej služby hlava-web (127.0.0.1:8000). Keď je v prehliadači otvorený Prehľad
s chatom, scenár sa hrá tam (na video), inak hlava hovorí do reproduktora Pi. Konzola vypisuje priebeh;
krok „čakaj“ potvrdíš Enterom, Ctrl+C scenár zastaví.

Prihlásenie: podpíše si session cookie kľúčom z dátového adresára (číta ho len vlastník – teda ten, kto sa
na Pi prihlásil cez SSH). Heslo netreba.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys
import time


def _cookie() -> str:
    import itsdangerous

    from .core.auth import session_secret
    from .core.db import DB

    rows = DB()._q("SELECT username FROM user LIMIT 1")
    if not rows:
        sys.exit("V admine ešte nie je používateľ (najprv sa prihlás na webe).")
    data = base64.b64encode(json.dumps({"user": rows[0][0]}).encode())
    return itsdangerous.TimestampSigner(session_secret()).sign(data).decode()


def _tty_lines(loop: asyncio.AbstractEventLoop, q: asyncio.Queue) -> None:
    """Enter z terminálu (stdin môže byť súbor so scenárom, preto /dev/tty)."""
    try:
        tty = open("/dev/tty")
    except OSError:
        return
    loop.add_reader(tty.fileno(), lambda: (tty.readline(), q.put_nowait(True)))


async def run(text: str, port: int, auto_next: bool) -> int:
    from websockets.asyncio.client import connect

    host = f"127.0.0.1:{port}"
    headers = {"Cookie": f"hlava_session={_cookie()}", "Origin": f"http://{host}"}
    enter: asyncio.Queue = asyncio.Queue()
    _tty_lines(asyncio.get_running_loop(), enter)
    t0 = time.time()
    out = ""
    async with connect(f"ws://{host}/ws/chat?cli=1", additional_headers=headers, max_size=None) as ws:
        await ws.send(json.dumps({"t": "scenario", "text": text}))
        while True:
            m = json.loads(await ws.recv())
            t = m.get("t")
            el = f"{time.time() - t0:6.1f}s"
            if t == "scenario_info":
                print(f"ℹ {m['msg']}")
            elif t == "scenario_step":
                print(f"{el} [{m['i'] + 1}/{m['n']}] {m['text']}")
            elif t == "scenario_warn":
                print(f"{el}   ⚠ {m['msg']}")
            elif t == "token":
                out += m["text"]
            elif t == "done":
                if out.strip():
                    print(f"{el}   hlava: {' '.join(out.split())[:300]}")
                out = ""
            elif t in ("error", "audio_error"):
                print(f"{el}   ⚠ {m.get('msg')}")
            elif t == "scenario_wait":
                if auto_next:
                    await ws.send(json.dumps({"t": "scenario_next"}))
                    continue
                print(f"{el}   ⏸ čakám – stlač Enter (alebo Ďalej v prehliadači)")
                while not enter.empty():
                    enter.get_nowait()
                waiter = asyncio.create_task(enter.get())
                recv = asyncio.create_task(ws.recv())
                done, _ = await asyncio.wait({waiter, recv}, return_when=asyncio.FIRST_COMPLETED)
                if waiter in done:
                    recv.cancel()
                    await ws.send(json.dumps({"t": "scenario_next"}))
                else:   # Ďalej stlačené v prehliadači – správa už prišla, spracuj ju v ďalšom kole
                    waiter.cancel()
                    m2 = json.loads(recv.result())
                    if m2.get("t") == "scenario_step":
                        print(f"{time.time() - t0:6.1f}s [{m2['i'] + 1}/{m2['n']}] {m2['text']}")
                    elif m2.get("t") == "scenario_end":
                        m = m2
                        t = "scenario_end"
            if t == "scenario_end":
                if m.get("ok"):
                    print(f"{el} ✔ hotovo" + (f" (⚠ {m['warn']})" if m.get("warn") else ""))
                    return 0
                print(f"{el} ✘ {m.get('msg')}")
                return 1


def main() -> None:
    ap = argparse.ArgumentParser(prog="spusti_scenar", description="Spustí scenár hlavy (povedz:, pohyb:, …).")
    ap.add_argument("subor", nargs="?", help="súbor so scenárom (inak sa číta zo vstupu: < scenar.txt)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("HLAVA_PORT", 8000)))
    ap.add_argument("--bez-cakania", action="store_true", help="kroky „čakaj“ preskočí")
    ap.add_argument("--kontrola", action="store_true", help="len skontroluje scenár a vypíše kroky (hlava nič nerobí)")
    a = ap.parse_args()
    if a.subor:
        with open(a.subor, encoding="utf-8") as f:
            text = f.read()
    elif sys.stdin.isatty():
        ap.error("daj súbor so scenárom: ./spusti_scenar scenar.txt  alebo  ./spusti_scenar < scenar.txt")
    else:
        text = sys.stdin.read()
    if a.kontrola:
        from .core import moves, scenario
        try:
            steps = scenario.parse(text)
        except scenario.ScenarioError as e:
            sys.exit(f"✘ {e}")
        for i, st in enumerate(steps, 1):
            extra = ""
            if st.kind == "move":
                extra = "   -> " + (moves.describe(moves.parse_simple(st.arg)) or "pohyb vyberie model")
            elif st.kind == "say" and scenario.split_inline(st.arg)[1]:
                extra = "   -> súčasne: " + ", ".join(f"{k}: {v}" for k, v in scenario.split_inline(st.arg)[1])
            print(f"{i:3}. riadok {st.line:3}  {st.text}{extra}")
        print(f"✔ {len(steps)} krokov v poriadku")
        return
    try:
        sys.exit(asyncio.run(run(text, a.port, a.bez_cakania)))
    except KeyboardInterrupt:
        print("\nzastavené")
        sys.exit(130)
    except OSError as e:
        sys.exit(f"Služba hlava-web neodpovedá na 127.0.0.1:{a.port} ({e}).")


if __name__ == "__main__":
    main()

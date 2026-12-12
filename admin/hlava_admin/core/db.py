"""SQLite úložisko (WAL). Jediný zdroj trvalých nastavení – prežijú reštart aj výpadok napájania."""
from __future__ import annotations

import copy
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS setting (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS device (
    name          TEXT PRIMARY KEY,
    enabled       INTEGER NOT NULL,
    last_error    TEXT,
    last_error_at REAL
);
CREATE TABLE IF NOT EXISTS user (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_choice (
    role     TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model_id TEXT NOT NULL,
    params   TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS conversation (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    created REAL NOT NULL,
    title   TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS correction (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL DEFAULT 'scene',   -- scene (popis scény), neskôr chat
    source     TEXT NOT NULL DEFAULT '',        -- vstup pre model (anglický popis z VLM)
    model_text TEXT NOT NULL,                   -- čo model napísal
    corrected  TEXT NOT NULL,                   -- ako to má byť správne
    model      TEXT,
    use_prompt INTEGER NOT NULL DEFAULT 1,      -- používať ako vzor v zadaní
    created    REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reminder (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    due     REAL NOT NULL,                  -- kedy sa má hlava ozvať (unix čas)
    text    TEXT NOT NULL,
    created REAL NOT NULL,
    done    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS message (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversation(id) ON DELETE CASCADE,
    role            TEXT NOT NULL,
    text            TEXT NOT NULL,
    model           TEXT,
    external        INTEGER NOT NULL DEFAULT 0,
    latency_ms      INTEGER,
    created         REAL NOT NULL,
    sources         TEXT                -- JSON [{url, title}] – odkiaľ sú informácie z internetu
);
CREATE TABLE IF NOT EXISTS guide (       -- navigácia podľa receptu/návodu (aj na viac dní)
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    title    TEXT NOT NULL,              -- napr. „bolonské špagety“
    items    TEXT NOT NULL,              -- JSON [suroviny/pomôcky]
    steps    TEXT NOT NULL,              -- JSON [kroky]
    pos      INTEGER NOT NULL DEFAULT -1, -- -1 = suroviny, 0… = index kroku
    awaiting INTEGER NOT NULL DEFAULT 0, -- hlava sa spýtala (napr. „máš už plnku?“) a čaká na odpoveď
    question TEXT,                       -- tá otázka
    created  REAL NOT NULL,
    updated  REAL NOT NULL,
    done     INTEGER NOT NULL DEFAULT 0,
    notes    TEXT,                       -- JSON [„parmezán: nahradený ementálom“, …]
    source   TEXT                        -- JSON pôvodné kroky z odpovede (steps sú prepísané na hovorené)
);
"""


class DB:
    def __init__(self, path: Path | None = None):
        self.path = Path(path or config.DB_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        # FULL: každý zápis je na SD hneď (prežije aj výpadok napájania); zápisy sú zriedkavé
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(SCHEMA)
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(message)")}
        if "sources" not in cols:              # staršia DB
            self._conn.execute("ALTER TABLE message ADD COLUMN sources TEXT")
        if "notes" not in {r[1] for r in self._conn.execute("PRAGMA table_info(guide)")}:
            self._conn.execute("ALTER TABLE guide ADD COLUMN notes TEXT")
        if "source" not in {r[1] for r in self._conn.execute("PRAGMA table_info(guide)")}:
            self._conn.execute("ALTER TABLE guide ADD COLUMN source TEXT")

    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def _x(self, sql: str, args: tuple = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, args)
            return cur.lastrowid or 0

    # ---------- nastavenia ----------
    def get_settings(self) -> dict[str, Any]:
        """Uložené nastavenia doplnené o predvolené hodnoty (aj vnorené prahy)."""
        out = copy.deepcopy(config.DEFAULT_SETTINGS)
        for row in self._q("SELECT key, value FROM setting"):
            try:
                val = json.loads(row["value"])
            except json.JSONDecodeError:
                continue
            if row["key"] not in out:
                continue  # neznámy kľúč z inej verzie ignoruj
            if isinstance(out[row["key"]], dict) and isinstance(val, dict):
                out[row["key"]].update({k: v for k, v in val.items() if k in out[row["key"]]})
            else:
                out[row["key"]] = val
        return out

    def set_setting(self, key: str, value: Any) -> None:
        if key not in config.DEFAULT_SETTINGS:
            raise KeyError(key)
        self._x(
            "INSERT INTO setting(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )

    # ---------- zariadenia ----------
    def get_devices(self) -> dict[str, dict[str, Any]]:
        out = {
            name: {"enabled": en, "last_error": None, "last_error_at": None}
            for name, en in config.DEFAULT_DEVICES.items()
        }
        for row in self._q("SELECT * FROM device"):
            if row["name"] in out:
                out[row["name"]] = {
                    "enabled": bool(row["enabled"]),
                    "last_error": row["last_error"],
                    "last_error_at": row["last_error_at"],
                }
        return out

    def set_device_enabled(self, name: str, enabled: bool) -> None:
        if name not in config.DEVICES:
            raise KeyError(name)
        self._x(
            "INSERT INTO device(name, enabled) VALUES(?, ?) "
            "ON CONFLICT(name) DO UPDATE SET enabled=excluded.enabled",
            (name, int(enabled)),
        )

    def set_device_error(self, name: str, error: str | None) -> None:
        cur = self.get_devices()[name]
        self._x(
            "INSERT INTO device(name, enabled, last_error, last_error_at) VALUES(?, ?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET last_error=excluded.last_error, "
            "last_error_at=excluded.last_error_at",
            (name, int(cur["enabled"]), error, time.time() if error else None),
        )

    # ---------- používateľ ----------
    def get_password_hash(self, username: str) -> str | None:
        rows = self._q("SELECT password_hash FROM user WHERE username=?", (username,))
        return rows[0]["password_hash"] if rows else None

    def set_password_hash(self, username: str, password_hash: str) -> None:
        self._x(
            "INSERT INTO user(username, password_hash) VALUES(?, ?) "
            "ON CONFLICT(username) DO UPDATE SET password_hash=excluded.password_hash",
            (username, password_hash),
        )

    def has_users(self) -> bool:
        return bool(self._q("SELECT 1 FROM user LIMIT 1"))

    # ---------- opravy jazyka (vzory pre model + dataset na dotrénovanie) ----------
    def add_correction(self, kind: str, source: str, model_text: str, corrected: str,
                       model: str | None) -> int:
        return self._x("INSERT INTO correction(kind, source, model_text, corrected, model, created) "
                       "VALUES (?,?,?,?,?,?)", (kind, source, model_text, corrected, model, time.time()))

    def list_corrections(self, kind: str | None = None, q: str = "") -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM correction WHERE 1=1", []
        if kind:
            sql += " AND kind=?"; args.append(kind)
        if q:
            sql += " AND (corrected LIKE ? OR model_text LIKE ?)"; args += [f"%{q}%", f"%{q}%"]
        return [dict(r) for r in self._q(sql + " ORDER BY id DESC", tuple(args))]

    def prompt_examples(self, kind: str, n: int) -> list[dict[str, Any]]:
        """Najnovšie opravy so zdrojom, v poradí od najstaršej (stabilný začiatok zadania = cache)."""
        rows = self._q("SELECT id, source, corrected FROM correction WHERE kind=? AND use_prompt=1 "
                       "AND source<>'' ORDER BY id DESC LIMIT ?", (kind, n))
        return [dict(r) for r in reversed(rows)]

    def set_correction_prompt(self, cid: int, use: bool) -> bool:
        return bool(self._q("SELECT 1 FROM correction WHERE id=?", (cid,))) and \
            self._x("UPDATE correction SET use_prompt=? WHERE id=?", (int(use), cid)) is not None

    def delete_correction(self, cid: int) -> bool:
        if not self._q("SELECT 1 FROM correction WHERE id=?", (cid,)):
            return False
        self._x("DELETE FROM correction WHERE id=?", (cid,))
        return True

    # ---------- chat ----------
    def current_conversation(self) -> int:
        """Posledná konverzácia (pokračuje sa v nej aj po reštarte); prvá sa založí sama."""
        rows = self._q("SELECT id FROM conversation ORDER BY id DESC LIMIT 1")
        return rows[0]["id"] if rows else self.new_conversation()

    def new_conversation(self) -> int:
        rows = self._q("SELECT c.id, (SELECT COUNT(*) FROM message m WHERE m.conversation_id=c.id) n "
                       "FROM conversation c ORDER BY c.id DESC LIMIT 1")
        if rows and rows[0]["n"] == 0:
            return rows[0]["id"]          # prázdnu nezakladaj znova
        return self._x("INSERT INTO conversation(created) VALUES (?)", (time.time(),))

    def add_message(self, conv_id: int, role: str, text: str, model: str | None = None,
                    external: bool = False, latency_ms: int | None = None,
                    sources: list[dict[str, str]] | None = None) -> int:
        import json
        mid = self._x("INSERT INTO message(conversation_id, role, text, model, external, latency_ms, created, sources) "
                      "VALUES (?,?,?,?,?,?,?,?)", (conv_id, role, text, model, int(external), latency_ms, time.time(),
                                                   json.dumps(sources, ensure_ascii=False) if sources else None))
        if role == "user":
            self._x("UPDATE conversation SET title=? WHERE id=? AND title=''", (text[:80], conv_id))
        return mid

    def messages(self, conv_id: int, limit: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM message WHERE conversation_id=? ORDER BY id DESC"
        rows = self._q(sql + (f" LIMIT {int(limit)}" if limit else ""), (conv_id,))
        return [dict(r) for r in reversed(rows)]

    def correct_answers(self, mid: int, model_text: str, corrected: str) -> int:
        """Oprava v rozhovore: prepíše odpoveď (a rovnaké odpovede v tom istom rozhovore), aby model
        v histórii videl opravené znenie. Skryté značky <pripomienka> ostanú. Vráti počet zmenených správ."""
        import re
        row = self.get_message(mid)
        if not row or row["role"] != "assistant":
            return 0
        tag = re.compile(r"\s*<pripomienka\b.*?</pripomienka>", re.S | re.I)
        n = 0
        for m in self.messages(row["conversation_id"]):
            visible = " ".join(tag.sub("", m["text"]).split())
            if m["role"] == "assistant" and (m["id"] == mid or visible == " ".join(model_text.split())):
                tags = "".join(tag.findall(m["text"]))
                self._x("UPDATE message SET text=? WHERE id=?", (corrected + tags, m["id"]))
                n += 1
        return n

    # ---------- navigácia podľa receptu/návodu ----------
    def save_guide(self, g: dict[str, Any]) -> int:
        """Nový postup. Rozrobené ostávajú (torta cez noc + šalát); staršie ako 14 dní sa ukončia. Vráti id."""
        now = time.time()
        self._x("UPDATE guide SET done=1 WHERE done=0 AND updated<?", (now - 14 * 86400,))
        return self._x("INSERT INTO guide(title, items, steps, pos, created, updated, source) VALUES (?,?,?,?,?,?,?)",
                       (g["title"], json.dumps(g["items"], ensure_ascii=False),
                        json.dumps(g["steps"], ensure_ascii=False), g.get("pos", -1), now, now,
                        json.dumps(g.get("source") or g["steps"], ensure_ascii=False)))

    def update_guide(self, gid: int, pos: int, awaiting: bool = False, question: str | None = None,
                     done: bool = False, notes: list[str] | None = None) -> None:
        self._x("UPDATE guide SET pos=?, awaiting=?, question=?, done=?, updated=?, notes=? WHERE id=?",
                (pos, int(awaiting), question, int(done), time.time(),
                 json.dumps(notes or [], ensure_ascii=False), gid))

    def open_guides(self, max_age_s: float = 14 * 86400) -> list[dict[str, Any]]:
        """Všetky rozrobené postupy, naposledy použitý prvý."""
        rows = self._q("SELECT * FROM guide WHERE done=0 AND updated>? ORDER BY updated DESC LIMIT 5",
                       (time.time() - max_age_s,))
        out = []
        for r in map(dict, rows):
            r["items"], r["steps"] = json.loads(r["items"]), json.loads(r["steps"])
            out.append(r)
        return out

    def active_guide(self, max_age_s: float = 14 * 86400) -> dict[str, Any] | None:
        """Rozrobený postup (aj z iného rozhovoru či spred niekoľkých dní)."""
        rows = self._q("SELECT * FROM guide WHERE done=0 AND updated>? ORDER BY updated DESC LIMIT 1",
                       (time.time() - max_age_s,))
        if not rows:
            return None
        r = dict(rows[0])
        r["items"], r["steps"] = json.loads(r["items"]), json.loads(r["steps"])
        return r

    def get_message(self, mid: int) -> dict[str, Any] | None:
        rows = self._q("SELECT * FROM message WHERE id=?", (mid,))
        return dict(rows[0]) if rows else None

    def list_conversations(self, q: str = "") -> list[dict[str, Any]]:
        sql = ("SELECT c.id, c.created, c.title, COUNT(m.id) n, MAX(m.created) last "
               "FROM conversation c JOIN message m ON m.conversation_id=c.id")
        args: tuple = ()
        if q:
            sql += " WHERE c.id IN (SELECT conversation_id FROM message WHERE text LIKE ?)"
            args = (f"%{q}%",)
        return [dict(r) for r in self._q(sql + " GROUP BY c.id ORDER BY c.id DESC", args)]

    def delete_conversation(self, conv_id: int) -> bool:
        if not self._q("SELECT 1 FROM conversation WHERE id=?", (conv_id,)):
            return False
        self._x("DELETE FROM conversation WHERE id=?", (conv_id,))
        return True

    # ---------- pripomienky (prežijú reštart) ----------
    def add_reminder(self, due: float, text: str) -> int:
        return self._x("INSERT INTO reminder(due, text, created) VALUES (?,?,?)", (due, text, time.time()))

    def pending_reminders(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._q("SELECT * FROM reminder WHERE done=0 ORDER BY due")]

    def finish_reminder(self, rid: int) -> None:
        self._x("UPDATE reminder SET done=1 WHERE id=?", (rid,))

    def list_reminders(self, done_limit: int = 30) -> dict[str, list[dict[str, Any]]]:
        pending = self.pending_reminders()
        done = [dict(r) for r in self._q("SELECT * FROM reminder WHERE done=1 ORDER BY due DESC LIMIT ?",
                                         (done_limit,))]
        return {"pending": pending, "done": done}

    def delete_reminder(self, rid: int) -> bool:
        if not self._q("SELECT 1 FROM reminder WHERE id=?", (rid,)):
            return False
        self._x("DELETE FROM reminder WHERE id=?", (rid,))
        return True

    def duplicate_reminders(self, window_s: float = 120) -> list[int]:
        """Čakajúce pripomienky s rovnakým textom a takmer rovnakým časom – vráti id tých navyše."""
        seen: list[dict[str, Any]] = []
        dup: list[int] = []
        for r in self.pending_reminders():
            key = " ".join(r["text"].lower().split())
            if any(" ".join(x["text"].lower().split()) == key and abs(x["due"] - r["due"]) <= window_s
                   for x in seen):
                dup.append(r["id"])
            else:
                seen.append(r)
        return dup

    def close(self) -> None:
        self._conn.close()

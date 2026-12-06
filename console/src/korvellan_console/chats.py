"""Saved chats: every conversation is kept in a small SQLite database.

The database lives wherever the web app runs (paths.chats_db in config): the
workstation for now, the home server later. Each chat stores:
- messages: what the model sees (system prompt, questions, tool calls and results)
- log:      what the page shows (questions, steps, answers)
"""
import json
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    id        TEXT PRIMARY KEY,
    title     TEXT NOT NULL,
    created   TEXT NOT NULL,
    updated   TEXT NOT NULL,
    messages  TEXT NOT NULL,     -- JSON list
    log       TEXT NOT NULL      -- JSON list
);
CREATE INDEX IF NOT EXISTS chats_updated ON chats(updated);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r["name"] for r in con.execute("PRAGMA table_info(chats)")}
    if "model" not in cols:  # added after the first version
        con.execute("ALTER TABLE chats ADD COLUMN model TEXT")
    return con


def _title(log: list[dict]) -> str:
    first = next((e["text"] or "Image" for e in log if e.get("type") == "user"), "New chat")
    first = " ".join(first.split())
    return first[:60] + ("…" if len(first) > 60 else "")


def save(db_path: Path, cid: str, messages: list[dict], log: list[dict], model: str | None = None) -> None:
    if not any(e.get("type") == "user" for e in log):
        return  # nothing worth keeping yet
    now = datetime.now().isoformat(timespec="seconds")
    con = connect(db_path)
    try:
        con.execute(
            "INSERT INTO chats (id, title, created, updated, messages, log, model) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET title = excluded.title, updated = excluded.updated, "
            "messages = excluded.messages, log = excluded.log, model = excluded.model",
            (cid, _title(log), now, now, json.dumps(messages, ensure_ascii=False),
             json.dumps(log, ensure_ascii=False), model))
        con.commit()
    finally:
        con.close()


def load(db_path: Path, cid: str) -> tuple[list[dict], list[dict], str | None] | None:
    """Return (messages, log, model) for a saved chat, or None."""
    if not db_path.exists():
        return None
    con = connect(db_path)
    try:
        row = con.execute("SELECT messages, log, model FROM chats WHERE id = ?", (cid,)).fetchone()
    finally:
        con.close()
    return (json.loads(row["messages"]), json.loads(row["log"]), row["model"]) if row else None


def delete(db_path: Path, cid: str) -> bool:
    """Remove a saved chat (the user asked to, from the web app). True if it existed."""
    if not db_path.exists():
        return False
    con = connect(db_path)
    try:
        cur = con.execute("DELETE FROM chats WHERE id = ?", (cid,))
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()


def recent(db_path: Path, limit: int = 50, text: str | None = None) -> list[dict]:
    if not db_path.exists():
        return []
    con = connect(db_path)
    try:
        sql, args = "SELECT id, title, updated, model FROM chats", []
        if text:
            sql += " WHERE title LIKE ? OR log LIKE ?"
            args += [f"%{text}%"] * 2
        sql += " ORDER BY updated DESC LIMIT ?"
        args.append(max(1, min(int(limit), 500)))
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()

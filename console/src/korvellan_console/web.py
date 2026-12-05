"""Korvellan Studios web app: the console in a browser.

Built to run on the home server (TrueNAS) and use the workstation for processing:
- this app (page, agent loop, outreach database, leads) lives on the server
- the AI model runs in Ollama on the workstation (llm.base_url in config)
- the workstation can be woken with Wake-on-LAN (workstation.mac in config.local.yaml)
Until the server is ready it runs on the workstation itself.

Run:  uv run korvellan-web     then open http://localhost:8800
"""
import json
import queue
import re
import socket
import threading
import urllib.request
import uuid
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from pydantic import BaseModel

from . import REPO, chats, load_config, outreach, tools
from .agent import Agent, system_message

STATIC = Path(__file__).parent / "static"

cfg = load_config()
app = FastAPI(title="Korvellan Studios", docs_url=None, redoc_url=None)

# ---------------------------------------------------------------------------
# Conversations: kept in memory while open, saved to the chats database after
# every reply (paths.chats_db: on the server once the app moves there).
# ---------------------------------------------------------------------------

conversations: dict[str, dict] = {}
conv_lock = threading.Lock()


def chats_db() -> Path:
    return tools.Context(cfg=cfg, repo=REPO).path("chats_db")


def get_conv(cid: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9-]{8,64}", cid or ""):
        raise HTTPException(400, "bad conversation id")
    with conv_lock:
        if cid not in conversations:
            agent = Agent(tools.Context(cfg=cfg, repo=REPO, web=True))
            log: list[dict] = []
            saved = chats.load(chats_db(), cid)
            if saved:
                agent.messages, log = saved
                agent.messages[0] = system_message()  # today's date, current instructions
            conversations[cid] = {"agent": agent, "log": log, "busy": threading.Lock()}
        return conversations[cid]


def save_conv(cid: str, conv: dict) -> None:
    try:
        chats.save(chats_db(), cid, conv["agent"].messages, conv["log"])
    except Exception as e:  # never lose the reply because saving failed; just report it
        print(f"Couldn't save chat {cid}: {e}")


def stream(cid: str, conv: dict, work) -> StreamingResponse:
    """Run `work(emit)` in a thread and stream its events to the browser as JSON lines."""
    if not conv["busy"].acquire(blocking=False):
        raise HTTPException(409, "Still working on the last message.")
    q: queue.Queue = queue.Queue()

    def emit(event: dict) -> None:
        if event["type"] != "output":
            conv["log"].append(event)
        q.put(event)

    def worker() -> None:
        try:
            work(emit)
        except RuntimeError as e:  # e.g. Ollama unreachable: workstation off
            emit({"type": "error", "text": str(e), "offline": "reach Ollama" in str(e)})
        except Exception as e:
            emit({"type": "error", "text": f"{type(e).__name__}: {e}"})
        finally:
            save_conv(cid, conv)
            conv["busy"].release()
            q.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def events():
        while (event := q.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"
        yield json.dumps({"type": "done", "waiting": conv["agent"].waiting}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


class ChatIn(BaseModel):
    cid: str
    message: str


class ConfirmIn(BaseModel):
    cid: str
    approved: bool


@app.post("/api/chat")
def chat(body: ChatIn):
    conv = get_conv(body.cid)
    text = body.message.strip()
    if not text:
        raise HTTPException(400, "empty message")
    conv["log"].append({"type": "user", "text": text})
    agent = conv["agent"]

    def work(emit):
        checkpoint = len(agent.messages)
        try:
            agent.ask_question(text, emit)
        except Exception:
            del agent.messages[checkpoint:]  # forget a question that failed
            raise

    return stream(body.cid, conv, work)


@app.post("/api/chat/confirm")
def confirm(body: ConfirmIn):
    conv = get_conv(body.cid)
    if not conv["agent"].waiting:
        raise HTTPException(409, "Nothing is waiting for confirmation.")
    conv["log"].append({"type": "action", "text": "✓ Run it" if body.approved else "✕ Cancel"})
    return stream(body.cid, conv, lambda emit: conv["agent"].resume(body.approved, emit))


@app.get("/api/chats")
def chat_list(text: str | None = None, limit: int = 50):
    """Saved chats, most recent first (a new chat starts when the page picks a new id)."""
    return chats.recent(chats_db(), limit, text or None)


@app.get("/api/chat/{cid}")
def chat_log(cid: str):
    conv = get_conv(cid)
    return {"log": conv["log"], "waiting": conv["agent"].waiting, "busy": conv["busy"].locked()}


# ---------------------------------------------------------------------------
# Workstation: status and Wake-on-LAN
# ---------------------------------------------------------------------------

def _ollama(path: str, timeout: float = 2.0) -> dict | None:
    try:
        with urllib.request.urlopen(cfg["llm"]["base_url"].rstrip("/") + path, timeout=timeout) as r:
            return json.load(r)
    except Exception:
        return None


@app.get("/api/status")
def status():
    tags = _ollama("/api/tags")
    loaded = _ollama("/api/ps") if tags is not None else None
    ws = cfg.get("workstation", {})
    con = outreach.connect(tools.Context(cfg=cfg, repo=REPO).path("outreach_db"))
    try:
        counts = outreach.summary_counts(con)
    finally:
        con.close()
    return {
        "workstation": {
            "name": ws.get("name", "Workstation"),
            "online": tags is not None,
            "model_ready": tags is not None and any(m.get("name") == cfg["llm"]["model"] for m in tags.get("models", [])),
            "model_loaded": bool(loaded and any(m.get("name") == cfg["llm"]["model"] for m in loaded.get("models", []))),
            "can_wake": bool(ws.get("mac")),
        },
        "model": cfg["llm"]["model"],
        "search": cfg["search"]["backend"],
        "follow_ups_due": counts["follow_ups_due"],
        "by_status": counts["by_status"],
        "today": date.today().isoformat(),
    }


def send_magic_packet(mac: str, broadcast: str, port: int = 9) -> None:
    hex_mac = re.sub(r"[^0-9A-Fa-f]", "", mac)
    if len(hex_mac) != 12:
        raise ValueError(f"'{mac}' isn't a MAC address")
    packet = b"\xff" * 6 + bytes.fromhex(hex_mac) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.sendto(packet, (broadcast, port))


@app.post("/api/wake")
def wake():
    ws = cfg.get("workstation", {})
    if not ws.get("mac"):
        raise HTTPException(400, "Set workstation.mac in console/config.local.yaml to enable Wake-on-LAN.")
    macs = ws["mac"] if isinstance(ws["mac"], list) else [ws["mac"]]
    try:
        for mac in macs:  # several = every wired port; only the connected one wakes the PC
            send_magic_packet(mac, ws.get("broadcast", "255.255.255.255"), int(ws.get("wol_port", 9)))
    except (OSError, ValueError) as e:
        raise HTTPException(500, f"Couldn't send the wake signal: {e}")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Outreach and leads (work without the workstation)
# ---------------------------------------------------------------------------

def _ctx() -> tools.Context:
    return tools.Context(cfg=cfg, repo=REPO, web=True)


def _db():
    return outreach.connect(_ctx().path("outreach_db"))


def _run_db(fn):
    con = _db()
    try:
        return fn(con)
    except outreach.OutreachError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/api/outreach")
def outreach_list(status: str | None = None, due_by: str | None = None, text: str | None = None,
                  limit: int = 200):
    return _run_db(lambda con: {"contacts": outreach.list_contacts(con, status or None, due_by or None,
                                                                   text or None, limit),
                                "summary": outreach.summary_counts(con)})


@app.get("/api/outreach/history")
def outreach_history(name: str, city: str | None = None):
    return _run_db(lambda con: outreach.history(con, name, city or None))


class LogIn(BaseModel):
    name: str
    action: str
    summary: str
    city: str | None = None
    day: str | None = None
    follow_up: str | None = None
    service: str | None = None
    status: str | None = None


@app.post("/api/outreach/log")
def outreach_log(body: LogIn):
    lead_dir = _ctx().path("prospect_finder") / "data"
    msg = _run_db(lambda con: outreach.log(con, lead_dir, body.name, body.action, body.summary,
                                           body.day or None, body.status or None, body.follow_up or None,
                                           body.city or None, body.service or None))
    return {"message": msg}


class UpdateIn(BaseModel):
    name: str
    city: str | None = None
    status: str | None = None
    follow_up: str | None = None
    clear_follow_up: bool = False
    notes: str | None = None
    service: str | None = None


@app.post("/api/outreach/update")
def outreach_update(body: UpdateIn):
    lead_dir = _ctx().path("prospect_finder") / "data"
    msg = _run_db(lambda con: outreach.update(con, lead_dir, body.name, body.status or None,
                                              body.follow_up or None, body.notes or None,
                                              body.service or None, body.city or None,
                                              body.clear_follow_up))
    return {"message": msg}


@app.get("/api/outreach/export")
def outreach_export():
    out_dir = _ctx().path("outreach_db").parent / "exports"
    path = _run_db(lambda con: outreach.export_xlsx(con, out_dir))
    return FileResponse(path, filename=path.name)


@app.get("/api/exports/{name}")
def export_file(name: str):
    if not re.fullmatch(r"outreach-[0-9_-]+\.xlsx", name):
        raise HTTPException(404)
    path = _ctx().path("outreach_db").parent / "exports" / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, filename=name)


@app.get("/api/leads")
def leads(kind: str = "local", industry: str = "", city: str = "", name_contains: str = "",
          has_phone: bool | None = None, has_email: bool | None = None, has_website: bool | None = None,
          clip_opportunity: str = "", limit: int = 100):
    result = tools.query_leads(_ctx(), kind, industry, city, name_contains, has_phone, has_email,
                               has_website, clip_opportunity, limit)
    if not result.startswith("{"):
        return {"total_matches": 0, "showing": 0, "rows": [], "message": result}
    return json.loads(result)


@app.get("/api/leads/names")
def lead_names(q: str = ""):
    """Name suggestions for the log form: tracked contacts first, then the lead lists."""
    q = q.strip().lower()
    if len(q) < 2:
        return []
    seen, out = set(), []
    con = _db()
    try:
        for r in con.execute("SELECT name, city FROM contacts WHERE name LIKE ? LIMIT 10", (f"%{q}%",)):
            key = (r["name"], r["city"] or "")
            if key not in seen:
                seen.add(key)
                out.append({"name": r["name"], "city": r["city"] or "", "tracked": True})
    finally:
        con.close()
    for r in outreach._lead_rows(_ctx().path("prospect_finder") / "data"):
        if len(out) >= 15:
            break
        key = (r["name"], r["city"] or "")
        if q in r["name"].lower() and key not in seen:
            seen.add(key)
            out.append({"name": r["name"], "city": r["city"] or "", "tracked": False})
    return out


# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC / "index.html").read_text(encoding="utf-8")


def main() -> int:
    import uvicorn
    web = cfg.get("web", {})
    host, port = web.get("host", "127.0.0.1"), int(web.get("port", 8800))
    if host not in ("127.0.0.1", "localhost"):
        print("WARNING: listening beyond this computer, and there is no login yet. Home network only.")
    print(f"Korvellan Studios web app: http://localhost:{port}")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0

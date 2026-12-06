"""Korvellan Studios web app: the console in a browser.

Built to run on the home server (TrueNAS) and use the workstation for processing:
- this app (page, agent loop, outreach database, leads) lives on the server
- the AI model runs in Ollama on the workstation (llm.base_url in config)
- the workstation can be woken with Wake-on-LAN (workstation.mac in config.local.yaml)
Until the server is ready it runs on the workstation itself.

Run:  uv run korvellan-web     then open http://localhost:8800
"""
import base64
import binascii
import hashlib
import json
import queue
import re
import secrets
import shutil
import socket
import threading
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import yaml

from . import REPO, auth, chats, load_config, outreach, tools
from .agent import Agent, system_message

STATIC = Path(__file__).parent / "static"
ASSETS = STATIC / "assets"   # stylesheet, script, fonts, icons: no secrets, so no login needed

cfg = load_config()
app = FastAPI(title="Korvellan Studios", docs_url=None, redoc_url=None)
app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")

# ---------------------------------------------------------------------------
# Login. With a password set, everything needs a session cookie. Without one,
# only this computer itself may use the app (and main() won't listen beyond it).
# ---------------------------------------------------------------------------

PUBLIC_PATHS = {"/login", "/api/login", "/manifest.webmanifest", "/icon.svg", "/icon-192.png",
                "/icon-512.png", "/apple-touch-icon.png"}
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def auth_file() -> Path:
    return tools.Context(cfg=cfg, repo=REPO).path("auth_file")


@app.middleware("http")
async def require_login(request: Request, call_next):
    if request.url.path in PUBLIC_PATHS or request.url.path.startswith("/assets/"):
        return await call_next(request)
    data = auth.load(auth_file())
    client = request.client.host if request.client else ""
    if data is None:
        if client in LOOPBACK:
            return await call_next(request)
        return JSONResponse({"detail": "No password set. Run: uv run korvellan-web --set-password"}, 403)
    if auth.valid_session(data, request.cookies.get(auth.COOKIE)):
        return await call_next(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Please log in."}, 401)
    return RedirectResponse("/login")


def page(name: str) -> str:
    """An HTML page with the icon sprite inlined and asset links versioned (so updates aren't cached)."""
    files = [ASSETS / "app.css", ASSETS / "app.js", ASSETS / "icons.svg"]
    version = hashlib.sha1("".join(f"{f.name}{f.stat().st_mtime_ns}" for f in files).encode()).hexdigest()[:10]
    html = (STATIC / name).read_text(encoding="utf-8")
    return html.replace("{{icons}}", (ASSETS / "icons.svg").read_text(encoding="utf-8")).replace("{{v}}", version)


@app.get("/login", response_class=HTMLResponse)
def login_page():
    return page("login.html")


class LoginIn(BaseModel):
    password: str


@app.post("/api/login")
def login(body: LoginIn, request: Request):
    data = auth.load(auth_file())
    if data is None:
        raise HTTPException(400, "No password set yet. Run: uv run korvellan-web --set-password")
    ip = request.client.host if request.client else "?"
    if auth.locked_out(ip):
        raise HTTPException(429, "Too many wrong passwords. Wait 5 minutes and try again.")
    if not auth.check_password(data, body.password):
        auth.record_failure(ip)
        raise HTTPException(401, "Wrong password.")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(auth.COOKIE, auth.make_session(data), max_age=auth.SESSION_DAYS * 86400,
                    httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return resp


@app.post("/api/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE)
    return resp


# ---------------------------------------------------------------------------
# Home-screen app: manifest and icons
# ---------------------------------------------------------------------------

@app.get("/manifest.webmanifest")
def manifest():
    return JSONResponse({
        "name": "Korvellan Studios", "short_name": "Korvellan",
        "start_url": "/#today", "scope": "/", "display": "standalone",
        "background_color": "#09090b", "theme_color": "#09090b",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"},
        ],
    }, media_type="application/manifest+json")


@app.get("/icon.svg")
def icon_svg():
    return FileResponse(STATIC / "icon.svg", media_type="image/svg+xml")


@app.get("/icon-192.png")
def icon_192():
    return FileResponse(STATIC / "icon-192.png", media_type="image/png")


@app.get("/icon-512.png")
def icon_512():
    return FileResponse(STATIC / "icon-512.png", media_type="image/png")


@app.get("/apple-touch-icon.png")
def apple_icon():
    return FileResponse(STATIC / "apple-touch-icon.png", media_type="image/png")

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
                agent.messages, log, agent.model = saved
                agent.messages[0] = system_message()  # today's date, current instructions
            agent.image_dir = uploads_dir()
            conversations[cid] = {"agent": agent, "log": log, "busy": threading.Lock()}
        return conversations[cid]


def save_conv(cid: str, conv: dict) -> None:
    try:
        chats.save(chats_db(), cid, conv["agent"].messages, conv["log"], conv["agent"].model)
    except Exception as e:  # never lose the reply because saving failed; just report it
        print(f"Couldn't save chat {cid}: {e}")


def stream(cid: str, conv: dict, work) -> StreamingResponse:
    """Run `work(emit)` in a thread and stream its events to the browser as JSON lines."""
    if not conv["busy"].acquire(blocking=False):
        raise HTTPException(409, "Still working on the last message.")
    q: queue.Queue = queue.Queue()

    def emit(event: dict) -> None:
        if event["type"] not in ("output", "delta"):  # live-only; the answer/step that follows is saved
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
        yield json.dumps({"type": "done", "waiting": conv["agent"].waiting,
                          "can_regenerate": conv["agent"].can_regenerate()}) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson")


class ChatIn(BaseModel):
    cid: str
    message: str = ""
    model: str | None = None
    images: list[str] = []   # attached pictures, as data: URLs (the page shrinks them first)


# Attached images are saved next to the chats database (data/uploads/<chat id>/), so they stay
# out of git and move with the chats. The model gets them as base64 when it's asked.
MAX_IMAGES = 4
MAX_IMAGE_BYTES = 12_000_000
IMAGE_NAME = re.compile(r"[0-9a-f]{16}\.(jpg|png|webp)")
CID = re.compile(r"[A-Za-z0-9-]{8,64}")


def uploads_dir() -> Path:
    return chats_db().parent / "uploads"


def _image_type(raw: bytes) -> str | None:
    if raw.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp"
    return None


def save_images(cid: str, data_urls: list[str]) -> list[str]:
    """Check and save attached images; returns their names (<chat id>/<random>.<ext>)."""
    if len(data_urls) > MAX_IMAGES:
        raise HTTPException(400, f"Attach up to {MAX_IMAGES} images per message.")
    decoded = []
    for d in data_urls:
        try:
            raw = base64.b64decode(d.split(",", 1)[1] if d.startswith("data:") else d, validate=True)
        except (binascii.Error, ValueError, IndexError):
            raise HTTPException(400, "An attached image couldn't be read.")
        ext = _image_type(raw)
        if not ext:
            raise HTTPException(400, "Attach JPEG, PNG or WebP images.")
        if len(raw) > MAX_IMAGE_BYTES:
            raise HTTPException(400, "An attached image is too large.")
        decoded.append((raw, ext))
    folder = uploads_dir() / cid
    names = []
    for raw, ext in decoded:
        folder.mkdir(parents=True, exist_ok=True)
        name = f"{secrets.token_hex(8)}.{ext}"
        (folder / name).write_bytes(raw)
        names.append(f"{cid}/{name}")
    return names


@app.get("/api/uploads/{cid}/{name}")
def uploaded_image(cid: str, name: str):
    if not CID.fullmatch(cid) or not IMAGE_NAME.fullmatch(name):
        raise HTTPException(404)
    path = uploads_dir() / cid / name
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})


class ConfirmIn(BaseModel):
    cid: str
    approved: bool


class ConvIn(BaseModel):
    cid: str
    model: str | None = None


def use_model(conv: dict, model: str | None) -> None:
    """Switch the chat's model (each chat keeps its own) if the page picked a different one."""
    agent = conv["agent"]
    if model and model != (agent.model or cfg["llm"]["model"]):
        if model not in {m["name"] for m in chat_models()}:
            raise HTTPException(400, f"'{model}' isn't an installed model that can use tools.")
        agent.model = model
        conv["log"].append({"type": "notice", "text": f"Switched to {model}"})


@app.post("/api/chat")
def chat(body: ChatIn):
    conv = get_conv(body.cid)
    text = body.message.strip()
    if not text and not body.images:
        raise HTTPException(400, "empty message")
    if conv["busy"].locked():
        raise HTTPException(409, "Still working on the last message.")
    agent = conv["agent"]
    if body.images:
        model = body.model or agent.model or cfg["llm"]["model"]
        info = next((m for m in chat_models() if m["name"] == model), None)
        if info and not info["vision"]:
            raise HTTPException(400, f"{model} can't see images. Pick a model that can (the picker marks them).")
    use_model(conv, body.model)
    images = save_images(body.cid, body.images) if body.images else []
    conv["log"].append({"type": "user", "text": text, **({"images": images} if images else {})})
    if images and not text:
        text = "(The user sent the attached image without a message. Describe it briefly and ask what they'd like to know.)"

    def work(emit):
        checkpoint = len(agent.messages)
        try:
            agent.ask_question(text, emit, images)
        except Exception:
            del agent.messages[checkpoint:]  # forget a question that failed
            raise

    return stream(body.cid, conv, work)


@app.post("/api/chat/confirm")
def confirm(body: ConfirmIn):
    conv = get_conv(body.cid)
    if not conv["agent"].waiting:
        raise HTTPException(409, "Nothing is waiting for confirmation.")
    conv["log"].append({"type": "action", "text": "Run it" if body.approved else "Cancel",
                        "approved": body.approved})
    return stream(body.cid, conv, lambda emit: conv["agent"].resume(body.approved, emit))


@app.post("/api/chat/stop")
def stop(body: ConvIn):
    """The Stop button: ends the reply being written, or the job (clipper, search) being run."""
    conv = get_conv(body.cid)
    if not conv["busy"].locked():
        return {"ok": False, "detail": "Nothing is running."}
    conv["agent"].stop()
    return {"ok": True}


@app.post("/api/chat/regenerate")
def regenerate(body: ConvIn):
    """Answer the last question again (optionally with another model). Refused when that answer
    logged outreach, changed a lead or ran a job, so nothing gets done twice."""
    conv = get_conv(body.cid)
    agent = conv["agent"]
    if conv["busy"].locked():
        raise HTTPException(409, "Still working on the last message.")
    if not agent.can_regenerate():
        raise HTTPException(409, "This answer can't be regenerated: it changed saved data or ran a job.")
    log = conv["log"]
    last_user = max(i for i, e in enumerate(log) if e["type"] == "user")
    saved = list(agent.messages), list(log)
    del log[last_user + 1:]
    try:
        use_model(conv, body.model)
    except HTTPException:
        log[:] = saved[1]
        raise

    def work(emit):
        try:
            agent.regenerate(emit)
        except Exception:
            agent.messages[:], log[:] = saved  # keep the old answer if the new one failed
            raise

    return stream(body.cid, conv, work)


@app.get("/api/chats")
def chat_list(text: str | None = None, limit: int = 50):
    """Saved chats, most recent first (a new chat starts when the page picks a new id)."""
    return chats.recent(chats_db(), limit, text or None)


@app.delete("/api/chat/{cid}")
def chat_delete(cid: str):
    """Delete a saved chat and its attached images. Outreach it logged stays in the outreach database."""
    if not CID.fullmatch(cid or ""):
        raise HTTPException(400, "bad conversation id")
    with conv_lock:
        conv = conversations.get(cid)
        if conv and conv["busy"].locked():
            raise HTTPException(409, "This chat is still writing a reply. Stop it first.")
        conversations.pop(cid, None)
    chats.delete(chats_db(), cid)
    folder = uploads_dir() / cid
    if folder.is_dir() and folder.parent == uploads_dir():
        shutil.rmtree(folder, ignore_errors=True)
    return {"ok": True}


@app.get("/api/chat/{cid}")
def chat_log(cid: str):
    conv = get_conv(cid)
    busy = conv["busy"].locked()
    return {"log": conv["log"], "waiting": conv["agent"].waiting, "busy": busy,
            "model": conv["agent"].model or cfg["llm"]["model"],
            "can_regenerate": not busy and conv["agent"].can_regenerate()}


_caps_cache: dict[str, list[str]] = {}   # model digest -> capabilities


def chat_models() -> list[dict]:
    """Installed Ollama models that can call tools (the console needs that). Empty if offline."""
    tags = _ollama("/api/tags")
    if tags is None:
        return []
    out = []
    for m in tags.get("models", []):
        digest = m.get("digest", m["name"])
        if digest not in _caps_cache:
            req = urllib.request.Request(cfg["llm"]["base_url"].rstrip("/") + "/api/show",
                                         json.dumps({"model": m["name"]}).encode(),
                                         {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    _caps_cache[digest] = json.load(r).get("capabilities", [])
            except Exception:
                continue
        caps = _caps_cache[digest]
        if "tools" in caps:
            details = m.get("details", {})
            out.append({"name": m["name"], "size_gb": round(m.get("size", 0) / 1e9, 1),
                        "params": details.get("parameter_size", ""), "thinking": "thinking" in caps,
                        "vision": "vision" in caps,
                        "default": m["name"] == cfg["llm"]["model"]})
    return sorted(out, key=lambda x: (not x["default"], x["name"]))


@app.get("/api/models")
def models():
    return {"default": cfg["llm"]["model"], "models": chat_models()}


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
    version = _ollama("/api/version") if tags is not None else None
    ws = cfg.get("workstation", {})
    con = outreach.connect(tools.Context(cfg=cfg, repo=REPO).path("outreach_db"))
    try:
        counts = outreach.summary_counts(con)
    finally:
        con.close()
    with conv_lock:
        generating = sum(1 for c in conversations.values() if c["busy"].locked())
    return {
        "workstation": {
            "name": ws.get("name", "Workstation"),
            "online": tags is not None,
            "model_ready": tags is not None and any(m.get("name") == cfg["llm"]["model"] for m in tags.get("models", [])),
            "model_loaded": bool(loaded and any(m.get("name") == cfg["llm"]["model"] for m in loaded.get("models", []))),
            "can_wake": bool(ws.get("mac")),
            "ollama_version": (version or {}).get("version"),
            # Models in memory right now, as Ollama reports them (/api/ps): nothing estimated.
            "loaded": [_loaded_model(m) for m in (loaded or {}).get("models", [])],
        },
        "generating": generating,   # replies being written right now (all chats)
        "clip_jobs": len(tools.clip_jobs()),
        "model": cfg["llm"]["model"],
        "search": cfg["search"]["backend"],
        "login": auth.load(auth_file()) is not None,
        "follow_ups_due": counts["follow_ups_due"],
        "by_status": counts["by_status"],
        "today": date.today().isoformat(),
    }


def _loaded_model(m: dict) -> dict:
    size, vram = m.get("size") or 0, m.get("size_vram") or 0
    details = m.get("details") or {}
    return {"name": m.get("name"), "size_gb": round(size / 1e9, 1), "vram_gb": round(vram / 1e9, 1),
            "gpu_percent": round(100 * vram / size) if size else None,
            "context": m.get("context_length"), "params": details.get("parameter_size", ""),
            "quantization": details.get("quantization_level", ""), "expires_at": m.get("expires_at")}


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
# Clips: what the clipper made, to watch and download (works without the
# workstation once the files exist). Read-only: nothing here changes or deletes files.
# ---------------------------------------------------------------------------

CLIP_FILE = re.compile(r"\d{2,}-[a-z0-9-]+\.mp4")


def _pipeline_dir(key: str, default: str) -> Path:
    """input_dir / output_dir from video-pipeline/config.yaml (relative to the pipeline folder)."""
    root = _ctx().path("video_pipeline")
    try:
        value = (yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8")) or {}).get(key) or default
    except (OSError, yaml.YAMLError):
        value = default
    return (root / value).resolve()


def clips_dir() -> Path:
    return _pipeline_dir("output_dir", "output")


def _video_folder(video: str) -> Path:
    """A folder directly inside the clipper's output, by name (never a path from the request)."""
    root = clips_dir()
    folder = (root / video).resolve()
    if not video or folder.parent != root or not folder.is_dir():
        raise HTTPException(404)
    return folder


def _downloads() -> dict[str, dict]:
    """Original videos in the pipeline's input folder, by name without extension."""
    input_dir = _pipeline_dir("input_dir", "input")
    files = [p for p in input_dir.glob("*") if p.is_file()] if input_dir.is_dir() else []
    return {p.stem: {"name": p.name, "size_mb": round(p.stat().st_size / 1e6)} for p in files}


def _video_entry(folder: Path, job: dict | None, downloads: dict[str, dict]) -> dict:
    clips_json, clip_dir = folder / "clips.json", folder / "clips"
    files = {p.name: p for p in clip_dir.glob("*.mp4")} if clip_dir.is_dir() else {}
    data = {}
    if clips_json.is_file():
        try:
            data = json.loads(clips_json.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
    clips = []
    for c in data.get("clips", []):
        prefix = f"{int(c.get('rank', 0)):02d}-"
        name = next((n for n in sorted(files) if n.startswith(prefix)), None)
        stat = files[name].stat() if name else None
        if job is not None:   # mid-job, a file is ready once the clipper has said it finished it
            ready = bool(name) and name in job["rendered"]
        else:
            ready = bool(stat) and stat.st_size > 0
        clips.append({
            "rank": c.get("rank"), "title": c.get("title", ""), "hook": c.get("hook", ""),
            "reason": c.get("reason", ""), "text": c.get("text", ""),
            "start": c.get("start"), "end": c.get("end"), "duration": c.get("duration"),
            "file": name if ready else None,
            "size_mb": round(stat.st_size / 1e6, 1) if ready and stat else None,
            "version": stat.st_mtime_ns if ready and stat else None,
        })
    rendered = sum(1 for c in clips if c["file"])
    if job is not None:
        state = "working"
    elif clips and rendered == len(clips):
        state = "done"
    else:
        state = "unfinished"   # stopped or failed partway; running the clipper again reuses what's saved
    return {
        "video": folder.name,
        "state": state,
        "has_transcript": (folder / "transcript.json").is_file(),
        "picked": len(clips),
        "rendered": rendered,
        "created": data.get("created"),
        "model": data.get("model"),
        "download": downloads.get(folder.name),   # the downloaded original in input/, if still there
        "updated": datetime.fromtimestamp(folder.stat().st_mtime).isoformat(timespec="seconds"),
        "clips": clips,
    }


@app.get("/api/clips")
def clips_list():
    root = clips_dir()
    jobs = tools.clip_jobs()
    by_video = {j["video"]: j for j in jobs if j.get("video")}
    folders = [p for p in root.iterdir() if p.is_dir()] if root.is_dir() else []
    downloads = _downloads()
    videos = [_video_entry(f, by_video.get(f.name), downloads)
              for f in sorted(folders, key=lambda p: p.stat().st_mtime, reverse=True)]
    now = time.time()
    return {
        "jobs": [{"id": j["id"], "video": j["video"], "source": j["source"], "step": j["step"],
                  "total": j["total"], "stage": j["stage"], "detail": j["detail"],
                  "rendered": len(j["rendered"]), "seconds": round(now - j["started"])} for j in jobs],
        "videos": videos,
    }


@app.get("/api/clips/file/{video}/{name}")
def clip_file(video: str, name: str, download: bool = False):
    if not CLIP_FILE.fullmatch(name):
        raise HTTPException(404)
    path = _video_folder(video) / "clips" / name
    if not path.is_file():
        raise HTTPException(404)
    # Range requests (seeking, iPhone playback) are handled by FileResponse.
    headers = {"Cache-Control": "private, max-age=86400"}
    if download:
        return FileResponse(path, media_type="video/mp4", filename=name, headers=headers)
    return FileResponse(path, media_type="video/mp4", headers=headers)


# Deleting clips: only from the page (the AI's tools still can't delete anything), always after
# the page has asked. Paths are rebuilt from checked names, never taken from the request.

def _not_while_running(video: str) -> None:
    if any(j.get("video") == video for j in tools.clip_jobs()):
        raise HTTPException(409, "The clipper is still working on this video. Stop it first.")


def _unlink(path: Path) -> None:
    """Delete a file, retrying briefly: on Windows a clip that's still streaming is locked."""
    for _ in range(12):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(0.25)
    raise HTTPException(409, f"{path.name} is in use (playing somewhere?). Try again in a moment.")


@app.delete("/api/clips/{video}/clip/{rank}")
def clip_delete(video: str, rank: int):
    """Delete one clip by its number: its video and caption files (if they still exist) and its
    entry in clips.json, so it leaves the page and a re-run of the clipper doesn't render it again."""
    folder = _video_folder(video)
    _not_while_running(folder.name)
    clip_dir = folder / "clips"
    files = [p for p in clip_dir.glob(f"{rank:02d}-*") if p.suffix in (".mp4", ".ass")
             and re.fullmatch(r"\d{2,}-[a-z0-9-]+", p.stem) and int(p.stem.split("-", 1)[0]) == rank] \
        if clip_dir.is_dir() else []
    clips_json = folder / "clips.json"
    data = json.loads(clips_json.read_text(encoding="utf-8")) if clips_json.is_file() else {}
    kept = [c for c in data.get("clips", []) if int(c.get("rank", -1)) != rank]
    if not files and len(kept) == len(data.get("clips", [])):
        raise HTTPException(404, "That clip doesn't exist.")
    for p in files:
        _unlink(p)
    if len(kept) != len(data.get("clips", [])):
        data["clips"] = kept
        tmp = clips_json.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(clips_json)
    return {"ok": True}


@app.delete("/api/clips/{video}")
def video_delete(video: str, source: bool = False):
    """Delete everything the clipper saved for a video (transcript, picks, clips); with
    source=true also the downloaded video in the pipeline's input folder."""
    folder = _video_folder(video)
    _not_while_running(folder.name)
    removed_source = None
    if source:
        input_dir = _pipeline_dir("input_dir", "input")
        for p in input_dir.glob("*"):
            if p.is_file() and p.stem == folder.name and p.parent == input_dir:
                _unlink(p)
                removed_source = p.name
    for p in sorted(folder.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if p.is_dir():
            p.rmdir()
        else:
            _unlink(p)
    folder.rmdir()
    return {"ok": True, "source_deleted": removed_source}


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
    return page("index.html")


def _lan_addresses() -> list[str]:
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    ips = sorted({i[4][0] for i in infos})
    # Skip loopback and VPN/Tailscale-style 100.64.0.0/10 addresses.
    return [ip for ip in ips if not ip.startswith("127.") and not (ip.startswith("100.") and 64 <= int(ip.split(".")[1]) <= 127)]


def main() -> int:
    import argparse

    import uvicorn
    parser = argparse.ArgumentParser(prog="korvellan-web", description="Korvellan Studios web app")
    parser.add_argument("--set-password", action="store_true", help="Set or change the login password")
    args = parser.parse_args()
    if args.set_password:
        auth.set_password(auth_file())
        return 0

    web = cfg.get("web", {})
    host, port = web.get("host", "127.0.0.1"), int(web.get("port", 8800))
    has_password = auth.load(auth_file()) is not None
    if host not in LOOPBACK and not has_password:
        print("Not starting: web.host lets other devices connect, but no password is set.\n"
              "Run:  uv run korvellan-web --set-password")
        return 1
    print(f"Korvellan Studios web app: http://localhost:{port}")
    if host not in LOOPBACK:
        for ip in _lan_addresses():
            print(f"  on your home network:   http://{ip}:{port}")
    print("  login: " + ("on" if has_password else "off (this computer only)"))
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0

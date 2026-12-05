"""The console's tools: the only things the model can do.

Rules enforced here in code (not left to the model):
- Only the tools in TOOLS exist. None of them deletes anything.
- Paths on the D: or F: drives are refused.
- Long or online jobs ask the user first (see `confirm`).
"""
import csv
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import outreach, websearch

BLOCKED_DRIVES = ("D:", "F:")


class ToolError(Exception):
    """A problem the model should hear about (bad input, blocked path, ...)."""


class Cancel:
    """The web app's Stop button: set from another thread, checked by the agent loop.

    Long-running work registers a hook (close the model connection, end a command)
    so stopping takes effect right away instead of at the next check."""

    def __init__(self):
        self._event = threading.Event()
        self._hooks: list = []
        self._lock = threading.Lock()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def reset(self) -> None:
        self._event.clear()

    def cancel(self) -> None:
        self._event.set()
        with self._lock:
            hooks = list(self._hooks)
        for hook in hooks:
            try:
                hook()
            except Exception:
                pass

    @contextmanager
    def hook(self, fn):
        with self._lock:
            self._hooks.append(fn)
        try:
            if self.cancelled:
                fn()
            yield
        finally:
            with self._lock:
                self._hooks.remove(fn)


@dataclass
class Context:
    cfg: dict
    repo: Path
    searches: int = 0  # web searches used for the current question
    web: bool = False  # running behind the web app (no Explorer windows; downloads instead)
    on_output: object = None  # callable(line) for live output of long tools; None = print
    cancel: Cancel = field(default_factory=Cancel)

    def path(self, key: str) -> Path:
        return (self.repo / self.cfg["paths"][key]).resolve()


TOOLS: dict[str, dict] = {}


def tool(description: str, params: dict, required: tuple = (), confirm=None):
    """Register a function as a tool. `confirm(args) -> str` makes it ask the user first."""
    def deco(fn):
        TOOLS[fn.__name__] = {
            "fn": fn,
            "confirm": confirm,
            "schema": {
                "type": "function",
                "function": {
                    "name": fn.__name__,
                    "description": description,
                    "parameters": {"type": "object", "properties": params, "required": list(required)},
                },
            },
        }
        return fn
    return deco


def schemas() -> list[dict]:
    return [t["schema"] for t in TOOLS.values()]


def check_path(p: str | Path) -> Path:
    path = Path(p).expanduser().resolve()
    if str(path)[:2].upper() in BLOCKED_DRIVES:
        raise ToolError("The D: and F: drives are off limits.")
    return path


def run_command(ctx: Context, cmd: list[str], cwd: Path, on_line=None) -> tuple[int, str]:
    """Run a command, showing its output live; return (exit code, last lines of output).

    on_line(line) also sees every line (the clipper uses it to report progress)."""
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    env.pop("VIRTUAL_ENV", None)  # the console's venv; the project being run uses its own (uv warns otherwise)
    tail: deque[str] = deque(maxlen=40)
    proc = subprocess.Popen(
        cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", start_new_session=sys.platform != "win32",
    )
    try:
        with ctx.cancel.hook(lambda: _end_process_tree(proc)):  # Stop button ends the job
            for line in proc.stdout:
                if on_line:
                    on_line(line.rstrip())
                if ctx.on_output:
                    ctx.on_output(line.rstrip("\n"))
                else:
                    sys.stdout.write("   \033[2m│ " + line.rstrip("\n") + "\033[0m\n")
                if "HF Hub" not in line:
                    tail.append(line.rstrip())
            proc.wait()
    except KeyboardInterrupt:
        _end_process_tree(proc)
        raise
    if ctx.cancel.cancelled:
        tail.append("Stopped by the user before it finished.")
    return proc.returncode, "\n".join(tail)


def _end_process_tree(proc: subprocess.Popen) -> None:
    """End a command and everything it started (uv starts Python, which starts ffmpeg...)."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        import signal
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            proc.terminate()


# ---------------------------------------------------------------------------
# Leads (CSV files written by prospect-finder)
# ---------------------------------------------------------------------------

LEAD_FILES = {"local": "local_prospects.csv", "creators": "creator_prospects.csv"}
LEAD_COLUMNS = {
    "local": ["name", "industry", "city", "phone", "email", "website", "address"],
    "creators": ["channel", "niche", "subscribers", "long_videos_30d", "shorts_30d",
                 "avg_video_minutes", "avg_views_long", "days_since_upload",
                 "clip_opportunity", "email", "url"],
}


@tool(
    "Search the saved lead lists (no internet). 'local' = local businesses "
    "(name, industry, city, phone, email, website, address). 'creators' = YouTube creators "
    "who could use the clipper. All filters are optional and case-insensitive. "
    "Returns the number of matches and up to `limit` rows.",
    {
        "kind": {"type": "string", "enum": ["local", "creators"]},
        "industry": {"type": "string", "description": "local: e.g. salon, dentist, plumber. creators: the niche searched"},
        "city": {"type": "string", "description": "local only, e.g. Edina"},
        "name_contains": {"type": "string"},
        "has_phone": {"type": "boolean"},
        "has_email": {"type": "boolean"},
        "has_website": {"type": "boolean", "description": "local only. false = no website listed"},
        "clip_opportunity": {"type": "string", "enum": ["HIGH", "MEDIUM", "LOW"], "description": "creators only"},
        "limit": {"type": "integer", "description": "max rows to return (default 20)"},
    },
    required=("kind",),
)
def query_leads(ctx: Context, kind: str, industry: str = "", city: str = "", name_contains: str = "",
                has_phone: bool | None = None, has_email: bool | None = None,
                has_website: bool | None = None, clip_opportunity: str = "", limit: int = 20) -> str:
    if kind not in LEAD_FILES:
        raise ToolError("kind must be 'local' or 'creators'")
    path = ctx.path("prospect_finder") / "data" / LEAD_FILES[kind]
    if not path.exists():
        return f"No {kind} leads saved yet ({path.name} doesn't exist). Use the find tools first."

    def has(v: str) -> bool:
        return bool((v or "").strip())

    matches = []
    with path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            if industry and industry.lower() not in (row.get("industry") or row.get("niche") or "").lower():
                continue
            if city and city.lower() not in (row.get("city") or "").lower():
                continue
            if name_contains and name_contains.lower() not in (row.get("name") or row.get("channel") or "").lower():
                continue
            if has_phone is not None and has(row.get("phone")) != has_phone:
                continue
            if has_email is not None and has(row.get("email")) != has_email:
                continue
            if has_website is not None and has(row.get("website")) != has_website:
                continue
            if clip_opportunity and (row.get("clip_opportunity") or "").upper() != clip_opportunity.upper():
                continue
            matches.append({k: row.get(k, "") for k in LEAD_COLUMNS[kind] if row.get(k)})

    limit = max(1, min(int(limit or 20), 100))
    return json.dumps({"total_matches": len(matches), "showing": min(limit, len(matches)),
                       "rows": matches[:limit]}, ensure_ascii=False)


@tool(
    "Find local businesses in the Minneapolis-St. Paul metro from the offline map data and add "
    "new ones to the local lead list. Fast, no internet. Use query_leads afterwards to filter them.",
    {
        "industry": {"type": "string", "description": "plumber, hvac, electrician, contractor, roofer, "
                     "landscaper, painter, dentist, salon, auto_repair, lawyer, real_estate, or any word"},
        "cities": {"type": "array", "items": {"type": "string"},
                   "description": "optional, e.g. ['Edina, MN']; omit for the whole metro"},
    },
    required=("industry",),
)
def find_local_businesses(ctx: Context, industry: str, cities: list[str] | None = None) -> str:
    cmd = ["uv", "run", "main.py", "search", "--industry", industry]
    for c in cities or []:
        cmd += ["--city", c]
    code, out = run_command(ctx, cmd, ctx.path("prospect_finder"))
    return f"exit code {code}\n{out}"


@tool(
    "Find YouTube creators in a niche who post long videos but few or no Shorts (good clipper "
    "customers) and add them to the creator lead list. Uses the internet, about 25 seconds.",
    {
        "niche": {"type": "string", "description": 'e.g. "business podcast"'},
        "min_subs": {"type": "integer"},
        "max_subs": {"type": "integer"},
        "limit": {"type": "integer", "description": "max creators (default 25)"},
    },
    required=("niche",),
    confirm=lambda a: f'Search YouTube for "{a.get("niche")}" creators (about 25 s, uses the internet)',
)
def find_creators(ctx: Context, niche: str, min_subs: int | None = None,
                  max_subs: int | None = None, limit: int | None = None) -> str:
    cmd = ["uv", "run", "main.py", "creators", "--niche", niche]
    if min_subs:
        cmd += ["--min-subs", str(min_subs)]
    if max_subs:
        cmd += ["--max-subs", str(max_subs)]
    if limit:
        cmd += ["--limit", str(limit)]
    code, out = run_command(ctx, cmd, ctx.path("prospect_finder"))
    return f"exit code {code}\n{out}"


# ---------------------------------------------------------------------------
# Video pipeline
# ---------------------------------------------------------------------------

def _clip_source(source: str) -> str:
    """A link passes through; a file must exist and not be on a blocked drive."""
    if _is_url(source):
        return source
    p = check_path(source)
    if not p.is_file():
        raise ToolError(f"File not found: {p}")
    return str(p)


@tool(
    "Turn a long video into captioned vertical short clips: download (if a link), transcribe on the "
    "RTX 5070, pick the best moments with the local AI, render. Takes several minutes. Only use "
    "videos the user has the rights to clip.",
    {
        "source": {"type": "string", "description": "a YouTube/web link or a video file path"},
        "max_clips": {"type": "integer", "description": "how many clips (default from config, 10)"},
    },
    required=("source",),
    confirm=lambda a: f"Run the clipper on {_clip_source(a.get('source', ''))} (takes several minutes, uses both GPUs)",
)
def make_clips(ctx: Context, source: str, max_clips: int | None = None) -> str:
    source = _clip_source(source)
    cmd = ["uv", "run", "korvellan-video", "clipper", source]
    if max_clips:
        cmd += ["-n", str(max_clips)]
    job = {"id": f"{time.time_ns():x}", "source": source, "started": time.time(), "step": 0, "total": 0,
           "stage": "Starting", "detail": "", "rendered": [],
           "video": None if _is_url(source) else Path(source).stem}
    with _jobs_lock:
        CLIP_JOBS[job["id"]] = job
    try:
        code, out = run_command(ctx, cmd, ctx.path("video_pipeline"),
                                on_line=lambda line: _clip_progress(job, line))
    finally:
        with _jobs_lock:
            CLIP_JOBS.pop(job["id"], None)
    return f"exit code {code}\n{out}"


# Clip jobs running in this process, for the web app's Clips page. Progress comes from the
# clipper's own output (its "=== Step n/N: ..." banners and progress lines); nothing is guessed.
CLIP_JOBS: dict[str, dict] = {}
_jobs_lock = threading.Lock()
_STEP = re.compile(r"^=== Step (\d+)/(\d+): (.+?) =*$")
_PERCENT = re.compile(r"^\s*\[\s*([\d.]+)%\]")
_CHUNK = re.compile(r"^\s*chunk (\d+)/(\d+)")
_RENDERED = re.compile(r"^\s*#\d+\s+\d+s -> (\S+\.mp4) ")  # printed after each clip is written


def _is_url(source: str) -> bool:
    return source.lower().startswith(("http://", "https://"))


def _clip_progress(job: dict, line: str) -> None:
    if m := _STEP.match(line):
        job.update(step=int(m[1]), total=int(m[2]), stage=m[3], detail="")
    elif line.startswith("Decoding audio from "):
        job["video"] = Path(line[len("Decoding audio from "):].rstrip(".")).stem
    elif line.startswith("Saved ") and job["stage"] == "Download":
        job["video"] = Path(line[len("Saved "):]).stem
    elif m := _PERCENT.match(line):
        job["detail"] = f"{float(m[1]):.0f}%"
    elif m := _CHUNK.match(line):
        job["detail"] = f"part {m[1]} of {m[2]}"
    elif m := _RENDERED.match(line):
        job["rendered"].append(m[1])


def clip_jobs() -> list[dict]:
    with _jobs_lock:
        return [dict(j, rendered=list(j["rendered"])) for j in CLIP_JOBS.values()]


@tool(
    "List videos that have been clipped and their clips (title, length, file). No internet.",
    {},
)
def list_clips(ctx: Context) -> str:
    out_dir = ctx.path("video_pipeline") / "output"
    videos = []
    for clips_json in sorted(out_dir.glob("*/clips.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        data = json.loads(clips_json.read_text(encoding="utf-8"))
        files = sorted((clips_json.parent / "clips").glob("*.mp4"))
        videos.append({
            "video": clips_json.parent.name,
            "folder": str(clips_json.parent / "clips"),
            "rendered_files": len(files),
            "clips": [{"rank": c["rank"], "title": c["title"], "seconds": round(c["duration"])}
                      for c in data.get("clips", [])],
        })
    if not videos:
        return "No clipped videos yet."
    return json.dumps(videos, ensure_ascii=False)


@tool(
    "Open a folder in Windows Explorer for the user. Only folders inside the Korvellan Studios "
    "project. Shortcuts: 'leads' (lead CSVs), 'clips' (video output).",
    {"folder": {"type": "string", "description": "'leads', 'clips', or a path inside the project"}},
    required=("folder",),
)
def open_folder(ctx: Context, folder: str) -> str:
    shortcuts = {
        "leads": ctx.path("prospect_finder") / "data",
        "clips": ctx.path("video_pipeline") / "output",
    }
    path = shortcuts.get(folder.lower().strip()) or check_path(
        folder if Path(folder).is_absolute() else ctx.repo / folder)
    path = check_path(path)
    if not path.is_relative_to(ctx.repo):
        raise ToolError("Only folders inside the Korvellan Studios project can be opened.")
    if not path.is_dir():
        raise ToolError(f"Not a folder: {path}")
    os.startfile(path)
    return f"Opened {path}"


# ---------------------------------------------------------------------------
# Web
# ---------------------------------------------------------------------------

@tool(
    "Search the internet. Use for facts that change or aren't in the local tools: a business's "
    "website or services, a creator's recent activity, prices, news, how-tos. Returns titles, "
    "links and snippets; use read_page on the most useful links for details.",
    {
        "query": {"type": "string"},
        "max_results": {"type": "integer", "description": "default 5"},
    },
    required=("query",),
)
def web_search(ctx: Context, query: str, max_results: int | None = None) -> str:
    scfg = ctx.cfg["search"]
    limit = int(scfg.get("max_searches_per_question", 5))
    if ctx.searches >= limit:
        raise ToolError(f"Search limit reached ({limit} per question). Answer with what you have.")
    ctx.searches += 1
    n = max(1, min(int(max_results or scfg.get("max_results", 5)), 10))
    results = websearch.search(scfg, query, n)
    if not results:
        return "No results."
    return json.dumps({"results": results,
                       "note": "Snippets only. Read a page before specific claims; cite the links you use."},
                      ensure_ascii=False)


@tool(
    "Read a web page (http/https link) and return its text. Use after web_search, or on a link "
    "from the lead lists (e.g. a business's website).",
    {"url": {"type": "string"}},
    required=("url",),
)
def read_page(ctx: Context, url: str) -> str:
    return websearch.read_page(url, int(ctx.cfg["search"].get("max_page_chars", 8000)))


# ---------------------------------------------------------------------------
# Outreach tracking (SQLite, see outreach.py)
# ---------------------------------------------------------------------------

@contextmanager
def _db(ctx: Context):
    con = outreach.connect(ctx.path("outreach_db"))
    try:
        yield con
    finally:
        con.close()


def _lead_dir(ctx: Context) -> Path:
    return ctx.path("prospect_finder") / "data"


@tool(
    "Record outreach the user says ALREADY happened (never a draft or a plan): an email sent, a "
    "call, a DM, a visit, a text, a reply received, or a meeting. Finds the business/creator in the "
    "lead lists (or tracks a new contact), adds it to their history, moves the status forward "
    "automatically (e.g. email -> contacted, reply -> replied), and can set the next follow-up date.",
    {
        "name": {"type": "string", "description": "business or creator name"},
        "action": {"type": "string", "enum": outreach.ACTIONS},
        "summary": {"type": "string", "description": "what happened, one or two sentences"},
        "day": {"type": "string", "description": "YYYY-MM-DD it happened; default today"},
        "status": {"type": "string", "enum": outreach.STATUSES, "description": "only to override the automatic status"},
        "follow_up": {"type": "string", "description": "YYYY-MM-DD for the next follow-up"},
        "service": {"type": "string", "description": "what we're pitching, e.g. promo video, website, clipping"},
        "city": {"type": "string", "description": "to tell apart businesses with the same name"},
        "email": {"type": "string", "description": "only for contacts not in the lead lists"},
        "phone": {"type": "string", "description": "only for contacts not in the lead lists"},
    },
    required=("name", "action", "summary"),
)
def log_outreach(ctx: Context, name: str, action: str, summary: str, day: str | None = None,
                 status: str | None = None, follow_up: str | None = None, service: str | None = None,
                 city: str | None = None, email: str | None = None, phone: str | None = None) -> str:
    with _db(ctx) as con:
        return outreach.log(con, _lead_dir(ctx), name, action, summary, day, status, follow_up,
                            city, service, {"email": email, "phone": phone})


@tool(
    "Change a tracked lead without logging a contact: set status (e.g. lost, not_a_fit, won), "
    "set or clear the follow-up date, add a note, or record what we're pitching.",
    {
        "name": {"type": "string"},
        "status": {"type": "string", "enum": outreach.STATUSES},
        "follow_up": {"type": "string", "description": "YYYY-MM-DD"},
        "clear_follow_up": {"type": "boolean"},
        "notes": {"type": "string", "description": "a note to add (kept with today's date)"},
        "service": {"type": "string"},
        "city": {"type": "string", "description": "to tell apart businesses with the same name"},
    },
    required=("name",),
)
def update_lead(ctx: Context, name: str, status: str | None = None, follow_up: str | None = None,
                clear_follow_up: bool = False, notes: str | None = None, service: str | None = None,
                city: str | None = None) -> str:
    with _db(ctx) as con:
        return outreach.update(con, _lead_dir(ctx), name, status, follow_up, notes, service, city,
                               clear_follow_up)


@tool(
    "List leads being tracked for outreach, soonest follow-up first. Filter by status, by follow-ups "
    "due on or before a date (use today's date for 'due today', etc.), or by text in name/city/notes. "
    "With no filters, also returns counts per status.",
    {
        "status": {"type": "string", "enum": outreach.STATUSES},
        "due_by": {"type": "string", "description": "YYYY-MM-DD"},
        "text": {"type": "string"},
        "limit": {"type": "integer", "description": "default 30"},
    },
)
def list_outreach(ctx: Context, status: str | None = None, due_by: str | None = None,
                  text: str | None = None, limit: int = 30) -> str:
    with _db(ctx) as con:
        rows = outreach.list_contacts(con, status, due_by, text, limit)
        for r in rows:  # explicit blanks, so the model doesn't fill gaps with guesses
            for k in ("service", "follow_up", "notes"):
                r.setdefault(k, "(none recorded)")
        result = {"contacts": rows}
        if not (status or due_by or text):
            result["summary"] = outreach.summary_counts(con)
    if not rows and not result.get("summary", {}).get("by_status"):
        return "No outreach tracked yet."
    return json.dumps(result, ensure_ascii=False)


@tool(
    "Show one tracked lead's details and full outreach history (every email, call, reply, note).",
    {"name": {"type": "string"}, "city": {"type": "string"}},
    required=("name",),
)
def outreach_history(ctx: Context, name: str, city: str | None = None) -> str:
    with _db(ctx) as con:
        return json.dumps(outreach.history(con, name, city), ensure_ascii=False)


@tool(
    "Export all tracked outreach (contacts and history) to a new Excel file for the user.",
    {},
)
def export_outreach(ctx: Context) -> str:
    out_dir = ctx.path("outreach_db").parent / "exports"
    with _db(ctx) as con:
        path = outreach.export_xlsx(con, out_dir)
    if ctx.web:
        return (f"Saved {path.name}. Give the user this download link as a markdown link: "
                f"[{path.name}](/api/exports/{path.name})")
    os.startfile(out_dir)
    return f"Saved {path}"


# ---------------------------------------------------------------------------

LABELS = {
    "query_leads": "Lead search", "find_local_businesses": "Find local businesses",
    "find_creators": "Find creators", "make_clips": "Make clips", "list_clips": "List clips",
    "open_folder": "Open folder", "web_search": "Web search", "read_page": "Read page",
    "log_outreach": "Log outreach", "update_lead": "Update lead", "list_outreach": "Outreach list",
    "outreach_history": "Outreach history", "export_outreach": "Export outreach",
}
# Tools that change saved data or start jobs: a reply that used them can't simply be regenerated.
SIDE_EFFECTS = {"find_local_businesses", "find_creators", "make_clips", "log_outreach",
                "update_lead", "export_outreach"}


def describe(name: str, args: dict) -> dict:
    """How a tool call is shown: kind (picks the icon), label, detail, and a one-line text."""
    if name == "web_search":
        kind, detail = "search", f'"{args.get("query", "")}"'
    elif name == "read_page":
        kind, detail = "read", str(args.get("url", ""))
    else:
        kind = "write" if name in ("log_outreach", "update_lead") else "tool"
        detail = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in args.items() if v not in (None, "", []))
    label = LABELS.get(name, name)
    return {"kind": kind, "label": label, "detail": detail,
            "text": f"{label}: {detail}" if detail else label}


def run(ctx: Context, name: str, args: dict, ask, on_output=None) -> str:
    """Run a tool call from the model. `ask(prompt) -> bool` asks the user to confirm;
    `on_output(line)` receives live output from long tools (None = print to the terminal)."""
    entry = TOOLS.get(name)
    if not entry:
        return f"Error: there is no tool named '{name}'. Available: {', '.join(TOOLS)}"
    if ctx.web and name == "open_folder":
        return "Error: open_folder only works in the terminal console. In the web app, point the user to the page instead (Outreach, Leads)."
    ctx.on_output = on_output
    try:
        # Checks inside `confirm` (e.g. blocked paths) run before the user is asked.
        if entry["confirm"] and not ask(entry["confirm"](args)):
            return (f"The user chose not to run {name} right now (nothing is broken). Don't offer "
                    "the same action again; briefly offer a different way to help.")
        return entry["fn"](ctx, **args)
    except (ToolError, outreach.OutreachError) as e:
        return f"Error: {e}"
    except TypeError as e:
        return f"Error: bad arguments for {name}: {e}"
    except Exception as e:  # network errors, bad pages, etc. The model can tell the user.
        return f"Error: {type(e).__name__}: {e}"
    finally:
        ctx.on_output = None


def schemas_for(ctx: Context) -> list[dict]:
    """Tool definitions the model sees (the web app hides open_folder)."""
    return [t["schema"] for n, t in TOOLS.items() if not (ctx.web and n == "open_folder")]

"""Outreach tracking: who was contacted, how, what happened, and when to follow up.

Stored in a small SQLite database (one file, no server; Excel can't lock it).
Nothing is ever deleted: a lead you're done with gets status 'lost' or 'not_a_fit'.

Tables:
- contacts: one row per business/creator being worked (copied from the lead CSVs)
- events:   dated history per contact (emailed, called, replied, note, ...)
"""
import csv
import sqlite3
from datetime import date, datetime
from pathlib import Path

STATUSES = ["new", "contacted", "replied", "interested", "meeting", "won", "lost", "not_a_fit"]
ACTIONS = ["email", "call", "dm", "visit", "text", "reply", "meeting", "note"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,          -- local | creator | other
    name        TEXT NOT NULL,
    lead_key    TEXT,                   -- osm_id or channel_id from the lead CSV
    category    TEXT,                   -- industry or niche
    city        TEXT,
    phone       TEXT,
    email       TEXT,
    website     TEXT,                   -- website or channel URL
    status      TEXT NOT NULL DEFAULT 'new',
    service     TEXT,                   -- what we're pitching
    follow_up   TEXT,                   -- YYYY-MM-DD
    notes       TEXT,
    created     TEXT NOT NULL,
    updated     TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS contacts_lead_key ON contacts(lead_key) WHERE lead_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY,
    contact_id  INTEGER NOT NULL REFERENCES contacts(id),
    day         TEXT NOT NULL,          -- YYYY-MM-DD
    action      TEXT NOT NULL,
    summary     TEXT,
    created     TEXT NOT NULL
);
"""


class OutreachError(Exception):
    pass


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_day(value: str | None, field: str) -> str | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise OutreachError(f"{field} must be a date like 2026-12-05, got '{value}'")


def check_status(status: str | None) -> str | None:
    if status is None:
        return None
    s = status.strip().lower().replace(" ", "_")
    if s not in STATUSES:
        raise OutreachError(f"status must be one of: {', '.join(STATUSES)}")
    return s


# ---------------------------------------------------------------------------
# Finding a contact (tracked already, or in the lead CSVs)
# ---------------------------------------------------------------------------

def _lead_rows(lead_dir: Path):
    """Yield (kind, normalized dict) for every row in the lead CSVs."""
    local = lead_dir / "local_prospects.csv"
    if local.exists():
        with local.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                yield {"kind": "local", "name": r.get("name", ""), "lead_key": r.get("osm_id") or None,
                       "category": r.get("industry"), "city": r.get("city"), "phone": r.get("phone"),
                       "email": r.get("email"), "website": r.get("website")}
    creators = lead_dir / "creator_prospects.csv"
    if creators.exists():
        with creators.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                yield {"kind": "creator", "name": r.get("channel", ""), "lead_key": r.get("channel_id") or None,
                       "category": r.get("niche"), "city": None, "phone": None,
                       "email": r.get("email"), "website": r.get("url")}


def _pick(name: str, candidates: list[dict], label) -> dict | None:
    """Exact (case-insensitive) match wins; otherwise a single partial match; else ask."""
    exact = [c for c in candidates if c["name"].strip().lower() == name.strip().lower()]
    if len(exact) == 1:
        return exact[0]
    pool = exact or candidates
    if len(pool) == 1:
        return pool[0]
    if len(pool) > 1:
        shown = "; ".join(label(c) for c in pool[:8])
        raise OutreachError(f"Several match '{name}': {shown}. Ask the user which one (use the full name"
                            f"{' and city' if any(c.get('city') for c in pool) else ''}).")
    return None


def find_contact(con, name: str, city: str | None = None) -> sqlite3.Row | None:
    rows = con.execute("SELECT * FROM contacts WHERE name LIKE ?", (f"%{name.strip()}%",)).fetchall()
    rows = [dict(r) for r in rows if not city or city.lower() in (r["city"] or "").lower()]
    found = _pick(name, rows, lambda c: f"{c['name']} ({c['city'] or c['kind']}, {c['status']})")
    return found


def find_lead(lead_dir: Path, name: str, city: str | None = None) -> dict | None:
    n = name.strip().lower()
    rows = [r for r in _lead_rows(lead_dir)
            if n in r["name"].lower() and (not city or city.lower() in (r["city"] or "").lower())]
    # The same business can appear twice in the CSV (found under two industries): dedupe by key.
    seen, unique = set(), []
    for r in rows:
        k = r["lead_key"] or (r["name"], r["city"])
        if k not in seen:
            seen.add(k)
            unique.append(r)
    return _pick(name, unique, lambda c: f"{c['name']} ({c['city'] or c['kind']}, {c['category']})")


def get_or_create(con, lead_dir: Path, name: str, city: str | None = None,
                  extra: dict | None = None) -> tuple[dict, bool]:
    """Return (contact, created). Looks in tracked contacts, then the lead CSVs, then
    creates an 'other' contact from `extra` (for people not in any lead list)."""
    existing = find_contact(con, name, city)
    if existing:
        return dict(existing), False
    lead = find_lead(lead_dir, name, city)
    if lead and lead["lead_key"]:
        row = con.execute("SELECT * FROM contacts WHERE lead_key = ?", (lead["lead_key"],)).fetchone()
        if row:
            return dict(row), False
    data = lead or {"kind": "other", "name": name.strip(), "lead_key": None, "category": None,
                    "city": city, "phone": None, "email": None, "website": None}
    for k, v in (extra or {}).items():
        if v:
            data[k] = v
    t = now()
    cur = con.execute(
        "INSERT INTO contacts (kind, name, lead_key, category, city, phone, email, website, "
        "status, created, updated) VALUES (?,?,?,?,?,?,?,?, 'new', ?, ?)",
        (data["kind"], data["name"], data["lead_key"], data["category"], data["city"],
         data["phone"], data["email"], data["website"], t, t))
    return dict(con.execute("SELECT * FROM contacts WHERE id = ?", (cur.lastrowid,)).fetchone()), True


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------

# When an action is logged and no status is given, move the status forward like this.
AUTO_STATUS = {"email": "contacted", "call": "contacted", "dm": "contacted", "visit": "contacted",
               "text": "contacted", "reply": "replied", "meeting": "meeting"}


def log(con, lead_dir: Path, name: str, action: str, summary: str, day: str | None = None,
        status: str | None = None, follow_up: str | None = None, city: str | None = None,
        service: str | None = None, extra: dict | None = None) -> str:
    action = action.strip().lower()
    if action not in ACTIONS:
        raise OutreachError(f"action must be one of: {', '.join(ACTIONS)}")
    day = parse_day(day, "day") or date.today().isoformat()
    status = check_status(status)
    follow_up = parse_day(follow_up, "follow_up")

    contact, created = get_or_create(con, lead_dir, name, city, extra)
    old = contact["status"]
    if not status and action in AUTO_STATUS:
        # Only move forward (don't knock 'interested' back to 'contacted' on a follow-up email).
        auto = AUTO_STATUS[action]
        if old in ("new", "contacted") or STATUSES.index(auto) > STATUSES.index(old):
            if old not in ("won", "lost", "not_a_fit"):
                status = auto
    new_status = status or old

    con.execute("INSERT INTO events (contact_id, day, action, summary, created) VALUES (?,?,?,?,?)",
                (contact["id"], day, action, summary.strip(), now()))
    con.execute("UPDATE contacts SET status = ?, follow_up = COALESCE(?, follow_up), "
                "service = COALESCE(?, service), updated = ? WHERE id = ?",
                (new_status, follow_up, service, now(), contact["id"]))
    con.commit()
    c = dict(con.execute("SELECT * FROM contacts WHERE id = ?", (contact["id"],)).fetchone())
    parts = [f"Logged {action} on {day} for {c['name']}" + (f" ({c['city']})" if c["city"] else "")]
    if created:
        parts.append("(new contact" + (" from the lead list)" if c["kind"] != "other" else ", not in any lead list)"))
    parts.append(f"status: {old} → {new_status}" if new_status != old else f"status: {new_status}")
    if c["follow_up"]:
        parts.append(f"follow-up: {_with_weekday(c['follow_up'])}")
    return ". ".join(parts) + "."


def _with_weekday(day: str) -> str:
    return f"{date.fromisoformat(day):%A} {day}"


def update(con, lead_dir: Path, name: str, status: str | None = None, follow_up: str | None = None,
           notes: str | None = None, service: str | None = None, city: str | None = None,
           clear_follow_up: bool = False) -> str:
    status = check_status(status)
    follow_up = parse_day(follow_up, "follow_up")
    contact, created = get_or_create(con, lead_dir, name, city)
    changes = []
    if status and status != contact["status"]:
        changes.append(f"status {contact['status']} → {status}")
    if follow_up:
        changes.append(f"follow-up {_with_weekday(follow_up)}")
    if clear_follow_up:
        changes.append("follow-up cleared")
    if service:
        changes.append(f"service: {service}")
    if notes:
        changes.append("note added")
    if not changes:
        return f"Nothing to change for {contact['name']}."
    new_notes = contact["notes"] or ""
    if notes:
        new_notes = (new_notes + "\n" if new_notes else "") + f"[{date.today().isoformat()}] {notes.strip()}"
    con.execute(
        "UPDATE contacts SET status = ?, follow_up = ?, notes = ?, service = COALESCE(?, service), "
        "updated = ? WHERE id = ?",
        (status or contact["status"],
         None if clear_follow_up else (follow_up or contact["follow_up"]),
         new_notes or None, service, now(), contact["id"]))
    if status and status != contact["status"]:
        con.execute("INSERT INTO events (contact_id, day, action, summary, created) VALUES (?,?,?,?,?)",
                    (contact["id"], date.today().isoformat(), "note", f"Status set to {status}", now()))
    con.commit()
    return f"Updated {contact['name']}" + (" (new contact)" if created else "") + ": " + ", ".join(changes) + "."


def list_contacts(con, status: str | None = None, due_by: str | None = None,
                  text: str | None = None, limit: int = 30) -> list[dict]:
    where, args = [], []
    if status:
        where.append("status = ?")
        args.append(check_status(status))
    if due_by:
        where.append("follow_up IS NOT NULL AND follow_up <= ? AND status NOT IN ('won','lost','not_a_fit')")
        args.append(parse_day(due_by, "due_by"))
    if text:
        where.append("(name LIKE ? OR city LIKE ? OR category LIKE ? OR notes LIKE ? OR service LIKE ?)")
        args += [f"%{text}%"] * 5
    sql = ("SELECT c.*, (SELECT MAX(day) FROM events e WHERE e.contact_id = c.id) AS last_contact, "
           "(SELECT COUNT(*) FROM events e WHERE e.contact_id = c.id) AS touches FROM contacts c")
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY (follow_up IS NULL), follow_up, updated DESC LIMIT ?"
    args.append(max(1, min(int(limit), 200)))
    keep = ("name", "kind", "category", "city", "phone", "email", "website", "status", "service",
            "follow_up", "last_contact", "touches", "notes")
    rows = [{k: r[k] for k in keep if r[k] not in (None, "")} for r in con.execute(sql, args)]
    for r in rows:
        if r.get("follow_up"):
            r["follow_up_weekday"] = date.fromisoformat(r["follow_up"]).strftime("%A")
    return rows


def history(con, name: str, city: str | None = None) -> dict:
    contact = find_contact(con, name, city)
    if not contact:
        raise OutreachError(f"'{name}' isn't being tracked yet (no outreach logged).")
    events = con.execute("SELECT day, action, summary FROM events WHERE contact_id = ? ORDER BY day, id",
                         (contact["id"],)).fetchall()
    c = {k: contact[k] for k in contact.keys() if contact[k] not in (None, "") and k not in ("id", "lead_key")}
    c["history"] = [dict(e) for e in events]
    return c


def summary_counts(con) -> dict:
    counts = {r["status"]: r["n"] for r in con.execute("SELECT status, COUNT(*) n FROM contacts GROUP BY status")}
    due = con.execute("SELECT COUNT(*) FROM contacts WHERE follow_up IS NOT NULL AND follow_up <= ? "
                      "AND status NOT IN ('won','lost','not_a_fit')", (date.today().isoformat(),)).fetchone()[0]
    return {"by_status": counts, "follow_ups_due": due}


def export_xlsx(con, out_dir: Path) -> Path:
    """Write contacts + history to a new dated .xlsx (a new file each time, so an
    open copy in Excel never blocks the export)."""
    from openpyxl import Workbook
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"outreach-{datetime.now():%Y-%m-%d_%H%M}.xlsx"
    wb = Workbook()

    def sheet(ws, headers, rows):
        ws.append(headers)
        for r in rows:
            ws.append(list(r))
        for cell in ws[1]:
            cell.font = Font(bold=True)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        for i, h in enumerate(headers, 1):
            width = max([len(str(h))] + [len(str(r[i - 1] or "")) for r in rows][:500])
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 8), 60)

    ws = wb.active
    ws.title = "Contacts"
    cols = ["name", "status", "follow_up", "service", "category", "city", "phone", "email",
            "website", "kind", "notes", "created", "updated"]
    sheet(ws, cols, con.execute(f"SELECT {', '.join(cols)} FROM contacts ORDER BY status, name").fetchall())
    ws2 = wb.create_sheet("History")
    sheet(ws2, ["day", "name", "action", "summary"], con.execute(
        "SELECT e.day, c.name, e.action, e.summary FROM events e JOIN contacts c ON c.id = e.contact_id "
        "ORDER BY e.day DESC, e.id DESC").fetchall())
    wb.save(path)
    return path

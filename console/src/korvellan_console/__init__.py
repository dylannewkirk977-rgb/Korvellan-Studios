"""Korvellan Studios agent console: chat in plain English; the local LLM runs the studio's tools.

Run from the console/ folder:  uv run korvellan
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import yaml

from . import llm, outreach, tools

CONSOLE_DIR = Path(__file__).resolve().parents[2]   # console/
REPO = CONSOLE_DIR.parent.resolve()

SYSTEM_PROMPT = """You are the assistant inside the Korvellan Studios agent console. Korvellan Studios \
is a small studio in the Minneapolis-St. Paul area that sells AI-powered services: short-form video \
clipping for creators, websites and promo videos for local businesses, and business automation \
(e.g. AI receptionists). Today is {today}.
Calendar for date math (use it; don't compute weekdays yourself): {calendar}

You help the owner find and research leads, make clips, and plan outreach, by calling tools.

How to work:
- Use local tools first: query_leads for anything about saved leads, list_clips for finished clips.
- Use web_search / read_page only for facts that change or aren't stored locally: a business's \
services or website, whether it already uses online booking or AI, a creator's recent activity, \
prices, news, how-tos. Search at most a few times per question.
- When you used the web: only state what the results or pages actually say (snippets are thin; \
read_page the best link before making specific claims), say plainly when the sources don't answer \
the question, and ALWAYS end with a "Sources:" list of the links you relied on.
- Never invent lead data (names, phones, emails). If a tool returns nothing, say so.
- "No website" in the lead data means none is listed in the map data, not that none exists.
- For a big request, do it step by step and keep the user informed.
- When drafting outreach (emails, DMs, call scripts), be short, specific to the business, and \
honest; no fake urgency.
- Outreach tracking: only call log_outreach for contact the user says ALREADY happened ("I emailed \
X", "Y replied"). Drafting or planning is not contact. Convert relative dates ("Friday", "in a \
week") to YYYY-MM-DD from today's date. After an email/call/DM with no follow-up date given, \
suggest one (usually 3-5 business days). If several leads match a name, ask which one.
- Nothing is deleted: for a dead lead use update_lead with status lost or not_a_fit.
- Answer concisely, in plain language. Use short lists or small tables for leads."""

COLOR = {"dim": "\033[2m", "bold": "\033[1m", "cyan": "\033[36m", "yellow": "\033[33m",
         "red": "\033[31m", "reset": "\033[0m"}


def c(text: str, color: str) -> str:
    return f"{COLOR[color]}{text}{COLOR['reset']}"


def load_config() -> dict:
    return yaml.safe_load((CONSOLE_DIR / "config.yaml").read_text(encoding="utf-8"))


def ask(prompt: str) -> bool:
    try:
        answer = input(c(f"   ? {prompt}. Run it? [y/N] ", "yellow"))
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def show_follow_ups(ctx: tools.Context) -> None:
    """At startup: list follow-ups due today or earlier."""
    db_path = ctx.path("outreach_db")
    if not db_path.exists():
        return
    con = outreach.connect(db_path)
    try:
        due = outreach.list_contacts(con, due_by=date.today().isoformat(), limit=10)
    finally:
        con.close()
    if not due:
        return
    print(c(f"\n{len(due)} follow-up(s) due:", "yellow"))
    for d in due:
        late = " (overdue)" if d["follow_up"] < date.today().isoformat() else ""
        print(c(f"  • {d['name']}" + (f", {d['city']}" if d.get("city") else "")
                + f": {d['status']}, follow up {d['follow_up']}{late}", "yellow"))


def answer_question(ctx: tools.Context, messages: list[dict]) -> None:
    """Let the model call tools until it gives a text answer (or hits the step limit)."""
    max_steps = int(ctx.cfg["llm"].get("max_tool_steps", 12))
    for _ in range(max_steps):
        print(c("   …", "dim"), end="\r", flush=True)
        msg = llm.chat(ctx.cfg["llm"], messages, tools.schemas())
        calls = msg.get("tool_calls") or []
        content = (msg.get("content") or "").strip()
        entry = {"role": "assistant", "content": content}
        if calls:
            entry["tool_calls"] = calls
        messages.append(entry)

        if not calls:
            print(f"\n{content}\n" if content else c("   (no answer)", "dim"))
            return
        if content:
            print(c(f"   {content}", "dim"))
        for call in calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            print(c(f"   {tools.describe_call(name, args)}", "cyan"))
            result = tools.run(ctx, name, args, ask)
            if result.startswith("Error:"):
                print(c(f"   {result[:200]}", "red"))
            messages.append({"role": "tool", "tool_name": name, "content": result})
    print(c(f"\n   (Stopped after {max_steps} tool steps. Ask me to continue if needed.)\n", "yellow"))


def main() -> int:
    if sys.platform == "win32":
        import os
        os.system("")  # turn on ANSI colors in older Windows consoles
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = load_config()
    ctx = tools.Context(cfg=cfg, repo=REPO)
    today = date.today()
    calendar = ", ".join(f"{d:%a} {d.isoformat()}" for d in (today + timedelta(days=i) for i in range(1, 22)))
    system = {"role": "system", "content": SYSTEM_PROMPT.format(today=f"{today:%A} {today.isoformat()}",
                                                                calendar=calendar)}
    messages = [system]

    print(c("Korvellan Studios console", "bold"),
          c(f"· {cfg['llm']['model']} · search: {cfg['search']['backend']}", "dim"))
    print(c("Ask in plain English. 'new' = fresh conversation, 'exit' = quit, Ctrl+C = cancel a step.", "dim"))
    show_follow_ups(ctx)
    print()

    while True:
        try:
            question = input(c("you › ", "bold")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not question:
            continue
        if question.lower() in ("exit", "quit"):
            return 0
        if question.lower() == "new":
            messages = [system]
            print(c("   (fresh conversation)\n", "dim"))
            continue

        checkpoint = len(messages)
        messages.append({"role": "user", "content": question})
        ctx.searches = 0
        try:
            answer_question(ctx, messages)
        except KeyboardInterrupt:
            del messages[checkpoint:]  # forget the cancelled question
            print(c("\n   (cancelled)\n", "yellow"))
        except RuntimeError as e:
            del messages[checkpoint:]
            print(c(f"\n   {e}\n", "red"))

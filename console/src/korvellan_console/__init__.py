"""Korvellan Studios agent console: chat in plain English; the local LLM runs the studio's tools.

Terminal:  uv run korvellan
Web app:   uv run korvellan-web   (see web.py)
"""
import sys
from datetime import date
from pathlib import Path

import yaml

from . import outreach, tools
from .agent import Agent

CONSOLE_DIR = Path(__file__).resolve().parents[2]   # console/
REPO = CONSOLE_DIR.parent.resolve()

COLOR = {"dim": "\033[2m", "bold": "\033[1m", "cyan": "\033[36m", "yellow": "\033[33m",
         "red": "\033[31m", "reset": "\033[0m"}


def c(text: str, color: str) -> str:
    return f"{COLOR[color]}{text}{COLOR['reset']}"


def _merge(base: dict, override: dict) -> dict:
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load_config() -> dict:
    """config.yaml, with config.local.yaml (gitignored: addresses, MACs, secrets) on top."""
    cfg = yaml.safe_load((CONSOLE_DIR / "config.yaml").read_text(encoding="utf-8"))
    local = CONSOLE_DIR / "config.local.yaml"
    if local.exists():
        _merge(cfg, yaml.safe_load(local.read_text(encoding="utf-8")) or {})
    return cfg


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


STEP_PREFIX = {"search": "🔎 ", "read": "🌐 ", "write": "📝 ", "tool": "⚙  ", "cancelled": "✕ "}


def print_event(event: dict) -> None:
    kind, text = event["type"], event.get("text", "")
    if kind == "answer":
        print(f"\n{text}\n")
    elif kind == "step":
        print(c(f"   {STEP_PREFIX.get(event.get('kind'), '')}{text}", "cyan"))
    elif kind == "output":
        print(c(f"   │ {text}", "dim"))
    elif kind == "error":
        print(c(f"   {text[:200]}", "red"))
    elif kind == "notice":
        print(c(f"\n   ({text})\n", "yellow"))


def main() -> int:
    if sys.platform == "win32":
        import os
        os.system("")  # turn on ANSI colors in older Windows consoles
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = load_config()
    ctx = tools.Context(cfg=cfg, repo=REPO)
    agent = Agent(ctx, ask=ask)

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
            agent.reset()
            print(c("   (fresh conversation)\n", "dim"))
            continue

        checkpoint = len(agent.messages)
        try:
            agent.ask_question(question, print_event)
        except KeyboardInterrupt:
            del agent.messages[checkpoint:]  # forget the cancelled question
            print(c("\n   (cancelled)\n", "yellow"))
        except RuntimeError as e:
            del agent.messages[checkpoint:]
            print(c(f"\n   {e}\n", "red"))

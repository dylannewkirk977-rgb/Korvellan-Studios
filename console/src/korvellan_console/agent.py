"""The agent loop, shared by the terminal and the web app.

The model answers or asks for tool calls; we run the tools and feed results back
until it answers. Every step is reported through `emit(event)`:

    {"type": "step", "text": "🔎 searching: ..."}     a tool call starting
    {"type": "output", "text": "..."}                  a line of output from a long tool
    {"type": "error", "text": "..."}                   a tool returned an error
    {"type": "confirm", "prompt": "..."}               needs the user's OK (web: loop pauses)
    {"type": "answer", "text": "..."}                  the final answer
    {"type": "notice", "text": "..."}                  e.g. stopped after too many steps

Confirmations: the terminal passes `ask` (asks y/n on the spot). The web app passes
no `ask`, so the loop pauses at a tool that needs confirming; `resume(approved)`
continues it.
"""
import json
from datetime import date, timedelta

from . import llm, tools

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
- Never invent lead data (names, phones, emails, services, notes). If a tool returns nothing, say \
so. In tables, only show values that appear in the tool results; leave a cell empty otherwise.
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


def system_message() -> dict:
    today = date.today()
    calendar = ", ".join(f"{d:%a} {d.isoformat()}" for d in (today + timedelta(days=i) for i in range(1, 22)))
    return {"role": "system", "content": SYSTEM_PROMPT.format(
        today=f"{today:%A} {today.isoformat()}", calendar=calendar)}


def date_hint() -> str:
    """Attached to each user message: models do weekday math badly, so give them the answers."""
    today = date.today()
    days = ", ".join(f"{d:%a} {d.isoformat()}" for d in (today + timedelta(days=i) for i in range(1, 15)))
    return f"[For date math. Today: {today:%a} {today.isoformat()}. Next 14 days: {days}]"


def _parse_call(call: dict) -> tuple[str, dict]:
    fn = call.get("function", {})
    args = fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except json.JSONDecodeError:
            args = {}
    return fn.get("name", ""), args


class Agent:
    def __init__(self, ctx: tools.Context, ask=None):
        self.ctx = ctx
        self.ask = ask                 # terminal: callable(prompt) -> bool; web: None (pause instead)
        self.messages = [system_message()]
        self.pending: list[dict] | None = None   # tool calls waiting on the user's OK (web)
        self._decision: bool | None = None

    def reset(self) -> None:
        self.messages = [system_message()]
        self.pending = None

    @property
    def waiting(self) -> bool:
        return self.pending is not None

    # -- public -------------------------------------------------------------

    def ask_question(self, text: str, emit) -> None:
        if self.pending is not None:
            # A new message instead of Run/Cancel counts as "no" for the waiting step.
            self._decline_pending()
        self.messages.append({"role": "user", "content": text + "\n\n" + date_hint()})
        self.ctx.searches = 0
        self._loop(emit)

    def resume(self, approved: bool, emit) -> None:
        if self.pending is None:
            return
        calls, self.pending = self.pending, None
        self._decision = approved
        if self._run_calls(calls, emit):
            self._loop(emit)

    # -- internals ----------------------------------------------------------

    def _decline_pending(self) -> None:
        for call in self.pending or []:
            name, _ = _parse_call(call)
            self.messages.append({"role": "tool", "tool_name": name,
                                  "content": "Not run: the user moved on without confirming."})
        self.pending = None

    def _loop(self, emit) -> None:
        max_steps = int(self.ctx.cfg["llm"].get("max_tool_steps", 12))
        for _ in range(max_steps):
            msg = llm.chat(self.ctx.cfg["llm"], self.messages, tools.schemas_for(self.ctx))
            calls = msg.get("tool_calls") or []
            content = (msg.get("content") or "").strip()
            entry = {"role": "assistant", "content": content}
            if calls:
                entry["tool_calls"] = calls
            self.messages.append(entry)
            if not calls:
                emit({"type": "answer", "text": content or "(no answer)"})
                return
            if content:
                emit({"type": "step", "text": content})
            if not self._run_calls(list(calls), emit):
                return  # paused for confirmation
        emit({"type": "notice", "text": f"Stopped after {max_steps} tool steps. Ask me to continue if needed."})

    def _run_calls(self, calls: list[dict], emit) -> bool:
        """Run tool calls in order. Returns False if paused waiting for the user's OK."""
        while calls:
            name, args = _parse_call(calls[0])
            entry = tools.TOOLS.get(name)
            if entry and entry["confirm"] and self.ask is None and self._decision is None:
                try:
                    prompt = entry["confirm"](args)
                except Exception as e:  # e.g. blocked path: report it, don't ask
                    self._record(name, f"Error: {e}", emit)
                    calls.pop(0)
                    continue
                self.pending = calls
                emit({"type": "confirm", "prompt": prompt})
                return False

            decision, self._decision = self._decision, None
            if decision is False and entry and entry["confirm"]:
                emit({"type": "step", "text": f"✕ Cancelled: {tools.describe_call(name, args)}"})
                self._record(name, "CANCELLED BY THE USER: they clicked Cancel, so this was not run. Nothing "
                             "is broken (the internet and tools are fine). Acknowledge it in one short "
                             "sentence and offer a different way to help; don't suggest running it again.", emit)
                calls.pop(0)
                continue
            ask = self.ask or (lambda _p: bool(decision))
            emit({"type": "step", "text": tools.describe_call(name, args)})
            result = tools.run(self.ctx, name, args, ask, lambda line: emit({"type": "output", "text": line}))
            self._record(name, result, emit)
            calls.pop(0)
        return True

    def _record(self, name: str, result: str, emit) -> None:
        if result.startswith("Error:"):
            emit({"type": "error", "text": result[:300]})
        self.messages.append({"role": "tool", "tool_name": name, "content": result})

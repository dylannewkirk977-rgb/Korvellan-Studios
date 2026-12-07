"""The agent loop, shared by the terminal and the web app.

The model answers or asks for tool calls; we run the tools and feed results back
until it answers. Every step is reported through `emit(event)`:

    {"type": "delta", "text": "..."}                   answer text as it streams in (not saved)
    {"type": "step", "kind": ..., "label": ..., "detail": ..., "text": ...}
                                                       a tool call starting; kind is search, read,
                                                       write, tool, note (the model's own words
                                                       between steps) or cancelled
    {"type": "output", "text": "..."}                  a line of output from a long tool
    {"type": "error", "text": "..."}                   a tool returned an error
    {"type": "confirm", "label": ..., "prompt": ...}   needs the user's OK (web: loop pauses)
    {"type": "answer", "text": ..., "model": ..., "stats": {...}, "stopped": bool}
                                                       the final answer (stats: Ollama's speed numbers)
    {"type": "notice", "text": "..."}                  e.g. stopped after too many steps

Confirmations: the terminal passes `ask` (asks y/n on the spot). The web app passes
no `ask`, so the loop pauses at a tool that needs confirming; `resume(approved)`
continues it. `stop()` (another thread) ends the current reply early.
"""
import base64
import json
from datetime import date, timedelta
from pathlib import Path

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


KEEP_FULL_QUESTIONS = 2    # tool results (web pages, lead lists) from the last N questions are sent whole
TRIMMED_CHARS = 400        # older tool results are cut to this much
IMAGE_TOKENS = 1500        # rough cost of one attached image


def _tokens(m: dict) -> int:
    """Rough token count (about 3 characters per token for web text, so it errs on the high side)."""
    n = len(m.get("content") or "") // 3 + IMAGE_TOKENS * len(m.get("image_files") or [])
    if m.get("tool_calls"):
        n += len(json.dumps(m["tool_calls"])) // 3
    return n + 4


def _trim(m: dict) -> dict:
    text = m.get("content") or ""
    if m["role"] != "tool" or len(text) <= TRIMMED_CHARS + 200:
        return m
    return {**m, "content": text[:TRIMMED_CHARS] + f"\n[... trimmed to save room: the full result "
            f"({len(text):,} characters) was for an earlier question. Run the tool again if it's needed.]"}


def fit_context(messages: list[dict], context_tokens: int) -> list[dict]:
    """What to send so the chat fits the model's context. Ollama silently cuts the oldest part of
    a prompt that's too long, system prompt included, which leaves the model confused (empty or
    off-topic replies) and makes every reply reread the whole chat. So, in order, until it fits:
      1. tool results from before the last KEEP_FULL_QUESTIONS questions are cut short (always);
      2. tool results from every earlier question are cut short;
      3. the oldest questions are left out, one at a time;
      4. in the current question, tool results except the newest two are cut short.
    Budget: 75% of the context, leaving room for the tool list and the reply."""
    budget = int(context_tokens * 0.75)
    users = [i for i, m in enumerate(messages) if m["role"] == "user"]
    if not users:
        return messages
    system, last = messages[:1], users[-1]

    def build(start: int, trim_before: int) -> list[dict]:
        return system + [_trim(m) if i < trim_before else m
                         for i, m in enumerate(messages) if i >= start]

    fits = lambda msgs: sum(map(_tokens, msgs)) <= budget
    keep_from = users[-KEEP_FULL_QUESTIONS] if len(users) >= KEEP_FULL_QUESTIONS else 0
    out = build(1, keep_from)
    if fits(out):
        return out
    for start in users:                       # 2 and 3: trim everything earlier, then drop oldest
        out = build(start, last)
        if fits(out):
            return out
    tool_idx = [i for i in range(last, len(messages)) if messages[i]["role"] == "tool"]
    newest = set(tool_idx[-2:])
    return system + [_trim(m) if i in tool_idx and i not in newest else m
                     for i, m in enumerate(messages) if i >= last]


class Agent:
    def __init__(self, ctx: tools.Context, ask=None):
        self.ctx = ctx
        self.ask = ask                 # terminal: callable(prompt) -> bool; web: None (pause instead)
        self.messages = [system_message()]
        self.pending: list[dict] | None = None   # tool calls waiting on the user's OK (web)
        self._decision: bool | None = None
        self.model: str | None = None            # per-chat model; None = llm.model from config
        self.image_dir: Path | None = None       # where a chat's attached images are saved (web)

    def llm_cfg(self) -> dict:
        cfg = dict(self.ctx.cfg["llm"])
        if self.model:
            cfg["model"] = self.model
        return cfg

    def reset(self) -> None:
        self.messages = [system_message()]
        self.pending = None

    @property
    def waiting(self) -> bool:
        return self.pending is not None

    # -- public -------------------------------------------------------------

    def ask_question(self, text: str, emit, images: list[str] | None = None) -> None:
        """`images`: file names (relative to image_dir) attached to this question."""
        if self.pending is not None:
            # A new message instead of Run/Cancel counts as "no" for the waiting step.
            self._decline_pending()
        msg = {"role": "user", "content": text + "\n\n" + date_hint()}
        if images:
            msg["image_files"] = list(images)   # saved as names; read only when sent to the model
        self.messages.append(msg)
        self._start()
        self._loop(emit)

    def resume(self, approved: bool, emit) -> None:
        if self.pending is None:
            return
        calls, self.pending = self.pending, None
        self._decision = approved
        self._start(new_question=False)
        status = self._run_calls(calls, emit)
        if status == "done":
            self._loop(emit)
        elif status == "stopped":
            self._stopped(emit)

    def stop(self) -> None:
        """Called from another thread (the Stop button): end the current reply early."""
        self.ctx.cancel.cancel()

    def can_regenerate(self) -> bool:
        """True when the last question got a plain answer and nothing in that turn changed saved
        data or started a job (redoing those could log outreach twice, re-run the clipper...)."""
        i = self._last_user()
        if i is None or self.pending is not None:
            return False
        turn = self.messages[i + 1:]
        if not turn or turn[-1]["role"] != "assistant" or turn[-1].get("tool_calls"):
            return False
        return not any(_parse_call(call)[0] in tools.SIDE_EFFECTS
                       for m in turn for call in m.get("tool_calls") or [])

    def regenerate(self, emit) -> None:
        """Answer the last question again (check can_regenerate first)."""
        del self.messages[self._last_user() + 1:]
        self._start()
        self._loop(emit)

    # -- internals ----------------------------------------------------------

    def _start(self, new_question: bool = True) -> None:
        if new_question:
            self.ctx.searches = 0
        self.ctx.cancel.reset()

    def _for_model(self, context_tokens: int = 32768) -> list[dict]:
        """The messages as Ollama wants them: trimmed to fit the context (see fit_context), with
        attached images inlined as base64 ("images"). self.messages itself is never trimmed."""
        messages = fit_context(self.messages, context_tokens)
        if not any("image_files" in m for m in messages):
            return messages
        out = []
        for m in messages:
            if "image_files" in m:
                paths = [self.image_dir / f for f in m["image_files"]] if self.image_dir else []
                m = {k: v for k, v in m.items() if k != "image_files"}
                m["images"] = [base64.b64encode(p.read_bytes()).decode() for p in paths if p.is_file()]
            out.append(m)
        return out

    def _last_user(self) -> int | None:
        return next((i for i in range(len(self.messages) - 1, 0, -1) if self.messages[i]["role"] == "user"), None)

    def _decline_pending(self) -> None:
        for call in self.pending or []:
            name, _ = _parse_call(call)
            self.messages.append({"role": "tool", "tool_name": name,
                                  "content": "Not run: the user moved on without confirming."})
        self.pending = None

    def _loop(self, emit) -> None:
        max_steps = int(self.ctx.cfg["llm"].get("max_tool_steps", 12))
        cfg = self.llm_cfg()
        for _ in range(max_steps):
            if self.ctx.cancel.cancelled:
                self._stopped(emit)
                return
            msg = llm.chat_stream(cfg, self._for_model(int(cfg.get("context_tokens", 32768))),
                                  tools.schemas_for(self.ctx),
                                  on_delta=lambda text: emit({"type": "delta", "text": text}),
                                  cancel=self.ctx.cancel)
            content = msg["content"].strip()
            if msg["stopped"]:
                self._stopped(emit, content)
                return
            calls = msg["tool_calls"]
            entry = {"role": "assistant", "content": content}
            if calls:
                entry["tool_calls"] = calls
            self.messages.append(entry)
            if not calls:
                if not content:
                    full = msg["stats"].get("prompt_tokens", 0) >= 0.9 * int(cfg.get("context_tokens", 32768))
                    content = ("(No answer: this chat has filled the model's memory. Start a new chat, "
                               "or raise llm.context_tokens in console/config.yaml.)" if full else
                               "(The model sent back an empty reply. Press Regenerate to try again.)")
                emit({"type": "answer", "text": content, "model": cfg["model"],
                      "stats": msg["stats"]})
                return
            if content:
                emit({"type": "step", "kind": "note", "label": "", "detail": "", "text": content})
            status = self._run_calls(list(calls), emit)
            if status == "stopped":
                self._stopped(emit)
            if status != "done":
                return  # paused for confirmation, or stopped
        emit({"type": "notice", "text": f"Stopped after {max_steps} tool steps. Ask me to continue if needed."})

    def _stopped(self, emit, partial: str = "") -> None:
        """The user pressed Stop: keep what was written so far, and tell the model it was cut off."""
        note = "[The user stopped this reply before it finished.]"
        self.messages.append({"role": "assistant", "content": f"{partial}\n\n{note}" if partial else note})
        if partial:
            emit({"type": "answer", "text": partial, "model": self.llm_cfg()["model"], "stopped": True})
        else:
            emit({"type": "notice", "text": "Stopped."})

    def _run_calls(self, calls: list[dict], emit) -> str:
        """Run tool calls in order. Returns "done", "paused" (waiting for the user's OK) or "stopped"."""
        while calls:
            name, args = _parse_call(calls[0])
            if self.ctx.cancel.cancelled:
                for call in calls:
                    self.messages.append({"role": "tool", "tool_name": _parse_call(call)[0],
                                          "content": "Not run: the user pressed Stop."})
                return "stopped"
            entry = tools.TOOLS.get(name)
            if entry and entry["confirm"] and self.ask is None and self._decision is None:
                try:
                    prompt = entry["confirm"](args)
                except Exception as e:  # e.g. blocked path: report it, don't ask
                    self._record(name, f"Error: {e}", emit)
                    calls.pop(0)
                    continue
                self.pending = calls
                emit({"type": "confirm", "label": tools.LABELS.get(name, name), "prompt": prompt})
                return "paused"

            decision, self._decision = self._decision, None
            info = tools.describe(name, args)
            if decision is False and entry and entry["confirm"]:
                emit({"type": "step", "kind": "cancelled", "label": "Cancelled", "detail": info["label"],
                      "text": f"Cancelled: {info['text']}"})
                self._record(name, "CANCELLED BY THE USER: they clicked Cancel, so this was not run. Nothing "
                             "is broken (the internet and tools are fine). Acknowledge it in one short "
                             "sentence and offer a different way to help; don't suggest running it again.", emit)
                calls.pop(0)
                continue
            ask = self.ask or (lambda _p: bool(decision))
            emit({"type": "step", **info})
            result = tools.run(self.ctx, name, args, ask, lambda line: emit({"type": "output", "text": line}))
            self._record(name, result, emit)
            calls.pop(0)
        return "done"

    def _record(self, name: str, result: str, emit) -> None:
        if result.startswith("Error:"):
            emit({"type": "error", "text": result[:300]})
        self.messages.append({"role": "tool", "tool_name": name, "content": result})

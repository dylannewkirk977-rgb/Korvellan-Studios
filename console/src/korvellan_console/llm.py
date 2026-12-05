"""Minimal Ollama chat client with tool calling and streaming (native API, standard library only)."""
import http.client
import json
import socket
from contextlib import nullcontext
from urllib.parse import urlsplit

CONNECT_SECONDS = 10  # a powered-off workstation shouldn't hang the app for the full reply timeout


def chat_stream(llm_cfg: dict, messages: list[dict], tools: list[dict], on_delta=None, cancel=None) -> dict:
    """Send the conversation and stream the reply.

    `on_delta(text)` receives answer text as it's generated. `cancel` (tools.Cancel) stops it early.
    Returns {"content", "tool_calls", "stopped", "stats"}; stats come from Ollama's final chunk.
    """
    body = {
        "model": llm_cfg["model"],
        "messages": messages,
        "tools": tools,
        "stream": True,
        "think": bool(llm_cfg.get("think", False)),
        "options": {
            "num_ctx": int(llm_cfg.get("context_tokens", 32768)),
            "temperature": float(llm_cfg.get("temperature", 0.4)),
        },
    }
    base = llm_cfg["base_url"].rstrip("/")
    url = urlsplit(base)
    https = url.scheme == "https"
    conn = (http.client.HTTPSConnection if https else http.client.HTTPConnection)(
        url.hostname, url.port or (443 if https else 80), timeout=CONNECT_SECONDS)
    unreachable = f"Can't reach Ollama at {base}. Is the Ollama app running?"
    content: list[str] = []
    calls: list[dict] = []
    stats: dict = {}
    stopped = False

    def abort() -> None:  # wakes up a blocked read so Stop works immediately
        if conn.sock:
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    with cancel.hook(abort) if cancel else nullcontext():
        try:
            try:
                conn.connect()
                conn.sock.settimeout(float(llm_cfg.get("timeout_seconds", 600)))
                conn.request("POST", url.path.rstrip("/") + "/api/chat", json.dumps(body).encode("utf-8"),
                             {"Content-Type": "application/json"})
                resp = conn.getresponse()
            except (OSError, http.client.HTTPException) as e:
                if cancel and cancel.cancelled:
                    return {"content": "", "tool_calls": [], "stopped": True, "stats": {}}
                raise RuntimeError(unreachable) from e

            if resp.status != 200:
                detail = resp.read().decode(errors="replace")
                if resp.status == 404 and "not found" in detail:
                    raise RuntimeError(
                        f"Ollama model '{llm_cfg['model']}' isn't downloaded. Run: ollama pull {llm_cfg['model']}")
                raise RuntimeError(f"Ollama error {resp.status}: {detail}")

            try:
                for line in resp:
                    if cancel and cancel.cancelled:
                        stopped = True
                        break
                    if not line.strip():
                        continue
                    chunk = json.loads(line)
                    if chunk.get("error"):
                        raise RuntimeError(f"Ollama error: {chunk['error']}")
                    msg = chunk.get("message") or {}
                    if msg.get("content"):
                        content.append(msg["content"])
                        if on_delta:
                            on_delta(msg["content"])
                    calls.extend(msg.get("tool_calls") or [])
                    if chunk.get("done"):
                        stats = _stats(chunk)
                        break
                stopped = stopped or bool(cancel and cancel.cancelled and not stats)
            except (OSError, http.client.HTTPException, ValueError) as e:
                if not (cancel and cancel.cancelled):
                    raise RuntimeError(f"Lost the connection to Ollama at {base} mid-reply.") from e
                stopped = True
        finally:
            conn.close()
    return {"content": "".join(content), "tool_calls": calls, "stopped": stopped, "stats": stats}


def _stats(chunk: dict) -> dict:
    """Speed of the reply, from the numbers Ollama reports (durations are in nanoseconds)."""
    tokens, ns = chunk.get("eval_count") or 0, chunk.get("eval_duration") or 0
    return {
        "tokens": tokens,
        "seconds": round(ns / 1e9, 1),
        "tokens_per_second": round(tokens / (ns / 1e9), 1) if ns else None,
        "prompt_tokens": chunk.get("prompt_eval_count") or 0,
        "load_seconds": round((chunk.get("load_duration") or 0) / 1e9, 1),
    }

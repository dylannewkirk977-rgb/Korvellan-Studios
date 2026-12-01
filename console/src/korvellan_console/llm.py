"""Minimal Ollama chat client with tool calling (native API, standard library only)."""
import json
import urllib.error
import urllib.request


def chat(llm_cfg: dict, messages: list[dict], tools: list[dict]) -> dict:
    """Send the conversation and return the model's reply message.

    The reply may contain `content` (text for the user) and/or `tool_calls`.
    """
    body = {
        "model": llm_cfg["model"],
        "messages": messages,
        "tools": tools,
        "stream": False,
        "think": bool(llm_cfg.get("think", False)),
        "options": {
            "num_ctx": int(llm_cfg.get("context_tokens", 32768)),
            "temperature": float(llm_cfg.get("temperature", 0.4)),
        },
    }
    url = llm_cfg["base_url"].rstrip("/") + "/api/chat"
    req = urllib.request.Request(
        url, json.dumps(body).encode("utf-8"), {"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=llm_cfg.get("timeout_seconds", 600)) as resp:
            reply = json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        if e.code == 404 and "not found" in detail:
            raise RuntimeError(
                f"Ollama model '{llm_cfg['model']}' isn't downloaded. Run: ollama pull {llm_cfg['model']}"
            ) from e
        raise RuntimeError(f"Ollama error {e.code}: {detail}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(
            f"Can't reach Ollama at {llm_cfg['base_url']}. Is the Ollama app running?"
        ) from e
    return reply["message"]

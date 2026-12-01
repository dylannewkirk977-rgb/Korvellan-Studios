"""Web search and page reading for the console.

Search backend is chosen in config.yaml:
- ddgs:    DuckDuckGo via the `ddgs` package (free, no key; can break if DuckDuckGo changes)
- searxng: a self-hosted SearXNG instance with JSON output enabled (LAN only)
"""
import json
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

import truststore

truststore.inject_into_ssl()  # trust the same HTTPS certificates Windows does

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) KorvellanConsole/0.1"
MAX_DOWNLOAD = 2_000_000  # bytes


def search(search_cfg: dict, query: str, n: int) -> list[dict]:
    """Return up to n results as {title, url, snippet}."""
    backend = search_cfg.get("backend", "ddgs")
    if backend == "searxng":
        base = search_cfg["searxng_url"].rstrip("/")
        url = f"{base}/search?" + urllib.parse.urlencode({"q": query, "format": "json"})
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=20) as resp:
            data = json.load(resp)
        return [
            {"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
            for r in data.get("results", [])[:n]
        ]
    if backend == "ddgs":
        from ddgs import DDGS
        errors = []
        # Engines scraped by ddgs fail now and then; try each in turn.
        for engine in search_cfg.get("ddgs_engines") or ["auto"]:
            try:
                results = DDGS(timeout=10).text(query, max_results=n, backend=engine)
            except Exception as e:
                errors.append(f"{engine}: {e}")
                continue
            if results:
                return [
                    {"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")}
                    for r in results
                ]
        if errors:
            raise RuntimeError("All search engines failed: " + "; ".join(errors))
        return []
    raise ValueError(f"Unknown search backend '{backend}' in config.yaml (use ddgs or searxng)")


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}
    BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "tr", "section", "article"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip_depth = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self.skip_depth += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip_depth:
            self.parts.append(data)


def read_page(url: str, max_chars: int) -> str:
    """Download a page and return its readable text (truncated to max_chars)."""
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("Only http(s) links can be read.")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=20) as resp:
        ctype = resp.headers.get("Content-Type", "")
        raw = resp.read(MAX_DOWNLOAD)
        charset = resp.headers.get_content_charset() or "utf-8"
    text = raw.decode(charset, errors="replace")
    title = ""
    if "html" in ctype or "<html" in text[:2000].lower():
        parser = _TextExtractor()
        parser.feed(text)
        title = parser.title.strip()
        text = "".join(parser.parts)
    elif not ctype.startswith("text/") and "json" not in ctype:
        return f"(Not a text page: {ctype or 'unknown type'})"
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n...(truncated; page has {len(text):,} characters)"
    return (f"Title: {title}\n" if title else "") + text

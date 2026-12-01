# Agent console

Chat with the studio in plain English. A local AI model (`qwen3.5:27b` on the R9700, through Ollama) decides which tools to run and answers with the results.

```powershell
cd console
uv sync          # first time only
uv run korvellan
```

Type a question and press Enter. Type `new` for a fresh conversation or `exit` to quit, and press Ctrl+C to cancel a step that's running.

## What you can ask

- "How many salons in Edina have a phone number and no website?"
- "Show me the HIGH clip-opportunity creators."
- "Check Be Your Kind's website: do they already have online booking?"
- "Find dentists in Bloomington, MN."
- "Find business podcast creators." (asks first: uses the internet)
- "Clip this: https://www.youtube.com/watch?v=..." (asks first: takes several minutes)
- "What booking software do salons use?" (searches the web)
- "Draft a short email to Be Your Kind offering a promo video."

## Tools

| Tool | What it does | Asks first? |
|---|---|---|
| `query_leads` | Filters the saved lead CSVs (local businesses, creators) | No |
| `find_local_businesses` | Offline map search; adds new leads | No |
| `find_creators` | YouTube creator search; adds new leads | **Yes** |
| `make_clips` | Runs the clipper (download → transcribe → pick → render) | **Yes** |
| `list_clips` | Lists finished clips | No |
| `open_folder` | Opens a project folder in Explorer | No |
| `web_search` | Searches the internet | No (shown as 🔎) |
| `read_page` | Reads a web page | No (shown as 🌐) |

**When it uses the internet:** each tool comes with a description, and the model picks the one that fits your request. Its instructions say to use the saved data first and to go online only for things that change or aren't stored locally. Every search and page it reads is shown on screen. Searches are capped per question (`max_searches_per_question`), and it ends web answers with a **Sources** list. Check those links: a local model can still overstate what a source says.

**Guardrails (enforced in code):** the model can only use the tools above, and none of them deletes anything. Paths on D: and F: are refused. Folders outside the project can't be opened.

## Settings ([config.yaml](config.yaml))

- `llm.model`: which Ollama model to use. `llm.think: true` makes it reason before each step, which is slower and sometimes smarter.
- `search.backend`:
  - `ddgs` (default) is a free library that scrapes Bing, Yahoo, Google and others, trying them in order (`ddgs_engines`). It needs no key, but individual engines fail now and then.
  - `searxng` is your own SearXNG server. Set `searxng_url`, and enable JSON output in SearXNG's `settings.yml` (`search.formats: [html, json]`). Keep it on your home network.

## Roadmap

1. ✅ Terminal chat with tools and web search.
2. Outreach tracking (contacted / replied / follow-up dates) in a small local database, with export to Excel.
3. Background jobs with progress, so the 5070 and R9700 can work on different videos at the same time.
4. A local web page with clip previews.

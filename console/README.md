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
- "I just emailed Be Your Kind pitching a promo video. Follow up Friday."
- "Joe Polish replied, he wants a sample clip. Remind me in 2 days."
- "What follow-ups are due this week?" / "Show Be Your Kind's history."
- "Mark Jane Doe Bakery as not a fit, they already have an agency."
- "Export my outreach to Excel."

## Outreach tracking

The console keeps a record of everyone you contact in `console/data/outreach.db`. That's a small SQLite database: it's kept out of git because it holds contact details, and Excel can't lock it.

- **Contacts** are copied from the lead lists the first time you log contact with them, including their phone, email and website. People who aren't in any lead list are tracked too.
- **Statuses:** `new → contacted → replied → interested → meeting → won`, or `lost` / `not_a_fit`. Logging an email, call, DM, visit or text moves a lead to *contacted*, a reply to *replied* and a meeting to *meeting*. The status only moves forward, so a follow-up email won't knock an *interested* lead back to *contacted*. You can still set any status yourself.
- **History:** every email, call, reply and note is stored with its date.
- **Follow-ups** due today or earlier are listed every time the console starts.
- **Nothing is ever deleted.** A dead lead gets the status *lost* or *not a fit*.
- **Only real contact gets logged.** Drafts aren't logged, and it records an email only when you say you sent it.
- **Excel export:** a new dated file in `console/data/exports/` each time, so a copy you have open in Excel never blocks it. It has two sheets: Contacts and History.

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
| `log_outreach` | Records contact that happened; updates status and follow-up | No (shown as 📝) |
| `update_lead` | Sets the status or follow-up date, or adds a note | No (shown as 📝) |
| `list_outreach` | Lists tracked leads and follow-ups that are due | No |
| `outreach_history` | Shows one lead's full history | No |
| `export_outreach` | Saves an Excel file and opens its folder | No |

**When it uses the internet:** each tool comes with a description, and the model picks the one that fits your request. Its instructions say to use the saved data first and to go online only for things that change or aren't stored locally. Every search and page it reads is shown on screen. Searches are capped per question (`max_searches_per_question`), and it ends web answers with a **Sources** list. Check those links: a local model can still overstate what a source says.

**Guardrails (enforced in code):** the model can only use the tools above, and none of them deletes anything. Paths on D: and F: are refused. Folders outside the project can't be opened.

## Settings ([config.yaml](config.yaml))

- `llm.model`: which Ollama model to use. `llm.think: true` makes it reason before each step, which is slower and sometimes smarter.
- `search.backend`:
  - `ddgs` (default) is a free library that scrapes Bing, Yahoo, Google and others, trying them in order (`ddgs_engines`). It needs no key, but individual engines fail now and then.
  - `searxng` is your own SearXNG server. Set `searxng_url`, and enable JSON output in SearXNG's `settings.yml` (`search.formats: [html, json]`). Keep it on your home network.

## Roadmap

1. ✅ Terminal chat with tools and web search.
2. ✅ Outreach tracking: statuses, history, follow-ups, Excel export.
3. Background jobs with progress, so the 5070 and R9700 can work on different videos at the same time.
4. A local web page with clip previews.

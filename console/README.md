# Agent console

Chat with the studio in plain English. A local AI model (`qwen3.5:27b` on the R9700, through Ollama) decides which tools to run and answers with the results. It comes as a **web app** (main) and a **terminal** version, and both share the same agent and tools.

```powershell
cd console
uv sync                 # first time only
uv run korvellan-web    # web app: open http://localhost:8800
uv run korvellan        # terminal version
```

## Web app

| Page | What it's for | Needs the workstation? |
|---|---|---|
| **Today** | Follow-ups due or overdue, the next 14 days, the pipeline by status, and the workstation's state | No |
| **Chat** | The AI assistant. Answers stream in as they're written; tool steps (searches, pages read, data changes) collect in a collapsible activity panel; long jobs ask first with Run/Cancel | **Yes** to chat (the AI runs there). Reading old chats doesn't need it |
| **Outreach** | Every tracked lead: search, filter by status (with counts), and open one to see its history, change its status or follow-up, add notes, or log contact. Export to Excel | No |
| **Leads** | Filter all saved leads (industry, city, has phone/email/website, clip opportunity). "Log" on a row starts tracking it | No |
| **Clips** | Every clipped video and its clips: play them in the page (phone too), download, copy titles, and see why each was picked. Clip jobs show their live progress here | Only to make new clips |

**Layout:** a sidebar with the pages, **New chat**, and your saved chats (grouped by day, searchable). It collapses to an icon rail on a computer and slides in from the ☰ button on a phone. At the bottom: the workstation's status and **Settings** (theme, keyboard shortcuts, log out). The page works on a phone, and `#today`, `#chat`, `#outreach`, `#leads` and `#clips` link straight to a page.

**Clips page:**
- **Make clips** opens a chat with "Clip this: " typed in; paste the link and send.
- While a job runs, it shows under **Working now** with its step (download, transcribe, pick, render) and progress, read from the clipper's own output, and the Clips item in the sidebar gets a dot. Clips appear as each one finishes rendering. To stop a job, use Stop in the chat that started it.
- A video whose run stopped partway is marked **Incomplete**. Ask the chat to clip it again: finished steps (download, transcript, picks) are reused.
- **Delete a clip** with the trash button on its card. Its video and caption files are deleted from `video-pipeline/output/<video>/clips/`, and it's taken out of the video's picks, so clipping the video again won't bring it back.
- **Delete a whole video** with the ⋯ button next to its name: its clips, transcript and picks. A checkbox also deletes the downloaded original in `video-pipeline/input/` (it's re-downloaded if you clip that video again).
- Both ask first, delete for good on every device, and are refused while the clipper is working on that video.

**Images in chat:** attach up to 4 images to a message with the image button in the message box. On a phone it opens your camera or photos; on a computer you can also paste or drag them in. The model sees them along with your question, and follow-up questions can refer back to them. Click a sent image to view it full size.
- Only models that can see images accept them. The model picker marks them with **images**; your Qwen 3.5 models all can.
- Images are shrunk in the browser (longest side 1600 px) and saved with your chats in `console/data/uploads/` (kept out of git). Deleting a chat deletes its images.
- The model is good at the overall picture (what's shown, mood, text on screen) but can get small details wrong, so check anything that matters.

**Chat controls:**
- **Stop** (the square button, or Esc) ends a reply early and keeps what was written. It also stops a running job like the clipper.
- **Copy** is on every answer, and code blocks have their own copy button.
- **Delete a chat:** the ⋯ button next to it in the sidebar. It asks first, and deletes only the chat; outreach logged from it stays.
- **Regenerate** on the last answer asks the model again, with whichever model is picked. It's offered only when that answer didn't change saved data or run a job (logging outreach, updating a lead, finding leads, clipping, exporting), so nothing is done twice.
- Each answer shows the model and its real speed in tokens per second.
- Shortcuts: Enter sends, Shift+Enter adds a new line, Ctrl+Shift+O starts a new chat, Ctrl+K searches chats, and `/` jumps to the message box.

**System status:** the status chip in the header (and the sidebar's workstation row) opens a panel showing only what the app and Ollama actually report:
- whether the workstation is online, and Ollama's version
- the selected model's size, and whether it's installed and in memory (with how much of it is on the GPU)
- its context size
- other models loaded
- whether a reply is being written right now
- the last reply's speed
- the search backend, and whether login is on

When the workstation is offline, chat shows that above the message box with a **Wake** button (once Wake-on-LAN is set up), then counts the time until it comes online. The app doesn't report hardware sensors (temperatures, GPU load) yet, so none are shown.

**Look:** dark by default (Settings → Theme switches to light or to match the device). Fonts: [Geist](https://vercel.com/font) (SIL Open Font License). Icons: [Lucide](https://lucide.dev) (ISC). Both are stored in `static/assets/`, so nothing loads from the internet.

**Where it runs:** the app is built to live on the home server (TrueNAS) and use the workstation for processing: Ollama for the AI, and later a worker for clip jobs. Until the server is ready, it runs on the workstation.

**Model picker:** inside the message box. It lists installed Ollama models that can use tools, with their size and whether they're in memory. Each chat keeps its own model, and a new chat starts with the last one you picked. The first reply after switching is slower while the model loads, and the chat says so while it waits.

### Login and phone access

1. **Set a password** (once; typed in the terminal and stored only as a salted hash in `data/auth.json`):
   `uv run korvellan-web --set-password`
   Changing it later logs out every device.
2. **Let your home network in:** set `web.host: 0.0.0.0` in `config.local.yaml`. The app refuses to start this way without a password.
3. **Windows:** your home Wi-Fi must be set to **Private** (Settings → Network & internet → Wi-Fi → your network → Private). Then allow the port, from an **admin** PowerShell:
   ```powershell
   New-NetFirewallRule -DisplayName "Korvellan Studios web app (home network)" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8800 -Profile Private -RemoteAddress LocalSubnet
   ```
4. **Phone (same Wi-Fi):** open the address the app prints at startup (e.g. `http://10.0.0.104:8800`) and log in. You stay logged in for 90 days. Then use **Add to Home Screen** (iPhone: Share → Add to Home Screen; Android: ⋮ → Add to Home screen) to get the orange **K** icon, which opens full-screen like an app.

Protections: a signed HttpOnly session cookie, lockout after 5 wrong passwords (for 5 minutes), and the icons and manifest are the only things that load without logging in. **Away from home** comes later, with Tailscale on the TrueNAS server. On this PC, Tailscale would clash with NordVPN, since both use 100.64.0.0/10 addresses.

**Saved data** lives wherever the app runs. On the server it goes in the data pool (set `paths.*` in `config.local.yaml`):
- `paths.chats_db`: every chat, saved after each reply
- `paths.outreach_db`: contacts and history

**Personal settings** go in `config.local.yaml`, which is kept out of git and overrides `config.yaml`. That covers things like the workstation's MAC addresses for Wake-on-LAN, and later the server addresses.

**Wake-on-LAN:** the workstation stays on Wi-Fi for the internet and is cabled to the server over Ethernet. The server sends the wake signal down that cable, to every MAC listed in `workstation.mac` (both Ethernet ports).

## Terminal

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
| `web_search` | Searches the internet | No (shown as a step) |
| `read_page` | Reads a web page | No (shown as a step) |
| `log_outreach` | Records contact that happened; updates status and follow-up | No (shown as a step) |
| `update_lead` | Sets the status or follow-up date, or adds a note | No (shown as a step) |
| `list_outreach` | Lists tracked leads and follow-ups that are due | No |
| `outreach_history` | Shows one lead's full history | No |
| `export_outreach` | Saves an Excel file and opens its folder | No |

**When it uses the internet:** each tool comes with a description, and the model picks the one that fits your request. Its instructions say to use the saved data first and to go online only for things that change or aren't stored locally. Every search and page it reads is shown on screen. Searches are capped per question (`max_searches_per_question`), and it ends web answers with a **Sources** list. Check those links: a local model can still overstate what a source says.

**Guardrails (enforced in code):** the model can only use the tools above, and none of them deletes anything. Deleting is something only you can do, from the web app (chats and clips), and it always asks first. Paths on D: and F: are refused. Folders outside the project can't be opened.

## Settings ([config.yaml](config.yaml))

- `llm.base_url`: where Ollama runs. On this PC it's `http://127.0.0.1:11434`. Don't use `localhost` there: on Windows it tries IPv6 first, and that adds about 2 seconds to every call.
- `llm.model`: which Ollama model to use. `llm.think: true` makes it reason before each step, which is slower and sometimes smarter.
- `search.backend`:
  - `ddgs` (default) is a free library that scrapes Bing, Yahoo, Google and others, trying them in order (`ddgs_engines`). It needs no key, but individual engines fail now and then.
  - `searxng` is your own SearXNG server. Set `searxng_url`, and enable JSON output in SearXNG's `settings.yml` (`search.formats: [html, json]`). Keep it on your home network.

## Roadmap

1. ✅ Terminal chat with tools and web search.
2. ✅ Outreach tracking: statuses, history, follow-ups, Excel export.
3. ✅ Web app: Today, Chat, Outreach, Leads, workstation status, and Wake-on-LAN (needs the MAC).
4. Workstation worker: clip jobs run in the background (not tied to a chat), so the 5070 and R9700 can work on different videos at once.
5. ✅ Clip library with previews, downloads and live job progress.
6. Login, then deploy to the TrueNAS server as a Docker app and point it at the workstation.

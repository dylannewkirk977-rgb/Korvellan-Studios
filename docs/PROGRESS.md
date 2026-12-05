# Progress

## Current focus
**Agent console** ([console/](../console/README.md)): terminal chat, outreach tracking, and the **web app** (`uv run korvellan-web`) work. Agreed design: the web app lives on the TrueNAS server and the workstation does the processing (Ollama, clip worker), woken by Wake-on-LAN. Next: the workstation's Ethernet MAC for Wake-on-LAN, then the clip worker.

## Done
- **2026-11-26**: New motherboard (ASUS ProArt X870E-CREATOR WIFI) and **Radeon AI PRO R9700 installed**. Windows reinstalled, so all tools and chat history on C: were lost.
- **2026-11-26**: **Moved the project off D: to `C:\Users\dylan\Downloads\Korvellan-Studios`** (the working copy; `C:\Korvellan-Studios` was a temporary copy and its edits were merged here). New rule: never use D: or F: (see CLAUDE.md).
- **2026-11-26**: Reinstalled uv, ffmpeg, Git, Node LTS, deno, Ollama 0.40.18 (winget) and yt-dlp (`uv tool`). Rebuilt both Python environments. Ollama sees the R9700 via ROCm (31.9 GB) and the 5070. Models are in the default C: location.
- **2026-11-20**: Assessed the dev environment (see [ARCHITECTURE.md](ARCHITECTURE.md)).
- **2026-11-20**: Rebranded the repo from Answer North to Korvellan Studios; added project docs.
- **2026-11-20**: Renamed the local folder to `Korvellan-Studios` and the GitHub repo to `Korvellan-Studios`.
- **2026-11-21**: Chose the first video products: **short vertical clips** and **faceless videos**.
- **2026-11-21**: Installed ffmpeg 9.1 (winget). Verified NVIDIA hardware encoding (h264/hevc/av1_nvenc) on the RTX 5070.
- **2026-11-21**: Agreed on the video pipeline design: one `video-pipeline/` project, shared stages, Clipper recipe first (see [ARCHITECTURE.md](ARCHITECTURE.md)).
- **2026-11-21**: Built the **transcribe** stage: faster-whisper on the RTX 5070 (~30× real time), word-level timestamps → `transcript.json`.
- **2026-11-21**: Installed yt-dlp; added `video-pipeline/input/` (gitignored) for source videos.
- **2026-11-21**: Transcribed a real 48-min gaming video: 92% avg word confidence, ~3 min.
- **2026-11-21**: Built the **pick** stage: local LLM (qwen3.5:9b) picks and ranks the top 10 clips (20–60 s) → `clips.json`. ~2.5 min for a 48-min video.
- **2026-11-21**: Built the **render** stage: picks → 1080×1920 MP4s on NVENC (~10 s/clip, ~10 Mbps). Layouts: `blur` (user's choice) and `crop`.
- **2026-11-21**: Built **captions**: word-by-word, spoken word highlighted yellow, burned in during render. Font size 100, max 16 chars per caption.
- **2026-11-21**: Built **`clipper`** (one command: link or file → download → transcribe → pick → render, reusing finished steps) and **`download`** (yt-dlp into `input/`). Tested end-to-end from a YouTube link: all 10 captioned clips in 1m 39s.

- **2026-11-21**: User ran the full `clipper` on a 40-min Matan Even video: 9 captioned clips (private test only; not rights-cleared for posting).
- **2026-11-21**: Transcription is now **fully offline** (loads the Whisper model locally, never contacts Hugging Face unless the model is missing).
- **2026-11-21**: Added **`auto` layout** (new default): YuNet face detection on 15 frames per video picks `split` (face cam on top, gameplay below), `crop` (centered on one person), or `blur` (groups / no face). Verified: gaming video → split, Matan group video → blur. Installed `opencv-python-headless`.

- **2026-11-21**: Rebuilt **prospect-finder** with two commands:
  - `creators` (new): finds YouTube creators posting long videos with few/no Shorts → `data/creator_prospects.csv`. Tested: "business podcast" → 12 creators, 4 HIGH, in 24 s.
  - `search` (fixed): industry now actually filters (OSM tag presets + name match), any capitalization works (geocoded), searches a radius around the city, flags businesses with no website. **Not yet verified:** the free OpenStreetMap servers were overloaded during testing.

- **2026-11-21**: Local search now covers the **Twin Cities metro** (7 counties, default) or specific cities, and runs on a **local copy of Minnesota's OpenStreetMap data** (`update-map`; 41k businesses indexed, searches in <1 s, offline). The public OSM servers were at capacity all day, so this replaced them. Installed `osmium`. Coverage: thin for trades (29 plumbers metro-wide), good for storefronts (303 dentists, 867 salons).

- **2026-11-26**: **First clipper run on the R9700 with `qwen3.5:27b`** (dense, 17 GB, now the default in `config.yaml`; 9B kept as fallback). Source: *Russell Peters | Blocks Podcast w/ Neal Brennan* (58 min, CC BY on Neal Brennan's channel, `cxyowd71_Qw`). 10 clips in 12m 08s total, including the one-time Whisper download. 27B ran 100% on the R9700 (ROCm0); about 17 s per 5-min transcript chunk. Rendering took 32 s on the 5070. Auto layout chose `crop`.
- **2026-11-26**: User feedback: clips cut off mid-thought. Cause: transcript lines are about 1.3 s and nearly all end in a period, so "end of a sentence" isn't "end of the thought". Fix: `snap_to_pauses` in `pick_moments.py` moves the end to a statement followed by a pause of at least 0.5 s (questions don't count) and the start back up to 8 s to the beginning of the thought. `max_seconds` raised from 60 to 90, and the prompt asks for setup plus a finished payoff. Re-run: 10 clips, 25–54 s, 9 of 10 end at a real pause (#4 still ends with a 0.1 s gap). Old clips kept in `clips-v1/`. Ranking with thinking took 261 s of the 8m 42s.
- **2026-11-30**: yt-dlp warning fixed: reinstalled as `yt-dlp[default]`, which bundles the challenge-solver script (`yt-dlp-ejs`) that deno needs.
- **2026-11-30**: **Agent console, phase 1** (`console/`, `uv run korvellan`). `qwen3.5:27b` with Ollama tool calling. Tools: `query_leads`, `find_local_businesses`, `find_creators`*, `make_clips`*, `list_clips`, `open_folder`, `web_search`, `read_page` (*asks first). D:/F: blocked and `open_folder` limited to the project, both in code. No delete tools. Web search: the model decides from the tool descriptions and the system prompt (local data first, web for things that change), every search is shown, capped at 5 per question, and answers end with Sources. Backend `ddgs` (free; engines fail at random, so it tries Bing → Yahoo → Google → DuckDuckGo → Brave); SearXNG on the TrueNAS server is one config line once it's up. Added `truststore` (uv's Python didn't trust Windows' HTTPS certificates). Tested: leads + website check in 35 s; automatic web search with sources; declining a job. Weakness: it can still overstate a single source (called one vendor's blog post "what most Twin Cities salons use").
- **2026-11-30**: **Agent console, phase 2: outreach tracking.** SQLite at `console/data/outreach.db` (gitignored): contacts (copied from the lead CSVs on first contact, or "other") plus a dated events history. Tools: `log_outreach`, `update_lead`, `list_outreach`, `outreach_history`, `export_outreach` (a new dated .xlsx each time, via `openpyxl`). Status only moves forward automatically; ambiguous names (e.g. many Great Clips) get asked about; nothing is deleted (lost / not_a_fit). Follow-ups that are due show at startup. The model gets a 3-week calendar and weekday names from code, because it got weekdays wrong on its own. The CSVs had no extra columns, so there were no Excel notes to import. Tested end to end with the 27B on a scratch database: logs only real contact (not drafts), handles "next Friday" and "in 2 days", suggests follow-up dates.
- **2026-12-05**: **Web app** (`console/`, FastAPI + uvicorn + one HTML page, no build step). Pages: Today (follow-ups due and upcoming, pipeline counts), Chat (steps stream as they happen, Run/Cancel buttons for long jobs, the conversation survives a page reload), Outreach (search and filter, a drawer with history, status/follow-up/notes, a log form with name suggestions that also fill in the city), Leads (filters and "Log" per row). Workstation status pill, an offline card in chat, and `/api/wake` (Wake-on-LAN magic packet; needs `workstation.mac` in the gitignored `config.local.yaml`). The agent loop moved to `agent.py`, shared by the terminal and the web. In web mode, `open_folder` is hidden and the Excel export becomes a download link. Fixes from testing: Cancel now says "cancelled" (before, the model blamed the internet); empty fields come back as "(none recorded)" (the model was inventing services); each message carries a 14-day calendar (the model said Wednesday = Dec 10). Checked in Edge at desktop width and in true 390 px phone frames. Binds to 127.0.0.1 only; needs a login before it's opened to the network. **Chats are saved** to `paths.chats_db` (SQLite, gitignored) after every reply and reload from it after a restart (tested: the restored chat remembered a code word). There's a History drawer with search, and New starts a fresh chat without losing the old one. On the server, point `chats_db` and `outreach_db` at the data pool. Wake-on-LAN sends to both Ethernet MACs (only the cabled port listens; the workstation's Wi-Fi can't wake it). Decided with the user: the app moves to the TrueNAS server later, the workstation sleeps instead of shutting down (Fast Startup stays on for now), and whether a wake from shutdown works will be tested.
- **2026-12-05**: **Model picker** in chat: lists installed Ollama models that can use tools (via `/api/show` capabilities), keeps a model per chat (saved with the chat), and a new chat starts with the last pick. Tested switching from the 27B to the 9B mid-chat. Looked up **Qwen 4** (`qwen4:35b-a3b`, MoE with ~3B active, 1M context, tools and thinking): 36–37 GB, so it won't fully fit the R9700's 32 GB and would spill into RAM. Not downloaded yet (user to decide).
- **2026-12-05**: **Login + phone access.** One password (`uv run korvellan-web --set-password`, PBKDF2 hash in gitignored `console/data/auth.json`), signed HttpOnly cookie for 90 days, lockout after 5 wrong tries for 5 minutes, and the app refuses `web.host: 0.0.0.0` without a password. Home-screen app: manifest plus K icons (SVG, 512/192 PNG, 180 apple-touch), opens full-screen. Tested: redirects, 401s, wrong password, forged cookie, lockout, and access via the Wi-Fi IP. The user's `config.local.yaml` now has `web.host: 0.0.0.0`. **Still to do by the user:** set a password, switch "NataliesWiFi" from Public to Private in Windows, and add the firewall rule (admin; the command is in console/README.md). Away-from-home access waits for Tailscale on the TrueNAS server (it would clash with NordVPN on this PC). **Done by the user, same day:** password set, Wi-Fi switched to Private. The firewall rule was added with the user's OK (inbound TCP 8800, Private profile, local subnet only; verified).
- **2026-12-05**: **Web app redesign** (still one page with no build step; now `static/index.html` plus `static/assets/app.css`, `app.js`, the icon sprite and fonts). This was a full redesign, done to the user's spec:
  - **Look:** neutral near-black palette with the orange used only for active states and primary actions; dark by default, plus a light theme. Geist font and Lucide icons, both stored locally (OFL and ISC licenses); no emoji in the interface.
  - **Layout:** a collapsible sidebar (icon rail on a computer, slide-in on a phone) with New chat, the pages, and saved chats grouped by day with search. The bottom of the sidebar has the workstation's status and Settings (theme, shortcuts, log out).
  - **Chat:** a centered empty state, a floating composer with the model picker built in, answers streamed token by token, and tool steps in a collapsible activity panel. Also: a Run/Cancel card, offline and error cards with Wake and Try again, copy (answers and code), and regenerate.
  - **System panel:** only real data from Ollama (`/api/ps`): model size, memory and % on GPU, context size, generating or idle, and the last reply's tokens/s.
  - **Delete chats** from the ⋯ menu in the sidebar (asks first; only the chat is removed, not outreach it logged).
  - **Business pages:** Today, Outreach and Leads restyled, with a stat strip, a pipeline meter, status filter chips with counts, dense tables and side sheets.
  - **Backend:**
    - streaming from Ollama (`llm.chat_stream`)
    - a real **Stop** (closes the model connection or ends a running job's whole process tree; Esc works too)
    - **Regenerate**, refused when the answer logged outreach, changed a lead, or ran a job
    - typed step events (`kind`/`label`/`detail`, with the terminal keeping its own icons)
    - `/api/status` now also reports loaded models, the Ollama version and how many replies are being written
  - **Found and fixed:** `localhost` on Windows added ~2 s to every Ollama call (it tries IPv6 first), so the status check took 6 s and could time out. `llm.base_url` is now `http://127.0.0.1:11434`, and the page no longer waits on the status check to draw.
  - **Tested:**
    - with the real 27B: streaming, Stop (partial answer kept), Regenerate, the refusal after logging outreach, and Run/Cancel
    - headless Edge driven over its debugging protocol: desktop, true 390 px phone, offline, waking, light theme and login, with no console errors or horizontal overflow
    - the terminal console still works

## Feedback so far
- Test video: timestamps were decent, but the source itself is low-energy. Need a livelier Creative Commons podcast/interview.
- No caption censoring for now (user's call).

## Next
1. Wake-on-LAN test once the server is running. The workstation stays on Wi-Fi for the internet and is cabled to the server over Ethernet; the links show "disconnected" only because the server is off. Both Ethernet MACs are in `console/config.local.yaml`. Test waking from sleep and from shutdown (that decides whether Fast Startup goes off). The server needs to reach Ollama on the workstation over that cable: work out the addressing (if it's a direct cable, both ends need static IPs), and NordVPN's "Invisibility on LAN" (already turned off, 2026-12-05).
2. Workstation worker for clip jobs (background, with progress), then a clip library with previews, then deploy to TrueNAS (login is done).
3. SearXNG on the TrueNAS server → set `search.backend: searxng` in `console/config.yaml`.
4. Clipper: re-run on new source material for user review (old test clips deleted 2026-11-30).
5. Later: speaker-following crop for group shows (crop onto whoever is talking).
6. Later: loudness detection to catch non-verbal moments (screams, big plays) in gaming content.
7. Later: optional caption censoring.

## Waiting on
- **Radeon AI PRO R9700**: installed 2026-11-26. Remaining:
  1. ~~AMD driver, verify detection~~ (done: Ollama sees it via ROCm).
  - Partly done: `qwen3.5:27b` pulled, set in `config.yaml`, and confirmed running fully on the R9700. The NVIDIA card is not hidden from Ollama yet (not needed so far, since the 27B fits on the R9700 alone).
  2. Ollama on the R9700 only (hide the NVIDIA card from it); pull a ~30B model; switch `llm.model` in `video-pipeline/config.yaml`; compare picks against the 9B model.
  3. ~~**Build the agent console**~~ (phase 1 done 2026-11-30; remaining phases are under Next) (`console/`, approved for after the install): chat in plain English, local LLM calls the existing tools (creators, search, download, clipper, open folder, outreach drafts). Include **lead tools**: query `local_prospects.csv` / `creator_prospects.csv` ("salons in Edina with a phone"), draft pitches, and track outreach (contacted / replied / follow-up dates) in a small local database (not the CSV, since Excel locks open files), with export to Excel and a one-time import of any notes the user added in Excel. Phases: terminal chat → background jobs + progress → local web UI with clip previews. Tools allowlisted, no deletes, D: and F: blocked in code, confirm before long jobs.

## Known issues
- **prospect-finder `search`**: OpenStreetMap is incomplete for trades (e.g. only 29 plumbers in the metro) and "no website" often means "not listed". If trade leads matter, consider Google Places API (paid). The `twin-cities` region is a rectangle, so it includes a few towns just outside the 7 counties (e.g. Big Lake, Buffalo, Monticello).

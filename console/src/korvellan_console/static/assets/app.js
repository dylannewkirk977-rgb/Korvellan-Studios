/* Korvellan Studios console: the web app's script (no build step, no dependencies).

   Sections: utilities · API · shared UI (icons, toasts, popovers, sheets) · status & wake ·
   navigation & sidebar · chat (thread, streaming, composer, models) · Today · Outreach ·
   Leads · contact sheets · keyboard shortcuts · start. */
"use strict";

/* ============================================================ utilities */
const STATUSES = ["new", "contacted", "replied", "interested", "meeting", "won", "lost", "not_a_fit"];
const ACTIONS = ["email", "call", "dm", "visit", "text", "reply", "meeting", "note"];
const ACTIVE = ["contacted", "replied", "interested", "meeting"];
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const label = s => String(s || "").replace(/_/g, " ");
const cap = s => (s = label(s)) && s[0].toUpperCase() + s.slice(1);
const icon = (name, cls = "") => `<svg class="i ${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`;
const el = html => { const t = document.createElement("template"); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
const store = {
  get: k => { try { return localStorage.getItem(k); } catch { return null; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
};
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform);
const MOD = IS_MAC ? "⌘" : "Ctrl";
const touch = matchMedia("(hover: none), (pointer: coarse)");
const narrow = matchMedia("(max-width: 899px)");
const newId = () => crypto.randomUUID ? crypto.randomUUID() : Date.now().toString(16) + Math.random().toString(16).slice(2);

const S = {
  status: null, statusError: false, view: null,
  models: [], defaultModel: null, pick: null,      // installed tool-capable models; the picked one
  cid: store.get("k-cid") || newId(),
  chatModel: null,                                   // the open chat's model (null = new chat)
  busy: false, stopping: false, waiting: false, canRegenerate: false,
  lastStats: null, waking: null, history: [],
};
store.set("k-cid", S.cid);

function today() { return S.status?.today || new Date().toISOString().slice(0, 10); }
function addDays(iso, n) { const d = new Date(iso + "T12:00:00"); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10); }
function fmtDate(iso, opts = { weekday: "short", month: "short", day: "numeric" }) {
  return iso ? new Date(iso + "T12:00:00").toLocaleDateString(undefined, opts) : "";
}
function dueTag(iso) {
  if (!iso) return "";
  const t = today();
  if (iso < t) return `<span class="pill bad">${icon("clock")}Overdue · ${esc(fmtDate(iso))}</span>`;
  if (iso === t) return `<span class="pill warn">${icon("clock")}Today</span>`;
  return `<span class="pill">${esc(fmtDate(iso))}</span>`;
}
const statusTag = s => `<span class="status s-${esc(s)}">${esc(label(s))}</span>`;
function relTime(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/* ============================================================ API */
async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || (opts.body ? "POST" : "GET"),
    headers: { "Content-Type": "application/json" },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (res.status === 401) { location.href = "/login" + location.hash; throw new Error("Please log in."); }
  if (!res.ok) {
    let msg = res.statusText || `Error ${res.status}`;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

/** POST and read the reply as JSON lines, calling onEvent for each. */
async function streamEvents(path, body, onEvent) {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (res.status === 401) { location.href = "/login" + location.hash; return; }
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch {}
    throw new Error(msg);
  }
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let nl;
    while ((nl = buf.indexOf("\n")) >= 0) {
      const line = buf.slice(0, nl); buf = buf.slice(nl + 1);
      if (line.trim()) onEvent(JSON.parse(line));
    }
  }
}

/* ============================================================ shared UI */
function toast(text, kind = "ok") {
  const t = el(`<div class="toast ${kind}">${icon(kind === "bad" ? "circle-alert" : kind === "info" ? "info" : "circle-check")}<div>${esc(text)}</div></div>`);
  $("#toasts").appendChild(t);
  setTimeout(() => t.remove(), kind === "bad" ? 6000 : 3200);
}

async function copyText(text) {
  try { if (navigator.clipboard && isSecureContext) { await navigator.clipboard.writeText(text); return true; } } catch {}
  // Plain http on the home network has no clipboard API; this older way still works there.
  const ta = Object.assign(document.createElement("textarea"), { value: text });
  ta.setAttribute("readonly", ""); ta.style.cssText = "position:fixed;opacity:0;top:0";
  document.body.appendChild(ta); ta.select();
  let ok = false; try { ok = document.execCommand("copy"); } catch {}
  ta.remove();
  return ok;
}
function copyButton(getText, title = "Copy") {
  const b = el(`<button class="icon-btn" title="${title}" aria-label="${title}">${icon("copy", "i-sm")}</button>`);
  b.addEventListener("click", async () => {
    if (!(await copyText(getText()))) { toast("Couldn't copy on this device.", "bad"); return; }
    b.innerHTML = icon("check", "i-sm"); b.classList.add("ok");
    setTimeout(() => { b.innerHTML = icon("copy", "i-sm"); b.classList.remove("ok"); }, 1500);
  });
  return b;
}

/* Popover: a floating panel anchored to a button. Closes on outside click / Escape.
   On phones it can sit at the bottom of the screen instead ({bottom: true}). */
let openPop = null;
function closePopover(restoreFocus = true) {
  if (!openPop) return;
  const { node, anchor } = openPop;
  openPop = null;
  node.remove();
  anchor?.setAttribute("aria-expanded", "false");
  if (restoreFocus) anchor?.focus({ preventScroll: true });
}
function popover(anchor, content, { align = "start", side = "below", width, bottom = false, onRender } = {}) {
  const same = openPop?.anchor === anchor;
  closePopover(false);
  if (same) return null;
  const node = el(`<div class="popover" role="dialog"></div>`);
  if (width) node.style.width = width + "px";
  typeof content === "string" ? (node.innerHTML = content) : node.appendChild(content);
  document.body.appendChild(node);
  openPop = { node, anchor, place };
  anchor.setAttribute("aria-expanded", "true");
  function place() {
    if (bottom && innerWidth <= 640) { node.classList.add("bottom"); return; }
    const r = anchor.getBoundingClientRect(), w = node.offsetWidth, h = node.offsetHeight;
    let left = align === "end" ? r.right - w : r.left;
    left = Math.max(8, Math.min(left, innerWidth - w - 8));
    let top = side === "above" ? r.top - h - 6 : r.bottom + 6;
    if (top + h > innerHeight - 8) top = Math.max(8, r.top - h - 6);
    if (top < 8) top = 8;
    node.style.left = left + "px"; node.style.top = top + "px";
  }
  place();
  onRender?.(node);
  (node.querySelector("[aria-checked=true]") || node.querySelector("button, input"))?.focus({ preventScroll: true });
  return node;
}
document.addEventListener("pointerdown", e => {
  if (openPop && !openPop.node.contains(e.target) && !openPop.anchor.contains(e.target)) closePopover(false);
}, true);
addEventListener("resize", () => openPop?.place());

/* Arrow-key movement inside menus. */
function menuKeys(node) {
  node.addEventListener("keydown", e => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const items = $$(".menu-item:not(:disabled)", node);
    const i = items.indexOf(document.activeElement);
    items[(i + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
    e.preventDefault();
  });
}

/* Sheet: a side panel (full screen on phones), built on <dialog> for focus and Escape handling. */
function sheet(title, bodyHtml) {
  $("dialog.sheet")?.remove();
  const d = el(`<dialog class="sheet" aria-label="${esc(title)}">
    <div class="sheet-head"><h2>${esc(title)}</h2><button class="icon-btn" data-close aria-label="Close">${icon("x")}</button></div>
    <div class="sheet-body">${bodyHtml}</div></dialog>`);
  document.body.appendChild(d);
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", e => { if (e.target === d) d.close(); });   // backdrop
  $("[data-close]", d).addEventListener("click", () => d.close());
  d.showModal();
  return d;
}

/* ============================================================ status & wake */
async function loadStatus() {
  try {
    S.status = await api("/api/status");
    S.statusError = false;
    if (S.status.workstation.online && S.waking) { S.waking = null; toast(`${S.status.workstation.name} is online.`); }
    if (S.status.workstation.online && !S.models.length) loadModels();
  } catch {
    S.statusError = true;
  }
  renderStatus();
}

function wsState() {
  if (S.statusError) return { cls: "bad", text: "App unreachable", short: "Unreachable" };
  const s = S.status;
  if (!s) return { cls: "", text: "Checking…", short: "Checking…" };
  const ws = s.workstation;
  if (ws.online) {
    if (S.busy || s.generating) return { cls: "busy", text: "Generating", short: "Generating" };
    return { cls: "ok", text: "Online", short: "Online" };
  }
  if (S.waking) {
    const sec = Math.round((Date.now() - S.waking) / 1000);
    return { cls: "warn", text: `Waking · ${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`, short: "Waking" };
  }
  return { cls: "warn", text: "Offline", short: "Offline" };
}
function loadedInfo(name) { return S.status?.workstation.loaded?.find(m => m.name === name); }

function renderStatus() {
  const s = S.status, st = wsState(), ws = s?.workstation;
  const name = ws?.name || "Workstation";
  $("#chip-dot").className = "dot " + st.cls;
  $("#chip-text").textContent = `${name} · ${st.text}`;
  $("#status-chip").title = `${name}: ${st.text}. Click for system details.`;
  $("#sb-dot").className = "dot " + st.cls;
  $("#sb-ws-name").textContent = name;
  $("#sb-ws-sub").textContent = ws?.online ? `${st.short} · ${S.pick || s.model}` : st.text;
  $$("[data-due]").forEach(b => b.textContent = s?.follow_ups_due || "");
  $$("[data-clip-busy]").forEach(d => d.hidden = !s?.clip_jobs);
  if (s?.clip_jobs && S.view === "clips" && !clipTimer) loadClips();   // a job started elsewhere
  $("#sb-account-sub").textContent = s ? (s.login ? "Signed in on this device" : "Local access, no login") : "This device";
  renderOffline();
  renderModelButton();
  renderTodayWorkstation();
  if (openPop?.node.classList.contains("sys")) renderSystem(openPop.node);
}

async function wake() {
  try { await api("/api/wake", { method: "POST" }); }
  catch (e) { toast(e.message, "bad"); return; }
  S.waking = Date.now();
  toast("Wake signal sent. It usually takes 10–60 seconds.", "info");
  renderStatus();
  const tick = setInterval(() => {
    if (!S.waking) { clearInterval(tick); return; }
    if (Date.now() - S.waking > 180000) {
      S.waking = null; clearInterval(tick);
      toast("No answer after 3 minutes. Check that the workstation is plugged in and Wake-on-LAN is on.", "bad");
      renderStatus(); return;
    }
    renderStatus();
  }, 1000);
  const poll = setInterval(async () => { if (!S.waking) { clearInterval(poll); return; } await loadStatus(); }, 4000);
}

function wakeAction(small = false) {
  const ws = S.status?.workstation;
  if (!ws || ws.online) return "";
  if (S.waking) return `<button class="btn ${small ? "btn-sm" : ""}" disabled>${icon("loader-circle", "spin")}Waking…</button>`;
  return ws.can_wake
    ? `<button class="btn btn-primary ${small ? "btn-sm" : ""}" data-wake>${icon("power")}Wake</button>`
    : `<span class="muted" style="font-size:12px">Wake-on-LAN isn't set up</span>`;
}
document.addEventListener("click", e => { if (e.target.closest("[data-wake]")) wake(); });

/* System panel: everything here is read from the app and Ollama; nothing is estimated. */
function renderSystem(node) {
  const s = S.status, ws = s?.workstation, st = wsState();
  const pick = S.pick || s?.model;
  const model = S.models.find(m => m.name === pick);
  const inMem = loadedInfo(pick);
  const expires = iso => {
    if (!iso) return "";
    const m = Math.round((new Date(iso) - Date.now()) / 60000);
    return m > 1440 * 365 ? "stays loaded" : m <= 0 ? "unloading" : `unloads in ${m} min`;
  };
  const row = (k, v) => `<div class="kv-row"><span class="k">${k}</span><span class="v">${v}</span></div>`;
  let html = `<div class="sys-head"><span class="t">System</span>
      <button class="icon-btn" data-refresh title="Refresh" aria-label="Refresh">${icon("refresh-cw", "i-sm")}</button></div>`;
  if (!s) {
    html += `<div class="sys-sec"><p class="note">${S.statusError ? "The app isn't answering. Is it still running?" : "Checking…"}</p></div>`;
  } else {
    html += `<div class="sys-sec"><div class="sys-ws">
        <span class="ico">${icon("monitor")}</span>
        <span class="t"><div class="t1">${esc(ws.name)}</div>
          <div class="t2">${ws.online ? `Ollama ${esc(ws.ollama_version || "")} reachable` : S.waking ? "Wake signal sent, waiting for it to start" : "Not reachable: asleep or off"}</div></span>
        <span class="pill ${st.cls === "ok" ? "ok" : st.cls === "busy" ? "accent" : st.cls === "bad" ? "bad" : "warn"}">${esc(st.text)}</span>
      </div>${!ws.online ? `<div style="margin-top:10px">${wakeAction(true)}</div>` : ""}</div>`;
    html += `<div class="sys-sec"><h4>Model for ${S.chatModel ? "this chat" : "new chats"}</h4>
      ${row("Name", `<span class="mono">${esc(pick || "")}</span>`)}
      ${model ? row("Size", `${esc(model.params ? model.params + " · " : "")}${model.size_gb} GB`) : ""}
      ${row("Available", ws.online ? (model ? "Installed, can use tools" : "Not installed") : "Unknown while offline")}
      ${ws.online ? row("Memory", inMem
          ? `Loaded · ${inMem.vram_gb} GB${inMem.gpu_percent != null ? ` · ${inMem.gpu_percent}% on GPU` : ""}`
          : "Not loaded · loads on the next message") : ""}
      ${inMem?.context ? row("Context", `${inMem.context.toLocaleString()} tokens`) : ""}
    </div>`;
    const others = (ws.loaded || []).filter(m => m.name !== pick);
    if (others.length) {
      html += `<div class="sys-sec"><h4>Also in memory</h4>${others.map(m =>
        row(`<span class="mono">${esc(m.name)}</span>`, `${m.vram_gb} GB${m.gpu_percent != null ? ` · ${m.gpu_percent}% GPU` : ""}<br><span class="muted">${expires(m.expires_at)}</span>`)).join("")}</div>`;
    }
    const gen = s.generating || 0;
    html += `<div class="sys-sec"><h4>Inference</h4>
      ${row("Now", gen ? `Writing ${gen} repl${gen === 1 ? "y" : "ies"}` : "Idle")}
      ${row("Last reply", S.lastStats?.tokens_per_second
          ? `${S.lastStats.tokens_per_second} tokens/s · ${S.lastStats.tokens} tokens`
          : "No reply yet this session")}
      ${inMem ? row("Unloads", expires(inMem.expires_at).replace("unloads ", "")) : ""}
    </div>
    <div class="sys-sec"><h4>Services</h4>
      ${row("Web search", s.search === "searxng" ? "SearXNG (your server)" : "DDGS (public engines)")}
      ${row("Login", s.login ? "On" : "Off: this computer only")}
    </div>`;
  }
  node.innerHTML = html;
  $("[data-refresh]", node)?.addEventListener("click", async e => {
    e.currentTarget.innerHTML = icon("refresh-cw", "i-sm spin");
    await loadStatus();
  });
}
function openSystem(anchor, opts = {}) {
  const node = popover(anchor, "", { width: 340, bottom: true, ...opts });
  if (!node) return;
  node.classList.add("sys");
  node.setAttribute("aria-label", "System status");
  renderSystem(node);
  loadStatus();
}
$("#status-chip").addEventListener("click", e => openSystem(e.currentTarget, { align: "end" }));
$("#sb-system").addEventListener("click", e => openSystem(e.currentTarget, { side: "above" }));

/* ============================================================ navigation & sidebar */
const VIEWS = { today: "Today", chat: "Chat", outreach: "Outreach", leads: "Leads", clips: "Clips" };

function show(view) {
  if (!VIEWS[view]) view = "today";
  S.view = view;
  store.set("k-view", view);
  if (location.hash.slice(1) !== view) history.replaceState(null, "", "#" + view);
  $$(".view").forEach(v => v.hidden = v.id !== "view-" + view);
  $$(".nav-item").forEach(b => b.dataset.view === view ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"));
  renderTopbar();
  setNav(false);
  closePopover(false);
  $$("dialog[open]").forEach(d => d.close());
  if (view === "today") loadToday();
  if (view === "outreach") loadOutreach();
  if (view === "leads") loadLeads();
  if (view === "clips") loadClips(); else { clearTimeout(clipTimer); clipTimer = null; $$("#c-videos video").forEach(v => v.pause()); }
  if (view === "chat") { measureDock(); scrollToEnd(); if (!touch.matches) setTimeout(() => input.focus(), 30); }
}
$$(".nav-item").forEach(b => b.addEventListener("click", () => show(b.dataset.view)));
addEventListener("hashchange", () => { const v = location.hash.slice(1); if (VIEWS[v] && v !== S.view) show(v); });

function renderTopbar() {
  const v = S.view;
  $("#title").textContent = v === "chat" ? (chatTitle() || "New chat") : VIEWS[v];
  $("#subtitle").textContent = v === "today" ? fmtDate(today(), { weekday: "long", month: "long", day: "numeric" }) : "";
  const acts = $("#top-actions");
  acts.innerHTML = {
    today: `<button class="btn" data-log>${icon("plus")}<span class="lbl">Log contact</span></button>`,
    chat: `<button class="btn btn-ghost" data-newchat title="New chat (${MOD}+Shift+O)">${icon("square-pen")}<span class="lbl">New chat</span></button>`,
    outreach: `<a class="btn btn-ghost" href="/api/outreach/export" title="Download an Excel file">${icon("download")}<span class="lbl">Export</span></a>
               <button class="btn btn-primary" data-log>${icon("plus")}<span class="lbl">Log contact</span></button>`,
    leads: "",
    clips: `<button class="btn btn-ghost" data-refresh title="Check for new clips">${icon("refresh-cw")}<span class="lbl">Refresh</span></button>
            <button class="btn btn-primary" data-newclip title="Start a chat to clip a video">${icon("scissors")}<span class="lbl">Make clips</span></button>`,
  }[v];
  $("[data-log]", acts)?.addEventListener("click", () => openLog());
  $("[data-newclip]", acts)?.addEventListener("click", startClipChat);
  $("[data-refresh]", acts)?.addEventListener("click", () => loadClips());
  $("[data-newchat]", acts)?.addEventListener("click", newChat);
}
function chatTitle() {
  const first = $(".msg-user", thread);
  if (!first) return "";
  const t = first.textContent.replace(/\s+/g, " ").trim() || ($(".msg-image", first) ? "Image" : "");
  return t.length > 60 ? t.slice(0, 60) + "…" : t;
}

/* Collapsible sidebar (desktop) and slide-in navigation (phones). */
const app = $("#app");
function setCollapsed(c) {
  app.toggleAttribute("data-collapsed", c);
  store.set("k-sidebar", c ? "collapsed" : "open");
  const b = $("#collapse-btn");
  b.setAttribute("aria-expanded", String(!c));
  b.title = b.ariaLabel = c ? "Expand sidebar" : "Collapse sidebar";
}
$("#collapse-btn").addEventListener("click", () => setCollapsed(!app.hasAttribute("data-collapsed")));
setCollapsed(store.get("k-sidebar") === "collapsed");

let scrim = null;
function setNav(open) {
  if (!narrow.matches) open = false;
  app.toggleAttribute("data-nav-open", open);
  $("#menu-btn").setAttribute("aria-expanded", String(open));
  if (open && !scrim) {
    scrim = el(`<div class="scrim"></div>`);
    scrim.addEventListener("click", () => setNav(false));
    document.body.appendChild(scrim);
    setTimeout(() => $(".nav-item[aria-current]")?.focus(), 50);
  } else if (!open && scrim) { scrim.remove(); scrim = null; }
}
$("#menu-btn").addEventListener("click", () => setNav(true));
narrow.addEventListener("change", () => setNav(false));

/* Saved chats in the sidebar, grouped by age, searchable. */
const loadHistory = async () => {
  const q = $("#h-search").value.trim();
  try { S.history = await api(`/api/chats?limit=80${q ? "&text=" + encodeURIComponent(q) : ""}`); }
  catch { S.history = []; }
  renderHistory();
};
function renderHistory() {
  const box = $("#history"), q = $("#h-search").value.trim();
  if (!S.history.length) {
    box.innerHTML = `<div class="h-empty">${q ? "No chats match." : "Saved chats appear here."}</div>`;
    return;
  }
  const start = new Date(); start.setHours(0, 0, 0, 0);
  const day = 86400000;
  const group = iso => {
    const t = new Date(iso).getTime();
    return t >= start ? "Today" : t >= start - day ? "Yesterday" : t >= start - 7 * day ? "Previous 7 days"
      : t >= start - 30 * day ? "Previous 30 days" : "Older";
  };
  let last = "", html = "";
  for (const c of S.history) {
    const g = group(c.updated);
    if (g !== last) { html += `<div class="h-group">${g}</div>`; last = g; }
    html += `<div class="h-row" role="listitem"><button class="h-item" data-id="${esc(c.id)}" ${c.id === S.cid ? 'aria-current="true"' : ""}
      title="${esc(c.title)} · ${esc(relTime(c.updated))}">${esc(c.title)}</button>
      <button class="icon-btn h-more" data-more="${esc(c.id)}" aria-haspopup="menu" aria-label="Options for ${esc(c.title)}" title="Chat options">${icon("ellipsis", "i-sm")}</button></div>`;
  }
  box.innerHTML = html;
}
$("#history").addEventListener("click", e => {
  const more = e.target.closest(".h-more");
  if (more) { chatMenu(more); return; }
  const b = e.target.closest(".h-item");
  if (!b) return;
  if (S.busy) { toast("Wait for the current reply to finish (or stop it) first.", "info"); return; }
  openChat(b.dataset.id);
  show("chat");
});

/* Per-chat options: delete (asks first; it can't be undone). */
function chatMenu(anchor) {
  const id = anchor.dataset.more;
  const chat = S.history.find(c => c.id === id);
  const node = popover(anchor, `<button class="menu-item danger" data-delete>${icon("trash-2")}<span class="t">Delete chat</span></button>`, { width: 200 });
  if (!node) return;
  node.setAttribute("role", "menu");
  $("[data-delete]", node).addEventListener("click", async () => {
    closePopover(false);
    if (!(await confirmDialog("Delete this chat?", `“${chat?.title || "This chat"}” will be removed for good, on every device. Outreach you logged from it stays.`, "Delete"))) return;
    try { await api(`/api/chat/${encodeURIComponent(id)}`, { method: "DELETE" }); }
    catch (e) { toast(e.message, "bad"); return; }
    toast("Chat deleted.");
    if (id === S.cid) openChat(newId());
    loadHistory();
  });
}

/* A yes/no question in a small dialog; resolves true when confirmed.
   With `check` (a label), it also shows a checkbox and resolves {checked} or false. */
function confirmDialog(title, text, okLabel = "OK", check = null) {
  return new Promise(resolve => {
    const d = el(`<dialog class="modal" aria-label="${esc(title)}">
      <div class="confirm-body"><h2>${esc(title)}</h2><p></p>
        ${check ? `<label class="check-row"><input type="checkbox"><span></span></label>` : ""}</div>
      <div class="confirm-actions"><button class="btn" data-no>Cancel</button><button class="btn btn-danger" data-yes>${esc(okLabel)}</button></div>
    </dialog>`);
    $("p", d).textContent = text;
    if (check) $(".check-row span", d).textContent = check;
    document.body.appendChild(d);
    let answer = false;
    d.addEventListener("close", () => { d.remove(); resolve(answer && check ? { checked: $(".check-row input", d).checked } : answer); });
    d.addEventListener("click", e => { if (e.target === d) d.close(); });
    $("[data-no]", d).addEventListener("click", () => d.close());
    $("[data-yes]", d).addEventListener("click", () => { answer = true; d.close(); });
    d.showModal();
    $("[data-no]", d).focus();
  });
}
$("#h-search").addEventListener("input", debounce(loadHistory, 220));
$("#h-search").addEventListener("keydown", e => { if (e.key === "Escape") { e.target.value = ""; loadHistory(); e.target.blur(); } });

/* Settings menu: theme, shortcuts, log out. */
$("#sb-account").addEventListener("click", e => {
  const pref = store.get("k-theme") || "dark";
  const node = popover(e.currentTarget, `
    <div class="menu-label">Theme</div>
    ${[["dark", "Dark", "moon"], ["light", "Light", "sun"], ["system", "Match device", "monitor"]].map(([v, t, ic]) =>
      `<button class="menu-item" role="menuitemradio" aria-checked="${pref === v}" data-theme="${v}">${icon(ic)}<span class="t">${t}</span>${icon("check", "check")}</button>`).join("")}
    <div class="menu-sep"></div>
    <button class="menu-item" data-shortcuts>${icon("keyboard")}<span class="t">Keyboard shortcuts</span></button>
    ${S.status?.login ? `<button class="menu-item" data-logout>${icon("log-out")}<span class="t">Log out of this device</span></button>` : ""}
  `, { side: "above", width: 240 });
  if (!node) return;
  node.setAttribute("role", "menu");
  menuKeys(node);
  $$("[data-theme]", node).forEach(b => b.addEventListener("click", () => { store.set("k-theme", b.dataset.theme); applyTheme(); closePopover(); }));
  $("[data-shortcuts]", node).addEventListener("click", () => { closePopover(); showShortcuts(); });
  $("[data-logout]", node)?.addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" }).catch(() => {});
    location.href = "/login";
  });
});
function applyTheme() {
  const p = store.get("k-theme") || "dark";
  const dark = p === "system" ? matchMedia("(prefers-color-scheme: dark)").matches : p !== "light";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $('meta[name="theme-color"]').content = dark ? "#09090b" : "#f3f3f5";
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", applyTheme);
applyTheme();

const SHORTCUTS = [
  ["Send message", ["Enter"]], ["New line", ["Shift", "Enter"]], ["Stop the reply", ["Esc"]],
  ["New chat", [MOD, "Shift", "O"]], ["Search chats", [MOD, "K"]], ["Focus the message box", ["/"]],
];
function showShortcuts() {
  const d = el(`<dialog class="modal" aria-label="Keyboard shortcuts">
    <div class="sheet-head"><h2>Keyboard shortcuts</h2><button class="icon-btn" data-close aria-label="Close">${icon("x")}</button></div>
    <div class="shortcuts">${SHORTCUTS.map(([t, keys]) => `<span>${t}</span><span class="keys">${keys.map(k => `<kbd>${k}</kbd>`).join("")}</span>`).join("")}</div>
  </dialog>`);
  document.body.appendChild(d);
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", e => { if (e.target === d || e.target.closest("[data-close]")) d.close(); });
  d.showModal();
}

/* ============================================================ chat: Markdown */
function inline(s) {
  s = esc(s);
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*\w])\*([^*\s][^*]*)\*(?!\w)/g, "$1<em>$2</em>");
  s = s.replace(/\[([^\]]+)\]\(((?:https?:\/\/|\/api\/)[^)\s]+)\)/g, (m, t, u) => `<a href="${u}" target="_blank" rel="noopener">${t}</a>`);
  s = s.replace(/(^|[\s(])(https?:\/\/[^\s<)]+[^\s<).,;:!?'"])/g, (m, p, u) => `${p}<a href="${u}" target="_blank" rel="noopener">${u}</a>`);
  return s;
}
const LIST = /^\s*([-*•+]|\d+[.)])\s+/;
function md(text) {
  const lines = String(text || "").replace(/\r/g, "").split("\n");
  let html = "", i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const fence = line.match(/^\s*```\s*([\w+#.-]*)/);
    if (fence) {
      const code = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      i++;
      html += `<div class="code"><div class="code-head">${esc(fence[1] || "text")}<span data-copy-code></span></div><pre><code>${esc(code.join("\n"))}</code></pre></div>`;
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line) && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {
      const cells = l => l.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
      html += `<div class="tbl"><table><thead><tr>${cells(line).map(c => `<th>${inline(c)}</th>`).join("")}</tr></thead><tbody>`;
      i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) html += `<tr>${cells(lines[i++]).map(c => `<td>${inline(c)}</td>`).join("")}</tr>`;
      html += "</tbody></table></div>";
      continue;
    }
    const h = line.match(/^(#{1,6})\s+(.*)/);
    if (h) { const n = Math.min(h[1].length + 2, 6); html += `<h${n}>${inline(h[2].replace(/#+\s*$/, ""))}</h${n}>`; i++; continue; }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { html += "<hr>"; i++; continue; }
    if (/^\s*>/.test(line)) {
      const q = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) q.push(lines[i++].replace(/^\s*>\s?/, ""));
      html += `<blockquote>${md(q.join("\n"))}</blockquote>`;
      continue;
    }
    if (LIST.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const start = ordered ? parseInt(line, 10) : 1;
      html += ordered ? `<ol${start > 1 ? ` start="${start}"` : ""}>` : "<ul>";
      while (i < lines.length && (LIST.test(lines[i]) || (/^\s{2,}\S/.test(lines[i]) && !/^\s*$/.test(lines[i])))) {
        let item = lines[i++].replace(LIST, "");
        while (i < lines.length && /^\s{2,}\S/.test(lines[i]) && !LIST.test(lines[i])) item += "\n" + lines[i++].trim();
        html += `<li>${item.split("\n").map(inline).join("<br>")}</li>`;
      }
      html += ordered ? "</ol>" : "</ul>";
      continue;
    }
    if (!line.trim()) { i++; continue; }
    const para = [];
    while (i < lines.length && lines[i].trim() && !/^(\s*```|#{1,6}\s|\s*>|\s*\|)/.test(lines[i]) && !LIST.test(lines[i])) para.push(lines[i++]);
    if (!para.length) para.push(lines[i++]);
    html += `<p>${para.map(inline).join("<br>")}</p>`;
  }
  return html;
}
function renderMd(node, text) {
  node.innerHTML = md(text);
  $$("[data-copy-code]", node).forEach(slot => {
    const code = slot.closest(".code").querySelector("code");
    slot.replaceWith(copyButton(() => code.textContent, "Copy code"));
  });
}

/* ============================================================ chat: thread */
const thread = $("#thread-inner"), threadBox = $("#thread"), chatView = $("#view-chat");
const input = $("#input"), sendBtn = $("#send-btn");
let attached = [];   // images waiting in the composer: [{url: data URL}]
let T = null;           // the assistant turn being built: { el, activity, steps, count, labels, output, draft, text }
let thinking = null;    // the live "Thinking…" line
let renderQueued = false;

const STEP_ICON = { search: "search", read: "globe", write: "pencil-line", tool: "wrench", cancelled: "ban", note: "message-square" };
const LEGACY = [[/^🔎\s*/, "search"], [/^🌐\s*/, "read"], [/^📝\s*/, "write"], [/^⚙️?\s*/, "tool"], [/^✕\s*/, "cancelled"]];

function setEmpty(empty) { chatView.toggleAttribute("data-empty", empty); measureDock(); }
/* Auto-scroll while a reply streams, but only while the reader is "following". Scrolling up by
   any means (wheel, swipe, scrollbar, keys) stops following; getting back to the bottom, the ↓
   button, or sending a message starts it again. Decided by what the user does, not by distance
   from the bottom, so a small scroll up isn't yanked back down. */
let follow = true;
function nearBottom() { return threadBox.scrollHeight - threadBox.scrollTop - threadBox.clientHeight < 120; }
const atEnd = () => threadBox.scrollHeight - threadBox.scrollTop - threadBox.clientHeight < 6;
function scrollToEnd(force = true) {
  if (force) follow = true;
  if (follow) threadBox.scrollTop = threadBox.scrollHeight;
  else $("#to-bottom").hidden = nearBottom();   // new text arrived below: offer the jump down
}
threadBox.addEventListener("scroll", () => {
  if (userScrolling && atEnd()) follow = true;   // the reader came back down
  $("#to-bottom").hidden = nearBottom();
}, { passive: true });
let userScrolling = false, scrollIdle;
function userScroll(up) {
  userScrolling = true;
  clearTimeout(scrollIdle);
  scrollIdle = setTimeout(() => { userScrolling = false; }, 800);   // covers momentum scrolling
  if (up) follow = false;
  else if (atEnd()) follow = true;
}
threadBox.addEventListener("wheel", e => userScroll(e.deltaY < 0), { passive: true });
let touchY = 0;
threadBox.addEventListener("touchstart", e => { touchY = e.touches[0].clientY; }, { passive: true });
threadBox.addEventListener("touchmove", e => { const y = e.touches[0].clientY; userScroll(y > touchY); touchY = y; }, { passive: true });
threadBox.addEventListener("pointerdown", e => { if (e.target === threadBox) userScroll(true); });   // the scrollbar
threadBox.addEventListener("keydown", e => {
  if (["ArrowUp", "PageUp", "Home"].includes(e.key)) userScroll(true);
  if (["ArrowDown", "PageDown", "End", " "].includes(e.key)) userScroll(false);
});
$("#to-bottom").addEventListener("click", () => { follow = true; threadBox.scrollTo({ top: threadBox.scrollHeight, behavior: "smooth" }); });

/* The composer floats over the thread; the thread leaves room for it at the bottom. */
function measureDock() { chatView.style.setProperty("--dock-h", $("#dock").offsetHeight + 16 + "px"); }
new ResizeObserver(measureDock).observe($("#dock"));

function newTurn() {
  const node = el(`<div class="turn"></div>`);
  thread.appendChild(node);
  T = { el: node, activity: null, steps: null, count: 0, labels: [], output: null, draft: null, text: "" };
  return T;
}
const turn = () => T || newTurn();

/* images: data: URLs (just sent) or saved names (<chat id>/<file>) from a saved chat. */
function addUser(text, images = []) {
  setEmpty(false);
  const node = thread.appendChild(el(`<div class="msg-user"></div>`));
  if (images.length) {
    node.classList.add("has-images");
    const box = node.appendChild(el(`<div class="msg-images"></div>`));
    for (const src of images) {
      const url = src.startsWith("data:") ? src : "/api/uploads/" + src.split("/").map(encodeURIComponent).join("/");
      const b = box.appendChild(el(`<button type="button" class="msg-image" aria-label="Open image"><img alt="Attached image" loading="lazy"></button>`));
      $("img", b).src = url;
      b.addEventListener("click", () => openImage(url));
    }
  }
  if (text) node.appendChild(el(`<div class="msg-text"></div>`)).textContent = text;
  T = null;
  if (S.view === "chat") $("#title").textContent = chatTitle();
}
function addDivider(text) { thread.appendChild(el(`<div class="divider-note">${esc(text)}</div>`)); }

function activity() {
  const t = turn();
  if (!t.activity) {
    t.activity = el(`<details class="activity" open><summary>${icon("layers")}<span class="sum">Working</span>${icon("chevron-right", "chev i-sm")}</summary><div class="steps"></div></details>`);
    t.steps = $(".steps", t.activity);
    t.count = 0; t.labels = [];
    const before = t.draft || null;
    t.el.insertBefore(t.activity, before);
  }
  return t;
}
function summarize(t) {
  if (!t.activity) return;
  const names = [...new Set(t.labels)].join(", ");
  $(".sum", t.activity).textContent = `${t.count} step${t.count === 1 ? "" : "s"}${names ? " · " + names : ""}`;
}
function addStep(ev) {
  dropDraft();
  let kind = ev.kind, lbl = ev.label, det = ev.detail, text = ev.text || "";
  if (!kind) {   // chats saved before steps had kinds
    const hit = LEGACY.find(([re]) => re.test(text));
    kind = hit ? hit[1] : "note";
    det = hit ? text.replace(hit[0], "") : text;
    lbl = "";
  }
  const t = activity();
  const row = el(`<div class="step ${kind === "note" ? "note" : ""}">${icon(STEP_ICON[kind] || "wrench", "i-sm")}
    ${lbl ? `<span class="lbl">${esc(lbl)}</span>` : ""}<span class="det"></span></div>`);
  $(".det", row).textContent = det ?? text;
  if (det) $(".det", row).title = det;
  t.steps.appendChild(row);
  t.output = null;
  if (kind !== "note") { t.count++; t.labels.push(lbl || cap(kind)); }
  summarize(t);
  setThinking(kind === "note" ? "Thinking" : `${lbl || "Working"}…`);
}
function addOutput(text) {
  const t = activity();
  if (!t.output) {
    const d = el(`<details class="output"><summary></summary><pre></pre></details>`);
    t.steps.appendChild(d);
    t.output = $("pre", d);
  }
  t.output.textContent += text + "\n";
  t.output.scrollTop = t.output.scrollHeight;
  t.output.parentElement.firstChild.textContent = text.slice(0, 120) || "Output";
  if (text.trim()) setThinking(text.trim().slice(0, 140));
}
function addToolError(text) {
  const t = activity();
  const row = el(`<div class="step err">${icon("circle-alert", "i-sm")}<span class="det"></span></div>`);
  $(".det", row).textContent = text.replace(/^Error:\s*/, "");
  t.steps.appendChild(row);
}
function addAlert(ev) {
  dropDraft();
  const offline = ev.offline;
  const node = el(`<div class="alert ${offline ? "warn" : ""}">${icon(offline ? "power" : "circle-alert")}<div class="body">
      <div>${offline ? `<strong>${esc(S.status?.workstation.name || "The workstation")} isn't answering.</strong> The AI runs there. Outreach, follow-ups and leads still work.`
                     : `<strong>Something went wrong.</strong> <span class="msg"></span>`}</div>
      <div class="actions"></div></div></div>`);
  if (!offline) $(".msg", node).textContent = ev.text;
  else node.title = ev.text;
  const acts = $(".actions", node);   // Wake lives in the banner above the message box
  const lastUser = [...$$(".msg-user", thread)].pop()?.textContent;
  if (lastUser && ev.live) {
    const retry = el(`<button class="btn btn-sm">${icon("rotate-ccw")}Try again</button>`);
    retry.addEventListener("click", () => { node.remove(); send(lastUser); });
    acts.appendChild(retry);
  }
  if (!acts.children.length) acts.remove();
  turn().el.appendChild(node);
}
function addConfirm(ev) {
  dropDraft();
  hideThinking();
  const node = el(`<div class="card-confirm">${icon("triangle-alert")}<div class="grow">
      <div class="title">${esc(ev.label || "Needs your OK")}</div><div class="text"></div>
      <div class="actions"><button class="btn btn-primary btn-sm" data-yes>${icon("play")}Run it</button><button class="btn btn-sm" data-no>Cancel</button></div>
    </div></div>`);
  $(".text", node).textContent = ev.prompt;
  $("[data-yes]", node).addEventListener("click", () => confirmStep(true));
  $("[data-no]", node).addEventListener("click", () => confirmStep(false));
  turn().el.appendChild(node);
}
function resolveConfirm(approved, note) {
  const card = [...$$(".card-confirm:not(.resolved)", thread)].pop();
  if (!card) return;
  card.classList.add("resolved");
  const title = $(".title", card).textContent;
  card.firstElementChild.outerHTML = icon(approved ? "circle-check" : "ban");
  $(".title", card).textContent = note || `${approved ? "Approved" : "Cancelled"}: ${title}`;
  $(".actions", card)?.remove();
  if (T) T.activity = null;   // steps after a decision start a new block below it
}

/* Streaming answer text. */
function onDelta(text) {
  const t = turn();
  if (!t.draft) {
    hideThinking();
    t.draft = el(`<div class="msg-ai prose streaming"></div>`);
    t.el.appendChild(t.draft);
    t.text = "";
  }
  t.text += text;
  if (!renderQueued) {
    renderQueued = true;
    requestAnimationFrame(() => {
      renderQueued = false;
      if (!T?.draft) return;
      renderMd(T.draft, T.text);
      scrollToEnd(false);
    });
  }
}
function dropDraft() { if (T?.draft) { T.draft.remove(); T.draft = null; T.text = ""; } }

function addAnswer(ev) {
  hideThinking();
  const t = turn();
  const node = t.draft || el(`<div class="msg-ai prose"></div>`);
  node.classList.remove("streaming");
  if (!t.draft) t.el.appendChild(node);
  t.draft = null;
  renderMd(node, ev.text);
  node._raw = ev.text;
  if (t.activity) { t.activity.open = false; summarize(t); }
  const acts = el(`<div class="msg-actions"></div>`);
  acts.appendChild(copyButton(() => node._raw, "Copy answer"));
  const meta = [];
  if (ev.stopped) meta.push(`<span class="pill">Stopped</span>`);
  if (ev.model) meta.push(`<span class="mono">${esc(ev.model)}</span>`);
  if (ev.stats?.tokens_per_second) meta.push(`<span title="${ev.stats.tokens} tokens in ${ev.stats.seconds}s">${ev.stats.tokens_per_second} tok/s</span>`);
  if (meta.length) acts.insertAdjacentHTML("beforeend", `<span class="meta">${meta.join('<span aria-hidden="true">·</span>')}</span>`);
  t.el.appendChild(acts);
  if (ev.stats) S.lastStats = ev.stats;
}

/* One place that turns an event (live or from a saved chat) into the page. */
function handle(ev, live = false) {
  switch (ev.type) {
    case "user": addUser(ev.text, ev.images || []); break;
    case "action": resolveConfirm(ev.approved ?? !/cancel/i.test(ev.text)); break;
    case "delta": onDelta(ev.text); break;
    case "step": addStep(ev); break;
    case "output": addOutput(ev.text); break;
    case "error":
      if (String(ev.text).startsWith("Error:")) addToolError(ev.text);
      else { addAlert({ ...ev, live }); if (ev.offline) loadStatus(); }
      break;
    case "notice":
      if (/^Switched to /.test(ev.text)) addDivider(ev.text);
      else { dropDraft(); turn().el.appendChild(el(`<div class="divider-note">${esc(ev.text)}</div>`)); }
      break;
    case "confirm": addConfirm(ev); break;
    case "answer": addAnswer(ev); break;
  }
}

function setThinking(text) {
  if (!S.busy) return;
  if (!thinking) {
    thinking = el(`<div class="thinking">${icon("loader-circle", "spin i-sm")}<span class="t"></span></div>`);
  }
  $(".t", thinking).textContent = text;
  turn().el.appendChild(thinking);
}
function hideThinking() { thinking?.remove(); thinking = null; }

function markLastTurn() {
  $$(".turn.last", thread).forEach(t => t.classList.remove("last"));
  $$("[data-regen]", thread).forEach(b => b.remove());
  const turns = $$(".turn", thread);
  const last = turns[turns.length - 1];
  if (!last || last.nextElementSibling) return;
  last.classList.add("last");
  const acts = $(".msg-actions", last);
  if (acts && S.canRegenerate && !S.busy) {
    const b = el(`<button class="icon-btn" data-regen title="Regenerate (asks the model again)" aria-label="Regenerate">${icon("rotate-ccw", "i-sm")}</button>`);
    b.addEventListener("click", regenerate);
    acts.insertBefore(b, acts.children[1] || null);
  }
}

/* ============================================================ chat: sending */
function setBusy(b) {
  S.busy = b;
  S.stopping = false;
  if (b) setThinking(firstReplyHint()); else hideThinking();
  updateSend();
  renderStatus();
}
function firstReplyHint() {
  const pick = S.pick;
  return S.status?.workstation.online && pick && !loadedInfo(pick) ? `Loading ${pick} into memory…` : "Thinking";
}
function updateSend() {
  sendBtn.classList.toggle("stop", S.busy);
  sendBtn.innerHTML = S.busy ? icon(S.stopping ? "loader-circle" : "square", S.stopping ? "spin" : "") : icon("arrow-up");
  sendBtn.disabled = S.busy ? S.stopping : !input.value.trim() && !attached.length;
  sendBtn.title = sendBtn.ariaLabel = S.busy ? (S.stopping ? "Stopping…" : "Stop (Esc)") : "Send (Enter)";
}

async function run(path, body) {
  setBusy(true);
  scrollToEnd();
  let finished = false, failed = false;
  try {
    await streamEvents(path, body, ev => {
      if (ev.type === "done") {
        finished = true;
        S.waiting = ev.waiting; S.canRegenerate = ev.can_regenerate;
        return;
      }
      if (ev.type === "error" && !String(ev.text).startsWith("Error:")) failed = true;
      handle(ev, true);
      if (S.busy && !["confirm", "answer", "delta"].includes(ev.type) && !thinking) setThinking("Thinking");
      scrollToEnd(false);
    });
  } catch (e) {
    failed = true;
    handle({ type: "error", text: e.message }, true);
  } finally {
    if (!finished) S.canRegenerate = false;
    if (T?.activity && !T.activity.open) summarize(T);
    if (T?.activity && $(".msg-ai", T.el)) T.activity.open = false;
    setBusy(false);
    markLastTurn();
    loadHistory();
    loadStatus();
  }
  return finished && !failed;
}

async function send(text) {
  const fromBox = text === undefined;
  text = (text ?? input.value).trim();
  const images = fromBox ? attached.map(a => a.url) : [];
  if ((!text && !images.length) || S.busy) return;
  if (images.length && pickedModel() && !pickedModel().vision) {
    toast(`${S.pick} can't see images. Pick a model marked with the image icon.`, "bad");
    return;
  }
  input.value = ""; autosize();
  if (fromBox) { attached = []; renderAttachments(); }
  updateSend();
  const model = S.models.length ? S.pick : undefined;
  if (model && S.chatModel && model !== S.chatModel) addDivider(`Switched to ${model}`);
  addUser(text, images);
  S.canRegenerate = false; markLastTurn();
  await run("/api/chat", { cid: S.cid, message: text, model, images });
  if (model) S.chatModel = model;
}

/* ---- attached images: button, paste, drag and drop. Shrunk in the page (longest side 1600 px,
   JPEG) so they upload fast from a phone and stay a sensible size for the model. */
const MAX_ATTACH = 4, MAX_SIDE = 1600;
function pickedModel() { return S.models.find(m => m.name === S.pick); }

async function shrinkImage(file) {
  let img;
  try { img = await createImageBitmap(file); }
  catch {
    img = await new Promise((ok, bad) => {
      const i = new Image(), u = URL.createObjectURL(file);
      i.onload = () => { URL.revokeObjectURL(u); ok(i); };
      i.onerror = () => { URL.revokeObjectURL(u); bad(new Error("unreadable")); };
      i.src = u;
    });
  }
  const w = img.width, h = img.height, k = Math.min(1, MAX_SIDE / Math.max(w, h));
  const c = Object.assign(document.createElement("canvas"), { width: Math.round(w * k), height: Math.round(h * k) });
  const g = c.getContext("2d");
  g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height);   // transparent PNGs get a white background
  g.drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL("image/jpeg", 0.88);
}
async function addFiles(files) {
  const imgs = [...files].filter(f => f.type.startsWith("image/") || /\.(heic|heif)$/i.test(f.name));
  if (!imgs.length) return;
  if (pickedModel() && !pickedModel().vision) { toast(`${S.pick} can't see images. Pick another model first.`, "bad"); return; }
  const room = MAX_ATTACH - attached.length;
  if (imgs.length > room) toast(`Up to ${MAX_ATTACH} images per message.`, "info");
  for (const f of imgs.slice(0, Math.max(0, room))) {
    try { attached.push({ url: await shrinkImage(f) }); }
    catch { toast(`Couldn't read ${f.name || "that image"}. Try a JPEG or PNG.`, "bad"); }
  }
  renderAttachments();
  input.focus();
}
function renderAttachments() {
  const box = $("#attachments");
  box.hidden = !attached.length;
  box.innerHTML = attached.map((a, i) => `<div class="att"><img src="${a.url}" alt="Image ${i + 1}">
    <button type="button" class="att-x" data-i="${i}" aria-label="Remove image ${i + 1}">${icon("x")}</button></div>`).join("");
  $$(".att-x", box).forEach(b => b.addEventListener("click", () => { attached.splice(+b.dataset.i, 1); renderAttachments(); }));
  updateSend(); measureDock();
}
function renderAttachButton() {
  const m = pickedModel(), ok = !m || m.vision;
  const b = $("#attach-btn");
  b.disabled = !ok;
  b.title = ok ? "Attach images (or paste / drop them)" : `${m.name} can't see images`;
}
$("#attach-btn").addEventListener("click", () => $("#file-input").click());
$("#file-input").addEventListener("change", e => { addFiles(e.target.files); e.target.value = ""; });
input.addEventListener("paste", e => {
  const files = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith("image/"));
  if (files.length) { e.preventDefault(); addFiles(files); }
});
const dock = $("#dock");
dock.addEventListener("dragover", e => { if ([...e.dataTransfer.types].includes("Files")) { e.preventDefault(); dock.classList.add("dropping"); } });
dock.addEventListener("dragleave", e => { if (!dock.contains(e.relatedTarget)) dock.classList.remove("dropping"); });
dock.addEventListener("drop", e => { e.preventDefault(); dock.classList.remove("dropping"); addFiles(e.dataTransfer.files); });

function openImage(url) {
  const d = el(`<dialog class="lightbox" aria-label="Image"><img alt="Attached image"><button class="icon-btn lb-x" aria-label="Close">${icon("x")}</button></dialog>`);
  $("img", d).src = url;
  document.body.appendChild(d);
  d.addEventListener("close", () => d.remove());
  d.addEventListener("click", () => d.close());
  d.showModal();
}
async function confirmStep(approved) {
  if (S.busy) return;
  resolveConfirm(approved);
  await run("/api/chat/confirm", { cid: S.cid, approved });
}
async function stop() {
  if (!S.busy || S.stopping) return;
  S.stopping = true; updateSend();
  setThinking("Stopping…");
  try { await api("/api/chat/stop", { body: { cid: S.cid } }); }
  catch (e) { toast(e.message, "bad"); S.stopping = false; updateSend(); }
}
async function regenerate() {
  if (S.busy || !S.canRegenerate) return;
  const users = $$(".msg-user", thread), lastUser = users[users.length - 1];
  if (!lastUser) return;
  while (lastUser.nextElementSibling) lastUser.nextElementSibling.remove();
  T = null;
  const model = S.models.length ? S.pick : undefined;
  if (model && S.chatModel && model !== S.chatModel) addDivider(`Switched to ${model}`);
  const ok = await run("/api/chat/regenerate", { cid: S.cid, model });
  if (ok && model) S.chatModel = model;
  if (!ok) openChat(S.cid);   // the server kept the previous answer; show it again with the error
}

$("#composer").addEventListener("submit", e => { e.preventDefault(); S.busy ? stop() : send(); });
function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, innerHeight * .4) + "px"; }
input.addEventListener("input", () => { autosize(); updateSend(); });
input.addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !touch.matches) { e.preventDefault(); S.busy || send(); }
});
$("#hint").innerHTML = `<kbd>↵</kbd> send · <kbd>⇧</kbd><kbd>↵</kbd> new line`;
const PLACEHOLDER = input.placeholder;
const fitPlaceholder = () => { input.placeholder = innerWidth <= 640 ? "Ask anything…" : PLACEHOLDER; };
addEventListener("resize", fitPlaceholder);
fitPlaceholder();

/* ============================================================ chat: open / new */
const SUGGESTIONS = [
  ["calendar-check", "What follow-ups are due this week?"],
  ["building-2", "Salons in Edina with a phone and no website"],
  ["globe", "Check Be Your Kind's website: do they have online booking?"],
  ["target", "Show me the HIGH opportunity creators"],
];
$("#suggestions").innerHTML = SUGGESTIONS.map(([ic, t]) => `<button type="button" class="suggestion">${icon(ic)}<span>${esc(t)}</span></button>`).join("");
$$("#suggestions .suggestion").forEach(b => b.addEventListener("click", () => send(b.textContent.trim())));

function resetThread() {
  thread.innerHTML = ""; T = null; hideThinking();
  S.canRegenerate = false; S.waiting = false;
}
async function openChat(id) {
  S.cid = id; store.set("k-cid", id);
  resetThread();
  renderHistory();
  let data;
  try { data = await api(`/api/chat/${id}`); }
  catch (e) { setEmpty(true); toast(e.message, "bad"); return; }
  if (S.cid !== id) return;
  S.chatModel = data.log.length ? data.model : null;   // a new chat starts with the last picked model
  S.pick = S.chatModel || store.get("k-model") || S.defaultModel || S.status?.model;
  if (S.models.length && !S.models.some(m => m.name === S.pick)) S.pick = S.defaultModel;
  S.canRegenerate = data.can_regenerate; S.waiting = data.waiting;
  renderModelButton();
  if (!data.log.length) { setEmpty(true); if (S.view === "chat") renderTopbar(); return; }
  setEmpty(false);
  data.log.forEach(ev => handle(ev));
  // Confirmations that were never answered (the user moved on) aren't actionable any more.
  $$(".card-confirm:not(.resolved)", thread).forEach((c, i, all) => {
    if (!(data.waiting && i === all.length - 1)) {
      c.classList.add("resolved");
      c.firstElementChild.outerHTML = icon("ban");
      $(".title", c).textContent = `Not run: ${$(".title", c).textContent}`;
      $(".actions", c)?.remove();
    }
  });
  $$(".activity", thread).forEach(a => { a.open = false; });
  T = null;
  markLastTurn();
  if (S.view === "chat") renderTopbar();
  if (data.busy) { S.busy = true; setThinking("Still working on this in the background…"); S.busy = false; pollBusy(id); }
  requestAnimationFrame(() => scrollToEnd());
}
async function pollBusy(id) {
  await new Promise(r => setTimeout(r, 3000));
  if (S.cid !== id || S.busy) return;
  const data = await api(`/api/chat/${id}`).catch(() => null);
  if (!data) return;
  if (data.busy) pollBusy(id); else openChat(id);
}
function newChat() {
  if (S.busy) { toast("Wait for the current reply to finish (or stop it) first.", "info"); return; }
  openChat(newId());   // the old chat stays saved in the sidebar
  show("chat");
  setTimeout(() => input.focus(), 30);
}
$("#new-chat").addEventListener("click", newChat);

/* Offline banner above the composer, with Wake when it's set up. */
function renderOffline() {
  const ws = S.status?.workstation, b = $("#offline-banner");
  const off = ws && !ws.online;
  b.hidden = !off;
  if (off) {
    b.innerHTML = `${icon("power", "")}<span class="t"><strong>${esc(ws.name)} is ${S.waking ? "waking up" : "offline"}.</strong> Chat needs it for the AI; the rest of the app works without it.</span>${wakeAction(true)}`;
  }
  const sub = $("#hero-sub");
  if (ws?.online) {
    const m = S.pick || S.status.model;
    sub.innerHTML = `<span class="dot ok"></span>Running on ${esc(ws.name)} · <span class="mono">${esc(m)}</span>`;
  } else if (ws) {
    sub.textContent = "Leads, research, outreach and clips, run on your own hardware.";
  }
  measureDock();
}

/* ============================================================ chat: models */
async function loadModels() {
  try {
    const data = await api("/api/models");
    S.models = data.models; S.defaultModel = data.default;
    if (!S.pick) S.pick = S.chatModel || store.get("k-model") || data.default;
    if (S.models.length && !S.models.some(m => m.name === S.pick)) S.pick = data.default;
  } catch {}
  renderModelButton();
}
function renderModelButton() {
  const pick = S.pick || S.status?.model || "";
  $("#model-name").textContent = pick || "Model";
  const loaded = !!loadedInfo(pick);
  $("#model-dot").hidden = !loaded;
  $("#model-dot").className = "dot ok";
  $("#model-btn").title = `Model: ${pick}${loaded ? " (in memory)" : ""}`;
  renderAttachButton();
}
$("#model-btn").addEventListener("click", e => {
  const online = S.status?.workstation.online;
  const items = S.models.map(m => {
    const mem = loadedInfo(m.name);
    return `<button type="button" class="menu-item" role="option" aria-checked="${m.name === S.pick}" data-model="${esc(m.name)}">
      ${icon("cpu")}<span class="t"><div class="t1 mono">${esc(m.name)}</div>
      <div class="t2">${esc([m.params, m.size_gb + " GB"].filter(Boolean).join(" · "))}${m.vision ? ` · <span class="sees" title="Can see images">${icon("image", "i-xs")}images</span>` : ""}${m.default ? ' · <span>default</span>' : ""}${mem ? ` · <span style="color:var(--ok)">in memory</span>` : ""}</div></span>
      ${icon("check", "check")}</button>`;
  }).join("");
  const node = popover(e.currentTarget, `
    <div class="menu-label">Model</div>
    ${items || `<div class="menu-note">${online ? "No installed models can use tools." : "The workstation is offline, so the model list isn't available."}</div>`}
    <div class="menu-sep"></div>
    <div class="menu-note">Installed models that can use tools. Each chat keeps its own.</div>`, { side: "above", width: 300 });
  if (!node) return;
  node.setAttribute("role", "listbox");
  menuKeys(node);
  $$("[data-model]", node).forEach(b => b.addEventListener("click", () => {
    S.pick = b.dataset.model;
    store.set("k-model", S.pick);
    closePopover();
    renderModelButton(); renderOffline();
    if (S.chatModel && S.pick !== S.chatModel) {
      toast(`Next message uses ${S.pick}.${loadedInfo(S.pick) ? "" : " The first reply is slower while it loads."}`, "info");
    }
    input.focus();
  }));
});

/* ============================================================ Today */
async function loadToday() {
  const t = today();
  $("#subtitle").textContent = fmtDate(t, { weekday: "long", month: "long", day: "numeric" });
  let due, soon;
  try {
    [due, soon] = await Promise.all([api(`/api/outreach?due_by=${t}`), api(`/api/outreach?due_by=${addDays(t, 14)}`)]);
  } catch (e) { toast(e.message, "bad"); return; }
  const by = due.summary.by_status || {};
  const n = s => by[s] || 0;
  const total = STATUSES.reduce((a, s) => a + n(s), 0);
  const stats = [
    ["Due now", due.summary.follow_ups_due, due.summary.follow_ups_due > 0],
    ["Active leads", ACTIVE.reduce((a, s) => a + n(s), 0)],
    ["Interested or meeting", n("interested") + n("meeting")],
    ["Won", n("won")],
  ];
  $("#t-stats").innerHTML = stats.map(([l, v, attn]) => `<div class="stat ${attn ? "attn" : ""}"><div class="l">${l}</div><div class="v">${Number(v).toLocaleString()}</div></div>`).join("");
  const upcoming = soon.contacts.filter(c => c.follow_up > t);
  $("#due-n").textContent = due.contacts.length || "";
  $("#soon-n").textContent = upcoming.length || "";
  listRows($("#due-list"), due.contacts, ["circle-check", "Nothing due", "You're caught up on follow-ups."]);
  listRows($("#soon-list"), upcoming, ["calendar-check", "Nothing scheduled", "No follow-ups in the next two weeks."]);
  const max = Math.max(1, ...STATUSES.map(n));
  $("#pipe-n").textContent = total ? `${total} tracked` : "";
  $("#pipeline").innerHTML = total
    ? STATUSES.map(s => `<div class="meter ${n(s) ? "" : "zero"}" title="${esc(label(s))}: ${n(s)}">
        ${statusTag(s)}<div class="track"><div class="fill" style="width:${(n(s) / max) * 100}%"></div></div><span class="fig">${n(s)}</span></div>`).join("")
    : `<div class="empty" style="padding:8px 0">No tracked leads yet.</div>`;
  renderTodayWorkstation();
}
function renderTodayWorkstation() {
  const box = $("#t-ws");
  if (!box) return;
  const s = S.status, ws = s?.workstation, st = wsState();
  if (!s) { box.innerHTML = `<div class="skeleton" style="width:60%"></div>`; return; }
  const pick = S.pick || s.model, mem = loadedInfo(pick);
  const row = (k, v) => `<div class="kv-row"><span class="k">${k}</span><span class="v">${v}</span></div>`;
  box.innerHTML = `<div class="kv-list">
      ${row("Status", `<span class="status" style="--dot:var(--${st.cls === "ok" ? "ok" : st.cls === "busy" ? "accent" : st.cls === "bad" ? "bad" : "warn"})">${esc(st.text)}</span>`)}
      ${row("Model", `<span class="mono">${esc(pick)}</span>`)}
      ${ws.online ? row("Memory", mem ? `Loaded${mem.gpu_percent != null ? ` · ${mem.gpu_percent}% GPU` : ""}` : "Not loaded") : ""}
    </div>${!ws.online ? `<div style="margin-top:10px">${wakeAction(true)}</div>` : ""}`;
}
function listRows(box, rows, [ic, title, sub]) {
  if (!rows.length) {
    box.innerHTML = `<div class="empty"><div class="ico">${icon(ic)}</div><div class="t">${title}</div>${sub}</div>`;
    return;
  }
  box.innerHTML = rows.map((c, i) => `<button class="list-row" data-i="${i}">
      <span class="lr-main"><div class="name">${esc(c.name)}</div>
        <div class="sub">${esc([c.city?.replace(/^~/, ""), label(c.category), c.service].filter(Boolean).join(" · ") || "No details yet")}</div></span>
      <span class="side">${statusTag(c.status)}${dueTag(c.follow_up)}</span></button>`).join("");
  $$(".list-row", box).forEach(r => r.addEventListener("click", () => openContact(rows[r.dataset.i])));
}

/* ============================================================ Outreach */
let oStatus = "";
async function loadOutreach() {
  const q = new URLSearchParams({ text: $("#o-text").value, status: oStatus });
  let data;
  try { data = await api("/api/outreach?" + q); }
  catch (e) { toast(e.message, "bad"); return; }
  const by = data.summary.by_status || {};
  const total = STATUSES.reduce((a, s) => a + (by[s] || 0), 0);
  $("#o-chips").innerHTML = `<button class="chip" data-s="" aria-pressed="${!oStatus}">All <span class="n">${total}</span></button>` +
    STATUSES.map(s => `<button class="chip" data-s="${s}" aria-pressed="${oStatus === s}"><span class="status s-${s}">${esc(cap(s))}</span><span class="n">${by[s] || 0}</span></button>`).join("");
  $$("#o-chips .chip").forEach(b => b.addEventListener("click", () => { oStatus = b.dataset.s; loadOutreach(); }));
  const body = $("#o-body");
  if (!data.contacts.length) {
    const filtered = $("#o-text").value || oStatus;
    body.innerHTML = `<tr><td colspan="5"><div class="empty"><div class="ico">${icon(filtered ? "search" : "inbox")}</div>
      <div class="t">${filtered ? "No matches" : "No tracked outreach yet"}</div>
      ${filtered ? "Try another search or status." : "Log your first contact, or tell the chat “I just emailed …”."}</div></td></tr>`;
    $("#o-foot").textContent = "";
    return;
  }
  body.innerHTML = data.contacts.map((c, i) => `<tr class="clickable" data-i="${i}" tabindex="0">
      <td><div class="cell-main">${esc(c.name)}</div><div class="cell-sub">${esc([c.city?.replace(/^~/, ""), label(c.category)].filter(Boolean).join(" · "))}</div></td>
      <td>${statusTag(c.status)}</td>
      <td>${dueTag(c.follow_up) || '<span class="nil">—</span>'}</td>
      <td class="hide-sm">${c.last_contact ? esc(fmtDate(c.last_contact)) : '<span class="nil">—</span>'}</td>
      <td class="hide-sm">${c.service ? esc(c.service) : '<span class="nil">—</span>'}</td></tr>`).join("");
  $$("tr.clickable", body).forEach(r => {
    const open = () => openContact(data.contacts[r.dataset.i]);
    r.addEventListener("click", open);
    r.addEventListener("keydown", e => { if (e.key === "Enter") open(); });
  });
  $("#o-foot").textContent = `${data.contacts.length} contact${data.contacts.length === 1 ? "" : "s"}`;
}
$("#o-text").addEventListener("input", debounce(loadOutreach, 220));

/* ============================================================ Leads */
let lKind = "local";
$$(".seg [data-kind]").forEach(b => b.addEventListener("click", () => {
  lKind = b.dataset.kind;
  $$(".seg [data-kind]").forEach(x => x.setAttribute("aria-pressed", String(x === b)));
  loadLeads();
}));
const reloadLeads = debounce(() => loadLeads(), 220);
$$("#view-leads input, #view-leads select").forEach(i => i.addEventListener(i.type === "checkbox" || i.tagName === "SELECT" ? "change" : "input", reloadLeads));
async function loadLeads() {
  const local = lKind === "local";
  $$("#view-leads [data-local]").forEach(e => e.hidden = !local);
  $$("#view-leads [data-creators]").forEach(e => e.hidden = local);
  const q = new URLSearchParams({ kind: lKind, industry: $("#l-industry").value, name_contains: $("#l-name").value, limit: 100 });
  if (local) {
    if ($("#l-city").value) q.set("city", $("#l-city").value);
    if ($("#l-phone").checked) q.set("has_phone", "true");
    if ($("#l-web").value) q.set("has_website", $("#l-web").value);
  } else if ($("#l-opp").value) q.set("clip_opportunity", $("#l-opp").value);
  if ($("#l-email").checked) q.set("has_email", "true");
  let data;
  try { data = await api("/api/leads?" + q); }
  catch (e) { toast(e.message, "bad"); return; }
  $("#l-count").textContent = data.message ? "" : `${data.total_matches.toLocaleString()} match${data.total_matches === 1 ? "" : "es"}` +
    (data.total_matches > data.showing ? ` · showing the first ${data.showing}` : "");
  const cols = local
    ? [["name", "Name"], ["city", "City"], ["industry", "Industry", "hide-sm"], ["phone", "Phone"], ["website", "Website", "hide-sm"]]
    : [["channel", "Channel"], ["clip_opportunity", "Opportunity"], ["subscribers", "Subscribers", "num"], ["long_videos_30d", "Long / 30 d", "num hide-sm"], ["shorts_30d", "Shorts / 30 d", "num hide-sm"], ["email", "Email", "hide-sm"]];
  $("#l-head").innerHTML = `<tr>${cols.map(([, h, cls = ""]) => `<th class="${cls}">${h}</th>`).join("")}<th class="act"><span class="sr-only">Actions</span></th></tr>`;
  if (!data.rows.length) {
    $("#l-body").innerHTML = `<tr><td colspan="${cols.length + 1}"><div class="empty"><div class="ico">${icon("search")}</div>
      <div class="t">No leads match</div>${esc(data.message || "Loosen a filter, or ask the chat to find more.")}</div></td></tr>`;
    return;
  }
  $("#l-body").innerHTML = data.rows.map((r, i) => `<tr>${cols.map(([k, , cls = ""]) => {
      let v = r[k] || "";
      if (k === "website" && v) v = `<a href="${esc(v)}" target="_blank" rel="noopener">${esc(v.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, ""))}</a>`;
      else if (k === "channel" && r.url) v = `<a href="${esc(r.url)}" target="_blank" rel="noopener" class="cell-main">${esc(v)}</a>`;
      else if (k === "name") v = `<span class="cell-main">${esc(v)}</span>`;
      else if (k === "phone" && v) v = `<a href="tel:${esc(v)}" style="white-space:nowrap">${esc(v)}</a>`;
      else if (k === "email" && v) v = `<a href="mailto:${esc(v)}">${esc(v)}</a>`;
      else if (k === "subscribers" && v) v = Number(v).toLocaleString();
      else if (k === "clip_opportunity" && v) v = `<span class="pill ${v === "HIGH" ? "accent" : ""}">${esc(v)}</span>`;
      else if (k === "city") v = esc(v.replace(/^~/, ""));
      else v = esc(label(v));
      return `<td class="${cls}">${v || '<span class="nil">—</span>'}</td>`;
    }).join("")}<td class="act"><button class="btn btn-ghost btn-sm" data-i="${i}" title="Log contact with this lead" aria-label="Log contact">${icon("plus")}<span class="lbl">Log</span></button></td></tr>`).join("");
  $$("#l-body [data-i]").forEach(b => b.addEventListener("click", () => {
    const r = data.rows[b.dataset.i];
    openLog({ name: r.name || r.channel, city: r.city?.replace(/^~/, "") });
  }));
}

/* ============================================================ Clips
   What the clipper made: watch in the page (phone too), download, copy titles. Running jobs
   show their real step from the clipper's output; the page refreshes itself while one runs.
   Cards are kept between refreshes (keyed by clip and file), so a playing clip isn't interrupted. */
let clipTimer = null;
const clipUrl = (video, file, query = "") => `/api/clips/file/${encodeURIComponent(video)}/${encodeURIComponent(file)}${query}`;
const fmtDur = s => { s = Math.round(s || 0); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const fmtWhen = iso => iso ? new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";
const lazyVideo = "IntersectionObserver" in window ? new IntersectionObserver(entries => entries.forEach(e => {
  if (!e.isIntersecting) return;
  const v = e.target; v.src = v.dataset.src; lazyVideo.unobserve(v);
}), { rootMargin: "400px" }) : null;

async function loadClips() {
  clearTimeout(clipTimer); clipTimer = null;
  let data;
  try { data = await api("/api/clips"); }
  catch (e) { toast(e.message, "bad"); return; }
  if (S.view !== "clips") return;
  const ready = data.videos.reduce((a, v) => a + v.rendered, 0);
  $("#subtitle").textContent = ready ? `${ready} clip${ready === 1 ? "" : "s"} from ${data.videos.filter(v => v.rendered).length} video${data.videos.filter(v => v.rendered).length === 1 ? "" : "s"}` : "";
  renderClipJobs(data);
  renderClipVideos(data);
  $$("[data-clip-busy]").forEach(d => d.hidden = !data.jobs.length);
  // While a job runs, refresh every few seconds (a hidden tab resumes via loadStatus → renderStatus).
  if (data.jobs.length) clipTimer = setTimeout(() => { clipTimer = null; if (S.view === "clips" && !document.hidden) loadClips(); }, 4000);
}

function renderClipJobs({ jobs, videos }) {
  const box = $("#c-jobs");
  if (!jobs.length) { box.innerHTML = ""; return; }
  box.innerHTML = `<section class="panel clip-jobs">
    <div class="panel-head">${icon("loader-circle", "spin")}<span class="grow">Working now</span>
      <span class="n">Stop a job with the Stop button in the chat that started it</span></div>
    ${jobs.map(j => {
      const v = videos.find(x => x.video === j.video);
      let detail = j.detail;
      if (j.stage === "Render clips" && v?.picked) detail = `${j.rendered} of ${v.picked} done`;
      const steps = Array.from({ length: j.total || 1 }, (_, i) =>
        `<span class="${i + 1 < j.step ? "done" : i + 1 === j.step ? "now" : ""}"></span>`).join("");
      return `<div class="job">
        <div class="job-main">
          <div class="name">${esc(j.video || j.source)}</div>
          <div class="sub">${j.step ? `Step ${j.step} of ${j.total} · ${esc(j.stage)}` : "Starting"}${detail ? ` · ${esc(detail)}` : ""} · ${fmtDur(j.seconds)} so far</div>
        </div>
        <div class="job-steps" aria-hidden="true">${steps}</div>
      </div>`;
    }).join("")}
  </section>`;
}

function renderClipVideos({ jobs, videos }) {
  const box = $("#c-videos");
  if (!videos.length) {
    box.innerHTML = jobs.length ? "" : `<div class="empty clip-empty"><div class="ico">${icon("clapperboard")}</div>
      <div class="t">No clips yet</div>Ask in the chat: <span class="mono">Clip this: &lt;link&gt;</span>. Finished clips show up here.
      <div style="margin-top:14px"><button class="btn btn-primary" data-newclip>${icon("scissors")}Make clips</button></div></div>`;
    $("[data-newclip]", box)?.addEventListener("click", startClipChat);
    return;
  }
  $(".clip-empty", box)?.remove();
  const keep = new Map($$(".clip-group", box).map(g => [g.dataset.video, g]));
  let prev = null;
  for (const v of videos) {
    let g = keep.get(v.video);
    keep.delete(v.video);
    if (!g) g = el(`<section class="clip-group"><header class="cg-head"></header><div class="clip-grid"></div></section>`);
    g.dataset.video = v.video;
    g.dataset.state = v.state;
    $(".cg-head", g).innerHTML = clipGroupHead(v);
    $("[data-video-menu]", g)?.addEventListener("click", e => videoMenu(e.currentTarget, v));
    syncClipCards($(".clip-grid", g), v);
    if (prev ? prev.nextElementSibling !== g : box.firstElementChild !== g) prev ? prev.after(g) : box.prepend(g);
    prev = g;
  }
  keep.forEach(g => g.remove());
}

function clipGroupHead(v) {
  const meta = [fmtWhen(v.created || v.updated), v.picked ? `${v.picked} picked` : "", v.model ? `<span class="mono">${esc(v.model)}</span>` : ""].filter(Boolean).join(" · ");
  let state = "", note = "";
  if (v.state === "working") state = `<span class="pill accent">${icon("loader-circle", "spin")}Working</span>`;
  else if (v.state === "unfinished") {
    state = `<span class="pill warn">${icon("circle-alert")}Incomplete</span>`;
    const where = v.picked ? `${v.rendered} of ${v.picked} clips rendered.`
      : v.has_transcript ? "Transcribed; no moments picked yet." : "Nothing saved yet.";
    note = `<p class="cg-note">${where} To finish it, ask the chat to clip the same video again; finished steps are reused.</p>`;
  }
  const menu = v.state === "working" ? ""
    : `<button class="icon-btn" data-video-menu aria-haspopup="menu" aria-label="Options for this video" title="Options">${icon("ellipsis")}</button>`;
  return `<div class="cg-title"><h2 title="${esc(v.video)}">${esc(v.video)}</h2><div class="cg-meta">${meta}</div>${note}</div>${state}${menu}`;
}

/* Deleting removes the files from this computer (asks first). A playing clip is unloaded first,
   since Windows won't delete a file that's still being streamed. */
function unloadVideos(scope) {
  $$("video", scope).forEach(v => { v.pause(); v.removeAttribute("src"); v.load(); });
}
function videoMenu(anchor, v) {
  const node = popover(anchor, `<button class="menu-item danger" data-delete>${icon("trash-2")}<span class="t">Delete video and its clips</span></button>`, { width: 240, align: "end" });
  if (!node) return;
  node.setAttribute("role", "menu");
  $("[data-delete]", node).addEventListener("click", async () => {
    closePopover(false);
    const n = v.rendered;
    const res = await confirmDialog("Delete this video's clips?",
      `“${v.video}”: ${n ? `${n} clip${n === 1 ? "" : "s"}, ` : ""}the transcript and the picks will be deleted from this computer for good.`,
      "Delete", v.download ? `Also delete the downloaded original (${v.download.size_mb ? v.download.size_mb.toLocaleString() + " MB" : "under 1 MB"}). Without it, clipping this video again downloads it again.` : null);
    if (!res) return;
    const group = $$(".clip-group").find(g => g.dataset.video === v.video);
    if (group) unloadVideos(group);
    try {
      await api(`/api/clips/${encodeURIComponent(v.video)}${res.checked ? "?source=true" : ""}`, { method: "DELETE" });
      toast(res.checked ? "Video, clips and download deleted." : "Video and clips deleted.");
    } catch (e) { toast(e.message, "bad"); }
    loadClips();
  });
}
async function deleteClip(v, c, card) {
  if (!(await confirmDialog("Delete this clip?",
    c.file ? `“${c.title}” will be deleted from this computer for good. The other clips from this video stay.`
      : `“${c.title}” isn't rendered. It will be removed from this video's clips, so clipping the video again won't render it.`, "Delete"))) return;
  unloadVideos(card);
  try {
    await api(`/api/clips/${encodeURIComponent(v.video)}/clip/${c.rank}`, { method: "DELETE" });
    toast("Clip deleted.");
  } catch (e) { toast(e.message, "bad"); }
  loadClips();
}

function syncClipCards(grid, v) {
  const keep = new Map($$(".clip-card", grid).map(c => [c.dataset.key, c]));
  const cards = v.clips.map(c => {
    const key = c.file ? `${c.rank}|${c.file}|${c.version}` : `${c.rank}|-|${v.state}`;
    const card = keep.get(key) || clipCard(v, c);
    card.dataset.key = key;
    keep.delete(key);
    return card;
  });
  keep.forEach(c => { $("video", c)?.pause(); c.remove(); });
  cards.forEach((c, i) => { if (grid.children[i] !== c) grid.insertBefore(c, grid.children[i] || null); });
}

function clipCard(v, c) {
  const card = el(`<article class="clip-card">
    <div class="clip-media">
      ${c.file ? `<video preload="metadata" playsinline data-src="${clipUrl(v.video, c.file)}?v=${c.version}#t=0.1"></video>
        <button class="clip-play" aria-label="Play ${esc(c.title)}">${icon("play")}</button>`
      : `<div class="clip-wait">${v.state === "working" ? `${icon("loader-circle", "spin")}<span>Waiting to render</span>` : `${icon("film")}<span>Not rendered</span>`}</div>`}
      <span class="clip-badge">#${c.rank}</span>
      <span class="clip-badge dur">${fmtDur(c.duration)}</span>
    </div>
    <div class="clip-body">
      <h3 class="clip-title">${esc(c.title)}</h3>
      ${c.hook ? `<p class="clip-hook">${esc(c.hook)}</p>` : ""}
      <details class="clip-more"><summary>Why this clip</summary>
        ${c.reason ? `<p>${esc(c.reason)}</p>` : ""}
        <p class="muted">${fmtDur(c.start)}–${fmtDur(c.end)} in the original${c.size_mb != null ? ` · ${c.size_mb} MB` : ""}</p>
        ${c.text ? `<blockquote>${esc(c.text.trim())}</blockquote>` : ""}
      </details>
      <div class="clip-actions">
        ${c.file ? `<a class="btn btn-sm" href="${clipUrl(v.video, c.file, "?download=1")}" download="${esc(c.file)}">${icon("download")}Download</a>` : ""}
      </div>
    </div>
  </article>`);
  $(".clip-actions", card).appendChild(copyButton(() => c.title, "Copy title"));
  {
    const del = el(`<button class="icon-btn clip-del" title="Delete clip" aria-label="Delete clip">${icon("trash-2", "i-sm")}</button>`);
    del.addEventListener("click", () => deleteClip(v, c, card));
    $(".clip-actions", card).appendChild(del);
  }
  const video = $("video", card);
  if (video) {
    lazyVideo ? lazyVideo.observe(video) : (video.src = video.dataset.src);
    $(".clip-play", card).addEventListener("click", () => {
      $$("#c-videos video").forEach(x => x !== video && x.pause());
      if (!video.src) video.src = video.dataset.src;
      video.controls = true;
      card.classList.add("playing");
      video.play().catch(() => {});
    });
    video.addEventListener("play", () => $$("#c-videos video").forEach(x => x !== video && x.pause()));
  }
  return card;
}

function startClipChat() {
  show("chat");
  input.value = "Clip this: ";
  autosize(); updateSend();
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
}

/* ============================================================ contacts: sheets & forms */
function refreshAll() { loadStatus(); if (S.view === "today") loadToday(); if (S.view === "outreach") loadOutreach(); }

function logForm(prefill = {}) {
  const t = today();
  return `<form class="form" data-logform>
    <div class="row2">
      <label class="field"><span>Name</span><input class="input" name="name" list="name-suggest" required value="${esc(prefill.name || "")}" autocomplete="off"></label>
      <label class="field"><span>City <span class="muted">(if several match)</span></span><input class="input" name="city" value="${esc(prefill.city || "")}"></label>
    </div>
    <div class="row2">
      <label class="field"><span>What happened</span><select class="select" name="action">${ACTIONS.map(a => `<option value="${a}">${a === "dm" ? "DM" : cap(a)}</option>`).join("")}</select></label>
      <label class="field"><span>When</span><input class="input" type="date" name="day" value="${t}"></label>
    </div>
    <label class="field"><span>Summary</span><textarea class="input" name="summary" required placeholder="e.g. Pitched a 30-second promo video"></textarea></label>
    <div class="row2">
      <label class="field"><span>Next follow-up</span><input class="input" type="date" name="follow_up" value="${addDays(t, 4)}"></label>
      <label class="field"><span>Pitching</span><input class="input" name="service" value="${esc(prefill.service || "")}" placeholder="promo video, website, clipping…"></label>
    </div>
    <div class="actions"><button class="btn btn-primary">${icon("check")}Log it</button></div>
  </form>`;
}
function bindLogForm(root, after) {
  const form = $("[data-logform]", root), name = form.elements.name;
  name.addEventListener("input", debounce(async () => {
    const list = await api("/api/leads/names?q=" + encodeURIComponent(name.value)).catch(() => []);
    // The value carries the city ("Great Clips — Chanhassen") so picking one fills both fields.
    $("#name-suggest").innerHTML = list.map(n => `<option value="${esc(n.city ? `${n.name} — ${n.city.replace(/^~/, "")}` : n.name)}">${n.tracked ? "tracked" : "lead list"}</option>`).join("");
  }, 200));
  name.addEventListener("change", () => {
    const m = name.value.match(/^(.*) — (.+)$/);
    if (m) { name.value = m[1]; form.elements.city.value = m[2]; }
  });
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    const m = body.name.match(/^(.*) — (.+)$/);
    if (m) { body.name = m[1]; body.city = body.city || m[2]; }
    const btn = $("button.btn-primary", form);
    btn.disabled = true;
    try {
      const r = await api("/api/outreach/log", { body });
      toast(r.message);
      after?.(body);
      refreshAll();
    } catch (err) { toast(err.message, "bad"); }
    btn.disabled = false;
  });
}
function openLog(prefill = {}) {
  const d = sheet("Log contact", logForm(prefill));
  bindLogForm(d, () => d.close());
  setTimeout(() => (prefill.name ? $("[name=summary]", d) : $("[name=name]", d)).focus(), 30);
}

async function openContact(c) {
  let h;
  try { h = await api(`/api/outreach/history?name=${encodeURIComponent(c.name)}&city=${encodeURIComponent(c.city || "")}`); }
  catch (e) { toast(e.message, "bad"); return; }
  const link = (k, v) => k === "Phone" ? `<a href="tel:${esc(v)}">${esc(v)}</a>`
    : k === "Email" ? `<a href="mailto:${esc(v)}">${esc(v)}</a>`
    : k === "Website" ? `<a href="${esc(v)}" target="_blank" rel="noopener">${esc(v.replace(/^https?:\/\/(www\.)?/, "").replace(/\/$/, ""))} ${icon("external-link", "i-sm")}</a>`
    : esc(v);
  const details = [["Status", null], ["Follow-up", null], ["Pitching", h.service], ["Category", label(h.category)], ["City", h.city?.replace(/^~/, "")],
    ["Phone", h.phone], ["Email", h.email], ["Website", h.website]]
    .map(([k, v]) => k === "Status" ? `<dt>Status</dt><dd>${statusTag(h.status)}</dd>`
      : k === "Follow-up" ? `<dt>Follow-up</dt><dd>${dueTag(h.follow_up) || '<span class="muted">None set</span>'}</dd>`
      : v ? `<dt>${k}</dt><dd>${link(k, v)}</dd>` : "").join("");
  const timeline = (h.history || []).slice().reverse().map(e => `<div class="tl-item">
      <div class="meta">${esc(e.action)} · ${esc(fmtDate(e.day, { month: "short", day: "numeric", year: "numeric" }))}</div><div>${esc(e.summary)}</div></div>`).join("");
  const d = sheet(h.name, `
    <div class="section"><dl class="details">${details}</dl></div>
    <div class="section">
      <h3 class="section-title">Update</h3>
      <div class="form">
        <div class="row2">
          <label class="field"><span>Status</span><select class="select" data-u="status">${STATUSES.map(s => `<option value="${s}" ${s === h.status ? "selected" : ""}>${esc(cap(s))}</option>`).join("")}</select></label>
          <label class="field"><span>Follow-up</span><input class="input" type="date" data-u="follow" value="${esc(h.follow_up || "")}"></label>
        </div>
        <label class="field"><span>Add a note</span><input class="input" data-u="note" placeholder="Optional"></label>
        <div class="actions">${h.follow_up ? `<button class="btn btn-ghost btn-sm" data-u="clear">Clear follow-up</button>` : ""}<button class="btn btn-sm" data-u="save">Save changes</button></div>
      </div>
    </div>
    ${h.notes ? `<div class="section"><h3 class="section-title">Notes</h3><p class="notes">${esc(h.notes)}</p></div>` : ""}
    <div class="section"><h3 class="section-title">History <span class="muted">${(h.history || []).length}</span></h3>
      ${timeline ? `<div class="timeline">${timeline}</div>` : `<p class="muted" style="margin:0">No history yet.</p>`}</div>
    <div class="section"><h3 class="section-title">Log new contact</h3>${logForm({ name: h.name, city: h.city, service: h.service })}</div>`);
  const update = async body => {
    try {
      const r = await api("/api/outreach/update", { body: { name: h.name, city: h.city, ...body } });
      toast(r.message); refreshAll(); d.close(); openContact(c);
    } catch (e) { toast(e.message, "bad"); }
  };
  $("[data-u=save]", d).addEventListener("click", () => {
    const body = {};
    const st = $("[data-u=status]", d).value, fu = $("[data-u=follow]", d).value, note = $("[data-u=note]", d).value.trim();
    if (st !== h.status) body.status = st;
    if (fu && fu !== h.follow_up) body.follow_up = fu;
    if (note) body.notes = note;
    if (!Object.keys(body).length) { toast("Nothing changed.", "info"); return; }
    update(body);
  });
  $("[data-u=clear]", d)?.addEventListener("click", () => update({ clear_follow_up: true }));
  bindLogForm(d, () => { d.close(); openContact(c); });
}

/* ============================================================ keyboard */
document.addEventListener("keydown", e => {
  const mod = IS_MAC ? e.metaKey : e.ctrlKey;
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable;
  if (e.key === "Escape") {
    if (openPop) { closePopover(); e.preventDefault(); return; }
    if (document.querySelector("dialog[open]")) return;      // the dialog closes itself
    if (app.hasAttribute("data-nav-open")) { setNav(false); return; }
    if (S.busy && S.view === "chat") { stop(); e.preventDefault(); }
    return;
  }
  if (mod && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); newChat(); return; }
  if (mod && !e.shiftKey && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (narrow.matches) setNav(true); else setCollapsed(false);
    setTimeout(() => $("#h-search").focus(), 60);
    return;
  }
  if (e.key === "/" && !typing && !mod) { e.preventDefault(); show("chat"); input.focus(); }
});

/* ============================================================ start */
(async () => {
  const status = loadStatus();   // also loads the model list when the workstation is online
  loadHistory();
  await openChat(S.cid);         // the page doesn't wait on the workstation: it may be asleep
  const v = location.hash.slice(1);
  show(VIEWS[v] ? v : (VIEWS[store.get("k-view")] ? store.get("k-view") : "today"));
  await status;
  if (S.view === "today") $("#subtitle").textContent = fmtDate(today(), { weekday: "long", month: "long", day: "numeric" });
  setInterval(() => { if (!document.hidden && !S.waking) loadStatus(); }, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) loadStatus(); });
})();

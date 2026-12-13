/* MCP servers, the Warp-Gate view (G30): the second view of the page in
 * mcp.js, switched from the header. warp-gate fronts every shared service
 * behind one endpoint, so this view is a catalogue of service cards (the
 * Service status page's catalogue, as cards), a service sheet, a Connect
 * harnesses sheet and an Add custom service sheet; docs/specs/G25-warp-gate-page.md
 * has every region and state. Data: GET /v1/app/mcp?view=gateway. Writes:
 * POST /v1/app/mcp/gateway_* (docs/web-app/mcp.md); a change that rewrites
 * harness files is previewed first (gateway_preview) and applied with the
 * preview's fingerprint (gateway_apply). Secret values never reach this
 * file: a key is a name and whether it is saved.
 *
 * This file loads before mcp.js and the two share only globalThis:
 * `mcpGate` (this view's entry points) and `mcpShared` (what mcp.js lends).
 */
"use strict";

const GATE_VIEW_KEY = "swe.mcpView";
// A reading younger than this is shown as it is, as the Per harness view's.
const GATE_MAX_AGE_MS = 60 * 1000;
const GATE_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.@-]*$/;
const GATE_KEY_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

const GATE_SVG = {
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  back: '<path d="m15 6-6 6 6 6"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  plug: '<path d="M9 3v5M15 3v5M7 8h10v4a5 5 0 0 1-10 0zM12 17v4"/>',
  retry: '<path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/>',
  arrow: '<path d="M7 17 17 7M8 7h9v9"/>',
};
const gateSvg = (name, cls = "") =>
  `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${GATE_SVG[name]}</svg>`;

/* The state arrows (state-<color>.svg beside the page), always beside the
 * word. Running is green, Idle grey, Error red; Off is grey and Not
 * answering yellow. docs/ported-logic.md has the mapping. */
const GATE_ARROW = { running: "green", idle: "grey", error: "red", off: "grey", down: "grey", waiting: "yellow" };
const GATE_STATE_WORD = { running: "Running", idle: "Idle", error: "Error", off: "Off", down: "Down" };
/* Why a service can't go through the gate, or why a catalogue entry can't
 * be added: warp-gate's word for it, in ours. A word this list lacks is
 * shown as the word itself, so a reason warp-gate adds later still reads. */
const GATE_WHY = {
  manual: "Set up by hand", stateful: "Keeps state per session", url: "Reached at a URL",
  oauth: "Needs a sign-in", sse: "Uses the older SSE transport", invalid: "Its hub entry cannot be served",
};
const gateWhy = (word) => GATE_WHY[word] || (word ? word[0].toUpperCase() + String(word).slice(1).replace(/_/g, " ") : "");

const gate = {
  data: null, at: 0, seq: 0, loading: false, failure: null,
  query: "", category: "all",
  // The view the switch just left, and whether this paint animates its cards.
  from: null, animate: true,
  notice: null,
  svc: null,        // the open service sheet's state (gateOpenService)
  connect: null,    // the Connect harnesses sheet's
  plan: null,       // a change being previewed and applied
  add: null,        // the Add custom service sheet's draft
  adding: new Map(), // catalogue id -> {working, error}
  retrying: false,
  view: null,       // the view chosen since this page loaded (gateView)
};

/* ------------------------------------------------------------- the switch */

/* Which view the page opens on: the last one used on this device, and Per
 * harness the first time. Read when the page renders, never before first
 * paint, so it lives in localStorage (swe.mcpView). */
function gateView() {
  // The choice made on this page load is kept in memory, so storage that
  // refuses a write (a blocked or private window) cannot undo the click.
  if (gate.view) return gate.view;
  try { return localStorage.getItem(GATE_VIEW_KEY) === "gateway" ? "gateway" : "harness"; } catch { return "harness"; }
}

const gateOnPage = () => currentRoute() === "mcp" && gateView() === "gateway";

function gateSwitchHtml(view) {
  const was = gate.from;
  const pillAt = (v) => (v === "gateway" ? "right" : "left");
  const views = [["harness", "Per harness"], ["gateway", "Warp-Gate"]];
  return `<div class="mcp-views" role="tablist" aria-label="View"${was ? ` data-from="${pillAt(was)}"` : ""} data-at="${pillAt(view)}">
    <span class="mcp-views-pill" aria-hidden="true"></span>
    ${views.map(([id, title]) => `<button type="button" class="mcp-view${id === view ? " selected" : ""}" role="tab"
      aria-selected="${id === view}" data-mcp-view="${id}">${title}</button>`).join("")}</div>`;
}

/* The pill slides from where the old view's tab was: it is drawn there
 * first, then moved on the next frame. */
function gateBindSwitch() {
  for (const btn of document.querySelectorAll("[data-mcp-view]")) {
    btn.onclick = () => gateSetView(btn.dataset.mcpView);
  }
  const bar = document.querySelector(".mcp-views[data-from]");
  if (bar) {
    requestAnimationFrame(() => requestAnimationFrame(() => { bar.dataset.from = bar.dataset.at; }));
    gate.from = null;
  }
}

/* The one place the chosen view is recorded: in memory (it wins over
 * storage, see gateView) and in storage for the next visit. */
function gateRememberView(view) {
  gate.view = view;
  try { localStorage.setItem(GATE_VIEW_KEY, view); } catch { /* private window */ }
}

function gateSetView(view) {
  const was = gateView();
  if (view === was) return;
  gateRememberView(view);
  gate.from = was;
  gate.animate = true;
  globalThis.mcpShared.render(true);
}

/* ------------------------------------------------------------- loading */

async function gateRender() {
  gatePaint();
  if (gate.loading) return;
  if (gate.data && Date.now() - gate.at < GATE_MAX_AGE_MS) return;
  await gateLoad();
}

/* The page's data. A reading that fails leaves the last good one showing
 * (cards keep what was last known) with the failure above it. */
async function gateLoad() {
  const seq = ++gate.seq;
  gate.loading = true;
  if (gateOnPage() && gate.data) gatePaintBusy();
  const { status, data } = await api("/v1/app/mcp?view=gateway");
  if (seq !== gate.seq) return;
  gate.loading = false;
  gate.retrying = false;
  if (status === 401) {
    if (gateOnPage()) renderGate();
    return;
  }
  if (status === 200 && data) {
    const first = !gate.data;
    gate.data = data;
    gate.at = Date.now();
    gate.failure = null;
    gate.animate = first || gate.animate;
  } else {
    gate.failure = { status, data };
  }
  gateRepaint();
}

/* Takes a fresh reading handed back by a write. */
function gateAdopt(data) {
  if (!data) return;
  gate.seq++;
  gate.loading = false;
  gate.data = data;
  gate.at = Date.now();
  gate.failure = null;
}

function gateRepaint() {
  if (gateOnPage()) gatePaint();
  gatePaintSheets();
}

function gatePaintBusy() {
  const btn = document.getElementById("page-refresh");
  if (btn) btn.classList.add("spinning");
}

const gatePost = async (action, body) => {
  const reply = await apiPost(`/v1/app/mcp/${action}`, body);
  // A write changes what the Per harness view last read.
  if (reply.status === 200 && action !== "gateway_preview" && action !== "gateway_tools" && globalThis.mcpShared) {
    globalThis.mcpShared.invalidate();
  }
  return reply;
};

/* ------------------------------------------------------------- the page */

function gateHeader() {
  return pageHeader("MCP servers",
    "One endpoint for the services you share: every connected harness sees the same ones.",
    `${gateSwitchHtml("gateway")}
     <button class="icon-button${gate.loading ? " spinning" : ""}" id="page-refresh" aria-label="Refresh" title="Read the gateway again">${icon("rescan")}</button>`);
}

function gateSkeleton() {
  const card = (i) => `<div class="mcp-gate-card skeleton">
    ${Sk.bar(32, 32, "", "border-radius:8px;flex:none")}
    <div class="mcp-gate-main">${Sk.bar(96 - (i % 3) * 14, 13)}${Sk.bar(`${64 - (i % 2) * 14}%`, 10)}</div>
    ${Sk.pill(54, 14)}</div>`;
  return `<div class="mcp-gate-strip card" role="status" aria-label="Loading">${Sk.bar(120, 20)}${Sk.bar(220, 14)}</div>
    <div class="mcp-gate-grid" role="status" aria-label="Loading">${Array.from({ length: 6 }, (_, i) => card(i)).join("")}</div>`;
}

function gateShell(inner) {
  const entering = gate.animate ? " entering" : "";
  document.getElementById("panel").innerHTML = `<div class="page mcp mcp-gate-page${entering}">${gateHeader()}
    <div class="stack" id="gate-stack">${inner}</div></div>`;
  gateBindSwitch();
  bindRefresh(() => gateLoad());
}

function gatePaint() {
  const d = gate.data;
  if (!d) {
    if (gate.failure) {
      const { status, data } = gate.failure;
      return gateShell(`<div class="card"><p class="error">${esc(failText(status, data, "then refresh"))}</p></div>`);
    }
    return gateShell(gateSkeleton());
  }
  const parts = [];
  if (gate.failure) {
    const { status, data } = gate.failure;
    parts.push(`<div class="card"><p class="error">${esc(failText(status, data, "then refresh"))}</p></div>`);
  }
  if (gate.notice) {
    parts.push(`<div class="card mcp-notice mcp-gate-notice${gate.notice.error ? " bad" : ""}"><p role="status">${
      gateSvg(gate.notice.error ? "plug" : "check")}<span>${esc(gate.notice.text)}</span>
      <button type="button" class="icon-button mcp-gate-dismiss" id="gate-notice-close" aria-label="Dismiss" title="Dismiss">×</button></p></div>`);
  }
  parts.push(gateStripHtml(d));
  if (d.state === "unreadable") {
    parts.push(`<div class="card"><p class="error">${esc(d.error || "The hub file could not be read.")}</p></div>`);
  } else if (d.state !== "not_installed") {
    parts.push(gateToolsHtml(d), `<div id="gate-results">${gateResultsHtml(d)}</div>`);
  }
  gateShell(parts.join(""));
  gate.animate = false;
  gateBindPage();
  // The Per harness view's warp-gate row asked for the Connect sheet.
  if (gate.pendingConnect) { gate.pendingConnect = false; gateOpenConnect(); }
}

/* The strip: the Warp-Gate switch, the endpoint, the state of the daemon,
 * and Connect harnesses with how many are connected. */
function gateStripHtml(d) {
  const st = d.state;
  const s = d.settings || {};
  if (st === "not_installed" || st === "unreadable") {
    return `<div class="card mcp-gate-strip">
      <div class="mcp-gate-strip-top">${gateSwitchControl(d, false, true)}</div>
      ${st === "unreadable" ? "" : `<div class="mcp-gate-missing" role="group" aria-label="Warp-Gate is not installed">
        <p class="mcp-gate-missing-title">Warp-Gate is not installed</p>
        <p class="caption">It is its own package. Install it, then read this page again.</p>
        <div class="command-wrap"><pre class="command">${esc(d.install.command)}</pre>
          <button type="button" class="icon-button command-copy" id="gate-copy-install" aria-label="Copy the install command" title="Copy">${Fmt.copyIcon()}</button></div>
        <div><button type="button" class="btn secondary" id="gate-reread">${gateSvg("retry")}<span>Check again</span></button></div></div>`}</div>`;
  }
  const answering = st === "not_answering"
    ? `<span class="mcp-gate-answer" role="status"><img class="state-arrow" src="state-yellow.svg" alt="" aria-hidden="true">
        <span>Not answering on port ${esc(s.port)}</span>
        <button type="button" class="btn secondary mcp-gate-retry" id="gate-retry"${gate.retrying ? " disabled" : ""}>${
          gate.retrying ? `<span class="spinner sm"></span>` : gateSvg("retry")}<span>Retry</span></button></span>` : "";
  // "2 connected" while harnesses hold the entry; "2 would connect" while
  // the mode or the gateway has none to hold.
  const holds = d.offers.switch_on && s.mode === "single";
  const count = holds ? `${d.connected_count} connected` : `${d.would_connect} would connect`;
  return `<div class="card mcp-gate-strip">
    <div class="mcp-gate-strip-top">
      ${gateSwitchControl(d, d.offers.switch_on, false)}
      <code class="mcp-gate-endpoint" title="The one URL every connected harness is given">${esc(s.endpoint)}</code>
      <span class="mcp-gate-spacer"></span>
      <button type="button" class="btn secondary" id="gate-connect-open">${gateSvg("plug")}<span>Connect harnesses</span>
        <span class="badge mcp-gate-count">${count}</span></button>
    </div>${answering}
    ${d.error ? `<p class="error mcp-gate-error" role="alert">${esc(d.error)}</p>` : ""}
    ${gate.owed ? `<p class="mcp-gate-owed" role="status"><span>${esc(gateOwedWords(gate.owed))}</span>
      <button type="button" class="btn secondary mcp-gate-retry" id="gate-finish"${gate.plan ? " disabled" : ""}>Finish the sync</button></p>` : ""}</div>`;
}

function gateSwitchControl(d, on, disabled) {
  return `<label class="mcp-gate-power"><input type="checkbox" class="switch" role="switch" id="gate-power" aria-label="Warp-Gate"
    ${on ? "checked" : ""}${disabled || gate.plan ? " disabled" : ""}><span class="mcp-gate-power-name">Warp-Gate</span></label>`;
}

function gateToolsHtml(d) {
  return `<div class="mcp-gate-tools">
    <input class="field search" id="gate-search" type="search" placeholder="Search services" aria-label="Search services"
      value="${esc(gate.query)}" autocomplete="off" spellcheck="false">
    <button type="button" class="btn secondary" id="gate-add-custom">${gateSvg("plus")}<span>Add custom service</span></button>
  </div>
  <div class="tabs table mcp-gate-tabs" role="tablist" aria-label="Category">${d.categories.map((c) =>
    `<button type="button" class="tab${gate.category === c.id ? " selected" : ""}" role="tab"
      aria-selected="${gate.category === c.id}" data-gate-cat="${esc(c.id)}">${esc(c.label)}</button>`).join("")}</div>`;
}

/* What the filter in effect leaves of each list. */
function gateFiltered(d) {
  const q = gate.query.trim().toLowerCase();
  const keep = (x) => (gate.category === "all" || x.category === gate.category)
    && (!q || `${x.title} ${x.id} ${x.description || ""}`.toLowerCase().includes(q));
  return {
    on: d.services.filter((s) => s.on).filter(keep),
    off: d.services.filter((s) => !s.on).filter(keep),
    catalogue: d.catalogue.filter(keep),
    notThrough: d.not_through.filter(keep),
  };
}

function gateResultsHtml(d) {
  const f = gateFiltered(d);
  const total = d.services.length + d.catalogue.length + d.not_through.length;
  const shown = f.on.length + f.off.length + f.catalogue.length + f.notThrough.length;
  const fresh = gate.animate;
  const anyOn = d.services.some((s) => s.on);
  const greyed = !d.offers.catalogue_enabled;
  const section = (key, title, count, body, cls = "") => (count ? `<section class="mcp-gate-section ${cls}" data-gate-section="${key}">
    <h2 class="mcp-gate-title">${esc(title)} <span class="caption num">· ${count}</span></h2>${body}</section>` : "");
  const grid = (cards) => `<div class="mcp-gate-grid${fresh ? " fresh" : ""}">${cards}</div>`;
  const onSection = section("on", "On", f.on.length, grid(f.on.map((s, i) => gateCard(s, i)).join("")));
  // Hub services that are off come first in the Catalogue, as the same
  // kind of card a catalogue entry gets, with "Turn on" for its action.
  const catCards = [...f.off.map((s, i) => gateHubOffCard(s, i, d)),
    ...f.catalogue.map((c, i) => gateCatalogueCard(c, f.off.length + i, d))].join("");
  const catSection = section("catalogue", "Catalogue", f.off.length + f.catalogue.length, grid(catCards), greyed ? "greyed" : "");
  const notSection = section("not-through", "Not through the gate", f.notThrough.length,
    `<div class="card mcp-gate-rows">${f.notThrough.map(gateNotThroughRow).join("")}</div>`);
  const invite = !anyOn && shown && !gate.query.trim() && gate.category === "all"
    ? `<p class="mcp-gate-invite">No services are on yet. Turn one on, or add one from the catalogue, and every connected harness can use it.</p>` : "";
  let body;
  if (!shown) {
    body = total ? `<div class="card mcp-gate-empty"><p class="empty">No services match</p>
      <button type="button" class="btn secondary" id="gate-clear">Clear</button></div>`
      : `<div class="card mcp-gate-empty"><p class="empty">No services yet.</p></div>`;
  } else if (!anyOn) {
    // Nothing is on: what could be turned on comes first.
    body = `${invite}${catSection}${onSection}${notSection}`;
  } else {
    body = `${onSection}${catSection}${notSection}`;
  }
  return `${body}<p class="caption mcp-gate-footer num" role="status">${shown} of ${total}</p>`;
}

/* A service's second line: its tools and whether its keys are in. */
function gateCardLine(s) {
  const missing = s.keys.filter((k) => !k.saved);
  if (missing.length) {
    const more = missing.length > 1 ? ` and ${missing.length - 1} more` : "";
    return `Needs <code class="mono">${esc(missing[0].name)}</code>${more}`;
  }
  const tools = s.tools == null ? "Tools not listed yet" : `${s.tools} ${s.tools === 1 ? "tool" : "tools"}`;
  const keys = !s.keys.length ? "no key needed" : s.keys.length === 1 ? "key saved" : "keys saved";
  return `${tools} · ${keys}`;
}

/* WarpGateIcon.letter: the letter for a service with no logo, the title's
 * first, or for a title that is the id ("dv__playwright") the first after
 * its prefix. */
function gateLetter(title) {
  const name = String(title || "");
  const cut = name.lastIndexOf("__");
  const ch = Array.from(cut >= 0 ? name.slice(cut + 2) : name).find((c) => /[\p{L}\p{N}]/u.test(c));
  return (ch || "?").toUpperCase();
}

/* WarpGateIcon: the logo the page data names (`icon`, resolved by
 * _mcp_gate.icon_file), or the letter on the subtle tile. */
function gateLogo(item, cls = "") {
  const extra = cls ? ` ${cls}` : "";
  if (item.icon) {
    const mono = item.icon.endsWith("-color.svg") ? "" : " mono";
    return `<span class="mcp-gate-logo${extra}"><img class="logo${mono}" src="/${esc(item.icon)}" alt=""></span>`;
  }
  return `<span class="mcp-gate-logo glyph${extra}" aria-hidden="true">${esc(gateLetter(item.title || item.id))}</span>`;
}

function gateStateHtml(state) {
  const word = GATE_STATE_WORD[state] || gateWhy(state);
  return `<span class="mcp-gate-state"><img class="state-arrow" src="state-${GATE_ARROW[state] || "grey"}.svg" alt="" aria-hidden="true"><span>${esc(word)}</span></span>`;
}

function gateCard(s, i) {
  const bad = s.state === "error";
  return `<button type="button" class="mcp-gate-card${bad ? " bad" : ""}" data-gate-svc="${esc(s.id)}" style="--i:${Math.min(i, 12)}">
    ${gateLogo(s)}
    <span class="mcp-gate-main"><span class="mcp-gate-name">${esc(s.title)}</span>
      <span class="caption mcp-gate-line">${gateCardLine(s)}</span></span>
    ${gateStateHtml(s.state)}</button>`;
}

function gateCatalogueCard(c, i, d) {
  const a = gate.adding.get(c.id) || {};
  const can = c.addable && d.can_add;
  let side;
  if (a.working) side = `<span class="mcp-gate-adding" role="status"><span class="spinner sm"></span><span>Adding</span></span>`;
  else if (can) side = `<button type="button" class="btn secondary mcp-gate-add" data-gate-add="${esc(c.id)}"${
    d.offers.catalogue_enabled ? "" : " disabled"} title="${d.offers.catalogue_enabled ? "Pull and build this service" : "Turn Warp-Gate on first"}">Add</button>`;
  else side = `<span class="caption mcp-gate-reason">${esc(gateWhy(c.addable ? "manual" : c.why_not))}</span>`;
  const label = gateCategoryLabel(d, c.category);
  return `<div class="mcp-gate-card catalogue" style="--i:${Math.min(i, 12)}">${gateLogo(c)}
    <span class="mcp-gate-main"><span class="mcp-gate-name">${esc(c.title)}</span>
      <span class="caption mcp-gate-line">${esc(label)}</span>
      ${a.error ? `<span class="error mcp-gate-card-error" role="alert">${esc(a.error)}</span>` : ""}</span>${side}</div>`;
}

/* A service that is in the hub but off: the catalogue's card with the
 * hub as its detail, and Turn on, which opens the service sheet. */
function gateHubOffCard(s, i, d) {
  return `<div class="mcp-gate-card catalogue hub" style="--i:${Math.min(i, 12)}">${gateLogo(s)}
    <span class="mcp-gate-main"><span class="mcp-gate-name">${esc(s.title)}</span>
      <span class="caption mcp-gate-line">In the hub · ${esc(gateCategoryLabel(d, s.category))}</span></span>
    <button type="button" class="btn secondary mcp-gate-add" data-gate-svc="${esc(s.id)}">Turn on</button></div>`;
}

const gateCategoryLabel = (d, id) => (d.categories.find((c) => c.id === id) || { label: id }).label;

function gateNotThroughRow(s) {
  return `<div class="mcp-gate-row">${gateLogo(s)}
    <span class="mcp-gate-main"><span class="mcp-gate-name">${esc(s.title)}</span>
      <span class="caption">${esc(gateWhy(s.why_not))}</span></span>
    <button type="button" class="link mcp-gate-per" data-gate-per="${esc(s.id)}" title="Open ${esc(s.id)} in the Per harness view">Per harness</button></div>`;
}

function gateBindPage() {
  const d = gate.data;
  const close = document.getElementById("gate-notice-close");
  if (close) close.onclick = () => { gate.notice = null; gatePaint(); };
  const power = document.getElementById("gate-power");
  if (power) {
    power.onchange = () => {
      // The switch shows what is true until the change is applied.
      power.checked = d.offers.switch_on;
      gateStartChange({ kind: d.offers.switch_on ? "uninstall" : "install" });
    };
  }
  const copy = document.getElementById("gate-copy-install");
  if (copy) Fmt.copyTick(copy, d.install.command);
  const reread = document.getElementById("gate-reread");
  if (reread) reread.onclick = () => gateLoad();
  const finish = document.getElementById("gate-finish");
  if (finish) finish.onclick = () => gateStartChange(gate.owed || { kind: "sync" });
  const retry = document.getElementById("gate-retry");
  if (retry) retry.onclick = () => { gate.retrying = true; gatePaint(); gateLoad(); };
  const open = document.getElementById("gate-connect-open");
  if (open) open.onclick = () => gateOpenConnect();
  const addCustom = document.getElementById("gate-add-custom");
  if (addCustom) addCustom.onclick = () => gateOpenAdd();
  const search = document.getElementById("gate-search");
  if (search) {
    search.oninput = () => {
      gate.query = search.value;
      gate.animate = false;
      gatePaintResults();
    };
  }
  for (const tab of document.querySelectorAll("[data-gate-cat]")) {
    tab.onclick = () => {
      if (gate.category === tab.dataset.gateCat) return;
      gate.category = tab.dataset.gateCat;
      gate.animate = true;
      gatePaint();
    };
  }
  gateBindResults();
}

function gatePaintResults() {
  const box = document.getElementById("gate-results");
  if (!box || !gate.data) return;
  box.innerHTML = gateResultsHtml(gate.data);
  gateBindResults();
}

function gateBindResults() {
  for (const card of document.querySelectorAll("[data-gate-svc]")) {
    card.onclick = () => gateOpenService(card.dataset.gateSvc);
  }
  for (const btn of document.querySelectorAll("[data-gate-add]")) {
    btn.onclick = () => gateAddBuiltin(btn.dataset.gateAdd);
  }
  for (const btn of document.querySelectorAll("[data-gate-per]")) {
    btn.onclick = () => gateOpenPerHarness(btn.dataset.gatePer);
  }
  const clear = document.getElementById("gate-clear");
  if (clear) {
    clear.onclick = () => {
      gate.query = "";
      gate.category = "all";
      gate.animate = true;
      gatePaint();
    };
  }
}

/* A "Not through the gate" row's link: the Per harness view, on that server. */
function gateOpenPerHarness(name) {
  gateRememberView("harness");
  gate.from = "gateway";
  globalThis.mcpShared.render(true, name);
}

/* ------------------------------------------------------- sheets in general */

function gateDialog(id, className, labelledby) {
  const dlg = bodySheet(id, `sheet mcp-sheet mcp-gate-sheet ${className}`);
  if (labelledby) dlg.setAttribute("aria-labelledby", labelledby);
  return dlg;
}

function gatePaintSheets() {
  if (gate.svc) gatePaintService();
  if (gate.connect) gatePaintConnect();
  if (gate.plan) gatePaintPlan();
}

const gateSheetOpen = (id) => { const el = document.getElementById(id); return !!(el && el.open); };

/* A field keeps its caret across the sheet being drawn again. */
function gateKeepFocus(dlg, paint) {
  const el = document.activeElement;
  const keep = el && dlg.contains(el) && el.id ? `#${CSS.escape(el.id)}` : null;
  const caret = keep && el.selectionStart != null ? [el.selectionStart, el.selectionEnd] : null;
  const scroll = dlg.querySelector(".mcp-gate-scroll");
  const top = scroll ? scroll.scrollTop : 0;
  paint();
  if (!dlg.open) dlg.showModal();
  const again = dlg.querySelector(".mcp-gate-scroll");
  if (again) again.scrollTop = top;
  const target = keep && dlg.querySelector(keep);
  if (target && !target.disabled) {
    target.focus();
    if (caret) { try { target.setSelectionRange(caret[0], caret[1]); } catch { /* not text */ } }
  }
}

const gateService = (id) => (gate.data ? gate.data.services.find((s) => s.id === id)
  || gate.data.not_through.find((s) => s.id === id) : null);

/* ----------------------------------------------------------- a change */

/* Every change that rewrites harness files: the strip's switch, the mode,
 * a service's On switch. The sheet previews the sync that follows, and
 * applying it makes the change and runs that sync: the gateway's own
 * entries alone (--gateway-only), and the full sync only when the box
 * "Also out of sync" is ticked. */
const GATE_NOTHING_ELSE = "Nothing else in their configs changes.";
const GATE_CHANGES = {
  install: { title: "Turn Warp-Gate on", go: "Turn on",
    lead: (d) => `Warp-Gate starts on port ${d.settings.port}. Then swe syncs the harness files below. ${GATE_NOTHING_ELSE}` },
  uninstall: { title: "Turn Warp-Gate off", go: "Turn off",
    lead: () => `Warp-Gate stops. Each shared service goes back into its harnesses as its own entry. ${GATE_NOTHING_ELSE}` },
  // The mode dialog draws its own title and lead from the preview
  // (gateModePlan); these stand until it is read, and with the gateway off.
  "mode:single": { title: "Turn on Warp-Gate", go: "Turn on", mode: true,
    lead: () => "Each connected harness gets one warp-gate entry in place of one entry per shared service." },
  "mode:per_server": { title: "Turn off Warp-Gate", go: "Turn off", mode: true,
    lead: () => "Each harness gets its own gateway entry per shared service again, and loses the warp-gate entry." },
  // What a failed change still owes: the same sync, from the hub as it is.
  sync: { title: "Finish the sync", go: "Run the sync",
    lead: () => "Some harness files did not take the last change. This runs its sync again." },
};

/* ------------------------------------------- turning the mode on or off */

/* The mode dialog's words, from a --gateway-only preview (G25, "Turning
 * one entry per harness on or off"). The Mac's WarpGateModePlan says the
 * same: keep the two in step (docs/ported-logic.md). */
const gatePlural = (n, one, many) => `${n} ${n === 1 ? one : many}`;
/* "a", "a and b", "a, b and c". */
const gateJoin = (names) => names.length < 2 ? names.join("")
  : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
const gateFirst = (names, shown = 3) => names.length > shown
  ? `${names.slice(0, shown).join(", ")} and ${names.length - shown} more` : gateJoin(names);
const gateCap = (t) => t ? t[0].toUpperCase() + t.slice(1) : t;

function gateModeCount(plan, on) {
  return plan.harnesses.filter((r) => on ? ["added", "kept", "updated"].includes(r.entry) : r.entry === "removed").length;
}

function gateModeTitle(plan, on) {
  const verb = on ? "Turn on Warp-Gate" : "Turn off Warp-Gate";
  if (!plan || !plan.sync) return verb;
  const n = gateModeCount(plan, on);
  return n ? `${verb} for ${gatePlural(n, "harness", "harnesses")}` : verb;
}

/* The lead, as HTML: the entry's name in the code font. */
function gateModeLead(plan, on) {
  const n = ((plan && plan.services) || []).length;
  const code = '<code class="mono">warp-gate</code>';
  const tail = "Nothing else in their configs changes.";
  if (on) return `Each gets one entry, ${code}, which reaches the ${n ? `${esc(gatePlural(n, "shared service", "shared services"))}` : "shared services"}. ${tail}`;
  return `Each loses its ${code} entry and gets its own entry back for each ${
    n ? `of the ${esc(gatePlural(n, "shared service", "shared services"))}` : "shared service"}. ${tail}`;
}

/* One harness's row: { text, skipped, changes }. A row that is skipped or
 * changes nothing is drawn muted. */
function gateModeRow(row) {
  const base = gateModeEntryRow(row);
  // The allow rules the sync writes with the entries (G36).
  const r = row.rules, words = [];
  if (r && r.unwritable) {
    words.push(`cannot write its allow rules in ${r.unwritable}${
      r.removed.length ? ` (${gateJoin(r.removed)} would still be allowed without a prompt)` : ""}`);
  } else if (r) {
    if (r.added.length) words.push(`adds ${gatePlural(r.added.length, "allow rule", "allow rules")}`);
    if (r.removed.length) words.push(`removes ${gatePlural(r.removed.length, "allow rule", "allow rules")}`);
  }
  if (!words.length) return base;
  const changes = base.changes || !r.unwritable;
  // A rule the sync could not take out: not a file change, and not a row
  // to draw as one that stays the same.
  const stuck = gateRulesStuck(row);
  const text = base.text === "No change" ? gateCap(words.join(", "))
    : `${base.text}${base.skipped ? "; " : ", "}${words.join(", ")}`;
  return { text, skipped: base.skipped && !changes && !stuck, changes, stuck };
}

function gateModeEntryRow(row) {
  const entries = (n) => gatePlural(n, "per-server entry", "per-server entries");
  if (row.local_only) return { text: "Skipped: takes local servers only", skipped: true, changes: false };
  // Its shared servers keep an entry each: skipped only with none to change.
  const touched = row.added.length || row.updated.length || row.removed.length;
  if (row.entry === "conflict" && !touched) return { text: "Skipped: has its own server named warp-gate", skipped: true, changes: false };
  if (row.entry === "off") {
    const n = row.updated.length;
    if (!n) return { text: "Skipped: disconnected", skipped: true, changes: false };
    return { text: `Disconnected: ${n === 1 ? "1 entry becomes its own copy" : `${n} entries become their own copies`}`,
      skipped: false, changes: true };
  }
  const parts = [];
  let changes = false;
  const say = (text, change = true) => { parts.push(text); changes = changes || change; };
  let addedSaid = false, removedSaid = false;
  if (row.entry === "conflict") say("keeps its own server named warp-gate", false);
  else if (row.entry === "added") {
    say("adds warp-gate");
    if (row.removed.length) { say(`removes ${entries(row.removed.length)}`); removedSaid = true; }
  } else if (row.entry === "removed") {
    say("removes warp-gate");
    if (row.added.length) { say(`puts back ${entries(row.added.length)}`); addedSaid = true; }
  } else if (row.entry === "kept") say("already has warp-gate", false);
  else if (row.entry === "updated") say("moves warp-gate to the new port");
  if (!addedSaid && row.added.length) say(`adds ${entries(row.added.length)}`);
  if (!removedSaid && row.removed.length) say(`removes ${entries(row.removed.length)}`);
  if (row.updated.length) say(`rewrites ${entries(row.updated.length)}`);
  if (row.skipped.length) say(`keeps its own ${gateJoin(row.skipped)}`, false);
  return { text: parts.length ? gateCap(parts.join(", ")) : "No change", skipped: false, changes };
}

/* The catch-up box: null when there is none, else { label, lines, error }. */
function gateCatchUp(plan) {
  const c = plan && plan.catch_up;
  if (!c || (!c.error && !c.harnesses.length)) return null;
  if (c.error) return { label: `The full sync would stop: ${c.error}`, lines: [], error: c.error };
  const name = (h) => Fmt.mark(h).name;
  const missing = [...new Set(c.harnesses.flatMap((r) => r.added))].sort();
  const lacking = c.harnesses.filter((r) => r.added.length);
  const lines = [];
  if (missing.length) {
    lines.push(`Add ${gatePlural(missing.length, "hub server", "hub servers")} missing from ${gatePlural(lacking.length, "harness", "harnesses")}`);
    lines.push(gateFirst(missing));
  }
  for (const r of c.harnesses) if (r.updated.length) lines.push(`Rewrite ${gateJoin(r.updated)} in ${name(r.harness)}`);
  for (const r of c.harnesses) if (r.removed.length) lines.push(`Remove ${gateJoin(r.removed)} from ${name(r.harness)}`);
  return lines.length ? { label: lines[0], lines: lines.slice(1), error: null } : null;
}

function gateModeBody(p) {
  const plan = p.plan, on = p.change.value === "single";
  const rows = plan.harnesses.map((r) => {
    const { text, skipped, changes, stuck } = gateModeRow(r);
    const what = esc(text).replace(/\bwarp-gate\b/, '<code class="mono">warp-gate</code>');
    return `<li class="mcp-gate-mode-row${skipped ? " skipped" : changes || stuck ? "" : " same"}">${mcpGateMark(r.harness)}<span class="mcp-gate-mode-name">${esc(Fmt.mark(r.harness).name)}</span>
      <span class="mcp-gate-mode-what">${what}</span></li>`;
  }).join("");
  return `<p class="caption mcp-gate-lead">${gateModeLead(plan, on)}</p>
    <ul class="mcp-gate-mode-rows">${rows}</ul>${gateCatchUpHtml(p)}
    ${plan.error ? `<p class="error" role="alert">${esc(plan.error)}</p>` : ""}`;
}

/* "Also out of sync": the one unticked box, under any sheet whose preview
 * reports a catch-up (the strip's switch, the mode, a service's switch). */
function gateCatchUpHtml(p) {
  const box = gateCatchUp(p.plan);
  return box ? `<section class="mcp-gate-catchup" aria-labelledby="gate-catchup-title">
      <div class="card-title" id="gate-catchup-title">Also out of sync <span class="caption">(not changed unless ticked)</span></div>
      <label class="mcp-gate-check mcp-gate-catchup-box${box.error ? " disabled" : ""}"><input type="checkbox" id="gate-catchup"${
        p.catchUp && !box.error ? " checked" : ""}${box.error || p.working ? " disabled" : ""}>
        <span class="mcp-gate-catchup-text"><span${box.error ? ' class="error-text"' : ""}>${esc(box.label)}</span>${box.lines.map((l) =>
          `<span class="caption">${esc(l)}</span>`).join("")}</span></label>
    </section>` : "";
}

function gateChangeCopy(change) {
  if (change.kind === "sync" && change.id && change.added) {
    const s = gateService(change.id);
    const name = s ? s.title : change.id;
    return { title: `Sync ${name} to your harnesses?`, go: "Sync",
      lead: () => `${name} is in the hub, and no harness has it yet. This gives each its entry.` };
  }
  if (change.kind === "sync" && change.rules && !change.id) {
    return { title: "Update the allow rules", go: "Run the sync",
      lead: () => `${GATE_RULES_OWED} This sync rewrites them with the gateway's entries. ${GATE_NOTHING_ELSE}` };
  }
  if (change.kind === "sync" && change.id) {
    const s = gateService(change.id);
    const name = s ? s.title : change.id;
    return { title: "Finish the sync", go: "Run the sync",
      lead: () => `Some harness files did not take the last change to ${name}. This runs its sync again.` };
  }
  if (change.kind === "service") {
    const s = gateService(change.id);
    const name = s ? s.title : change.id;
    // With the gateway on the switch rewrites harness files in either mode; off, it is the hub flag alone.
    return change.on
      ? { title: `Turn ${name} on`, go: "Turn on", lead: (d) => d.settings.enabled
        ? `Warp-Gate serves ${name}. Each harness drops its own copy that the gateway now covers. ${GATE_NOTHING_ELSE}`
        : `${name} is shared through Warp-Gate once it is on.` }
      : { title: `Turn ${name} off`, go: "Turn off", lead: (d) => d.settings.enabled
        ? `Warp-Gate stops serving ${name}. ${GATE_NOTHING_ELSE}`
        : `${name} stops being shared through Warp-Gate.` };
  }
  return GATE_CHANGES[change.kind === "mode" ? `mode:${change.value}` : change.kind];
}

async function gateStartChange(change) {
  const copy = gateChangeCopy(change);
  gate.plan = { change, copy, plan: null, result: null, error: null, working: "preview", token: {}, catchUp: false };
  const mine = gate.plan;
  gatePaintPlan();
  const { status, data } = await gatePost("gateway_preview", { change });
  if (gate.plan !== mine) return;
  mine.working = null;
  if (status === 401) { gateClosePlan(); return renderGate(); }
  if (status !== 200 || !data) mine.error = failText(status, data);
  else mine.plan = data;
  gatePaintPlan();
}

async function gateApplyChange() {
  const p = gate.plan;
  if (!p || !p.plan || p.working) return;
  p.working = "apply";
  p.error = null;
  gatePaintPlan();
  const catchUp = !!(p.catchUp && gateCatchUp(p.plan) && !p.plan.catch_up.error);
  const { status, data } = await gatePost("gateway_apply", { change: p.change, fingerprint: p.plan.fingerprint,
    ...(catchUp ? { catch_up: true } : {}) });
  if (gate.plan !== p) return;
  p.working = null;
  if (status === 401) { gateClosePlan(); return renderGate(); }
  if (status !== 200 || !data) {
    p.error = failText(status, data);
    // The plan moved under it: read it again, so the files named are today's.
    if (data && data.error && data.error.code === "plan_changed") return gateStartChangeAgain(p);
  } else {
    p.result = data;
    // A sync that stopped part way is still owed, whatever the gateway's
    // settings say now (a second uninstall of a gateway already off names
    // no sync); the strip offers to finish it.
    gateOwe(gateSyncRun(p.change, catchUp), !!((data.failed && data.failed.length) || data.error), !!data.sync);
    gateAdopt(data.gate);
    gateRepaint();
  }
  gatePaintPlan();
}

/* The sync a change runs, as a "sync" change: a service's alone (id) or
 * every server's, the gateway's own entries alone (scope "gateway") unless
 * the box was ticked. A "sync" change is already one. */
function gateSyncRun(change, catchUp) {
  if (change.kind === "sync") return catchUp ? (change.id ? { kind: "sync", id: change.id } : { kind: "sync" }) : change;
  const run = { kind: "sync", ...(change.kind === "service" ? { id: change.id } : {}) };
  return catchUp ? run : { ...run, scope: "gateway" };
}

/* Whether running sync `a` also runs all of sync `b`. The full sync covers
 * any; the full sync of one service covers that service's gateway entries.
 * The gateway's entries for every server do not cover one service's: a run
 * narrowed to a service also hands it back where the warp-gate entry no
 * longer reaches it. */
function gateCovers(a, b) {
  if (!a.id && !a.scope) return true;
  if ((a.id || null) !== (b.id || null)) return false;
  return !a.scope || a.scope === b.scope;
}

/* What the strip's "Finish the sync" runs: the sync a change left undone
 * (gateSyncRun). Owed alone it stays that; two different debts become the
 * full sync, which covers both. A sync that ran clears a debt it covers. A
 * change that ran no sync (a mode change with the gateway off, say) pays
 * nothing back. */
function gateOwe(run, failed, synced) {
  const owed = gate.owed || null;
  if (failed) {
    if (!owed || gateCovers(run, owed)) gate.owed = { kind: "sync", ...(run.id ? { id: run.id } : {}), ...(run.scope ? { scope: run.scope } : {}) };
    else if (!gateCovers(owed, run)) gate.owed = { kind: "sync" };
  } else if (synced && owed && gateCovers(run, owed)) gate.owed = null;
}

/* A service just added to the hub is in no harness yet: its own sync is
 * owed from now on ("Finish the sync" offers it after a cancel, or after a
 * preview that stops on a key with no value yet), and its preview opens. */
/* The strip's words for what is owed: a just-added service is not in
 * any harness yet; anything else is a sync that stopped part way. */
function gateOwedWords(owed) {
  if (owed && owed.added && owed.id) {
    const s = gateService(owed.id);
    return `${s ? s.title : owed.id} is not in your harnesses yet.`;
  }
  if (owed && owed.rules) return GATE_RULES_OWED;
  return "Some harness files did not update.";
}

const GATE_RULES_OWED = "A service's setting changed, so the harness allow rules are out of date.";

/* `swe mcp gateway set` changed a setting the harness allow rules follow
 * (G36): its reply names the gateway-only sync, which is owed from now on,
 * as after a change whose sync did not finish. A debt of its own (or the
 * same one again) reads as the allow rules; one merged into another debt
 * keeps that debt's words. The preview opens over the service sheet, as
 * its On switch's does, and never over another preview: the strip's
 * "Finish the sync" offers it then. */
function gateOweRules() {
  const had = gate.owed;
  gateOwe({ kind: "sync", scope: "gateway" }, true, false);
  if ((!had || had.rules) && gate.owed) gate.owed = { ...gate.owed, rules: true };
  if (gateOnPage() && !gate.plan) gateStartChange(gate.owed);
}

function gateOweAdded(id) {
  gateOwe({ kind: "sync", id }, true, false);
  // Its own sync keeps the words of a first sync, not of a retry.
  if (gate.owed && gate.owed.id === id) gate.owed = { ...gate.owed, added: true };
  // The debt is recorded either way. The preview opens only over this
  // view, and never over another preview or a sync still running: the
  // strip's "Finish the sync" offers it then.
  if (gateOnPage() && !gate.plan) gateStartChange({ kind: "sync", id, added: true });
}

async function gateStartChangeAgain(p) {
  const err = p.error;
  await gateStartChange(p.change);
  if (gate.plan && gate.plan.error == null) gate.plan.error = err;
  gatePaintPlan();
}

function gateClosePlan() {
  const dlg = document.getElementById("mcp-gate-plan");
  gate.plan = null;
  if (dlg && dlg.open) dlg.close();
  gateRepaint();
}

/* A harness's allow rules (G36) in a plan row. `rules` is null where the
 * harness has no rule format; `path` is the file that holds them,
 * `unwritable` that file when the sync could not write it, and `removed`
 * then names rules still in it. */
function gateRulesStuck(row) {
  const r = row.rules;
  return !!(r && r.unwritable && r.removed.length);
}

function gateRuleLines(row, done) {
  const r = row.rules;
  if (!r) return [];
  const lines = [];
  if (r.unwritable) {
    lines.push([done ? "Could not write its allow rules in" : "Cannot write its allow rules in", r.unwritable]);
    if (r.removed.length) lines.push([done ? "Still allowed without a prompt" : "Would still be allowed without a prompt", r.removed.join(", ")]);
    if (r.added.length) lines.push(["Add by hand", r.added.join(", ")]);
    return lines;
  }
  if (r.added.length) lines.push(["Adds allow rules", r.added.join(", ")]);
  if (r.removed.length) lines.push(["Removes allow rules", r.removed.join(", ")]);
  // The rules sit in another file than the entries for most harnesses.
  if (lines.length && r.path && r.path !== row.path) lines.unshift(["Allow rules in", r.path]);
  return lines;
}

/* Whether the sync changes a file of this harness: its config, or its
 * allow rules. */
function gateRowChanges(row) {
  const r = row.rules;
  return !!(row.changes || (r && !r.unwritable && (r.added.length || r.removed.length)));
}

/* Whether a row has something to say: a change, or a rule file to look at. */
function gateRowShown(row) {
  return gateRowChanges(row) || !!(row.rules && row.rules.unwritable);
}

/* One harness's line in a plan: what the sync does to its file. */
function gatePlanLines(row, done) {
  const lines = [];
  const entry = {
    added: "Gets the warp-gate entry", updated: "Its warp-gate entry moves to the new port",
    removed: "Loses the warp-gate entry", off: "Switched off for Warp-Gate: no entry",
    unsupported: "Takes local servers only: no entry", conflict: "Has its own server named warp-gate, which stays",
  }[row.entry];
  if (entry) lines.push([entry, row.services.length ? `reaches ${row.services.join(", ")}` : ""]);
  if (row.removed.length) lines.push(["Drops its own entries for", row.removed.join(", ")]);
  if (row.added.length) lines.push(["Adds", row.added.join(", ")]);
  // --force writes the hub's definition over the harness's own copy.
  if (row.updated.length) lines.push(["Writes from the hub", row.updated.join(", ")]);
  if (row.pruned.length) lines.push(["Removes", row.pruned.join(", ")]);
  if (row.skipped.length) lines.push(["Leaves as it is (changed in the harness)", row.skipped.join(", ")]);
  if (row.unsupported.length && row.entry !== "unsupported") lines.push(["Cannot take", row.unsupported.join(", ")]);
  return [...lines, ...gateRuleLines(row, done)];
}

function gatePlanRowHtml(row, done) {
  const mark = Fmt.mark(row.harness);
  const lines = gatePlanLines(row, done);
  const badge = gateRulesStuck(row) ? "Not updated" : gateRowChanges(row) ? "Updated" : "Unchanged";
  // The config file, unless only the allow rules change and they sit in
  // another file, which its own line names.
  const showFile = row.path && (row.changes || !row.rules || row.rules.path === row.path);
  return `<li class="mcp-plan-row"><div class="mcp-plan-head">${mcpGateMark(row.harness)}<span class="mcp-plan-name">${esc(mark.name)}</span>
      ${done ? `<span class="badge">${badge}</span>` : ""}</div>
    ${showFile ? `<div class="mcp-plan-line"><span class="caption">File</span><code class="mcp-plan-path">${esc(row.path)}</code></div>` : ""}
    ${lines.map(([what, which]) => `<div class="mcp-plan-line"><span class="caption">${esc(what)}</span>${
      which ? `<code class="mcp-plan-cmd">${esc(which)}</code>` : "<span></span>"}</div>`).join("")}</li>`;
}

/* The harness mark: its logo, and the word where the logo alone is unclear. */
function mcpGateMark(h) {
  const m = Fmt.mark(h);
  return `<span class="mcp-mark" title="${esc(m.name)}">${m.icon ? Fmt.logo(m.icon) : ""}${m.word ? `<span>${esc(m.word)}</span>` : ""}</span>`;
}

function gatePaintPlan() {
  const p = gate.plan;
  if (!p) return;
  const dlg = gateDialog("mcp-gate-plan", "mcp-gate-plan", "mcp-gate-plan-title");
  dlg.oncancel = (e) => { if (p.working === "apply") e.preventDefault(); };
  dlg.onclose = () => { if (gate.plan === p) gate.plan = null; dlg.replaceChildren(); gateRepaint(); };
  gateKeepFocus(dlg, () => {
    const d = gate.data;
    const plan = p.plan, result = p.result;
    let body = "";
    if (result) {
      const failed = result.failed || [];
      const rows = (result.harnesses || []).filter(gateRowShown);
      body = `<p class="mcp-sentence">${gateSvg(failed.length || result.error ? "plug" : "check")}<span>${
        failed.length || result.error ? "The change is made, but not every harness file updated." : "Done."}</span></p>
        ${result.sync ? "" : `<p class="caption">${esc(result.note || "No harness file changed.")}</p>`}
        ${result.error ? `<p class="error" role="alert">${esc(result.error)}</p>` : ""}
        ${failed.length ? `<p class="caption">Did not update: ${esc(failed.map((f) => Fmt.mark(f.harness).name).join(", "))}. The strip offers Finish the sync, which runs it again, or you can turn the change back.</p>` : ""}
        ${rows.length ? `<ul class="mcp-plan">${rows.map((r) => gatePlanRowHtml(r, true)).join("")}</ul>` : ""}`;
    } else if (p.working === "preview") {
      body = `<div role="status" aria-label="Loading">${Sk.bar("60%", 12)}<div style="height:8px"></div>${Sk.bar("85%", 12)}<div style="height:8px"></div>${Sk.bar("40%", 12)}</div>`;
    } else if (plan && p.copy.mode && plan.sync) {
      body = gateModeBody(p);
    } else if (plan) {
      const shown = plan.harnesses.filter(gateRowShown);
      const changing = shown.filter(gateRowChanges).length;
      const same = plan.harnesses.filter((r) => !gateRowShown(r)).map((r) => Fmt.mark(r.harness).name);
      body = `<p class="caption">${esc(p.copy.lead(d))}</p>
        ${plan.sync ? "" : `<p class="mcp-sentence">${gateSvg("check")}<span>${esc(plan.note || "No harness file changes.")}</span></p>`}
        ${plan.sync && !shown.length && !plan.error ? `<p class="mcp-sentence">${gateSvg("check")}<span>No harness file changes.</span></p>` : ""}
        ${changing ? `<div class="card-title">${changing === 1 ? "This file changes" : `These ${changing} files change`}</div>` : ""}
        ${shown.length ? `<ul class="mcp-plan">${shown.map((r) => gatePlanRowHtml(r, false)).join("")}</ul>` : ""}
        ${same.length ? `<p class="caption">No change in ${esc(same.join(", "))}.</p>` : ""}
        ${plan.sync ? gateCatchUpHtml(p) : ""}
        ${plan.error ? `<p class="error" role="alert">${esc(plan.error)}</p>` : ""}`;
    }
    if (p.error && !result) body += `<p class="error" role="alert">${esc(p.error)}</p>`;
    const busy = !!p.working;
    const go = result ? "" : `<button type="button" class="btn secondary mcp-sheet-button primary" id="gate-plan-go"${
      busy || !plan || plan.error ? " disabled" : ""}>${p.working === "apply" ? "Working…" : esc(p.copy.go)}</button>`;
    const title = p.copy.mode && !result ? gateModeTitle(plan, p.change.value === "single") : p.copy.title;
    dlg.innerHTML = `<div class="sheet-body"><div class="sheet-title" id="mcp-gate-plan-title">${esc(title)}</div>
      <div class="mcp-gate-scroll">${body}</div>
      <div class="sheet-actions mcp-sync-actions"><span class="mcp-spacer"></span>
        <button type="button" class="btn secondary mcp-sheet-button" id="gate-plan-cancel"${p.working === "apply" ? " disabled" : ""}>${result ? "Done" : "Cancel"}</button>${go}</div></div>`;
    const cancel = dlg.querySelector("#gate-plan-cancel");
    cancel.onclick = () => gateClosePlan();
    const goBtn = dlg.querySelector("#gate-plan-go");
    if (goBtn) goBtn.onclick = () => gateApplyChange();
    const box = dlg.querySelector("#gate-catchup");
    if (box) box.onchange = () => { p.catchUp = box.checked; };
  });
}

/* --------------------------------------------------- Connect harnesses */

function gateOpenConnect() {
  gate.connect = { busy: new Set(), errors: {}, notes: {} };
  gatePaintConnect();
}

/* One harness's right-hand side, by what the hub says it can be offered
 * (offers.connect_rows, from _mcp_gate.offers). */
function gateConnectRow(row, kind, st) {
  const mark = Fmt.mark(row.harness);
  const busy = st.busy.has(row.harness);
  const button = (verb, label, cls = "") => `<button type="button" class="btn secondary mcp-gate-connect-btn${cls}" data-gate-conn="${verb}"
    data-harness="${esc(row.harness)}"${busy ? " disabled" : ""}>${busy ? `<span class="spinner sm"></span>` : ""}<span>${label}</span></button>`;
  let side;
  switch (kind) {
    case "unsupported": side = `<span class="caption mcp-gate-reason">${esc((row.why_not || "Not supported")[0].toUpperCase() + (row.why_not || "Not supported").slice(1))}</span>`; break;
    case "blocked": side = `<span class="caption mcp-gate-reason">Needs warp-gate</span>`; break;
    case "connected": side = `<span class="mcp-gate-connected">${gateSvg("check")}<span>Connected</span></span>${button("disconnect", "Disconnect")}`; break;
    case "connect": side = button("connect", "Connect"); break;
    case "off": side = `<span class="caption mcp-gate-reason">Disconnected</span>${button("connect", "Connect")}`; break;
    default: side = `<span class="caption mcp-gate-reason">Would connect</span>${button("disconnect", "Disconnect")}`; break;
  }
  if (kind === "would" && row.off) side = `<span class="caption mcp-gate-reason">Disconnected</span>${button("connect", "Connect")}`;
  return `<li class="mcp-gate-conn-row${kind === "unsupported" ? " dim" : ""}"><span class="mcp-gate-conn-name">${mcpGateMark(row.harness)}<span>${esc(mark.name)}</span></span>
    <span class="mcp-gate-conn-side">${side}</span>
    ${st.errors[row.harness] ? `<p class="error mcp-gate-conn-error" role="alert">${esc(st.errors[row.harness])}</p>` : ""}
    ${st.notes[row.harness] ? `<p class="caption mcp-gate-conn-error">${esc(st.notes[row.harness])}</p>` : ""}</li>`;
}

function gatePaintConnect() {
  const st = gate.connect, d = gate.data;
  if (!st || !d) return;
  const dlg = gateDialog("mcp-gate-connect", "mcp-gate-connect-sheet", "mcp-gate-connect-title");
  dlg.onclose = () => { gate.connect = null; dlg.replaceChildren(); };
  gateKeepFocus(dlg, () => {
    const mode = d.settings.mode, single = mode === "single";
    const on = d.offers.switch_on;
    const can = d.offers.switch; // warp-gate is there to ask; with the gateway off the mode is saved alone
    const control = single
      ? `<p class="caption">Each connected harness holds one <code class="mono">warp-gate</code> entry.</p>
         <button type="button" class="btn secondary" id="gate-mode-back"${can ? "" : " disabled"}>Use one entry per service</button>`
      : `<p class="caption">${on ? "Each harness holds one entry per shared service today. With one entry per harness, a connected harness holds a single warp-gate entry."
        : "Warp-Gate is off. The mode is saved now; harness files change when Warp-Gate is turned on, and that switch shows the sync first."}</p>
         <button type="button" class="btn secondary primary" id="gate-mode-single"${can ? "" : " disabled"}>Use one entry per harness</button>`;
    const rows = d.connected.map((r) => gateConnectRow(r, d.offers.connect_rows[r.harness], st)).join("");
    dlg.innerHTML = `<div class="sheet-body"><div class="sheet-title" id="mcp-gate-connect-title">Connect harnesses</div>
      <div class="mcp-gate-scroll">
        <div class="field-row"><span class="caption">Endpoint</span><code class="mono mcp-gate-endpoint">${esc(d.settings.endpoint)}</code></div>
        ${d.hub_conflict ? `<p class="error">The hub has its own server named warp-gate, so no harness can be connected. Rename it first.</p>` : ""}
        <div class="mcp-gate-mode">${control}</div>
        <ul class="mcp-gate-conn">${rows || `<li class="caption">No harness reads MCP servers here.</li>`}</ul>
      </div>
      <div class="sheet-actions mcp-sync-actions"><span class="mcp-spacer"></span>
        <button type="button" class="btn secondary mcp-sheet-button primary" id="gate-conn-done">Done</button></div></div>`;
    dlg.querySelector("#gate-conn-done").onclick = () => dlg.close();
    const single1 = dlg.querySelector("#gate-mode-single");
    if (single1) single1.onclick = () => gateStartChange({ kind: "mode", value: "single" });
    const back = dlg.querySelector("#gate-mode-back");
    if (back) back.onclick = () => gateStartChange({ kind: "mode", value: "per_server" });
    for (const btn of dlg.querySelectorAll("[data-gate-conn]")) {
      btn.onclick = () => gateConnect(btn.dataset.harness, btn.dataset.gateConn === "connect");
    }
  });
}

async function gateConnect(harness, connect) {
  const st = gate.connect;
  if (!st || st.busy.has(harness)) return;
  st.busy.add(harness);
  delete st.errors[harness];
  delete st.notes[harness];
  gatePaintConnect();
  const { status, data } = await gatePost("gateway_connect", { harnesses: [harness], connect });
  st.busy.delete(harness);
  if (status === 401) { const dlg = document.getElementById("mcp-gate-connect"); if (dlg) dlg.close(); return renderGate(); }
  if (status !== 200 || !data) {
    st.errors[harness] = failText(status, data);
  } else {
    const bad = (data.failed || []).find((f) => f.harness === harness);
    if (bad) {
      st.errors[harness] = `${connect ? "Not connected" : "Not disconnected"}: ${bad.error}`;
    } else {
      // A definition the harness changed itself is kept, as sync does.
      const kept = (data.targets || []).flatMap((t) => t.skipped || []);
      if (kept.length) st.notes[harness] = `Left as it is, because the harness changed it: ${kept.join(", ")}.`;
      else if (!data.synced.length) st.notes[harness] = "Saved. No file changes until the gateway is on and uses one entry per harness.";
    }
  }
  await gateLoad();
}

/* ------------------------------------------------------------ a service */

async function gateOpenService(id) {
  const s = gateService(id);
  if (!s) return;
  gate.svc = { id, tools: { state: "idle", data: null, error: null }, query: "", open: new Set(),
    keyOpen: null, keyDraft: "", keyShow: false, keyBusy: false, keyError: null,
    exposeBusy: false, error: null, removing: false, removeBusy: false };
  gatePaintService();
  gateLoadTools(false);
}

async function gateLoadTools(refresh) {
  const st = gate.svc;
  if (!st) return;
  const id = st.id;
  st.tools = { state: "loading", data: st.tools.data, error: null };
  gatePaintService();
  const { status, data } = await gatePost("gateway_tools", { id, refresh });
  if (gate.svc !== st) return;
  if (status === 401) { gateCloseService(); return renderGate(); }
  if (status !== 200 || !data) st.tools = { state: "failed", data: st.tools.data, error: failText(status, data) };
  else st.tools = { state: "ready", data, error: data.failed ? data.error : null };
  gatePaintService();
}

function gateCloseService() {
  const dlg = document.getElementById("mcp-gate-service");
  gate.svc = null;
  if (dlg && dlg.open) dlg.close();
}

function gateLastCall(iso) {
  if (!iso) return "Never";
  const m = /^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d)/.exec(String(iso));
  if (!m) return String(iso);
  return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5]).toLocaleString("en-US",
    { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function gateFactsHtml(s) {
  const fact = (label, value) => `<div class="field-row"><span class="caption">${esc(label)}</span><span>${value}</span></div>`;
  const state = `${gateStateHtml(s.state)}${s.error ? `<span class="caption mcp-gate-fact-error">${esc(s.error)}</span>` : ""}`;
  const calls = s.calls ? `${s.calls}${s.call_errors ? ` · ${s.call_errors} failed` : ""}` : "None yet";
  return `<div class="fields">${fact("State", state)}
    ${fact("Tools", s.tools == null ? `<span class="caption">Not listed yet</span>` : `${s.tools}`)}
    ${fact("Calls", calls)}${fact("Last call", esc(gateLastCall(s.last_call)))}</div>`;
}

function gateKeysHtml(s, st) {
  if (!s.keys.length) return `<p class="caption">No key needed.</p>`;
  return `<div class="mcp-secret-rows">${s.keys.map((k) => {
    const editing = st.keyOpen === k.name;
    const verb = k.saved ? "Replace" : "Set";
    return `<div class="mcp-secret-row" data-gate-key="${esc(k.name)}">
      <code class="mcp-secret-name mono">${esc(k.name)}</code>
      ${editing
        ? `<input class="field mcp-secret-input" id="gate-key-input" type="${st.keyShow ? "text" : "password"}" autocomplete="new-password"
            spellcheck="false" placeholder="value" aria-label="Value for ${esc(k.name)}" value="${esc(st.keyDraft)}"${st.keyBusy ? " disabled" : ""}>
           <button type="button" class="icon-button mcp-secret-icon" id="gate-key-show" aria-label="${st.keyShow ? "Hide" : "Show"} the value" title="${st.keyShow ? "Hide" : "Show"} the value">${gateSvg("eye")}</button>
           <button type="button" class="btn secondary mcp-sheet-button" id="gate-key-cancel"${st.keyBusy ? " disabled" : ""}>Cancel</button>
           <button type="button" class="btn secondary mcp-sheet-button primary" id="gate-key-save"${st.keyBusy || !st.keyDraft.trim() ? " disabled" : ""}>${st.keyBusy ? "Saving…" : "Save"}</button>`
        : `<span class="mcp-gate-keystate ${k.saved ? "saved" : "missing"}">${k.saved ? "Saved" : "Missing"}</span><span class="mcp-spacer"></span>
           <button type="button" class="btn secondary mcp-sheet-button" data-gate-key-open="${esc(k.name)}">${verb}</button>`}</div>`;
  }).join("")}</div>${st.keyError ? `<p class="error" role="alert">${esc(st.keyError)}</p>` : ""}`;
}

function gateExposeHtml(s, st) {
  const listedTools = s.tools == null ? "its tools" : `${s.tools} ${s.tools === 1 ? "tool" : "tools"}`;
  const opts = [
    ["on_demand", "On demand", "Agents find its tools by searching, so a session starts with nothing extra."],
    ["listed", "Listed", `Its tools appear by name in every session. That adds ${listedTools} to each one.`],
  ];
  return `<div class="mcp-add-kinds mcp-gate-expose" role="radiogroup" aria-label="How agents see it">${opts.map(([id, title, line]) =>
    `<button type="button" class="mcp-add-kind-card${s.expose === id ? " selected" : ""}" role="radio" aria-checked="${s.expose === id}"
      data-gate-expose="${id}"${st.exposeBusy ? " disabled" : ""}><span class="mcp-add-kind-title">${title}</span><span class="caption">${esc(line)}</span></button>`).join("")}</div>`;
}

function gateToolsListHtml(s, st) {
  const t = st.tools;
  const data = t.data;
  const head = `<div class="mcp-gate-tools-head"><div class="card-title">Tools</div>
    <button type="button" class="btn secondary mcp-sheet-button" id="gate-tools-refresh"${t.state === "loading" ? " disabled" : ""}>${
      t.state === "loading" ? `<span class="spinner sm"></span>` : ""}<span>List again</span></button></div>`;
  let body;
  if (t.state === "loading" && !data) {
    body = `<div role="status" aria-label="Loading">${Sk.bar("70%", 12)}<div style="height:8px"></div>${Sk.bar("50%", 12)}</div>`;
  } else if (t.state === "failed" && !data) {
    body = `<p class="error" role="alert">${esc(t.error)}</p>`;
  } else if (!data || data.tools == null) {
    body = `<p class="caption">Not listed yet. warp-gate lists a service's tools the first time it starts.</p>${
      data && data.error ? `<p class="error" role="alert">${esc(data.error)}</p>` : ""}`;
  } else {
    const q = st.query.trim().toLowerCase();
    const shown = data.tools.filter((x) => !q || `${x.name} ${x.description}`.toLowerCase().includes(q));
    body = `<input class="field search mcp-gate-tool-search" id="gate-tool-search" type="search" placeholder="Search tools" aria-label="Search tools"
      value="${esc(st.query)}" autocomplete="off" spellcheck="false">
      <ul class="mcp-gate-tool-list">${shown.map((x) => {
        const open = st.open.has(x.name);
        return `<li class="mcp-gate-tool${open ? " open" : ""}"><button type="button" class="mcp-gate-tool-head" data-gate-tool="${esc(x.name)}" aria-expanded="${open}">
          <code class="mono mcp-gate-tool-name">${esc(x.name)}</code>
          <span class="mcp-gate-chip ${x.read_only ? "read" : "write"}">${x.read_only ? "Read only" : "Can write"}</span>
          ${gateSvg("down", "mcp-gate-chevron")}</button>
          ${open ? `<p class="caption mcp-gate-tool-desc">${esc(x.description || "No description.")}</p>` : ""}</li>`;
      }).join("") || `<li class="caption">No tool matches.</li>`}</ul>
      <p class="caption num">${shown.length} of ${data.tools.length}</p>
      ${data.stale ? `<p class="caption">This list is older than the service's definition. List again to refresh it.</p>` : ""}
      ${t.error ? `<p class="error" role="alert">${esc(t.error)}</p>` : ""}`;
  }
  return head + body;
}

function gatePaintService() {
  const st = gate.svc;
  if (!st) return;
  const s = gateService(st.id);
  const dlg = gateDialog("mcp-gate-service", "mcp-gate-service-sheet", "mcp-gate-service-title");
  if (!s) { gate.svc = null; if (dlg.open) dlg.close(); return; }
  dlg.onclose = () => { gate.svc = null; dlg.replaceChildren(); };
  dlg.oncancel = (e) => { if (st.removeBusy || st.keyBusy) e.preventDefault(); };
  gateKeepFocus(dlg, () => {
    const custom = s.source === "custom";
    const removeConfirm = st.removing ? `<div class="mcp-confirm mcp-remove-confirm" role="group" aria-label="Confirm remove">
      <p class="mcp-confirm-title">Remove ${esc(s.id)}?</p>
      <p class="caption">It goes from ${esc(s.places.map((p) => (p === "swe" ? "the SWE hub" : Fmt.mark(p).name)).join(", "))}.</p>
      ${st.error ? `<p class="error" role="alert">${esc(st.error)}</p>` : ""}
      <div class="sheet-actions"><button type="button" class="btn secondary mcp-sheet-button" id="gate-remove-cancel"${st.removeBusy ? " disabled" : ""}>Cancel</button>
        <button type="button" class="btn secondary mcp-sheet-button danger" id="gate-remove-go"${st.removeBusy ? " disabled" : ""}>${st.removeBusy ? "Removing…" : "Remove"}</button></div></div>` : "";
    dlg.innerHTML = `<div class="sheet-body">
      <div class="mcp-gate-sheet-top"><button type="button" class="btn secondary mcp-sheet-button" id="gate-back">${gateSvg("back")}<span>Services</span></button></div>
      <div class="mcp-gate-sheet-head">${gateLogo(s)}
        <div class="mcp-gate-main"><div class="sheet-title" id="mcp-gate-service-title"><span class="mcp-sheet-name">${esc(s.title)}</span></div>
          <div class="caption">${custom ? "Custom" : "Built in"} · <code class="mono">${esc(s.id)}</code></div></div>
        <label class="mcp-gate-power"><input type="checkbox" class="switch" role="switch" id="gate-svc-on" aria-label="${esc(s.title)} on"
          ${s.on ? "checked" : ""}${gate.plan ? " disabled" : ""}><span class="mcp-gate-power-name">On</span></label></div>
      ${s.description ? `<p class="caption">${esc(s.description)}</p>` : ""}
      <div class="mcp-gate-scroll">
        ${gateFactsHtml(s)}
        <hr class="mcp-rule"><div class="card-title">Keys</div>${gateKeysHtml(s, st)}
        <hr class="mcp-rule"><div class="card-title">How agents see it</div>${gateExposeHtml(s, st)}
        ${st.exposeError ? `<p class="error" role="alert">${esc(st.exposeError)}</p>` : ""}
        <hr class="mcp-rule">${gateToolsListHtml(s, st)}
      </div>
      ${removeConfirm}
      <div class="sheet-actions mcp-sync-actions">
        ${custom && !st.removing ? `<button type="button" class="btn secondary mcp-sheet-button mcp-remove" id="gate-remove">Remove…</button>` : ""}
        <span class="mcp-spacer"></span>
        <button type="button" class="btn secondary mcp-sheet-button primary" id="gate-svc-done">Done</button></div></div>`;
    gateBindService(dlg, s, st);
  });
}

function gateBindService(dlg, s, st) {
  const by = (id) => dlg.querySelector(id);
  by("#gate-back").onclick = () => gateCloseService();
  by("#gate-svc-done").onclick = () => gateCloseService();
  by("#gate-svc-on").onchange = (e) => {
    e.target.checked = s.on; // it shows the hub's real state until the change lands
    gateStartChange({ kind: "service", id: s.id, on: !s.on });
  };
  for (const btn of dlg.querySelectorAll("[data-gate-key-open]")) {
    btn.onclick = () => { st.keyOpen = btn.dataset.gateKeyOpen; st.keyDraft = ""; st.keyShow = false; st.keyError = null; gatePaintService(); const i = dlg.querySelector("#gate-key-input"); if (i) i.focus(); };
  }
  const input = by("#gate-key-input");
  if (input) {
    input.oninput = () => { st.keyDraft = input.value; const save = by("#gate-key-save"); if (save) save.disabled = !st.keyDraft.trim(); };
    input.onkeydown = (e) => { if (e.key === "Enter" && st.keyDraft.trim()) { e.preventDefault(); gateSaveKey(s, st); } };
  }
  const show = by("#gate-key-show");
  if (show) show.onclick = () => { st.keyShow = !st.keyShow; gatePaintService(); };
  const cancel = by("#gate-key-cancel");
  if (cancel) cancel.onclick = () => { st.keyOpen = null; st.keyDraft = ""; st.keyError = null; gatePaintService(); };
  const save = by("#gate-key-save");
  if (save) save.onclick = () => gateSaveKey(s, st);
  for (const btn of dlg.querySelectorAll("[data-gate-expose]")) {
    btn.onclick = () => gateSetExpose(s, st, btn.dataset.gateExpose);
  }
  const refresh = by("#gate-tools-refresh");
  if (refresh) refresh.onclick = () => gateLoadTools(true);
  const search = by("#gate-tool-search");
  if (search) search.oninput = () => { st.query = search.value; gatePaintService(); };
  for (const btn of dlg.querySelectorAll("[data-gate-tool]")) {
    btn.onclick = () => { const n = btn.dataset.gateTool; if (st.open.has(n)) st.open.delete(n); else st.open.add(n); gatePaintService(); };
  }
  const remove = by("#gate-remove");
  if (remove) remove.onclick = () => { st.removing = true; st.error = null; gatePaintService(); };
  const rc = by("#gate-remove-cancel");
  if (rc) rc.onclick = () => { st.removing = false; st.error = null; gatePaintService(); };
  const rg = by("#gate-remove-go");
  if (rg) rg.onclick = () => gateRemove(s, st);
}

/* Set or replace a key's value. The value goes to the hub and is cleared
 * from the sheet as it leaves; the page keeps only whether it is saved. */
async function gateSaveKey(s, st) {
  if (st.keyBusy || !st.keyDraft.trim()) return;
  const name = st.keyOpen;
  const value = st.keyDraft;
  st.keyBusy = true;
  st.keyError = null;
  st.keyDraft = "";
  st.keyShow = false;
  gatePaintService();
  const { status, data } = await gatePost("secret_set", { name, value });
  st.keyBusy = false;
  if (status === 401) { gateCloseService(); return renderGate(); }
  if (status !== 200 || !data) {
    st.keyError = failText(status, data);
    return gatePaintService();
  }
  st.keyOpen = null;
  await gateLoad();
  gatePaintService();
}

async function gateSetExpose(s, st, value) {
  if (st.exposeBusy || s.expose === value) return;
  const was = s.expose;
  st.exposeBusy = true;
  st.exposeError = null;
  s.expose = value; // shown at once; put back if the hub refuses
  gatePaintService();
  const { status, data } = await gatePost("gateway_set", { id: s.id, expose: value });
  st.exposeBusy = false;
  if (status === 401) { gateCloseService(); return renderGate(); }
  if (status !== 200 || !data) {
    const now = gateService(s.id);
    if (now) now.expose = was;
    st.exposeError = failText(status, data);
    return gatePaintService();
  }
  gateAdopt(data.gate);
  gateRepaint();
  if (data.sync) gateOweRules();
}

async function gateRemove(s, st) {
  if (st.removeBusy) return;
  st.removeBusy = true;
  st.error = null;
  gatePaintService();
  const { status, data } = await gatePost("remove", { server: s.id, from: s.places });
  st.removeBusy = false;
  if (status === 401) { gateCloseService(); return renderGate(); }
  if (status !== 200 || !data) {
    st.error = failText(status, data);
    return gatePaintService();
  }
  gateCloseService();
  gate.notice = data.failed && data.failed.length
    ? { text: `Removed ${s.id}, but ${data.failed.map((p) => (p === "swe" ? "the hub" : Fmt.mark(p).name)).join(", ")} could not be written.`, error: true }
    : { text: `Removed ${s.id}.` };
  await gateLoad();
  // The reply may land after the user went to another page or the other view.
  if (gateOnPage()) gatePaint();
}

/* ------------------------------------------------------- catalogue Add */

/* The one place a catalogue card is added. `swe mcp gateway add <id>`
 * pulls and builds a built-in service's code (warp-gate's G13), so it can
 * take a while: the card reads "Adding" until it finishes, and says why
 * when it fails. The hub offers it as can_add; without it the card reads
 * "Set up by hand". */
async function gateAddBuiltin(id) {
  const a = gate.adding.get(id);
  if (a && a.working) return;
  gate.adding.set(id, { working: true, error: null });
  gate.animate = false;
  gatePaintResults();
  const { status, data } = await gatePost("gateway_add", { id, verb: "add" });
  if (status === 401) { gate.adding.delete(id); return renderGate(); }
  if (status !== 200 || !data) {
    gate.adding.set(id, { working: false, error: failText(status, data) });
  } else {
    gate.adding.delete(id);
    gateAdopt(data.gate);
    const s = gateService(id);
    gate.notice = { text: `Added ${s ? s.title : id}. Sync it to hand it to your harnesses.` };
  }
  gate.animate = false;
  gateRepaint();
  if (status === 200 && data) gateOweAdded(id);
}

/* ------------------------------------------------------ Add custom service */

function gateOpenAdd() {
  gate.add = { name: "", kind: "command", line: "", keys: "", stateful: false, working: false, errors: {}, error: null };
  gatePaintAdd();
  const first = document.getElementById("gate-add-name");
  if (first) first.focus();
}

const gateKeyChips = (keys) => keys.map((k) => `<code class="mcp-key mono">${esc(k)}</code>`).join("");

function gateAddKeys(a) {
  return a.keys.split(/[\s,]+/).filter(Boolean);
}

/* The draft's problems by field, before anything is sent. */
function gateAddProblems(a) {
  const out = {};
  if (!GATE_NAME_RE.test(a.name.trim())) {
    out.name = a.name.trim() ? "A name is letters, digits, . _ @ - and starts with a letter or digit." : "Give the service a name.";
  } else if (a.name.trim() === "warp-gate") out.name = "warp-gate is the gateway's own entry.";
  const words = globalThis.mcpShared.commandWords(a.line);
  if (words == null) out.line = "A quote is not closed.";
  else if (!words.length) out.line = "Enter the command that starts the service.";
  const bad = gateAddKeys(a).filter((k) => !GATE_KEY_RE.test(k));
  if (bad.length) out.keys = `${bad[0]} is not a key name: letters, digits and underscores, such as MCP_NOTES_TOKEN.`;
  return out;
}

function gatePaintAdd() {
  const a = gate.add;
  if (!a) return;
  const dlg = gateDialog("mcp-gate-add", "mcp-gate-add-sheet", "mcp-gate-add-title");
  dlg.onclose = () => { gate.add = null; dlg.replaceChildren(); };
  dlg.oncancel = (e) => { if (a.working) e.preventDefault(); };
  gateKeepFocus(dlg, () => {
    const dis = a.working ? " disabled" : "";
    const err = (k) => (a.errors[k] ? `<span class="error mcp-gate-field-error" role="alert">${esc(a.errors[k])}</span>` : "");
    const words = globalThis.mcpShared.commandWords(a.line);
    const hint = words && words.length ? `command ${words[0]}${words.length > 1 ? ` · args ${words.slice(1).join(" ")}` : ""}` : "";
    const keys = gateAddKeys(a);
    dlg.innerHTML = `<form method="dialog" class="sheet-body" novalidate>
      <div class="sheet-title" id="mcp-gate-add-title">Add custom service</div>
      <div class="mcp-gate-scroll">
      <label class="mcp-add-field"><span class="caption">Display name</span>
        <input class="field" id="gate-add-name" placeholder="notes" autocomplete="off" spellcheck="false" value="${esc(a.name)}"${dis}>${err("name")}</label>
      <div class="mcp-add-field"><span class="caption">Runs as</span>
        <div class="tabs mcp-add-kind" role="tablist" aria-label="Runs as">
          <button type="button" class="tab selected" role="tab" aria-selected="true" data-gate-kind="command"${dis}>Command</button>
          <button type="button" class="tab" role="tab" aria-selected="false" aria-disabled="true" disabled title="Not supported yet: this sheet adds a service that runs as a command">URL</button>
          <span class="caption mcp-gate-kind-note">Not supported yet</span></div></div>
      <label class="mcp-add-field"><span class="caption">Command</span>
        <input class="field mono" id="gate-add-line" placeholder="node /srv/notes/index.js" autocomplete="off" spellcheck="false" value="${esc(a.line)}"${dis}>
        <span class="caption mono" id="gate-add-hint">${esc(hint)}</span>${err("line")}</label>
      <label class="mcp-add-field"><span class="caption">Keys it needs</span>
        <input class="field mono" id="gate-add-keys" placeholder="MCP_NOTES_TOKEN" autocomplete="off" spellcheck="false" value="${esc(a.keys)}"${dis}>
        <span class="caption">Names only, separated by commas. Set each value on the service's sheet afterwards.</span>
        <span class="mcp-gate-keychips" id="gate-add-chips">${gateKeyChips(keys)}</span>${err("keys")}</label>
      <label class="mcp-gate-check"><input type="checkbox" id="gate-add-stateful"${a.stateful ? " checked" : ""}${dis}>
        <span>Keeps state per session, so don't share it</span></label>
      ${a.error ? `<p class="error" role="alert">${esc(a.error)}</p>` : ""}
      </div>
      <div class="sheet-actions mcp-sync-actions"><span class="mcp-spacer"></span>
        <button type="button" class="btn secondary mcp-sheet-button" id="gate-add-cancel"${dis}>Cancel</button>
        <button type="submit" class="btn secondary mcp-sheet-button primary" id="gate-add-go"${dis}>${a.working ? "Adding…" : "Add"}</button></div>
    </form>`;
    const f = (id) => dlg.querySelector(id);
    f("#gate-add-name").oninput = (e) => { a.name = e.target.value; delete a.errors.name; };
    f("#gate-add-line").oninput = (e) => {
      a.line = e.target.value;
      delete a.errors.line;
      const w = globalThis.mcpShared.commandWords(a.line);
      f("#gate-add-hint").textContent = w && w.length ? `command ${w[0]}${w.length > 1 ? ` · args ${w.slice(1).join(" ")}` : ""}` : "";
    };
    // The chips follow the field in place: drawing the sheet again on blur
    // would swallow the click that caused it.
    f("#gate-add-keys").oninput = (e) => { a.keys = e.target.value; delete a.errors.keys; f("#gate-add-chips").innerHTML = gateKeyChips(gateAddKeys(a)); };
    f("#gate-add-stateful").onchange = (e) => { a.stateful = e.target.checked; };
    f("#gate-add-cancel").onclick = () => dlg.close();
    f("form").onsubmit = (e) => { e.preventDefault(); gateAddCustom(); };
  });
}

async function gateAddCustom() {
  const a = gate.add;
  if (!a || a.working) return;
  a.errors = gateAddProblems(a);
  a.error = null;
  if (Object.keys(a.errors).length) return gatePaintAdd();
  a.working = true;
  gatePaintAdd();
  const body = { name: a.name.trim(), command: globalThis.mcpShared.commandWords(a.line), keys: gateAddKeys(a), stateful: a.stateful };
  const { status, data } = await gatePost("gateway_add_custom", body);
  a.working = false;
  if (status === 401) { gate.add = null; const dlg = document.getElementById("mcp-gate-add"); if (dlg) dlg.close(); return renderGate(); }
  if (status !== 200 || !data) {
    const code = data && data.error && data.error.code;
    const text = failText(status, data);
    if (code === "bad_name" || code === "exists") a.errors.name = text;
    else if (code === "bad_command" || code === "add_refused") a.errors.line = text;
    else if (code === "bad_keys" || code === "bad_vars") a.errors.keys = text;
    else a.error = text;
    return gatePaintAdd();
  }
  const dlg = document.getElementById("mcp-gate-add");
  gate.add = null;
  if (dlg && dlg.open) dlg.close();
  gateAdopt(data.gate);
  gate.notice = data.shared
    ? { text: `Added ${data.name} and shared it. Sync it to hand it to your harnesses.` }
    : { text: data.share_error ? `Added ${data.name} to the hub, but it is not shared: ${data.share_error}` : `Added ${data.name} to the hub. It stays per harness: it keeps state per session.`,
        error: !!data.share_error };
  gate.animate = false;
  gateRepaint();
  // Shared or not, no harness has it yet.
  gateOweAdded(data.name);
}

globalThis.mcpGate = {
  view: gateView, logo: gateLogo, letter: gateLetter, switchHtml: gateSwitchHtml, bindSwitch: gateBindSwitch, render: gateRender,
  /* The Per harness view's warp-gate row: its switch is Connect. */
  openConnect() { gate.pendingConnect = true; gateSetView("gateway"); },
  /* The Per harness view wrote something: this view reads again next time. */
  invalidate() { gate.at = 0; },
};

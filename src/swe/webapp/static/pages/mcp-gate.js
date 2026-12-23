/* MCP servers, the Warp-Gate pane (G30, G43): the second pane of the page in
 * mcp.js, switched from the header. warp-gate fronts every shared service
 * behind one endpoint, so this pane is a strip (the switch, the endpoint, the
 * Mode button and one button per harness), the services in Local, Remote and
 * Own copies sections, a service sheet, a "How harnesses connect" sheet and an
 * Add custom service sheet; docs/specs/G38-mcp-two-panes.md and
 * docs/specs/G25-warp-gate-page.md have every region and state. It is a port
 * of the Mac's WarpGate rules (docs/ported-logic.md). Data: GET /v1/app/mcp?view=gateway. Writes:
 * POST /v1/app/mcp/gateway_* (docs/web-app/mcp.md); a change that rewrites
 * harness files is previewed first (gateway_preview) and applied with the
 * preview's fingerprint (gateway_apply). Secret values never reach this
 * file: a key is a name and whether it is saved.
 *
 * This file loads before mcp-harness.js and mcp.js, and the three share only
 * globalThis: `mcpGate` (this pane's entry points), `mcpHarness` and
 * `mcpShared` (what mcp.js lends).
 */
"use strict";

const GATE_VIEW_KEY = "swe.mcpView";
// A reading younger than this is shown as it is, as the Harnesses pane's.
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
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
  sliders: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
  chevron: '<path d="m6 9 6 6 6-6"/>',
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
  connect: null,    // the "How harnesses connect" sheet, open
  connecting: null, // the harness whose connect or disconnect runs
  harnessFailure: null, harnessNotice: null,
  unfolded: new Set(), // sections opened past ten rows: local, remote, own
  stale: new Map(), // the services of the last list read, by id
  plan: null,       // a change being previewed and applied
  add: null,        // the Add custom service sheet's draft
  adding: new Map(), // catalogue id -> {working, error}
  retrying: false,
  view: null,       // the view chosen since this page loaded (gateView)
};

/* ------------------------------------------------------------- the switch */

/* Which pane the page opens on: the last one used on this device, and
 * Harnesses the first time. Read when the page renders, never before first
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
  const views = [["harness", "Harnesses"], ["gateway", "Warp-Gate"]];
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
    if (!data.error) gate.stale = new Map([...(data.services || []), ...(data.not_through || [])].map((s) => [s.id, s]));
    gate.data = data;
    gate.at = Date.now();
    gate.failure = null;
    gate.animate = first || gate.animate;
  } else {
    gate.failure = { status, data };
  }
  gateRepaint();
  // The control pane names what runs behind the gateway.
  if (globalThis.mcpShared && currentRoute() === "mcp" && !gateOnPage()) globalThis.mcpShared.gateRead();
}

/* Takes a fresh reading handed back by a write. */
function gateAdopt(data) {
  if (!data) return;
  gate.seq++;
  gate.loading = false;
  // What a failed reread falls back to is the newest list, a write's too.
  if (!data.error) gate.stale = new Map([...(data.services || []), ...(data.not_through || [])].map((s) => [s.id, s]));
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
  // A write changes what the Harnesses pane last read.
  if (reply.status === 200 && action !== "gateway_preview" && action !== "gateway_tools" && globalThis.mcpShared) {
    globalThis.mcpShared.invalidate();
  }
  return reply;
};

/* ------------------------------------------------------------- the page */

function gateHeader() {
  return pageHeader("MCP servers",
    "One endpoint for every harness: the services behind it, and which harnesses are connected.",
    `${gateSwitchHtml("gateway")}
     <button class="icon-button${gate.loading ? " spinning" : ""}" id="page-refresh" aria-label="Refresh" title="Read the gateway again">${icon("rescan")}</button>`);
}

function gateSkeleton() {
  const row = (i) => `<div class="mcp-gate-item skeleton">${Sk.bar(28, 28, "", "border-radius:7px;flex:none")}
    <div class="mcp-gate-main">${Sk.bar(120 - (i % 3) * 14, 12)}${Sk.bar(180 - (i % 2) * 40, 10)}</div>${Sk.pill(56, 10)}</div>`;
  return `<div class="mcp-gate-strip card" role="status" aria-label="Loading">${Sk.bar(120, 20)}${Sk.bar(220, 14)}</div>
    <div class="mcp-gate-rows-list" role="status" aria-label="Reading the services">${Array.from({ length: 6 }, (_, i) => row(i)).join("")}</div>`;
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
  if (d.state !== "not_installed" && d.state !== "unreadable") {
    parts.push(gateToolsHtml(d));
    if (d.error) {
      parts.push(`<div class="card mcp-gate-read-error"><p class="error" role="alert">${esc(d.error)}</p>
        <button type="button" class="btn secondary" id="gate-error-retry">${gateSvg("retry")}<span>Retry</span></button></div>`);
    }
    parts.push(`<div id="gate-results">${gateResultsHtml(d)}</div>`);
  }
  gateShell(parts.join(""));
  gate.animate = false;
  gateBindPage();
}

/* --------------------------------------------------------- the strip */

/* The gateway writes one entry per harness. */
const gateIsSingle = (d) => !!(d.settings && d.settings.enabled && d.settings.mode === "single");

/* "2 connected", or what stands in for it before single mode. */
function gateSummary(d) {
  const rows = d.connected || [];
  if (!gateIsSingle(d)) {
    const would = rows.filter((r) => r.supported && !r.off).length;
    return would ? `${would} would connect` : "None would connect";
  }
  const n = rows.filter((r) => r.connected).length;
  return n ? `${n} connected` : "None connected";
}

/* A write is running: a change being applied, a connect, or a catalogue add.
 * The strip's buttons and the rows' switches wait for it. */
function gateWriting() {
  return !!(gate.plan && gate.plan.working === "apply") || !!gate.connecting
    || [...gate.adding.values()].some((a) => a.working);
}

/* WarpGateHarnessButton: one harness's button in the strip. `state` is
 * "through", "canConnect", "wouldConnect", "switchedOff" or "cannot";
 * `write` is "idle", "waiting", "inFlight" or "unavailable" (the last read
 * failed, so a click does nothing until it is read again). */
function gateHarnessButton(row, single, write) {
  const name = Fmt.mark(row.harness).name;
  const state = !row.supported ? "cannot" : !single ? (row.off ? "switchedOff" : "wouldConnect")
    : (row.connected ? "through" : "canConnect");
  const reason = gateWhy(row.why_not || "local servers only");
  const words = {
    through: "through Warp-Gate", canConnect: "not through Warp-Gate",
    wouldConnect: "would connect with one entry per harness", switchedOff: "switched off for Warp-Gate",
    cannot: `cannot connect: ${reason[0].toLowerCase()}${reason.slice(1)}`,
  }[state];
  const click = state === "through" ? false : state === "canConnect" ? true : null;
  const busy = write === "inFlight";
  const doing = click === false ? "disconnecting" : "connecting";
  let tip = `${name}: ${words}.`;
  if (busy) tip = `${name}: ${doing} …`;
  else if (click !== null && write === "waiting") tip += " Another change is running. Try again when it is done.";
  else if (click !== null && write === "unavailable") tip = `${name}: ${words}, as last read. Retry reading Warp-Gate to change it.`;
  else if (click !== null) tip += click ? " Click to connect." : " Click to disconnect.";
  return { harness: row.harness, name, state, click, tip, label: busy ? `${name}, ${doing}` : `${name}, ${words}` };
}

function gateHarnessesHtml(d) {
  const rows = d.connected || [];
  if (!rows.length) return "";
  const single = gateIsSingle(d), stale = !!(d.error || gate.failure), writing = gateWriting();
  const buttons = rows.map((row) => {
    const write = stale ? "unavailable" : gate.connecting === row.harness ? "inFlight" : writing ? "waiting" : "idle";
    const b = gateHarnessButton(row, single, write);
    const mark = b.state === "through" ? "green" : b.state === "wouldConnect" ? "grey" : null;
    const face = `${Fmt.logo(row.harness, "logo")}${write === "inFlight" ? `<span class="spinner sm"></span>`
      : mark ? `<img class="state-arrow mcp-gate-hmark" src="state-${mark}.svg" alt="">` : ""}`;
    const cls = `mcp-gate-harness ${b.state} ${write}`;
    return b.click !== null && !stale
      ? `<button type="button" class="${cls}" data-gate-hconn="${b.click ? "connect" : "disconnect"}" data-harness="${esc(row.harness)}"
          title="${esc(b.tip)}" aria-label="${esc(b.label)}"${write === "idle" ? "" : " disabled"}>${face}</button>`
      : `<span class="${cls}" role="img" tabindex="0" title="${esc(b.tip)}" aria-label="${esc(b.label)}">${face}</span>`;
  }).join("");
  return `<div class="mcp-gate-harnesses" role="group" aria-label="Harnesses and whether they go through Warp-Gate">
    <span class="caption">Harnesses</span>${buttons}</div>`;
}

/* The strip: the Warp-Gate switch, the endpoint and the Mode button, one
 * button per harness, then the line a state needs saying. */
function gateStripHtml(d) {
  const st = d.state;
  const s = d.settings || {};
  if (st === "not_installed" || st === "unreadable") {
    return `<div class="card mcp-gate-strip">
      <div class="mcp-gate-strip-top">${gateSwitchControl(d, false, true)}</div>
      ${st === "unreadable" ? `<p class="error" role="alert">${esc(d.error || "The hub file could not be read.")}</p>` : `<div class="mcp-gate-missing" role="group" aria-label="Warp-Gate is not installed">
        <p class="mcp-gate-missing-title">Warp-Gate is not installed</p>
        <p class="caption">It is its own package. Install it, then read this page again.</p>
        <div class="command-wrap"><pre class="command">${esc(d.install.command)}</pre>
          <button type="button" class="icon-button command-copy" id="gate-copy-install" aria-label="Copy the install command" title="Copy">${Fmt.copyIcon()}</button></div>
        <div><button type="button" class="btn secondary" id="gate-reread">${gateSvg("retry")}<span>Check again</span></button></div></div>`}</div>`;
  }
  const answering = st === "not_answering"
    ? `<span class="mcp-gate-answer" role="status"><img class="state-arrow" src="state-red.svg" alt="" aria-hidden="true">
        <span>Not answering on port ${esc(s.port)}</span>
        <button type="button" class="btn secondary mcp-gate-retry" id="gate-retry"${gate.retrying ? " disabled" : ""}>${
          gate.retrying ? `<span class="spinner sm"></span>` : gateSvg("retry")}<span>Retry</span></button></span>`
    : st === "off" ? `<p class="caption mcp-gate-off">Off. Each shared server runs as its own entry in every harness.</p>` : "";
  return `<div class="card mcp-gate-strip">
    <div class="mcp-gate-strip-top">
      ${gateSwitchControl(d, d.offers.switch_on, false)}
      <code class="mcp-gate-endpoint" aria-label="Endpoint ${esc(s.endpoint)}" title="The one URL every connected harness is given">${esc(s.endpoint)}</code>
      <span class="mcp-gate-spacer"></span>
      <span class="caption num mcp-gate-summary">${esc(gateSummary(d))}</span>
      <button type="button" class="btn secondary" id="gate-connect-open" title="Choose one entry per service or one entry per harness"${
        d.offers.mode_control ? "" : " disabled"}>${gateSvg("sliders")}<span>Mode</span></button>
    </div>${gateHarnessesHtml(d)}${answering}
    ${gate.harnessNotice ? `<p class="caption mcp-gate-hnotice" role="status">${esc(gate.harnessNotice)}</p>` : ""}
    ${gate.harnessFailure ? `<p class="error mcp-gate-error" role="alert">${esc(gate.harnessFailure)}</p>` : ""}
    ${gate.owed ? `<p class="mcp-gate-owed" role="status"><img class="state-arrow" src="state-yellow.svg" alt="" aria-hidden="true"><span>${esc(gateOwedWords(gate.owed))}</span>
      <button type="button" class="btn secondary mcp-gate-retry" id="gate-finish"${gate.plan ? " disabled" : ""}>Finish the sync</button></p>` : ""}</div>`;
}

function gateSwitchControl(d, on, disabled) {
  return `<label class="mcp-gate-power"><input type="checkbox" class="switch" role="switch" id="gate-power" aria-label="Warp-Gate"
    ${on ? "checked" : ""}${disabled || gate.plan || gateWriting() ? " disabled" : ""}><span class="mcp-gate-power-name">Warp-Gate</span></label>`;
}

/* -------------------------------------------------- tools and sections */

function gateToolsHtml(d) {
  return `<div class="mcp-gate-tools">
    <input class="field search" id="gate-search" type="search" placeholder="Search services" aria-label="Search services"
      value="${esc(gate.query)}" autocomplete="off" spellcheck="false">
    <button type="button" class="btn secondary" id="gate-add-custom" aria-label="Add custom service, beta"
      title="Add a server of your own to the hub">${gateSvg("plus")}<span>Add custom service</span><span class="badge mcp-gate-beta">Beta</span></button>
  </div>
  <div class="tabs table mcp-gate-tabs" role="tablist" aria-label="Category">${d.categories.map((c) =>
    `<button type="button" class="tab${gate.category === c.id ? " selected" : ""}" role="tab"
      aria-selected="${gate.category === c.id}" data-gate-cat="${esc(c.id)}">${esc(c.label)}</button>`).join("")}</div>`;
}

const gateCategoryLabel = (d, id) => ((d.categories || []).find((c) => c.id === id) || { label: id }).label;

function gateByTitle(rows) {
  return rows.slice().sort((a, b) => {
    const [x, y] = [String(a.title).toLowerCase(), String(b.title).toLowerCase()];
    if (x !== y) return x < y ? -1 : 1;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
}

/* WarpGateBoard.make: the services that are on (whatever warp-gate says about
 * gating them now), the hub ones that are off and could go behind the gate,
 * the catalogue, and the ones that stay as each harness's own copy, under one
 * search and category. */
function gateBoard(d, category = gate.category, query = gate.query) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  const matches = (fields, cat) => {
    if (category !== "all" && cat !== category) return false;
    const text = [...fields, gateCategoryLabel(d, cat)].join(" ").toLowerCase();
    return words.every((w) => text.includes(w));
  };
  const all = [...d.services, ...d.not_through];
  const shown = all.filter((s) => matches([s.title, s.id, s.description || ""], s.category));
  const off = shown.filter((s) => !s.on);
  return {
    on: gateByTitle(shown.filter((s) => s.on)),
    available: gateByTitle(off.filter((s) => s.gateable !== false)),
    catalogue: gateByTitle(d.catalogue.filter((c) => matches([c.title, c.id, c.developer || ""], c.category))),
    perHarness: gateByTitle(off.filter((s) => s.gateable === false)),
    total: all.length + d.catalogue.length,
  };
}

/* The pane's Local, Remote and Own copies (WarpGateSections): in each of the
 * first two the services that are on come first, then the hub's off ones,
 * then catalogue entries not added yet. */
function gateSections(board) {
  const local = [], remote = [];
  for (const s of [...board.on, ...board.available]) (s.remote ? remote : local).push({ service: s });
  for (const c of board.catalogue) (c.kind === "hosted" ? remote : local).push({ entry: c });
  return { local, remote, ownCopies: board.perHarness };
}

// WarpGateSections.foldAfter.
const GATE_FOLD = 10;
/* The rows a section shows and how many its fold hides. Nothing folds under
 * a filter, so a search never hides its own matches. */
function gateFold(rows, open, filtering) {
  if (open || filtering || rows.length <= GATE_FOLD) return { shown: rows, hidden: 0 };
  return { shown: rows.slice(0, GATE_FOLD), hidden: rows.length - GATE_FOLD };
}

const gateFiltering = () => gate.category !== "all" || !!gate.query.trim();

function gateResultsHtml(d) {
  const board = gateBoard(d);
  const shown = board.on.length + board.available.length + board.catalogue.length + board.perHarness.length;
  if (!shown) {
    return gateFiltering() && board.total
      ? `<div class="card mcp-gate-empty"><p class="empty">No services match</p><button type="button" class="btn secondary" id="gate-clear">Clear</button></div>`
      : `<div class="card mcp-gate-empty"><p class="empty">No services in the hub or the catalogue yet.</p></div>`;
  }
  const sections = gateSections(board);
  // With the switch off nothing runs through the gate: what would be there.
  const dim = !d.offers.catalogue_enabled;
  const invite = !board.on.length && !gateFiltering() && !dim
    ? `<p class="mcp-gate-invite">No services are on yet. Turn one on from the lists below.</p>` : "";
  const machine = d.machine || "the hub";
  return `${invite}<div class="mcp-gate-sides${dim ? " greyed" : ""}"${dim ? " inert" : ""}>${
    gateSectionHtml(d, "local", "Local", `Started on ${machine}`, sections.local)}${
    gateSectionHtml(d, "remote", "Remote", "Reached at a URL", sections.remote)}</div>${
    gateOwnHtml(sections.ownCopies)}<p class="caption mcp-gate-footer num" role="status">${shown} of ${board.total}</p>`;
}

function gateSectionHead(title, count, note) {
  return `<h2 class="mcp-gate-title">${esc(title)} <span class="caption num">${count}</span><span class="caption mcp-gate-note">${esc(note)}</span></h2>`;
}

function gateFoldButton(key, open, hidden, total) {
  if (hidden) return `<button type="button" class="link mcp-gate-fold" data-gate-fold="${key}">Show ${hidden} more</button>`;
  return open && !gateFiltering() && total > GATE_FOLD ? `<button type="button" class="link mcp-gate-fold" data-gate-fold="${key}">Show fewer</button>` : "";
}

/* One section: its title, then ruled rows, folding after ten. */
function gateSectionHtml(d, key, title, note, rows) {
  if (!rows.length) return "";
  const open = gate.unfolded.has(key);
  const { shown, hidden } = gateFold(rows, open, gateFiltering());
  return `<section class="mcp-gate-section" data-gate-section="${key}">${gateSectionHead(title, rows.length, note)}
    <div class="mcp-gate-rows-list${gate.animate ? " fresh" : ""}">${shown.map((r, i) =>
      (r.service ? gateServiceRow(r.service, i) : gateCatalogueRow(r.entry, key, i, d))).join("")}</div>
    ${gateFoldButton(key, open, hidden, rows.length)}</section>`;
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

/* A service in the hub as a ruled row: the button opens its sheet, the state
 * and the On switch sit beside it. */
function gateServiceRow(s, i) {
  const bad = s.state === "error";
  const session = s.runs === "per_session"
    ? `<span class="badge" title="${esc(`warp-gate starts one copy of ${s.title} for each session that calls it`)}">One per session</span>` : "";
  return `<div class="mcp-gate-item${bad ? " bad" : ""}" style="--i:${Math.min(i, 12)}">
    <button type="button" class="mcp-gate-open" data-gate-svc="${esc(s.id)}" title="${esc(s.error || s.description || "Opens the service")}">${gateLogo(s)}
      <span class="mcp-gate-main"><span class="mcp-gate-name-line"><span class="mcp-gate-name">${esc(s.title)}</span>${session}</span>
        <span class="caption mcp-gate-line">${gateCardLine(s)}</span></span></button>
    ${gateStateHtml(s.state)}
    <span class="mcp-gate-on" title="${esc(s.on ? `On: ${s.title} runs behind Warp-Gate` : `Off: ${s.title} is not behind Warp-Gate`)}"><input type="checkbox"
      class="switch" role="switch" data-gate-on="${esc(s.id)}" aria-label="${esc(`${s.title} through Warp-Gate`)}"${s.on ? " checked" : ""}${
      gateWriting() || gate.plan ? " disabled" : ""}></span></div>`;
}

/* A catalogue entry not in the hub yet: an Install icon button under Local,
 * a Connect one under Remote, or why it cannot be added. */
function gateCatalogueRow(c, side, i, d) {
  const a = gate.adding.get(c.id) || {};
  const can = c.addable && d.can_add;
  const word = side === "local" ? "Install" : "Connect";
  const waits = !a.working && gateWriting();
  const help = waits ? "Another change is running. Try again when it is done."
    : side === "local" ? `Install ${c.title}: pull and build it, then put it behind Warp-Gate`
      : `Connect ${c.title} and put it behind Warp-Gate`;
  let action;
  if (a.working) action = `<span class="mcp-gate-adding" role="status"><span class="spinner sm"></span><span>Adding</span></span>`;
  else if (can) action = `<button type="button" class="icon-button mcp-gate-add" data-gate-add="${esc(c.id)}"${waits || !d.offers.catalogue_enabled ? " disabled" : ""}
      title="${esc(help)}" aria-label="${esc(`${word} ${c.title}`)}">${gateSvg(side === "local" ? "download" : "plug")}</button>`;
  else action = `<span class="caption mcp-gate-reason">${esc(gateWhy(c.addable ? "manual" : c.why_not || "manual"))}</span>`;
  return `<div class="mcp-gate-item catalogue" style="--i:${Math.min(i, 12)}">${gateLogo(c)}
    <span class="mcp-gate-main"><span class="mcp-gate-name">${esc(c.title)}</span>
      <span class="caption mcp-gate-line">${esc(gateCategoryLabel(d, c.category))}</span></span>${action}
    ${a.error ? `<p class="error mcp-gate-row-error" role="alert">${esc(`${c.title} could not be added. ${gateCap(a.error)}`)}</p>` : ""}</div>`;
}

/* Servers that cannot go behind the gate, each with its reason; a row opens
 * the server's sheet. */
function gateOwnHtml(services) {
  if (!services.length) return "";
  const open = gate.unfolded.has("own");
  const { shown, hidden } = gateFold(services, open, gateFiltering());
  return `<section class="mcp-gate-section" data-gate-section="own">${gateSectionHead("Own copies", services.length, "Not behind the gate")}
    <div class="mcp-gate-rows-list${gate.animate ? " fresh" : ""}">${shown.map((s) => {
      const title = s.title === s.id ? `<code class="mono">${esc(s.id)}</code>` : `<span class="mcp-gate-name">${esc(s.title)}</span>`;
      return `<button type="button" class="mcp-gate-own" data-gate-own="${esc(s.id)}" aria-label="${esc(`${s.title}, ${gateWhy(s.why_not)}`)}"
        title="${esc(`Open ${s.title}`)}">${title}<span class="caption">${esc(gateWhy(s.why_not))}</span><span class="mcp-gate-spacer"></span>${
        gateSvg("chevron")}</button>`;
    }).join("")}</div>${gateFoldButton("own", open, hidden, services.length)}</section>`;
}

function gateBindPage() {
  const d = gate.data;
  const by = (id) => document.getElementById(id);
  const close = by("gate-notice-close");
  if (close) close.onclick = () => { gate.notice = null; gatePaint(); };
  const power = by("gate-power");
  if (power) {
    power.onchange = () => {
      // The switch shows what is true until the change is applied.
      power.checked = d.offers.switch_on;
      gateStartChange({ kind: d.offers.switch_on ? "uninstall" : "install" });
    };
  }
  const copy = by("gate-copy-install");
  if (copy) Fmt.copyTick(copy, d.install.command);
  const reread = by("gate-reread");
  if (reread) reread.onclick = () => gateLoad();
  const finish = by("gate-finish");
  if (finish) finish.onclick = () => gateStartChange(gate.owed || { kind: "sync" });
  const retry = by("gate-retry");
  if (retry) retry.onclick = () => { gate.retrying = true; gatePaint(); gateLoad(); };
  const errorRetry = by("gate-error-retry");
  if (errorRetry) errorRetry.onclick = () => gateLoad();
  const open = by("gate-connect-open");
  if (open) open.onclick = () => gateOpenConnect();
  for (const btn of document.querySelectorAll("[data-gate-hconn]")) {
    btn.onclick = () => gateConnect(btn.dataset.harness, btn.dataset.gateHconn === "connect");
  }
  const addCustom = by("gate-add-custom");
  if (addCustom) addCustom.onclick = () => gateOpenAdd();
  const search = by("gate-search");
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
  for (const row of document.querySelectorAll("[data-gate-svc]")) row.onclick = () => gateOpenService(row.dataset.gateSvc);
  for (const box of document.querySelectorAll("[data-gate-on]")) {
    box.onchange = () => {
      const s = gateService(box.dataset.gateOn);
      if (!s) return;
      box.checked = s.on; // it shows the hub's real state until the change lands
      gateStartChange({ kind: "service", id: s.id, on: !s.on });
    };
  }
  for (const btn of document.querySelectorAll("[data-gate-add]")) btn.onclick = () => gateAddBuiltin(btn.dataset.gateAdd);
  for (const row of document.querySelectorAll("[data-gate-own]")) row.onclick = () => gateOpenOwn(row.dataset.gateOwn);
  for (const btn of document.querySelectorAll("[data-gate-fold]")) {
    btn.onclick = () => {
      const key = btn.dataset.gateFold;
      if (gate.unfolded.has(key)) gate.unfolded.delete(key); else gate.unfolded.add(key);
      gatePaintResults();
    };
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

/* An Own copies row: the server's sheet over this pane, or, when the page's
 * list is not read yet, the Harnesses pane, which opens it once it is. */
function gateOpenOwn(name) {
  if (globalThis.mcpShared.openServer(name)) return;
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

/* ------------------------------------------------ How harnesses connect */

function gateOpenConnect() {
  gate.connect = {};
  gatePaintConnect();
}

/* The one control that switches between one entry per service and one entry
 * per harness (WarpGateConnectBody.modeWords). The harnesses themselves are
 * the buttons in the strip. */
function gateModeWords(mode, enabled) {
  if (mode === "single") {
    return enabled ? ["One entry per harness today", "Switching back to an entry per shared service shows what changes first."]
      : ["Warp-Gate is off", "Turn Warp-Gate on and these harnesses connect on the sync that follows."];
  }
  return enabled ? ["One entry per shared server today", "Each harness holds an entry for every shared server. Switching shows what changes first."]
    : ["One entry per shared server is the setting", "Warp-Gate is off, so switching changes only the setting. Harness files change when you turn Warp-Gate on, after its preview."];
}

function gatePaintConnect() {
  const st = gate.connect, d = gate.data;
  if (!st || !d || !d.settings) return;
  const dlg = gateDialog("mcp-gate-connect", "mcp-gate-connect-sheet", "mcp-gate-connect-title");
  dlg.onclose = () => { gate.connect = null; dlg.replaceChildren(); };
  gateKeepFocus(dlg, () => {
    const single = d.settings.mode === "single";
    const enabled = !!d.settings.enabled;
    const can = d.offers.mode_control && !gateWriting();
    const [title, note] = gateModeWords(d.settings.mode, enabled);
    const explain = single && enabled
      ? "A connected harness holds one entry named warp-gate at this address and reaches every service through it. Connect or disconnect each harness with its button in the strip."
      : "A connected harness would hold one entry named warp-gate at this address.";
    dlg.innerHTML = `<div class="sheet-body"><div class="sheet-title" id="mcp-gate-connect-title">How harnesses connect</div>
      <div class="mcp-gate-scroll">
        <code class="mono mcp-gate-endpoint" aria-label="Endpoint ${esc(d.settings.endpoint)}">${esc(d.settings.endpoint)}</code>
        <p class="caption">${explain}</p>
        ${d.hub_conflict ? `<p class="error">The hub has its own server named warp-gate, so no harness can be connected. Rename it first.</p>` : ""}
        <div class="mcp-gate-mode"><div><div class="mcp-gate-mode-title">${title}</div><p class="caption">${note}</p></div>
          ${single ? `<button type="button" class="btn secondary" id="gate-mode-back"${can ? "" : " disabled"}>Use one entry per service</button>`
      : `<button type="button" class="btn secondary primary" id="gate-mode-single"${can ? "" : " disabled"}>Use one entry per harness</button>`}</div>
      </div>
      <div class="sheet-actions mcp-sync-actions"><span class="mcp-spacer"></span>
        <button type="button" class="btn secondary mcp-sheet-button primary" id="gate-conn-done">Done</button></div></div>`;
    dlg.querySelector("#gate-conn-done").onclick = () => dlg.close();
    const single1 = dlg.querySelector("#gate-mode-single");
    if (single1) single1.onclick = () => gateStartChange({ kind: "mode", value: "single" });
    const back = dlg.querySelector("#gate-mode-back");
    if (back) back.onclick = () => gateStartChange({ kind: "mode", value: "per_server" });
  });
}

/* A harness button's click: connect it to the one entry, or take the entry
 * away. Only in `single` mode, which is the only time a button clicks. */
async function gateConnect(harness, connect) {
  if (gateWriting()) return;
  gate.connecting = harness;
  gate.harnessFailure = null;
  gate.harnessNotice = null;
  gatePaint();
  const { status, data } = await gatePost("gateway_connect", { harnesses: [harness], connect });
  gate.connecting = null;
  if (status === 401) return renderGate();
  const name = Fmt.mark(harness).name;
  if (status !== 200 || !data) {
    gate.harnessFailure = `${name}: ${failText(status, data)}`;
  } else {
    const bad = (data.failed || []).find((f) => f.harness === harness);
    if (bad) {
      gate.harnessFailure = `${name}: ${connect ? "Not connected" : "Not disconnected"}: ${bad.error}`;
    } else {
      // A definition the harness changed itself is kept, as sync does.
      const kept = (data.targets || []).flatMap((t) => t.skipped || []);
      if (kept.length) gate.harnessNotice = `Left as it is, because the harness changed it: ${kept.join(", ")}.`;
      else if (!data.synced.length) gate.harnessNotice = "Saved. No file changes until the gateway is on and uses one entry per harness.";
    }
  }
  if (gateOnPage()) gatePaint();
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
  // The whole pane: the strip's buttons and the switches wait for the add.
  if (gateOnPage()) gatePaint();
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
  /* The Harnesses pane wrote something: this pane reads again next time. */
  invalidate() { gate.at = 0; },
  /* For the control pane: the last read, a later read's failure, and the
   * services of the last list read. */
  read: () => ({ data: gate.data, failure: gate.failure, stale: gate.stale }),
  /* A read unless one is out or a fresh one is in. */
  ensure() {
    if (gate.loading || (gate.data && Date.now() - gate.at < GATE_MAX_AGE_MS)) return;
    gateLoad();
  },
  reload: () => gateLoad(),
  show: () => gateSetView("gateway"),
  /* Catalogue entries not in the hub yet: what this pane can install. */
  catalogueCount: () => ((gate.data && gate.data.catalogue) || []).length,
};

/* MCP servers, the control pane (G43): the first of the page's two panes,
 * which servers each harness is given. A port of the Mac app's
 * McpHarnessBoard (SWECore/Mcp), McpHarnessesView and McpAddToHarnessSheet;
 * docs/specs/G38-mcp-two-panes.md has every region and state, and
 * docs/ported-logic.md says the rules are written twice. The logic is plain
 * functions (hb*) with no DOM, so tests/test_webapp_mcp.py runs each one under
 * node; the paint and bind half follows it.
 *
 * Data: the page's own list (mcp.js, GET /v1/app/mcp) and the gateway's
 * (mcp-gate.js, GET /v1/app/mcp?view=gateway). A row's switch and the Add
 * servers sheet's Add are POST /v1/app/mcp/toggle: swe mcp enable or disable
 * <server> --for=<harness>, one harness and one server.
 *
 * This file loads after mcp-gate.js and before mcp.js; the three share only
 * globalThis: `mcpGate` (the gateway's), `mcpShared` (what mcp.js lends) and
 * `mcpHarness` (this pane's entry points).
 */
"use strict";

const HB_KEY = "swe.mcpControlHarness";
// McpHarnessesPaneView.foldLimit: a list shows this many rows before it folds.
const HB_FOLD = 20;
const HB_SINGLE_LOCK = "Every connected harness reaches it until warp-gate filters by harness.";
const HB_LOCAL_ONLY = "Takes local servers only";
const HB_UNREAD = "Warp-Gate could not be read";
const HB_READING = "Reading Warp-Gate";
const HB_CATEGORIES = ["dev", "productivity", "research", "social", "search", "other"];
const HB_CATEGORY_TITLES = { dev: "Dev", productivity: "Productivity", research: "Research", social: "Social",
  search: "Search", other: "Other" };
const HB_TAGS = {
  differs: ["Differs from the hub", "This harness holds another definition than the other harnesses do. Open the server to see which."],
  notInHub: ["Not in the hub yet", "Found in a harness only. The next swe mcp sync adopts it into the hub."],
};

/* ------------------------------------------------------------- the gateway */

/* McpGatewayFacts: what the pane needs to know about Warp-Gate. `phase` is
 * loading, failed, notInstalled, off, notAnswering or on; `list` says where
 * the read of the service list stands (reading, read, failed); `services`
 * is a Map by hub id and `connected` a Set, since an id may be called
 * "constructor". The table in the Mac's McpGatewayFacts says what each
 * case means for a server with no `given_to`; the tests have a row for each. */
function hbFacts(o = {}) {
  return { phase: "notInstalled", endpoint: null, single: false, services: new Map(), connected: new Set(),
    list: "read", ...o };
}

/* The page's gateway data (`gate.data`, mcp-gate.js) as facts. `failure` is
 * a read that failed, the first or a later one: what an earlier read said is
 * then no longer current, as on the Mac, which drops its status. `stale` is
 * the services of the last list that was read, kept through a failed one for
 * titles, logos and for which servers the gateway may run. */
function hbFactsFrom(d, failure, stale) {
  if (failure || (d && d.state === "unreadable")) {
    return hbFacts({ phase: "failed", services: stale || new Map(), list: "failed" });
  }
  if (!d) return hbFacts({ phase: "loading", list: "reading" });
  const services = new Map();
  for (const s of [...(d.services || []), ...(d.not_through || [])]) {
    if (s && typeof s.id === "string" && !services.has(s.id)) services.set(s.id, s);
  }
  const phase = { not_installed: "notInstalled", off: "off", not_answering: "notAnswering", on: "on" }[d.state] || "failed";
  const settings = d.settings || {};
  const failed = !!d.error;
  return hbFacts({
    phase, endpoint: settings.endpoint || null, single: !!settings.enabled && settings.mode === "single",
    services: failed && stale ? stale : services,
    connected: new Set((d.connected || []).filter((c) => c.connected && c.supported).map((c) => c.harness)),
    list: failed ? "failed" : "read",
  });
}

/* The gateway is switched on, answering or not. */
const hbActive = (f) => f.phase === "on" || f.phase === "notAnswering";

/* Whether what the gateway says about who reaches what is in: the status,
 * and in `single` mode the service list too. In `per_server` mode every
 * harness holds its own entries, so the list places nothing. */
function hbPlacement(f) {
  switch (f.phase) {
    case "loading": return "reading";
    case "failed": return "failed";
    case "notInstalled": case "off": return "read";
    default: return f.single ? f.list : "read";
  }
}

const hbGiven = (s) => Array.isArray(s.given_to);

/* The pane and the sheet show loading: the gateway's answer is still out
 * and some server has no `given_to` to place it by. */
const hbWaits = (f, servers) => hbPlacement(f) === "reading" && servers.some((s) => !hbGiven(s));

const hbOnCount = (f) => [...f.services.values()].filter((s) => s.on).length;

/* The hub server `name` runs behind the gateway, which is on, by a list
 * that is current. */
const hbServes = (f, name) => hbActive(f) && f.list === "read" && !!(f.services.get(name) && f.services.get(name).on === true);

/* The server may run behind the gateway, by what is known without a current
 * read: the last list read, or the list's own entries (swe's `/mcp/<name>`). */
const hbMarkedShared = (f, s) => !!(f.services.get(s.name) && f.services.get(s.name).on === true) || s.gate_url === true;

/* Whether where `s` stands with `harness` is still unknown, and why: the
 * read is out ("reading"), or it failed ("failed"). Null when it is known. */
function hbUnsettled(f, s, harness) {
  if (hbGiven(s)) return null;
  if (s.harnesses.includes(harness)) return null;
  switch (hbPlacement(f)) {
    case "reading": return "reading";
    case "failed": return hbMarkedShared(f, s) ? "failed" : null;
    default: return null;
  }
}

/* The one line above the rail: "Warp-Gate", its state and service count,
 * the endpoint. McpGatewayLine.of. */
function hbLine(f) {
  // No count until the list is in, and none from a list that failed.
  const services = f.list === "read" ? (hbOnCount(f) === 1 ? "1 service" : `${hbOnCount(f)} services`)
    : f.list === "reading" ? null : "services could not be read";
  const joined = (state) => (services ? `${state} · ${services}` : state);
  const line = (arrow, state, endpoint = null) => ({ arrow, title: "Warp-Gate", state, endpoint,
    accessibility: `Warp-Gate${state ? `, ${state}` : ""}` });
  switch (f.phase) {
    case "loading": return line("grey", null);
    case "failed": return line("grey", "Status unknown");
    case "notInstalled": return { arrow: "grey", title: "Warp-Gate is not installed", state: null, endpoint: null,
      accessibility: "Warp-Gate is not installed" };
    case "off": return line("grey", "Off");
    case "notAnswering": return line("yellow", joined("Not answering"), f.endpoint);
    default: return line(f.list === "failed" ? "yellow" : "green", joined("On"), f.endpoint);
  }
}

/* ------------------------------------------------------------ the servers */

const hbIsHub = (p) => p === "swe" || p === "quiver";

/* McpServer.isRemote(from:): whether the definition `source` holds is at a
 * URL. The hub answers to "swe" and "quiver". */
function hbRemoteFrom(s, source) {
  if (!s.remote_in) return s.transport === "http" || s.transport === "sse";
  return hbIsHub(source) ? s.remote_in.some(hbIsHub) : s.remote_in.includes(source);
}

/* McpServer.localOnly: a harness whose config launches commands only
 * (Claude Desktop). The page data says it (`caps`, from swe's takes_remote). */
const hbLocalOnly = (caps, harness) => !!(caps && caps[harness] && caps[harness].remote === false);

/* McpServer.groups: definitions grouped by who agrees. */
function hbGroups(s) {
  if (s.variants) return s.variants;
  return s.conflict ? s.harnesses.map((h) => [h]) : [s.harnesses];
}
const hbGroupOf = (s, h) => hbGroups(s).findIndex((g) => g.includes(h));

/* McpServer.canBeOn: it is on already, or swe has something to write there.
 * A URL server has no place in a harness that only launches commands, and a
 * server outside the hub can only come back where a copy was kept. */
function hbCanBeOn(s, harness, caps) {
  if (s.harnesses.includes(harness)) return true;
  if (hbLocalOnly(caps, harness) && hbRemoteFrom(s, "swe")) return false;
  return !!s.in_hub || (s.disabled_in || []).includes(harness);
}

/* Before G39: a connected harness reaches a shared server through the one
 * entry, and nothing filters it. */
const hbReachesAlone = (s, harness, f) => f.single && hbServes(f, s.name) && f.connected.has(harness);

/* Where `s` stands with `harness`: "given", "turnedOff" or "notGiven". With
 * `given_to` (G39) that list decides; without it a server is given when the
 * harness holds an entry, and in `single` mode every connected harness
 * reaches a shared server the off list does not name. */
function hbState(s, harness, f) {
  const off = (s.disabled_in || []).includes(harness);
  if (hbGiven(s)) {
    // `given_to` is what the harness reaches now, an off-list mark or not:
    // behind a gateway that cannot filter by harness it still reaches a
    // server it is turned off for.
    if (s.given_to.includes(harness)) return "given";
    return off ? "turnedOff" : "notGiven";
  }
  // Before G39 nothing filters by harness: a connected harness reaches a
  // shared server through its one entry whatever its off list says.
  if (hbReachesAlone(s, harness, f)) return "given";
  // An entry the harness holds is given even under an old off mark (put
  // back by hand): `disable` takes it out again.
  if (s.harnesses.includes(harness)) return "given";
  return off ? "turnedOff" : "notGiven";
}

/* The list says `harness` holds swe's `/mcp/<name>` entry for the server.
 * `gate_url` is the first holder's definition, and the list files the
 * gateway's URL in the same group as the hub's own definition, so a harness
 * agrees with the first holder and holds a URL. */
function hbHoldsGatewayUrl(s, harness) {
  if (!s.harnesses.includes(harness) || s.gate_url !== true || !s.harnesses.length) return false;
  if (hbGroupOf(s, harness) !== hbGroupOf(s, s.harnesses[0])) return false;
  return s.remote_in ? s.remote_in.includes(harness) : true;
}

/* How `s` reaches `harness`, or would, were it given:
 * {kind: "gateway", tools} | {kind: "ownLocal"} | {kind: "ownRemote"}. */
function hbRoute(s, harness, f, caps) {
  const svc = f.services.get(s.name);
  const tools = hbServes(f, s.name) && svc && svc.tools != null ? svc.tools : null;
  // The harness holds the gateway's own entry: it goes through the gate
  // whether or not the gateway has answered yet. The tool count comes only
  // from a current list.
  if (f.phase !== "notInstalled" && f.phase !== "off" && hbHoldsGatewayUrl(s, harness)) return { kind: "gateway", tools };
  if (hbServes(f, s.name)) {
    let through;
    if (f.single) through = f.connected.has(harness);
    else if (hbLocalOnly(caps, harness)) through = false;
    else if (s.harnesses.includes(harness) && s.remote_in) through = s.remote_in.includes(harness); // a command it kept in place of the URL is its own copy
    else through = true;
    if (through) return { kind: "gateway", tools };
  }
  const remote = s.harnesses.includes(harness) ? hbRemoteFrom(s, harness) : hbRemoteFrom(s, "swe");
  return { kind: remote ? "ownRemote" : "ownLocal" };
}

function hbRouteDetail(route) {
  if (route.kind === "gateway") {
    return route.tools == null ? "Through Warp-Gate" : `Through Warp-Gate · ${route.tools === 1 ? "1 tool" : `${route.tools} tools`}`;
  }
  return route.kind === "ownRemote" ? "Own copy · remote" : "Own copy · local";
}

/* The definition most harnesses agree on: the largest group, the first on a
 * tie (definition A, as the server sheet letters them). */
function hbReferenceGroup(s) {
  const groups = hbGroups(s);
  let best = 0;
  for (let i = 1; i < groups.length; i++) if (groups[i].length > groups[best].length) best = i;
  return best;
}

/* The warning tag: another definition than the rest hold, or a server the
 * hub does not have yet. "differs", "notInHub" or null. */
function hbTag(s, harness) {
  if (!s.harnesses.includes(harness)) return null;
  if (!s.in_hub) return "notInHub";
  if (hbGroups(s).length > 1) {
    const group = hbGroupOf(s, harness);
    if (group >= 0 && group !== hbReferenceGroup(s)) return "differs";
  }
  return null;
}

function hbReason(unsettled) {
  return unsettled === "failed" ? HB_UNREAD : unsettled === "reading" ? HB_READING : null;
}

/* Why a row's switch is locked, null when it can be flipped. */
function hbLock(s, harness, state, f, caps) {
  if (state === "given") {
    // Reached through the one `warp-gate` entry, which does not leave it out
    // for this harness: turning it off would change nothing. Before G39
    // nothing filters by harness; with `given_to`, a harness still on the
    // list and on its off list is behind an entry that cannot filter. A copy
    // the harness holds itself, off list or not, switches off as usual.
    if (!hbReachesAlone(s, harness, f)) return null;
    return !hbGiven(s) || (s.disabled_in || []).includes(harness) ? HB_SINGLE_LOCK : null;
  }
  if (state === "turnedOff") {
    // Sync would skip the entry the switch asks for. The list does not say
    // what the kept copy is, so this goes by the hub's.
    if (!hbCanBeOn(s, harness, caps)) return HB_LOCAL_ONLY;
    return hbReason(hbUnsettled(f, s, harness));
  }
  return null;
}

/* The category a server files under in the Add servers sheet: the hub's own
 * type, else the one warp-gate gives the service (the hub entry usually
 * carries none), else Other. */
function hbCategory(s, f) {
  const type = typeof s.type === "string" ? s.type.toLowerCase() : "";
  if (HB_CATEGORIES.includes(type)) return type;
  const svc = f.services.get(s.name);
  const raw = svc && typeof svc.category === "string" ? svc.category.toLowerCase() : "";
  return HB_CATEGORIES.includes(raw) ? raw : "other";
}

/* The title the hub gives a server, its id when it gives none. */
function hbTitle(s, f) {
  const svc = f.services.get(s.name);
  return (svc && svc.title) || s.name;
}

const hbIcon = (s, f) => { const svc = f.services.get(s.name); return (svc && svc.icon) || s.icon || null; };

function hbByTitle(rows) {
  return rows.slice().sort((a, b) => {
    const [x, y] = [a.title.toLowerCase(), b.title.toLowerCase()];
    if (x !== y) return x < y ? -1 : 1;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
}

/* Why Add is disabled for a hub server this harness does not hold. */
function hbUnavailable(s, harness, f, caps) {
  if (!hbCanBeOn(s, harness, caps)) return HB_LOCAL_ONLY;
  // A shared server this harness may already reach through its `warp-gate`
  // entry, while the gateway has not said: not offered.
  return hbReason(hbUnsettled(f, s, harness));
}

/* One harness's side of the page: `servers` is the list without the
 * gateway's own entry. */
function hbMake(servers, harness, env) {
  const { facts: f, caps } = env;
  const given = [], off = [], candidates = [];
  for (const s of servers) {
    const state = hbState(s, harness, f);
    const title = hbTitle(s, f);
    if (state !== "notGiven") {
      const route = hbRoute(s, harness, f, caps);
      const row = {
        id: s.name, server: s, title, icon: hbIcon(s, f), state, route,
        tag: state === "given" ? hbTag(s, harness) : null,
        lock: hbLock(s, harness, state, f, caps), isOn: state === "given",
        // A server turned off does not reach the harness, so it says only
        // where the hub's definition runs.
        detail: state === "turnedOff" ? (hbRemoteFrom(s, "swe") ? "Remote" : "Local") : hbRouteDetail(route),
      };
      (state === "given" ? given : off).push(row);
    }
    if (state !== "given" && s.in_hub) {
      const category = hbCategory(s, f);
      candidates.push({
        id: s.name, server: s, title, icon: hbIcon(s, f), category, wasTurnedOff: state === "turnedOff",
        onGate: hbServes(f, s.name), unavailable: hbUnavailable(s, harness, f, caps),
        detail: `${state === "turnedOff" ? "Turned off · " : ""}${HB_CATEGORY_TITLES[category]} · ${hbRemoteFrom(s, "swe") ? "Remote" : "Local"}`,
      });
    }
  }
  const board = {
    harness, given: hbByTitle(given), turnedOff: hbByTitle(off), candidates: hbByTitle(candidates),
    takesLocalOnly: hbLocalOnly(caps, harness),
    // Said above the list when the gateway could not be read and some
    // server's place therefore rests on a guess.
    gatewayNote: hbPlacement(f) === "failed" && servers.some((s) => !hbGiven(s))
      ? `Warp-Gate could not be read, so servers it runs for ${Fmt.mark(harness).name} may be missing here.` : null,
  };
  board.summary = board.turnedOff.length ? `${board.given.length} on · ${board.turnedOff.length} turned off` : `${board.given.length} on`;
  return board;
}

/* The footer's sentence; the same action sits beside it. */
function hbFooter(board, name) {
  if (!board.given.length && !board.turnedOff.length && !board.candidates.length) return "The hub holds no servers yet.";
  const n = board.candidates.length;
  return n === 0 ? `Every server in the hub is in ${name}.` : n === 1 ? `1 more server is not in ${name}.` : `${n} more servers are not in ${name}.`;
}

/* `ids` in `order`'s order; ids it does not name keep their own order after
 * them. */
function hbOrdered(ids, order) {
  const rank = new Map();
  order.forEach((id, i) => { if (!rank.has(id)) rank.set(id, i); });
  return ids.map((id, offset) => ({ id, offset })).sort((a, b) => {
    const [x, y] = [rank.get(a.id), rank.get(b.id)];
    if (x != null && y != null) return x - y;
    if (x != null) return -1;
    if (y != null) return 1;
    return a.offset - b.offset;
  }).map((e) => e.id);
}

/* The rail: every harness in the given order, then any the order does not
 * name in swe's own. */
function hbRail(harnesses, servers, order, env) {
  return hbOrdered(harnesses, order).map((harness) => {
    const states = servers.map((s) => hbState(s, harness, env.facts));
    return { harness, given: states.filter((x) => x === "given").length, turnedOff: states.filter((x) => x === "turnedOff").length };
  });
}

/* The Add servers sheet's rows for a search and a category (McpAddList.make):
 * the services running on the gate first, then the rest of the hub. */
function hbAddList(candidates, category, query) {
  const words = String(query || "").toLowerCase().split(/\s+/).filter(Boolean);
  const kept = candidates.filter((c) => {
    if (category && category !== "all" && c.category !== category) return false;
    const text = `${c.title} ${c.id} ${HB_CATEGORY_TITLES[c.category]}`.toLowerCase();
    return words.every((w) => text.includes(w));
  });
  return { running: kept.filter((c) => c.onGate), hub: kept.filter((c) => !c.onGate), total: candidates.length,
    shown: kept.length, isEmpty: kept.length === 0, nothingLeft: candidates.length === 0 };
}

/* ---------------------------------------------------------------- paint */

const hb = {
  selected: null, turnedOffOpen: false, foldGiven: false, foldOff: false, busy: new Set(), error: null,
  // What the last paint drew, "harness:server:state", so a row that is new
  // fades in and the others stay put; and whether the harness changed.
  seen: new Set(), fresh: true,
  // The Add servers sheet's state while it is open: { query, category, busy, errors }.
  add: null, menuOpen: false,
};

const HB_SVG = {
  chevron: '<path d="m9 6 6 6-6 6"/>',
  down: '<path d="m6 9 6 6 6-6"/>',
  up: '<path d="m6 15 6-6 6 6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  warn: '<path d="M12 4 2.5 20h19z"/><path d="M12 10v4.5M12 17.5v.01"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
};
const hbSvg = (name, cls = "") =>
  `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${HB_SVG[name]}</svg>`;

const hbShared = () => globalThis.mcpShared;
const hbName = (h) => Fmt.mark(h).name;

function hbStored() {
  try { return localStorage.getItem(HB_KEY) || ""; } catch { return ""; }
}

function hbRemember(h) {
  hb.selected = h;
  try { localStorage.setItem(HB_KEY, h); } catch { /* private window */ }
}

/* The gateway's facts as they stand now: the Warp-Gate pane's last read,
 * and the failure of a later one. */
function hbCurrentFacts() {
  if (!globalThis.mcpGate) return hbFacts();
  const read = mcpGate.read();
  return hbFactsFrom(read.data, read.failure, read.stale);
}

/* What the pane draws from now: the list without the gateway's own entry,
 * the gateway's facts, and the rail. */
function hbNow() {
  const shared = hbShared();
  const d = shared.data();
  const f = hbCurrentFacts();
  const servers = d.servers.filter((s) => !s.gate_entry);
  const env = { facts: f, caps: d.caps || {} };
  const waiting = hbWaits(f, servers);
  const rail = waiting ? [] : hbRail(d.harnesses, servers, d.harness_order || [], env);
  const selected = rail.some((r) => r.harness === hb.selected) ? hb.selected
    : rail.some((r) => r.harness === hbStored()) ? hbStored() : rail.length ? rail[0].harness : null;
  return { d, f, servers, env, waiting, rail, selected, board: selected ? hbMake(servers, selected, env) : null };
}

/* The service's logo or first letter, as the Warp-Gate pane draws it. */
const hbLogo = (item, cls) => (globalThis.mcpGate ? mcpGate.logo(item, cls)
  : `<span class="mcp-gate-logo glyph ${cls}" aria-hidden="true">${esc((item.title || item.id || "?")[0])}</span>`);

function hbLineHtml(f, loading) {
  const line = hbLine(f);
  const face = loading ? Sk.bar(160, 12)
    : `<img class="state-arrow" src="state-${line.arrow}.svg" alt="" aria-hidden="true"><span class="mcp-hb-line-title">${esc(line.title)}</span>${
      line.state ? `<span class="caption mcp-hb-line-state">${esc(line.state)}</span>` : ""}`;
  return `<button type="button" class="mcp-hb-line" id="hb-gateway" aria-label="${esc(loading ? "Warp-Gate, reading" : line.accessibility)}"
    title="Open the Warp-Gate view">${face}<span class="mcp-hb-spacer"></span>${
    line.endpoint && !loading ? `<code class="mcp-hb-line-endpoint">${esc(line.endpoint)}</code>` : ""}${hbSvg("chevron", "mcp-hb-chevron")}</button>`;
}

function hbRailHtml(rail, selected) {
  return `<nav class="card mcp-hb-rail" aria-label="Harnesses">${rail.map((r) => {
    const name = hbName(r.harness), on = r.harness === selected;
    return `<button type="button" class="mcp-hb-rail-row${on ? " selected" : ""}" data-hb-harness="${esc(r.harness)}"${on ? ' aria-current="true"' : ""}
      aria-label="${esc(`${name}, ${r.given} given`)}">${Fmt.logo(r.harness, "logo")}<span class="mcp-hb-rail-name">${esc(name)}</span>
      <span class="mcp-hb-count num" aria-hidden="true">${r.given}</span></button>`;
  }).join("")}</nav>`;
}

/* On a phone the rail is a menu above the list: one button showing the
 * harness on show, and the others under it. */
function hbMenuHtml(rail, selected) {
  const cur = rail.find((r) => r.harness === selected) || rail[0];
  const item = (r) => `${Fmt.logo(r.harness, "logo")}<span class="mcp-hb-rail-name">${esc(hbName(r.harness))}</span><span class="mcp-hb-count num">${r.given}</span>`;
  return `<div class="mcp-hb-menu${hb.menuOpen ? " open" : ""}">
    <button type="button" class="mcp-hb-menu-button" id="hb-menu" aria-haspopup="listbox" aria-expanded="${hb.menuOpen}"
      aria-label="${esc(`Harness: ${hbName(cur.harness)}, ${cur.given} given`)}">${item(cur)}${hbSvg("down", "mcp-hb-menu-chevron")}</button>
    <ul class="mcp-hb-menu-list" role="listbox" aria-label="Harnesses"${hb.menuOpen ? "" : " hidden"}>${rail.map((r) =>
      `<li role="option" aria-selected="${r.harness === selected}"><button type="button" class="mcp-hb-menu-option${r.harness === selected ? " selected" : ""}"
        data-hb-harness="${esc(r.harness)}" aria-label="${esc(`${hbName(r.harness)}, ${r.given} given`)}">${item(r)}</button></li>`).join("")}</ul></div>`;
}

function hbHealthHtml(s) {
  if (s.health == null) return "";
  if (s.health === "ok") return `<img class="state-arrow" src="state-green.svg" alt="Healthy" title="Healthy">`;
  if (s.health === "error") return `<img class="state-arrow" src="state-red.svg" alt="Failing" title="${esc(s.detail || "The probe is failing.")}">`;
  return `<img class="state-arrow" src="state-grey.svg" alt="Not probed" title="Not probed">`;
}

function hbRowHtml(row, harness, enter) {
  const s = row.server, name = hbName(harness), busy = hb.busy.has(row.id);
  const warn = s.secrets_missing && s.secrets_missing.length
    ? `<span class="mcp-warn" title="${esc(`Needs a value for ${s.secrets_missing.join(", ")}`)}">${hbSvg("warn")}</span>` : "";
  const tag = row.tag ? `<span class="mcp-hb-tag" title="${esc(HB_TAGS[row.tag][1])}">${hbSvg("warn")}<span>${esc(HB_TAGS[row.tag][0])}</span></span>` : "";
  const tip = row.lock || (row.isOn
    ? `Given to ${name}. Turn it off to take it out of its config; swe keeps the copy.`
    : `Turned off for ${name}. Turn it on to give it back.`);
  const label = [row.title, row.detail, row.tag ? HB_TAGS[row.tag][0] : null].filter(Boolean).join(", ");
  const control = busy ? `<span class="spinner sm" role="status" aria-label="Working"></span>`
    : `<input type="checkbox" class="switch" role="switch" data-hb-switch="${esc(row.id)}" aria-label="${esc(`${row.title} for ${name}`)}"${
      row.isOn ? " checked" : ""}${row.lock ? " disabled" : ""}>`;
  return `<div class="mcp-hb-row${enter ? " enter" : ""}" data-hb-row="${esc(row.id)}">
    <button type="button" class="mcp-hb-open" data-hb-open="${esc(row.id)}" aria-label="${esc(label)}" title="Opens the server">${
      hbLogo({ icon: row.icon, title: row.title }, "mcp-hb-logo")}
      <span class="mcp-hb-main"><span class="mcp-hb-title-line"><span class="mcp-hb-title">${esc(row.title)}</span>${hbHealthHtml(s)}${warn}${tag}</span>
        <span class="caption mcp-hb-sub">${esc(row.detail)}</span></span></button>
    <span class="mcp-hb-switch" title="${esc(tip)}">${control}</span></div>`;
}

/* A list of rows in a card, folding past HB_FOLD under a Show more row. */
function hbListHtml(rows, harness, key, open, entering) {
  const shown = open || rows.length <= HB_FOLD ? rows : rows.slice(0, HB_FOLD);
  const hidden = Math.max(0, rows.length - HB_FOLD);
  return `<div class="card mcp-hb-list" data-hb-list="${key}">${shown.map((r) =>
    hbRowHtml(r, harness, entering.has(`${harness}:${r.id}:${r.state}`))).join("")}${
    hidden ? `<button type="button" class="mcp-expand mcp-hb-expand" data-hb-fold="${key}" title="${esc(open ? `Show only the first ${HB_FOLD}` : "Show every server")}">${
      hbSvg(open ? "up" : "down")}<span>${open ? "Show less" : hidden === 1 ? "Show 1 more" : `Show ${hidden} more`}</span></button>` : ""}</div>`;
}

function hbDetailHtml(board, now) {
  const harness = board.harness, name = hbName(harness);
  // Rows not drawn by the last paint fade in; all of them after a change of harness.
  const entering = new Set();
  for (const r of [...board.given, ...board.turnedOff]) {
    const key = `${harness}:${r.id}:${r.state}`;
    if (hb.fresh || !hb.seen.has(key)) entering.add(key);
  }
  const header = `<div class="mcp-hb-head">${Fmt.logo(harness, "logo mcp-hb-head-logo")}
    <div class="mcp-hb-head-text"><h2 class="mcp-hb-name">${esc(name)}${board.takesLocalOnly
      ? ` <span class="badge" title="${esc(`${name} takes servers it launches with a command. A server at a URL cannot go in its config.`)}">${HB_LOCAL_ONLY}</span>` : ""}</h2>
      <p class="caption mcp-hb-summary">${esc(board.summary)}</p></div>
    <button type="button" class="btn primary mcp-hb-add" data-hb-add>${hbSvg("plus")}<span>Add servers</span></button></div>`;
  const note = board.gatewayNote ? `<p class="mcp-hb-note">${hbSvg("warn")}<span>${esc(board.gatewayNote)}</span></p>` : "";
  const given = board.given.length ? hbListHtml(board.given, harness, "given", hb.foldGiven, entering)
    : `<div class="card mcp-hb-empty"><p class="empty">${esc(`No servers are given to ${name} yet.`)}</p>
        <button type="button" class="btn secondary" data-hb-add>Add servers</button></div>`;
  const off = board.turnedOff.length ? `<div class="mcp-hb-off">
    <button type="button" class="mcp-hb-off-toggle" id="hb-off" aria-expanded="${hb.turnedOffOpen}">${hbSvg("chevron", "mcp-hb-off-chevron")}<span>${
      esc(`Turned off, copy kept · ${board.turnedOff.length}`)}</span></button>
    <div class="mcp-hb-fold${hb.turnedOffOpen ? " open" : ""}"><div class="mcp-hb-fold-inner">${
      hbListHtml(board.turnedOff, harness, "off", hb.foldOff, entering)}</div></div></div>` : "";
  const error = hb.error ? `<p class="error mcp-hb-error" role="alert">${esc(hb.error)}</p>` : "";
  const footer = `<p class="caption mcp-hb-footer">${esc(hbFooter(board, name))}${
    board.candidates.length ? ` <button type="button" class="link" data-hb-add>Add servers</button>` : ""}</p>`;
  hb.seen = new Set([...board.given, ...board.turnedOff].map((r) => `${harness}:${r.id}:${r.state}`));
  hb.fresh = false;
  return `${header}${note}${given}${off}${error}${footer}`;
}

/* The pane's loading shape: the rail's rows and a list of server rows. */
function hbSkeleton() {
  const row = (i) => `<div class="mcp-hb-row skeleton">${Sk.bar(28, 28, "", "border-radius:7px;flex:none")}
    <span class="mcp-hb-main">${Sk.bar(130 - (i % 3) * 22, 13)}${Sk.bar(160 - (i % 2) * 40, 10)}</span>${Sk.bar(36, 20, "", "border-radius:10px;flex:none")}</div>`;
  const rail = Array.from({ length: 6 }, () => `<div class="mcp-hb-rail-row skeleton">${Sk.bar(16, 16, "", "border-radius:4px;flex:none")}${
    Sk.bar(96, 11)}<span class="mcp-hb-spacer"></span>${Sk.bar(14, 10)}</div>`).join("");
  return `<div class="mcp-hb-body" role="status" aria-label="Reading the configs"><div class="card mcp-hb-rail">${rail}</div>
    <div class="mcp-hb-detail"><div class="card mcp-hb-list">${Array.from({ length: 6 }, (_, i) => row(i)).join("")}</div></div></div>`;
}

/* The whole pane: the gateway line, then the rail (a menu on a phone) and
 * the selected harness. Needs the page's list. */
function hbPaneHtml() {
  const now = hbNow();
  const line = hbLineHtml(now.f, now.waiting);
  if (now.waiting) return `<div class="mcp-hb">${line}${hbSkeleton()}</div>`;
  if (!now.rail.length) {
    return `<div class="mcp-hb">${line}<div class="card"><p class="empty mcp-label">swe reads no harness configs on this machine yet.</p></div></div>`;
  }
  hb.selected = now.selected;
  return `<div class="mcp-hb">${line}<div class="mcp-hb-body">${hbRailHtml(now.rail, now.selected)}${hbMenuHtml(now.rail, now.selected)}
    <section class="mcp-hb-detail" id="hb-detail" aria-label="${esc(hbName(now.selected))}">${hbDetailHtml(now.board, now)}</section></div></div>`;
}

/* ----------------------------------------------------------------- bind */

function hbRepaintDetail() {
  const box = document.getElementById("hb-detail");
  const shared = hbShared();
  if (!box || !shared.data()) return;
  const now = hbNow();
  if (!now.board) return;
  box.innerHTML = hbDetailHtml(now.board, now);
  box.setAttribute("aria-label", hbName(now.selected));
  hbBindDetail();
  // The counts in the rail move with a switch.
  for (const r of now.rail) {
    const count = document.querySelectorAll(`[data-hb-harness="${CSS.escape(r.harness)}"] .mcp-hb-count`);
    for (const el of count) el.textContent = String(r.given);
  }
}

function hbSelect(harness) {
  if (harness === hb.selected) { hb.menuOpen = false; hbSyncMenu(); return; }
  hbRemember(harness);
  hb.turnedOffOpen = false;
  hb.foldGiven = false;
  hb.foldOff = false;
  hb.error = null;
  hb.fresh = true;
  hb.menuOpen = false;
  for (const el of document.querySelectorAll("[data-hb-harness]")) {
    const on = el.dataset.hbHarness === harness;
    el.classList.toggle("selected", on);
    if (el.classList.contains("mcp-hb-rail-row")) { if (on) el.setAttribute("aria-current", "true"); else el.removeAttribute("aria-current"); }
  }
  const menu = document.querySelector(".mcp-hb-menu");
  if (menu) {
    const now = hbNow();
    const holder = document.createElement("div");
    holder.innerHTML = hbMenuHtml(now.rail, now.selected);
    menu.replaceWith(holder.firstElementChild);
  }
  const box = document.getElementById("hb-detail");
  if (box) box.classList.remove("swap");
  hbRepaintDetail();
  hbBindMenu();
  if (box) { void box.offsetWidth; box.classList.add("swap"); }
}

function hbSyncMenu() {
  const menu = document.querySelector(".mcp-hb-menu");
  if (!menu) return;
  menu.classList.toggle("open", hb.menuOpen);
  const btn = menu.querySelector("#hb-menu"), list = menu.querySelector(".mcp-hb-menu-list");
  if (btn) btn.setAttribute("aria-expanded", String(hb.menuOpen));
  if (list) list.hidden = !hb.menuOpen;
}

/* A harness is picked from the rail, or on a phone from the menu. */
function hbBindHarnesses() {
  for (const el of document.querySelectorAll("[data-hb-harness]")) el.onclick = () => hbSelect(el.dataset.hbHarness);
}

let hbOutside = null;
function hbBindMenu() {
  const menu = document.querySelector(".mcp-hb-menu");
  if (!menu) return;
  const btn = menu.querySelector("#hb-menu");
  btn.onclick = () => { hb.menuOpen = !hb.menuOpen; hbSyncMenu(); if (hb.menuOpen) { const cur = menu.querySelector(".mcp-hb-menu-option.selected"); if (cur) cur.focus(); } };
  menu.onkeydown = (e) => {
    if (e.key === "Escape" && hb.menuOpen) { hb.menuOpen = false; hbSyncMenu(); btn.focus(); e.stopPropagation(); }
  };
  hbBindHarnesses(); // the menu's options are drawn anew after a pick
  if (hbOutside) document.removeEventListener("click", hbOutside);
  hbOutside = (e) => {
    const m = document.querySelector(".mcp-hb-menu");
    if (!m) { document.removeEventListener("click", hbOutside); hbOutside = null; return; }
    if (hb.menuOpen && !m.contains(e.target)) { hb.menuOpen = false; hbSyncMenu(); }
  };
  document.addEventListener("click", hbOutside);
}

function hbBindDetail() {
  for (const el of document.querySelectorAll("[data-hb-add]")) el.onclick = () => hbOpenAdd();
  for (const el of document.querySelectorAll("[data-hb-open]")) el.onclick = () => hbShared().openServer(el.dataset.hbOpen);
  for (const el of document.querySelectorAll("[data-hb-switch]")) {
    el.onchange = () => {
      // The switch shows what is true until the write lands.
      const on = el.checked;
      el.checked = !on;
      hbSetOn(el.dataset.hbSwitch, on);
    };
  }
  for (const el of document.querySelectorAll("[data-hb-fold]")) {
    el.onclick = () => {
      if (el.dataset.hbFold === "given") hb.foldGiven = !hb.foldGiven; else hb.foldOff = !hb.foldOff;
      hbRepaintDetail();
    };
  }
  const off = document.getElementById("hb-off");
  if (off) {
    off.onclick = () => {
      // In place, so the fold animates.
      hb.turnedOffOpen = !hb.turnedOffOpen;
      off.setAttribute("aria-expanded", String(hb.turnedOffOpen));
      const fold = off.parentElement.querySelector(".mcp-hb-fold");
      if (fold) fold.classList.toggle("open", hb.turnedOffOpen);
    };
  }
}

function hbBind() {
  const gateway = document.getElementById("hb-gateway");
  if (gateway) gateway.onclick = () => mcpGate.show();
  hbBindHarnesses();
  hbBindMenu();
  hbBindDetail();
}

/* swe mcp enable or disable <server> --for=<harness>: one harness and one
 * server. The row waits on a spinner; the list the write answers with is
 * the page's, and the gateway is read once more after it. A write that
 * fails is read after too: it may have changed a file before it stopped. */
const hbFlight = { out: 0, overlapped: false };

async function hbToggle(server, harness, on) {
  const shared = hbShared();
  if (++hbFlight.out > 1) hbFlight.overlapped = true;
  const { status, data } = await shared.post("toggle", { server, harness, on });
  hbFlight.out--;
  if (status === 200 && data) shared.adopt(data.page);
  else if (status !== 401) shared.reload(); // a lost reply too: the write may have landed
  // Overlapping writes can answer in either order, so neither reply's list
  // is known to be the newest: read it once the last one is back.
  if (!hbFlight.out && hbFlight.overlapped) {
    hbFlight.overlapped = false;
    shared.reload();
  }
  if (globalThis.mcpGate) mcpGate.reload();
  return { status, data };
}

async function hbSetOn(name, on) {
  const harness = hb.selected;
  if (!harness || hb.busy.has(name)) return;
  const now = hbNow();
  const row = [...now.board.given, ...now.board.turnedOff].find((r) => r.id === name);
  const title = row ? row.title : name;
  hb.error = null;
  hb.busy.add(name);
  hbRepaintDetail();
  const { status, data } = await hbToggle(name, harness, on);
  hb.busy.delete(name);
  if (status === 401) { if (hbShared().onPage()) renderGate(); return; }
  if (status !== 200 || !data) hb.error = `${hbName(harness)}: ${failText(status, data)}`;
  else if (data.stayed) hb.error = `${hbName(harness)}: ${title} stayed ${on ? "off" : "on"}`;
  if (hbShared().onPage()) hbShared().repaint();
}

/* --------------------------------------------------- Add servers to <harness> */

function hbOpenAdd() {
  if (!hb.selected || !hbShared().data()) return;
  hb.add = { harness: hb.selected, query: "", category: "all", busy: new Set(), errors: new Map() };
  hbPaintAdd(true);
}

function hbCloseAdd() {
  const dlg = document.getElementById("mcp-hb-add");
  hb.add = null;
  if (dlg && dlg.open) dlg.close();
}

/* The candidates for the harness the sheet is open for, from the list and
 * the gateway as they stand now, so a server added from the sheet leaves it. */
function hbAddNow() {
  const a = hb.add, shared = hbShared();
  const d = shared.data();
  if (!a || !d) return null;
  const f = hbCurrentFacts();
  const servers = d.servers.filter((s) => !s.gate_entry);
  const env = { facts: f, caps: d.caps || {} };
  // A read still out is not an empty hub.
  const loading = hbWaits(f, servers);
  const board = loading ? null : hbMake(servers, a.harness, env);
  return { a, loading, board, catalogue: globalThis.mcpGate ? mcpGate.catalogueCount() : 0 };
}

function hbAddRowHtml(c, a) {
  const busy = a.busy.has(c.id), name = hbName(a.harness), error = a.errors.get(c.id);
  return `<li class="mcp-hb-add-row"><div class="mcp-hb-add-line">
    <button type="button" class="mcp-hb-open" data-hb-add-open="${esc(c.id)}" aria-label="${esc(`${c.title}, ${c.detail}`)}" title="${esc(`Open ${c.title} to inspect, edit or remove it`)}">${
      hbLogo({ icon: c.icon, title: c.title }, "mcp-hb-logo")}<span class="mcp-hb-main"><span class="mcp-hb-title">${esc(c.title)}</span>
        <span class="caption mcp-hb-sub">${esc(c.detail)}</span></span></button>
    ${c.unavailable ? `<span class="caption mcp-hb-reason">${esc(c.unavailable)}</span>` : ""}
    ${busy ? `<span class="mcp-hb-adding" role="status"><span class="spinner sm"></span><span>Adding</span></span>`
      : `<button type="button" class="btn secondary" data-hb-add-go="${esc(c.id)}" aria-label="${esc(`Add ${c.title} to ${name}`)}"${
        c.unavailable ? ` disabled title="${esc(c.unavailable)}"` : ""}>Add</button>`}</div>${
    error ? `<p class="error mcp-hb-add-error" role="alert">${esc(error)}</p>` : ""}</li>`;
}

function hbAddSectionHtml(title, rows, a) {
  if (!rows.length) return "";
  return `<section class="mcp-hb-add-section"><h3 class="mcp-hb-add-title">${esc(title)} <span class="caption num">${rows.length}</span></h3>
    <ul class="mcp-hb-add-rows">${rows.map((c) => hbAddRowHtml(c, a)).join("")}</ul></section>`;
}

function hbAddResultsHtml(now) {
  const { a, loading, board } = now;
  if (loading) return `<div class="card" role="status" aria-label="Reading the configs"><p class="empty">Reading the configs…</p></div>`;
  const list = hbAddList(board.candidates, a.category, a.query);
  if (list.nothingLeft) return `<div class="card"><p class="empty mcp-label">${hbSvg("check")}${esc(`Every server in the hub is already in ${hbName(a.harness)}.`)}</p></div>`;
  if (list.isEmpty) {
    return `<div class="card mcp-hb-empty"><p class="empty">No servers match</p><button type="button" class="btn secondary" id="hb-add-clear">Clear</button></div>`;
  }
  return `${hbAddSectionHtml("Running on Warp-Gate", list.running, a)}${hbAddSectionHtml("In the hub", list.hub, a)}`;
}

function hbAddTabsHtml(a) {
  const tabs = [["all", "All"], ...HB_CATEGORIES.map((c) => [c, HB_CATEGORY_TITLES[c]])];
  return tabs.map(([id, title]) => `<button type="button" class="tab${a.category === id ? " selected" : ""}" role="tab"
    aria-selected="${a.category === id}" data-hb-add-cat="${id}">${title}</button>`).join("");
}

function hbAddFooterHtml(now) {
  return `${now.catalogue > 0 ? `<button type="button" class="link" id="hb-add-catalogue" title="Open the Warp-Gate view, where catalogue entries are installed">${
    now.catalogue} more in the catalogue</button>` : ""}<span class="mcp-spacer"></span>
    <button type="button" class="btn secondary mcp-sheet-button primary" id="hb-add-done">Done</button>`;
}

function hbSearchPrompt(now) {
  const n = now.board ? now.board.candidates.length : 0;
  return !n ? "Search servers" : `Search ${n} ${n === 1 ? "server" : "servers"}`;
}

/* The results, the search prompt and the footer follow the data in place, so
 * the field keeps its caret; the whole sheet is drawn when it opens. */
function hbPaintAdd(open) {
  const dlg = bodySheet("mcp-hb-add", "sheet mcp-sheet mcp-hb-sheet", "");
  const now = hbAddNow();
  if (!now) { if (dlg.open) dlg.close(); return; }
  if (open || !dlg.querySelector("#hb-add-results")) {
    dlg.setAttribute("aria-labelledby", "mcp-hb-add-title");
    dlg.innerHTML = `<div class="sheet-body mcp-hb-add-body">
      <div class="sheet-title" id="mcp-hb-add-title">${esc(`Add servers to ${hbName(now.a.harness)}`)}</div>
      <input class="field search" id="hb-add-search" type="search" placeholder="${esc(hbSearchPrompt(now))}" aria-label="Search servers"
        value="${esc(now.a.query)}" autocomplete="off" spellcheck="false">
      <div class="tabs table mcp-hb-add-tabs" role="tablist" aria-label="Category" id="hb-add-tabs">${hbAddTabsHtml(now.a)}</div>
      <div class="mcp-hb-add-results" id="hb-add-results"></div>
      <div class="sheet-actions mcp-sync-actions" id="hb-add-footer"></div></div>`;
    dlg.onclose = () => { hb.add = null; dlg.replaceChildren(); };
    const search = dlg.querySelector("#hb-add-search");
    search.oninput = () => { hb.add.query = search.value; hbPaintAdd(false); };
    dlg.querySelector("#hb-add-tabs").onclick = (e) => {
      const tab = e.target.closest("[data-hb-add-cat]");
      if (!tab) return;
      hb.add.category = tab.dataset.hbAddCat;
      hbPaintAdd(false);
    };
    if (!dlg.open) dlg.showModal();
  }
  dlg.querySelector("#hb-add-search").placeholder = hbSearchPrompt(now);
  for (const tab of dlg.querySelectorAll("[data-hb-add-cat]")) {
    const on = tab.dataset.hbAddCat === now.a.category;
    tab.classList.toggle("selected", on);
    tab.setAttribute("aria-selected", String(on));
  }
  const results = dlg.querySelector("#hb-add-results");
  const keep = document.activeElement && results.contains(document.activeElement)
    ? document.activeElement.getAttribute("data-hb-add-go") : null;
  results.innerHTML = hbAddResultsHtml(now);
  dlg.querySelector("#hb-add-footer").innerHTML = hbAddFooterHtml(now);
  hbBindAdd(dlg);
  if (keep) { const again = results.querySelector(`[data-hb-add-go="${CSS.escape(keep)}"]`); if (again) again.focus(); }
}

function hbBindAdd(dlg) {
  for (const btn of dlg.querySelectorAll("[data-hb-add-go]")) btn.onclick = () => hbAddServer(btn.dataset.hbAddGo);
  for (const btn of dlg.querySelectorAll("[data-hb-add-open]")) {
    btn.onclick = () => { const name = btn.dataset.hbAddOpen; hbCloseAdd(); hbShared().openServer(name); };
  }
  const clear = dlg.querySelector("#hb-add-clear");
  if (clear) clear.onclick = () => { hb.add.query = ""; hb.add.category = "all"; dlg.querySelector("#hb-add-search").value = ""; hbPaintAdd(false); };
  const catalogue = dlg.querySelector("#hb-add-catalogue");
  if (catalogue) catalogue.onclick = () => { hbCloseAdd(); mcpGate.show(); };
  dlg.querySelector("#hb-add-done").onclick = () => hbCloseAdd();
}

/* Add gives the server to this one harness: swe mcp enable --for. */
async function hbAddServer(name) {
  const a = hb.add;
  if (!a || a.busy.has(name)) return;
  const now = hbAddNow();
  const c = now && now.board ? now.board.candidates.find((x) => x.id === name) : null;
  const title = c ? c.title : name;
  a.errors.delete(name);
  a.busy.add(name);
  hbPaintAdd(false);
  const { status, data } = await hbToggle(name, a.harness, true);
  a.busy.delete(name);
  if (status === 401) { hbCloseAdd(); if (hbShared().onPage()) renderGate(); return; }
  if (status !== 200 || !data) a.errors.set(name, failText(status, data));
  else if (data.stayed) a.errors.set(name, `${title} stayed out of ${hbName(a.harness)}.`);
  if (hbShared().onPage()) hbShared().repaint();
  if (hb.add === a) hbPaintAdd(false);
}

globalThis.mcpHarness = {
  paneHtml: hbPaneHtml,
  bind: hbBind,
  skeleton: () => `<div class="mcp-hb">${Sk.bar("100%", 40)}${hbSkeleton()}</div>`,
  /* The page's list or the gateway's landed: the open sheet follows. */
  refresh() { if (hb.add) hbPaintAdd(false); },
  /* The page was left: a sheet and a menu left open are not kept. */
  reset() { hb.add = null; hb.menuOpen = false; hb.fresh = true; },
};

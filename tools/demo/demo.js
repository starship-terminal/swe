/* The demo's stand-in for the hub. index.html loads it before the app's own
 * scripts, which run unchanged: every request the app makes is answered here
 * from the answers record.py saved (demo-api/, beside index.html), so nothing
 * leaves the page. A write is refused with a message and nothing is saved.
 *
 * The page is shown inside another site's page, so it also keeps its storage
 * apart (every key under "demo:swe:"), and it runs on the clock of the
 * recording, in UTC, so "today" and "3 min ago" stay true to the data.
 */
"use strict";

(() => {
  const FOLDER = "demo-api/";
  const PREFIX = "demo:swe:";
  const NOT_SAVED = "This is a demo, so nothing is changed or saved.";
  const NOT_RECORDED = "This part isn't in the demo, which shows invented data recorded ahead of time. SWE works it out from your own machine.";
  // Asking the hub to look again, or naming the reader's clock: one recording answers them all.
  const IGNORED = new Set(["tz", "rescan", "refresh", "force", "fetch", "cached"]);
  // bundle.py writes the recording's time and day in here.
  const RECORDED_AT = /*recordedAt*/0/**/ * 1000;
  const TODAY = "/*today*/";

  /* ------------------------------------------------------------ requests */

  const addDays = (iso, n) => new RealDate(RealDate.parse(iso + "T00:00:00Z") + n * 864e5).toISOString().slice(0, 10);

  function calendarArgs(args) {
    const mode = args.mode || "week", first = args.first_weekday === "7" ? 7 : 1;
    let anchor = args.anchor || TODAY;
    if (mode === "week") {
      const weekday = new RealDate(anchor + "T00:00:00Z").getUTCDay() || 7;
      anchor = addDays(anchor, -((weekday - first + 7) % 7));
    }
    if (mode === "month") anchor = anchor.slice(0, 8) + "01";
    const out = { mode, anchor };
    if (mode === "week" || mode === "month") out.first_weekday = String(first);
    if (mode === "days") out.n = args.n || "7";
    return out;
  }

  /* The name an answer was recorded under: record.py's key_of. */
  function keyOf(url) {
    const [path, query = ""] = url.split(/\?(.*)/s);
    let args = {};
    for (const [k, v] of new URLSearchParams(query)) if (!IGNORED.has(k) && v !== "") args[k] = v;
    if (path === "/v1/app/calendar") args = calendarArgs(args);
    else if ((path === "/v1/app/pricing" || path === "/v1/app/models") && args.harness) args.harness = args.harness.split(",").sort().join(",");
    const pairs = Object.keys(args).sort().map((k) => `${encodeURIComponent(k)}=${encodeURIComponent(args[k])}`);
    return path + (pairs.length ? "?" + pairs.join("&") : "");
  }

  const realFetch = window.fetch.bind(window);
  const files = new Map();
  const file = (name) => {
    if (!files.has(name)) {
      const read = realFetch(`${FOLDER}${name}.json`).then((r) => {
        if (!r.ok) throw new Error(`${name}: ${r.status}`);
        return r.json();
      });
      files.set(name, read);
      read.catch(() => files.delete(name)); // asked again next time
    }
    return files.get(name);
  };
  const json = (body, status = 200) => new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
  const refuse = (message, status) => json({ error: { code: "demo", message } }, status);
  const missed = new Set();

  /* A chat's live stream: open and quiet, until the page closes it. */
  function quietStream(signal) {
    const body = new ReadableStream({
      start(ctrl) {
        ctrl.enqueue(new TextEncoder().encode(": demo\n\n"));
        if (signal) signal.addEventListener("abort", () => { try { ctrl.error(new DOMException("Aborted", "AbortError")); } catch { /* closed */ } });
      },
    });
    return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
  }

  async function answer(url, signal) {
    const path = url.split("?")[0];
    if (/^\/v1\/sessions\/[^/]+\/events$/.test(path)) return quietStream(signal);
    // The sample machine has no search index, so the hub finds nothing said in a chat.
    if (path === "/v1/search") return json({ results: [], indexed: false });
    const key = keyOf(url);
    let at;
    try {
      at = (await file("index")).keys[key];
      if (at) return json((await file(at[0]))[at[1]]);
    } catch (err) {
      console.error("[SWE demo] couldn't read the recorded answers", err);
      return refuse("The demo couldn't load its data. Reload the page.", 503);
    }
    if (!missed.has(key)) {
      missed.add(key);
      console.warn(`[SWE demo] not recorded: ${key}`);
    }
    return refuse(NOT_RECORDED, 501);
  }

  window.fetch = async (input, init = {}) => {
    const raw = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
    const method = (init.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const url = raw.startsWith(location.origin + "/v1/") ? raw.slice(location.origin.length) : raw;
    if (init.signal && init.signal.aborted) throw new DOMException("Aborted", "AbortError");
    if (!url.startsWith("/v1/")) throw new TypeError("The demo makes no requests.");
    if (method === "GET") return answer(url, init.signal);
    // Opening a chat marks it read; only a person's own action says so.
    if (/\/read$/.test(url.split("?")[0]) && url.startsWith("/v1/sessions/")) return json({ ok: true });
    say(NOT_SAVED);
    return refuse(NOT_SAVED, 403);
  };

  /* -------------------------------------------------------------- storage */

  /* An iframe has its own Storage prototype, so the page around it keeps
   * its own. clear() and length see only the demo's keys. */
  const S = window.Storage && window.Storage.prototype;
  if (S) {
    const { getItem, setItem, removeItem, key } = S;
    const length = Object.getOwnPropertyDescriptor(S, "length").get;
    const own = (store) => Array.from({ length: length.call(store) }, (_, i) => key.call(store, i))
      .filter((k) => k && k.startsWith(PREFIX)).map((k) => k.slice(PREFIX.length));
    const define = (name, value) => Object.defineProperty(S, name, { configurable: true, writable: true, value });
    define("getItem", function (k) { return getItem.call(this, PREFIX + k); });
    define("setItem", function (k, v) { setItem.call(this, PREFIX + k, v); });
    define("removeItem", function (k) { removeItem.call(this, PREFIX + k); });
    define("key", function (i) { return own(this)[i] ?? null; });
    define("clear", function () { for (const k of own(this)) removeItem.call(this, PREFIX + k); });
    Object.defineProperty(S, "length", { configurable: true, get() { return own(this).length; } });
  }

  /* ---------------------------------------------------------------- clock */

  const RealDate = Date, opened = RealDate.now();
  const now = () => RECORDED_AT + (RealDate.now() - opened);
  class DemoDate extends RealDate {
    constructor(...args) {
      if (!args.length) super(now());
      else if (args.length > 1) super(RealDate.UTC(...args));
      // "2026-12-01T10:00" with no zone is local time, which is UTC here.
      else if (typeof args[0] === "string" && /T\d\d:\d\d(:\d\d(\.\d+)?)?$/.test(args[0])) super(args[0] + "Z");
      else super(args[0]);
    }
    static now() { return now(); }
    getTimezoneOffset() { return 0; }
  }
  for (const part of ["Date", "Day", "FullYear", "Hours", "Milliseconds", "Minutes", "Month", "Seconds"]) {
    for (const verb of ["get", "set"]) {
      const utc = RealDate.prototype[`${verb}UTC${part}`];
      if (utc) DemoDate.prototype[verb + part] = function (...args) { return utc.apply(this, args); };
    }
  }
  for (const name of ["toLocaleString", "toLocaleDateString", "toLocaleTimeString"]) {
    const real = RealDate.prototype[name];
    DemoDate.prototype[name] = function (locale, options) { return real.call(this, locale, { timeZone: "UTC", ...options }); };
  }
  window.Date = DemoDate;
  const RealFormat = Intl.DateTimeFormat;
  Intl.DateTimeFormat = function (locale, options) { return new RealFormat(locale, { timeZone: "UTC", ...options }); };
  Intl.DateTimeFormat.prototype = RealFormat.prototype;
  Intl.DateTimeFormat.supportedLocalesOf = RealFormat.supportedLocalesOf;

  /* ------------------------------------------------------------- messages */

  let hide = 0;
  function say(text) {
    let box = document.getElementById("demo-message");
    if (!box) {
      box = document.createElement("div");
      box.id = "demo-message";
      box.setAttribute("role", "status");
    }
    // Above an open sheet, which covers everything outside it.
    (document.querySelector("dialog[open]") || document.body).appendChild(box);
    box.textContent = text;
    box.classList.add("shown");
    clearTimeout(hide);
    hide = setTimeout(() => box.classList.remove("shown"), 4000);
  }

  /* The sample's repositories don't exist on GitHub, and an outside page
   * can't open in the frame: the first says so, the rest open a new tab. */
  document.addEventListener("click", (e) => {
    const link = e.target.closest && e.target.closest("a[href]");
    if (!link || !/^https?:/.test(link.getAttribute("href"))) return;
    if (/quillworks|example\.com/.test(link.href)) {
      e.preventDefault();
      say("That link is part of the sample data, so it goes nowhere.");
    } else {
      link.target = "_blank";
      link.rel = "noopener noreferrer";
    }
  }, true);

  window.SweDemo = { keyOf };
})();

/* The Sessions chat's new view (G14): with remote.session_view on, opening
 * a session (#/sessions?chat=<key>) shows the React session view
 * (app/web-session, served at /session/) instead of chat.js's chat. Not a
 * page of its own: sessions.js calls SessionFrame.choose(key, row) for
 * every chat route, then either open()s the view here or opens the old
 * chat. docs/specs/G14-webapp-flag.md has the rules; the short version:
 *
 *  - The view runs in an iframe on /session/?key=<key>. Its stylesheet is
 *    Tailwind's, whose utility names (hidden, grid, table, ...) are global,
 *    so mounting it in this page would restyle this page, and this page's
 *    unlayered rules would restyle it. The frame shares this origin's
 *    storage, so the device credential, the appearance and the view's
 *    drafts are the same ones.
 *  - The page learns the flag from GET /v1/status (`session_view`, read
 *    when the hub started), at most every FLAG_TTL_MS.
 *  - A view that does not load (no bundle, a chunk that fails, a page that
 *    never draws) falls back to the old chat with a note, for the rest of
 *    this page load.
 *  - view=old and view=new in the hash pick one for a link; the flag
 *    decides the rest.
 *
 * The bundle runs this file in its own scope; SessionFrame is its one
 * global.
 */
"use strict";

const SessionFrame = (() => {
  const FLAG_TTL_MS = 30000;
  // How long the status read may take before it counts as no answer, and
  // how long the frame's page may take to load before the view counts as
  // failed. A stalled hub must never keep a chat from opening.
  const STATUS_MS = 3000;
  const LOAD_MS = 15000;
  // After the frame's page loaded, how long the view has to draw.
  const READY_MS = 6000;
  const POLL_MS = 150;
  const VIEW_PATH = "/session/";
  // Where the view keeps the message being typed (app/web-session/src/
  // composer/draft.ts: PREFIX, DRAFT_MAX_AGE_MS). A test holds the two in step.
  const DRAFT_PREFIX = "swe.sv.draft.v1:";
  const DRAFT_MAX_AGE_MS = 14 * 24 * 60 * 60 * 1000;

  const NOTES = {
    unbuilt: "The new session view is not built in this copy of SWE, so this is the old chat.",
    failed: "The new session view did not load, so this is the old chat. Reload the page to try it again.",
  };

  const view = {
    // The last status read: { on, at }. A read that failed is kept as off.
    flag: null, reading: null,
    // "" | "unbuilt" | "failed": the view did not load in this page load.
    broken: "",
    // The open frame: its session key, element, generation, the timer that
    // waits for it to draw and the one that waits for it to load.
    key: null, frame: null, gen: 0, timer: null, loadTimer: null,
    // The text waiting for the old chat that is about to open.
    toOld: null,
    // A switch to the view that has copied the old chat's box and not yet
    // replaced it: { key, before, wrote } (the view's own draft text ahead
    // of the copy, and the whole draft as written).
    pending: null,
    // What the open old chat's box was given from the view's draft:
    // { key, text }. It is the one record of a carry: set when the text goes
    // in, replaced by the next old chat that opens (an empty box has none).
    boxed: null,
  };

  /* ------------------------------------------------------------- routes */

  /* "old" or "new" when the hash asks for one view; otherwise "". */
  function viewParam(hash = location.hash) {
    const m = String(hash || "").match(/^#\/?sessions\?(.*)$/);
    const v = m ? new URLSearchParams(m[1]).get("view") : null;
    return v === "old" || v === "new" ? v : "";
  }

  function chatKey(hash = location.hash) {
    const m = String(hash || "").match(/^#\/?sessions\?(.*)$/);
    return m ? new URLSearchParams(m[1]).get("chat") : null;
  }

  const chatHash = (key, which = "") =>
    `#/sessions?chat=${encodeURIComponent(key)}${which ? `&view=${which}` : ""}`;

  /* ---------------------------------------------------------------- flag */

  /* ``session_view`` from the hub's status: true only from a hub that
   * speaks sync v2 and says its runtime is on. An older hub leaves the
   * field out, which reads as off. */
  function flagOf(status) {
    return !!status && status.session_view === true
      && Array.isArray(status.protocols) && status.protocols.includes(2);
  }

  /* One status request at a time, shared by whoever asks. It ends after
   * STATUS_MS: a hub that stalls (restarting, a network change) is a hub
   * that did not answer. Every outcome is kept for FLAG_TTL_MS, a failed
   * read as off, so a bad hub costs one wait, not one per chat. */
  function refreshFlag(now = Date.now) {
    if (!view.reading) {
      view.reading = (async () => {
        let on = false;
        const abort = typeof AbortController === "function" ? new AbortController() : null;
        const cut = setTimeout(() => { if (abort) abort.abort(); }, STATUS_MS);
        try {
          const resp = await fetch("/v1/status", abort ? { signal: abort.signal } : undefined);
          if (resp.ok) on = flagOf(await resp.json());
        } catch { /* hub down or too slow: off for now */ }
        clearTimeout(cut);
        view.reading = null;
        view.flag = { on, at: now() };
        return on;
      })();
    }
    return view.reading;
  }

  /* Whether the new view is on. A fresh answer is used as it is. A stale
   * "off" is used too, with no wait, and asked again in the background: with
   * the setting off a chat opens as fast as it did before G14. Only the very
   * first chat of a page load (nothing known yet), and a stale "on", wait
   * for the read, which ends within STATUS_MS. */
  async function readFlag(now = Date.now) {
    const known = view.flag;
    if (known && now() - known.at < FLAG_TTL_MS) return known.on;
    if (known && !known.on) {
      refreshFlag(now);
      return false;
    }
    return refreshFlag(now);
  }

  /* The last answered read, for the old chat's link: no request. */
  const flagOn = () => !!(view.flag && view.flag.on) && !view.broken;

  /* ------------------------------------------------------------ the choice */

  /* Which chat opens for ``key``: { use: "new", row } or { use: "old",
   * note } or { use: "gate" } (the hub refused this browser). ``row`` is the
   * list's row for the session, or null (a deep link, which asks the hub). */
  async function choose(key, row) {
    const on = await readFlag();
    if (!on || viewParam() === "old") return { use: "old", note: "" };
    if (view.broken) return { use: "old", note: NOTES[view.broken] };
    let r = row || null;
    if (!r) {
      // A hub that stalls here is a hub that did not answer (status 0):
      // the view opens and retries by itself.
      const abort = typeof AbortController === "function" ? new AbortController() : null;
      const cut = setTimeout(() => { if (abort) abort.abort(); }, STATUS_MS);
      const got = await api(`/v1/sessions?key=${encodeURIComponent(key)}`, abort ? { signal: abort.signal } : {});
      clearTimeout(cut);
      if (got.status === 401) return { use: "gate" };
      const found = got.status === 200 && got.data
        ? (got.data.sessions || []).find((x) => x.key === key) || null : null;
      // Not in the catalog: the old chat says so in its own words.
      if (got.status === 404 || (got.status === 200 && !found)) return { use: "old", note: "" };
      r = found;
    }
    // A mirrored copy has no live stream and no way to drive it: the old
    // chat words that calmly, and the view has no wording for it.
    if (r && r.mirrored) return { use: "old", note: "" };
    return { use: "new", row: r };
  }

  /* The old chat's link to the view: nothing unless the flag is on, the
   * view has not failed, and the session is not a mirrored copy. */
  function offerHtml(key, row) {
    if (!flagOn() || !key || (row && row.mirrored)) return "";
    const href = esc(chatHash(key, "new"));
    return `<a class="chat-switch" id="chat-switch" href="${href}"
      title="Open this session in the new session view">New session view</a>`;
  }

  /* ---------------------------------------------------------------- drafts */

  /* The view's draft for ``key`` ({text, files}), as its own reader takes
   * it: a draft with no time or older than 14 days is not one. */
  function readViewDraft(key) {
    try {
      const v = JSON.parse(localStorage.getItem(DRAFT_PREFIX + key) || "null");
      if (v && typeof v.t === "string" && typeof v.a === "number" && Date.now() - v.a <= DRAFT_MAX_AGE_MS) {
        return { text: v.t, files: Array.isArray(v.f) ? v.f : [] };
      }
    } catch { /* unreadable: no draft */ }
    return { text: "", files: [] };
  }

  /* Whether the draft was stored: storage can be off or full. */
  function writeViewDraft(key, text, files) {
    try {
      localStorage.setItem(DRAFT_PREFIX + key, JSON.stringify({ t: text, f: files, a: Date.now() }));
      return true;
    } catch {
      return false;
    }
  }

  /* Old chat -> view. The old chat keeps no draft of its own, so whatever
   * is in its box goes into the view's: an empty draft takes it, the same
   * text changes nothing, text the old chat was given from the view and
   * then edited replaces that same text, and anything else (two different
   * drafts) keeps both, the view's first. Files do not travel. Returns
   * false when the text could not be stored: the old chat then stays open
   * with its text (the link is cancelled), since the view would replace it. */
  function carryToView(key, text) {
    if (!key || !String(text || "").trim()) return true;
    const cur = readViewDraft(key);
    // What the box in front of the person was given from the view's draft,
    // if anything: only text that came out of that box may replace it.
    const given = view.boxed && view.boxed.key === key ? view.boxed.text : undefined;
    let stored, before = "", wrote = text;
    if (cur.text === text) stored = true;
    else if (cur.text === "" || (given !== undefined && cur.text === given)) stored = writeViewDraft(key, text, cur.files);
    else {
      before = cur.text;
      wrote = `${cur.text}\n\n${text}`;
      stored = writeViewDraft(key, wrote, cur.files);
    }
    // The record is spent only once the text is stored: a retry after a
    // failed write must still replace it.
    if (stored) {
      view.boxed = null;
      view.pending = { key, before, wrote };
    }
    return stored;
  }

  /* The old chat's box is about to be replaced (sessions.js, once the choice
   * is made): the link copied it when it was clicked, and the person may have
   * typed on while the choice was out. Copy the latest text over that copy, in
   * place, never beside it, and queue it for the old chat in case that is
   * what opens (the view was refused or failed). */
  function settle(key) {
    const p = view.pending;
    view.pending = null;
    if (!p || p.key !== key) return;
    const box = document.getElementById("chat-text");
    const text = box ? String(box.value || "") : "";
    const cur = readViewDraft(key);
    let next;
    if (cur.text === p.wrote) next = text.trim() ? (p.before ? `${p.before}\n\n${text}` : text) : p.before;
    else next = text.trim() ? (cur.text ? `${cur.text}\n\n${text}` : text) : cur.text;
    if (next !== cur.text) {
      if (next === "" && !cur.files.length) {
        try { localStorage.removeItem(DRAFT_PREFIX + key); } catch { /* nothing to remove */ }
      } else {
        writeViewDraft(key, next, cur.files);
      }
    }
    const now = readViewDraft(key).text;
    if (now.trim()) view.toOld = { key, text: now };
  }

  /* View -> old chat: the text waits for the chat to open (carryIn).
   * The view's draft stays where it is, so leaving the old chat without
   * sending loses nothing. */
  function carryFromView(key) {
    const text = readViewDraft(key).text;
    if (!text.trim()) return;
    view.toOld = { key, text };
  }

  /* Called by sessions.js right after chat.open() painted its shell. The
   * text goes in only if the view still holds it: a draft sent or dropped
   * since (a sign-out clears them all) is not brought back. */
  function carryIn(key) {
    const c = view.toOld;
    view.toOld = null;
    // A new old chat has an empty box, whatever an earlier one held.
    view.boxed = null;
    if (!c || c.key !== key) return;
    if (readViewDraft(key).text !== c.text) return;
    const box = document.getElementById("chat-text");
    if (!box) return;
    box.value = box.value ? `${box.value}\n\n${c.text}` : c.text;
    box.dispatchEvent(new Event("input"));
    view.boxed = { key, text: c.text };
  }

  /* The old chat is about to send a message in ``key`` (chat.js, before the
   * post). Returns the view's draft text that the box this send leaves was
   * given, or null: only a box that received a draft from the view counts,
   * and any message it sends does (the person may have fixed a typo or sent
   * part of it). A box opened empty since, or another session's, carries
   * nothing. */
  function claim(key) {
    const b = view.boxed;
    if (!b || b.key !== key || !b.text.trim()) return null;
    return b.text;
  }

  /* The hub accepted a send that ``claim`` matched to ``given``. The view's
   * copy is spent, so the view never offers a sent text again, if its draft
   * is still what was given: later typing in the view is never thrown away.
   * Text lives in the view's draft until the old chat sends it. It does not
   * matter whether the old chat is still on screen: the claim was made when
   * the message left. If the view is open for ``key`` now, it holds the text
   * in memory and would write it back on its next keystroke: it is asked to
   * save, and when its draft and its own message box both still show what
   * was given, the box is emptied the way typing would (the view then drops
   * its draft itself), so what else it holds, an upload under way included,
   * is left as it is. */
  function sent(key, given) {
    if (view.boxed && view.boxed.key === key && view.boxed.text === given) view.boxed = null;
    const showing = view.key === key && view.frame;
    if (showing) flushFrame();
    const cur = readViewDraft(key);
    if (cur.text !== given) return;
    if (showing) {
      // Storage may hold only what the view could save: when it cannot (full,
      // off, a very long draft) newer text lives in the view's box alone. The
      // box is the view's own word for its current draft.
      const inBox = viewBoxText();
      if (inBox !== null && inBox !== given) return;
      if (inBox !== null) clearViewBox();
    }
    dropViewDraft(key, cur);
  }

  /* What the view's message box holds now, or null when it is not drawn
   * (same origin: the frame's document can be read). */
  function viewBoxText() {
    try {
      const box = view.frame.contentDocument.querySelector('textarea[aria-label="Message"]');
      return box ? String(box.value) : null;
    } catch {
      return null;
    }
  }

  /* Empty the view's box as a person would: through the native setter and an
   * `input` event, which is what the view's own onChange hears. */
  function clearViewBox() {
    try {
      const win = view.frame.contentWindow;
      const box = view.frame.contentDocument.querySelector('textarea[aria-label="Message"]');
      if (!box) return false;
      Object.getOwnPropertyDescriptor(win.HTMLTextAreaElement.prototype, "value").set.call(box, "");
      box.dispatchEvent(new win.Event("input", { bubbles: true }));
      return true;
    } catch {
      return false;
    }
  }

  function dropViewDraft(key, cur) {
    if (cur.files.length) writeViewDraft(key, "", cur.files);
    else {
      try { localStorage.removeItem(DRAFT_PREFIX + key); } catch { /* nothing to remove */ }
    }
  }

  /* Signed out (app.js pairForget removes the drafts themselves). */
  function forget() {
    // A switch waiting on its choice ends with the sign-out: the copy of the
    // box it holds is private text that the sign-out deleted.
    view.pending = null;
    view.toOld = null;
    view.boxed = null;
  }

  /* Another tab signed out (the saved pairing was removed). The view reads
   * storage again after the events settle, since banking a new credential
   * removes the legacy key after writing the new one. */
  const CREDENTIAL_KEYS = ["swe.remote", "quiver.remote"];
  function credentialKept() {
    try {
      return CREDENTIAL_KEYS.some((k) => {
        const v = JSON.parse(localStorage.getItem(k) || "null");
        return !!(v && v.credential);
      });
    } catch {
      return false;
    }
  }
  window.addEventListener("storage", (e) => {
    if (!(e.key === null || (CREDENTIAL_KEYS.includes(e.key) && e.newValue === null))) return;
    setTimeout(() => { if (!credentialKept()) forget(); }, 0);
  });

  /* ------------------------------------------------------------- the frame */

  const BACK_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m14.5 6-6 6 6 6"/></svg>';

  function unreadHook(name, ...args) {
    const u = globalThis.SessionUnread;
    if (!u) return;
    try {
      const p = u[name](...args);
      if (p && p.catch) p.catch(() => {});
    } catch { /* best effort */ }
  }

  /* Show the view for ``key`` in the panel. ``fallback(note)`` runs when
   * the view turns out not to load, and opens the old chat. */
  function open(key, { row = null, fallback = null } = {}) {
    close();
    const gen = ++view.gen;
    view.key = key;
    // The window stops scrolling and the panel gives its height to the
    // frame, as for the old chat (pages/chat.css).
    document.body.classList.add("chat-open");
    const panel = document.getElementById("panel");
    const oldHref = esc(chatHash(key, "old"));
    panel.innerHTML = `<div class="sv-frame-page" id="sv-frame-page">
      <div class="sv-frame-bar">
        <a class="icon-button chat-back" href="#/sessions" aria-label="Back to Sessions" title="Back to Sessions">${BACK_ICON}</a>
        <span class="sv-frame-label">Sessions</span>
        <a class="sv-frame-switch" id="sv-frame-old" href="${oldHref}"
          title="Open this session in the old chat">Old chat</a>
      </div>
      <iframe class="sv-frame" id="sv-frame" title="Session view"
        src="${VIEW_PATH}?key=${encodeURIComponent(key)}"></iframe>
    </div>`;
    const frame = document.getElementById("sv-frame");
    view.frame = frame;
    frame.addEventListener("load", () => loaded(gen, fallback));
    // The frame's page or one of its scripts may stall, and then neither
    // `load` nor the draw check ever runs.
    view.loadTimer = setTimeout(() => fail(gen, "failed", fallback), LOAD_MS);
    document.getElementById("sv-frame-old").addEventListener("click", () => {
      flushFrame();
      carryFromView(key);
    });
    // This browser's read cursor, as the old chat keeps it (sessions.js).
    unreadHook("opened", key, row ? row.last_active_at : 0);
  }

  /* The view saves its draft on pagehide; ask it to before the link goes. */
  function flushFrame() {
    try { view.frame.contentWindow.dispatchEvent(new Event("pagehide")); } catch { /* gone */ }
  }

  /* The frame's page loaded: is it the view? */
  function loaded(gen, fallback) {
    if (gen !== view.gen) return;
    let win, doc;
    try {
      win = view.frame.contentWindow;
      doc = view.frame.contentDocument;
      // No document at all: Chromium's page for a request that failed. (The
      // first document of a frame is about:blank, which has one.)
      if (!doc || !win) {
        clearTimeout(view.loadTimer);
        return fail(gen, "failed", fallback);
      }
      if (win.location.pathname !== VIEW_PATH) return;  // about:blank before the real load
      clearTimeout(view.loadTimer);
    } catch {
      clearTimeout(view.loadTimer);
      // The browser's own error page (the hub did not answer).
      return fail(gen, "failed", fallback);
    }
    // The "not built" page has no #root; a bundle whose scripts failed has
    // a #root and no SWESessionView.
    if (!doc.getElementById("root")) return fail(gen, "unbuilt", fallback);
    if (!win.SWESessionView) return fail(gen, "failed", fallback);
    const t0 = Date.now();
    clearInterval(view.timer);
    view.timer = setInterval(() => {
      if (gen !== view.gen) return clearInterval(view.timer);
      let drawn = false;
      try { drawn = !!doc.querySelector(".swe-sv"); } catch { /* frame gone */ }
      if (drawn) {
        clearInterval(view.timer);
        view.frame.dataset.ready = "1";
      } else if (Date.now() - t0 > READY_MS) {
        clearInterval(view.timer);
        fail(gen, "failed", fallback);
      }
    }, POLL_MS);
  }

  function fail(gen, reason, fallback) {
    if (gen !== view.gen) return;
    view.broken = reason;
    // What was typed (a draft the person just carried in from the old chat
    // included) goes back into the old chat that is about to open.
    if (view.key !== null) carryFromView(view.key);
    close();
    if (fallback) fallback(NOTES[reason]);
  }

  /* Leave the frame: the window scrolls again, the read cursor moves. The
   * element itself goes when the panel is painted over. */
  function close() {
    // A switch that was waiting on the choice is over, whatever the reason.
    view.pending = null;
    view.gen++;
    clearInterval(view.timer);
    clearTimeout(view.loadTimer);
    view.timer = null;
    view.loadTimer = null;
    if (view.key === null) return;
    unreadHook("closed", view.key);
    view.key = null;
    view.frame = null;
    document.body.classList.remove("chat-open");
  }

  /* A line above the old chat saying why it opened instead of the view. */
  function note(text) {
    if (!text) return;
    const bar = document.getElementById("chat-bar");
    if (!bar) return;
    const old = document.getElementById("chat-view-note");
    if (old && old.remove) old.remove();
    const el = document.createElement("div");
    el.className = "card chat-view-note";
    el.id = "chat-view-note";
    el.setAttribute("role", "status");
    el.textContent = text;
    bar.insertAdjacentElement("afterend", el);
  }

  /* Back on the tab, the read cursor moves as the old chat's does. */
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && view.key) unreadHook("activity", view.key);
  });

  /* Leaving the chat route by any other way closes the frame. */
  window.addEventListener("hashchange", () => {
    // Leaving the session a switch was started in abandons the switch.
    if (view.pending && chatKey() !== view.pending.key) view.pending = null;
    if (view.key !== null && chatKey() !== view.key) close();
  });

  return {
    choose, open, close, note, carryIn, carryToView, offerHtml, flagOn, claim, sent, forget, settle,
    get key() { return view.key; },
    // Pure helpers and the page's state, for tests.
    _test: { view, viewParam, chatKey, chatHash, flagOf, readFlag, readViewDraft, writeViewDraft, carryFromView,
      DRAFT_PREFIX, NOTES, FLAG_TTL_MS, READY_MS, STATUS_MS, LOAD_MS, refreshFlag },
  };
})();

globalThis.SessionFrame = SessionFrame;

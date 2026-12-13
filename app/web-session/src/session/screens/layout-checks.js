// Layout checks for the session view, run in the page by layout.mjs (Chrome) and webkit.swift (WebKit) over the screens
// page. jsdom has no layout, so the unit tests hold the class contracts and these hold the result. Each check returns
// `{ ok, ... }` with what it measured. Plain script, no imports: both runners inject it as it is.
window.__layout = {
  /**
   * The waiting request's answers are whole, above the bar, and each one is what a press at its middle lands on
   * (nothing clips it or covers it), whatever else is above the bar.
   */
  answers() {
    const answers = document.querySelector("[data-dock-answers]");
    const form = document.querySelector("form[aria-label='Composer']");
    if (answers === null || form === null) return { ok: false, why: "no dock or no bar" };
    const a = answers.getBoundingClientRect();
    const f = form.getBoundingClientRect();
    const buttons = Array.from(answers.querySelectorAll("[data-option]")).map((button) => {
      const r = button.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return { text: (button.textContent ?? "").trim().slice(0, 20), top: Math.round(r.top), bottom: Math.round(r.bottom), hit: hit !== null && button.contains(hit) };
    });
    const header = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0;
    const ok = buttons.length > 0 && buttons.every((b) => b.hit) && a.bottom <= f.top + 0.5 && a.top >= header;
    return { ok, answersTop: Math.round(a.top), answersBottom: Math.round(a.bottom), barTop: Math.round(f.top), buttons };
  },

  /**
   * The page itself never scrolls: with every disclosure of a long timeline open (tool rows and task rows hold text for
   * a screen reader only), after focusing the box and after pressing a button, the document is the window's height
   * and is not scrolled.
   */
  async pageFits() {
    const settle = () => new Promise((resolve) => setTimeout(resolve, 300));
    const doc = () => ({ scrollHeight: document.documentElement.scrollHeight, clientHeight: document.documentElement.clientHeight, scrollY: Math.round(window.scrollY) });
    const seen = [doc()];
    // A disclosure's own disclosures are made only once it opens: open, look again, until none is closed.
    for (let pass = 0; pass < 6; pass++) {
      const closed = Array.from(document.querySelectorAll("main button[aria-expanded='false']"));
      if (closed.length === 0) break;
      for (const button of closed) button.click();
      await settle();
    }
    const stillClosed = document.querySelectorAll("main button[aria-expanded='false']").length;
    seen.push(doc());
    document.querySelector("textarea[aria-label='Message']")?.focus();
    await settle();
    seen.push(doc());
    document.querySelector("main button[aria-expanded]")?.click();
    await settle();
    seen.push(doc());
    const ok = stillClosed === 0 && seen.every((s) => s.scrollHeight <= s.clientHeight && s.scrollY === 0);
    return { ok, stillClosed, seen };
  },

  /** The timeline is at its end, and "Jump to latest" is not offered. */
  atEnd() {
    const main = document.querySelector("main[aria-label='Timeline']");
    if (main === null) return { ok: false, why: "no timeline" };
    const fromEnd = Math.round(main.scrollHeight - main.scrollTop - main.clientHeight);
    const jump = Array.from(document.querySelectorAll("button")).some((b) => (b.textContent ?? "").includes("Jump to latest"));
    return { ok: fromEnd <= 2 && !jump, fromEnd, jump };
  },

  // ---------------------------------------------------------------------------------------------------------------
  // The room grid (room.ts): every state the area above the bar can be in, at every size, keyboard and home indicator.
  // A runner loads a scene, calls `setup(tray, request)` once, then for each size calls `cells(...)`, which sets the
  // keyboard and the home indicator (the CSS variables the iPhone embed sets) and the draft, and checks each cell.

  /** Builds a state over the loaded scene: `tray` none | q1 | q1-open | q8-open; `request` none | tool | plan | choice2 |
   * choice6 | text | error-plan | orphan | send-menu | attach-menu (the plan ones over the plan-approval scene). */
  async setup(tray, request) {
    const K = "claude:session-1";
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    let seq = 900;
    const frame = (type, data, turn = "t1") => ({ v: 2, type, session: K, seq: seq++, ts: 1760000900 + seq, ...(turn ? { turn_id: turn } : {}), data });
    const send = (...frames) => window.__scene.transport.frames(...frames);
    const button = (label) => Array.from(document.querySelectorAll("button")).find((b) => b.getAttribute("aria-label") === label || (b.textContent ?? "").trim() === label);
    const ready = async () => {
      for (let i = 0; i < 100; i++) {
        if ((document.querySelector("[data-dock-status]")?.textContent ?? "").startsWith("You can answer now")) return;
        await sleep(50);
      }
      throw new Error(`the ${request} request never became ready to answer`);
    };
    const openTray = async () => {
      const strip = document.querySelector("[data-tray] button[aria-controls]");
      if (strip !== null && strip.getAttribute("aria-expanded") !== "true") strip.click();
      await sleep(300);
    };
    const queue = (n) =>
      send(
        frame("queue.updated", {
          items: Array.from({ length: n }, (_, i) => ({ command_id: `qq${i}`, text: i % 2 ? "Update the retry logic so that a request which fails with a 502 is tried again after a pause that doubles each time, up to five tries." : `then lint it ${i}`, by: "device-1", mode: "queue" })),
        }, null),
      );
    const n = { none: 0, q1: 1, "q1-open": 1, "q8-open": 8 }[tray] ?? 0;
    if (n > 0) queue(n);
    await sleep(100);
    if (request === "tool" || request === "attach-menu") {
      const command = `set -e\n${Array.from({ length: 40 }, (_, i) => `python manage.py migrate app_${i} --database=replica_${i % 3} --noinput`).join("\n")}`;
      send(
        frame("tool.started", { call_id: "cz", name: "Bash", summary: "run migrations", input: { command, description: "Run every migration against each replica" } }),
        frame("approval.requested", { request_id: "rz", kind: "command", call_id: "cz", prompt: `Run the migration script against every replica database? ${"This touches production data. ".repeat(12)}`, options: [{ id: "allow", label: "Allow", kind: "allow" }, { id: "always", label: "Always allow", kind: "allow", standing: true }, { id: "deny", label: "Deny", kind: "deny" }] }),
        frame("session.state", { state: "waiting" }, null),
      );
    }
    if (request === "choice2" || request === "choice6") {
      const labels = ["main", "release-2.4", "Create a new branch named after the task", "hotfix/upload-retry", "develop", "experiment/new-client"];
      const count = request === "choice2" ? 2 : 6;
      send(frame("input.requested", { request_id: "rc", prompt: "Which branch should I push to? I found several candidates and want to be sure before pushing.", kind: "choice", options: labels.slice(0, count).map((label, i) => ({ id: `o${i}`, label })) }), frame("session.state", { state: "waiting" }, null));
    }
    if (request === "text") send(frame("input.requested", { request_id: "rt", prompt: "Which branch should I push to?", kind: "text" }), frame("session.state", { state: "waiting" }, null));
    if (request !== "none" && request !== "orphan") await ready();
    if (tray.endsWith("-open")) await openTray();
    if (request === "error-plan") {
      await this.type("Run the whole suite");
      window.__scene.store.setState({ send: () => Promise.resolve({ ok: false, reason: "gone", message: "This session no longer exists. It was closed on another device, so nothing typed here can reach it." }) });
      (button("Queue message") ?? button("Send message"))?.click();
      await sleep(200);
    }
    if (request === "orphan") {
      queue(1);
      await sleep(100);
      await openTray();
      button("Edit queued message")?.click();
      await sleep(200);
      const editor = document.querySelector("[data-tray] textarea");
      if (editor !== null) {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(editor, "an edit in progress that did not get saved\nwith a second line\nand a third");
        editor.dispatchEvent(new Event("input", { bubbles: true }));
      }
      await sleep(100);
      send(frame("queue.updated", { items: [{ command_id: "qx", text: "something else", by: "device-2", mode: "queue" }] }, null));
      await sleep(300);
    }
    if (request === "edit") {
      // A queued message open in its editor while a plan waits.
      button("Edit queued message")?.click();
      await sleep(250);
    }
    if (request === "send-menu") {
      await this.type("Actually use the helper");
      (button("Queue message") ?? button("Send message"))?.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true }));
      await sleep(250);
    }
    if (request === "attach-menu") {
      const attach = Array.from(document.querySelectorAll("button[aria-label='Attach']")).find((b) => b.getClientRects().length > 0);
      attach?.click();
      await sleep(250);
    }
    // The state is what was asked for, or there is nothing to measure: a check of a question with no question passes nothing.
    const dock = document.querySelector("[data-dock]");
    if (request !== "none" && dock === null) throw new Error(`no dock for ${request}`);
    if ((request === "choice2" || request === "choice6") && document.querySelectorAll("[data-choices] [data-option]").length !== (request === "choice2" ? 2 : 6)) throw new Error(`${request}: the choices are not drawn`);
    if (request === "orphan" && document.querySelector("[data-orphan]") === null) throw new Error("no unsaved edit");
    if (request === "edit" && document.querySelector("[data-tray] textarea") === null) throw new Error("no editor");
    if (request === "send-menu" && document.querySelector("[data-send-menu]") === null) throw new Error("the send menu did not open");
    if (request === "attach-menu" && document.querySelector("[data-attach-menu]") === null) throw new Error("the attach menu did not open");
    if (n > 0 && request !== "orphan" && document.querySelector("[data-tray]") === null) throw new Error("no tray");
    return { ok: true };
  },

  /** One cell of the grid, for a named check: the state, then the keyboard, home indicator and draft, at the current size. */
  async room(tray, request, kb, safe, draft) {
    await this.setup(tray, request);
    const [cell] = await this.cells([[kb, safe]], [draft]);
    return cell;
  },

  /** The grid: the scene each state is built over, and every size, keyboard, home indicator and draft to check it at. */
  GRID: {
    sizes: [[320, 568], [375, 603], [375, 667], [390, 600], [390, 664], [390, 753], [390, 844]],
    insets: [[0, 0], [0, 34], [260, 0], [260, 34], [336, 0], [336, 34]],
    drafts: ["empty", "one", "long"],
    trays: ["none", "q1", "q1-open", "q8-open"],
    requests: ["none", "tool", "plan", "choice2", "choice6", "text", "error-plan"],
    /** States checked once, not crossed with the trays: [tray, request, drafts]. */
    extra: [["q1", "orphan", ["empty", "one", "long"]], ["q1-open", "edit", ["empty", "one", "long"]], ["q1-open", "send-menu", [null]], ["q1", "attach-menu", [null]]],
  },

  /** The scene a state is built over: the plan ones start from the plan approval, the rest from an idle session. */
  sceneFor(request) {
    return ["plan", "error-plan", "orphan", "edit", "send-menu"].includes(request) ? "plan-approval" : "composer-empty";
  },

  /** Types into the message box as a person does. */
  async type(words) {
    const box = document.querySelector("textarea[aria-label='Message']");
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(box, words);
    box.dispatchEvent(new Event("input", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 60));
  },

  DRAFTS: {
    empty: "",
    one: "Can you also add a test for the empty-file case?",
    long: "Two things:\n1. Rename load_config to read_config everywhere.\n2. Keep the old name as a thin wrapper.\n3. a\n4. b\n5. c\n6. d\n7. e\n8. f\n9. g\n10. h\nRun the linter at the end.",
  },

  /** Checks every keyboard, home indicator and draft at the current size. `drafts` is a list of DRAFTS names (null: leave it). */
  async cells(insets, drafts) {
    const out = [];
    for (const draft of drafts) {
      if (draft !== null) await this.type(this.DRAFTS[draft]);
      for (const [kb, safe] of insets) {
        document.documentElement.style.setProperty("--keyboard-inset", `${kb}px`);
        document.documentElement.style.setProperty("--safe-bottom", `${safe}px`);
        await new Promise((resolve) => setTimeout(resolve, 140));
        await this.rest();
        out.push({ kb, safe, draft, ...this.cell(Math.max(kb, safe)) });
      }
    }
    return out;
  },

  /** Waits (up to a second) until the room is shared out and drawn: the same heights and the same tray twice in a row. */
  async rest() {
    const look = () => {
      const stack = document.querySelector(".sv-composer");
      const strip = document.querySelector("[data-tray] button[aria-controls]");
      return [stack?.getAttribute("style"), stack?.getAttribute("data-room"), strip?.getAttribute("aria-expanded"), document.querySelector("#sv-queue-list")?.getBoundingClientRect().height, document.querySelector("[data-composer-above]")?.getBoundingClientRect().height].join("|");
    };
    let last = look();
    for (let i = 0; i < 16; i++) {
      await new Promise((resolve) => setTimeout(resolve, 60));
      const now = look();
      if (now === last) return;
      last = now;
    }
  },

  /** The checks of one cell, with the keyboard (or the home indicator) `bottom` px tall. */
  cell(bottom) {
    const limit = window.innerHeight - bottom;
    const header = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0;
    const form = document.querySelector("form[aria-label='Composer']")?.getBoundingClientRect();
    const above = document.querySelector("[data-composer-above]");
    const seen = (el) => {
      const r = el.getBoundingClientRect();
      const hit = r.height > 0 && r.top + r.height / 2 < window.innerHeight ? document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2) : null;
      return { top: Math.round(r.top), bottom: Math.round(r.bottom), h: Math.round(r.height), hit: hit !== null && el.contains(hit) };
    };
    const fails = [];
    // D: the area above the bar scrolls (the stack could not fit): the answers must still be in view at rest.
    const scrolls = above !== null && above.scrollHeight > above.clientHeight + 1;
    const answers = Array.from(document.querySelectorAll("[data-dock-answers] [data-option]")).map((b) => ({ t: (b.textContent ?? "").trim().slice(0, 14), ...seen(b) }));
    // With a menu open in a room too short for everything (rule D), the answers may lose a few pixels to the top edge of the
    // scroll area: they must still be what a press at their middle lands on.
    const menuOpen = document.querySelector("[data-send-menu], [data-attach-menu]") !== null;
    for (const a of answers) {
      const whole = a.top >= header - 0.5 && a.bottom <= Math.min(limit, form?.top ?? limit) + 0.5;
      if (!(a.hit && a.h > 0 && (whole || (scrolls && menuOpen)))) fails.push(`answer ${a.t} ${a.top}..${a.bottom} hit=${a.hit}`);
    }
    // The bar's control row (the send or queue button, and attach) is above the keyboard and in view.
    for (const el of [document.querySelector("form[aria-label='Composer'] button[aria-label='Send message'], form[aria-label='Composer'] button[aria-label='Queue message']"), Array.from(document.querySelectorAll("button[aria-label='Attach']")).find((b) => b.getClientRects().length > 0)]) {
      if (el === null || el === undefined) continue;
      const s = seen(el);
      if (!(s.hit && s.bottom <= limit + 0.5 && s.top >= header - 0.5)) fails.push(`control ${el.getAttribute("aria-label")} ${s.top}..${s.bottom} limit=${Math.round(limit)} hit=${s.hit}`);
    }
    const box = document.querySelector("textarea[aria-label='Message']");
    if (box !== null) {
      const s = seen(box);
      if (!(s.h >= 30 && s.top >= header - 0.5 && s.bottom <= limit + 0.5)) fails.push(`box ${s.top}..${s.bottom} h=${s.h}`);
    }
    if (!scrolls) {
      // B, then C: the heading is whole, a question's choices keep one whole choice, an open list has room.
      const heading = document.querySelector("[data-dock-heading]");
      if (heading !== null && !seen(heading).hit) fails.push("heading hidden");
      // An editor open in the tray keeps its box and its buttons in view.
      for (const el of Array.from(document.querySelectorAll("[data-tray] [data-queued] textarea, [data-tray] [data-queued] button"))) {
        if (el.closest("[inert]") !== null || el.getClientRects().length === 0 || el.closest("[data-queued]")?.querySelector("textarea") === null) continue;
        if (!seen(el).hit) fails.push(`editor part hidden: ${el.tagName} ${(el.textContent ?? "").trim().slice(0, 12)}`);
      }
      const text = document.querySelector("[data-dock-text]");
      const choices = Array.from(document.querySelectorAll("[data-choices] [data-option]"));
      if (text !== null && choices.length > 0) {
        const t = text.getBoundingClientRect();
        const whole = choices.filter((c) => {
          const r = c.getBoundingClientRect();
          return r.top >= t.top - 0.5 && r.bottom <= t.bottom + 0.5 && seen(c).hit;
        });
        if (whole.length === 0) fails.push("no whole choice");
      }
    } else {
      // Everything else is reached by scrolling: the area is a scroll area that holds its whole content.
      const style = getComputedStyle(above);
      if (!/(auto|scroll)/.test(style.overflowY)) fails.push("overflows without scrolling");
    }
    const strip = document.querySelector("[data-tray] button[aria-controls]");
    if (strip !== null && !scrolls && !seen(strip).hit) fails.push("tray strip hidden");
    const list = document.querySelector("#sv-queue-list");
    if (strip !== null && strip.getAttribute("aria-expanded") === "true" && list !== null && list.getBoundingClientRect().height < 20) fails.push(`open list ${Math.round(list.getBoundingClientRect().height)} px`);
    // No focusable element that is drawn has no height (a squeezed list's rows must be out of the tab order).
    for (const el of Array.from(document.querySelectorAll("button, textarea, input, select, a[href], [tabindex='0']"))) {
      if (el.closest("[inert]") !== null || el.disabled === true || el.getClientRects().length === 0) continue;
      const r = el.getBoundingClientRect();
      let clipped = false;
      for (let p = el.parentElement; p !== null && !clipped; p = p.parentElement) {
        const o = getComputedStyle(p).overflowY;
        if (o === "hidden" || o === "clip") clipped = p.getBoundingClientRect().height < 1;
      }
      if (r.height < 1 || clipped) fails.push(`zero-height focusable ${el.tagName} ${el.getAttribute("aria-label") ?? (el.textContent ?? "").trim().slice(0, 20)}`);
    }
    const doc = document.documentElement;
    if (doc.scrollHeight > doc.clientHeight + 1 || window.scrollY !== 0) fails.push(`document scrolls ${doc.scrollHeight}/${doc.clientHeight} y=${window.scrollY}`);
    return { ok: fails.length === 0, scrolls, fails, answers: answers.map((a) => `${a.t}@${a.top}`).join(",") };
  },
};

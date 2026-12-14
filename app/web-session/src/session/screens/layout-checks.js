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

  /** Builds a state over the loaded scene: `tray` none | q1 | q1-open | q3-open | q8-open; `request` none | tool | plan |
   * choice2 | choice6 | text | error-plan | orphan | send-menu | attach-menu (the plan ones over the plan-approval scene),
   * with `+edit` for the first queued message open in its editor (pressed before any keyboard rises). */
  async setup(tray, state) {
    const [request, edit] = state.split("+");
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
    const n = { none: 0, q1: 1, "q1-open": 1, "q3-open": 3, "q8-open": 8 }[tray] ?? 0;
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
    if (edit === "edit") {
      // The first queued message open in its editor (it takes the focus), the keyboard not up yet.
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
    if (edit === "edit" && document.querySelector("[data-tray] [data-queued] textarea") === null) throw new Error("no editor");
    if (request === "send-menu" && document.querySelector("[data-send-menu]") === null) throw new Error("the send menu did not open");
    if (request === "attach-menu" && document.querySelector("[data-attach-menu]") === null) throw new Error("the attach menu did not open");
    if (n > 0 && request !== "orphan" && document.querySelector("[data-tray]") === null) throw new Error("no tray");
    return { ok: true };
  },

  /** One cell of the grid, for a named check: the state, then the keyboard, home indicator and draft, at the current size. */
  async room(tray, request, kb, safe, draft, font = 16) {
    await this.setup(tray, request);
    const [cell] = font === 16 ? await this.cells([[kb, safe]], [draft]) : (await this.cells([], [draft], { [font]: { insets: [[kb, safe]], drafts: [draft] } }));
    return cell;
  },

  /** Two queued messages open in their editors: the first opened, the keyboard up, then the last one's Edit pressed (the list
   * scrolled to it, as a person does). The one just opened has the focus and is whole, with its Save and Cancel. */
  async twoEditors(kb, safe) {
    const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
    await this.setup("q8-open", "none+edit");
    document.documentElement.style.setProperty("--keyboard-inset", `${kb}px`);
    document.documentElement.style.setProperty("--safe-bottom", `${safe}px`);
    await sleep(140);
    await this.rest();
    const list = document.querySelector("[data-tray-list]");
    if (list !== null) list.scrollTop = list.scrollHeight;
    await sleep(100);
    const last = Array.from(document.querySelectorAll("[data-tray] [data-queued]")).at(-1);
    last?.querySelector("button[aria-label='Edit queued message']")?.click();
    await sleep(250);
    await this.rest();
    const cell = this.cell(Math.max(kb, safe));
    const open = document.querySelectorAll("[data-tray] [data-queued] textarea").length;
    if (open !== 2) cell.fails.push(`${open} editors open, not 2`);
    if (last === undefined || document.activeElement !== last.querySelector("textarea")) cell.fails.push("the focus is not in the editor just opened");
    return { ...cell, ok: cell.fails.length === 0 };
  },

  /** The grid: the scene each state is built over, and every size, keyboard, home indicator and draft to check it at. */
  GRID: {
    sizes: [[320, 568], [375, 603], [375, 667], [390, 600], [390, 664], [390, 753], [390, 844]],
    insets: [[0, 0], [0, 34], [260, 0], [260, 34], [336, 0], [336, 34]],
    drafts: ["empty", "one", "long"],
    trays: ["none", "q1", "q1-open", "q8-open"],
    requests: ["none", "tool", "plan", "choice2", "choice6", "text", "error-plan"],
    /** States checked once, not crossed with the trays: [tray, request, drafts]. */
    extra: [
      ["q1", "orphan", ["empty", "one", "long"]],
      // A queued message being edited, with each kind of request, in trays of 1, 3 and 8 (the keyboard rises after Edit).
      ...["none", "tool", "plan", "choice6", "text"].flatMap((request) => ["q1-open", "q3-open", "q8-open"].map((tray) => [tray, `${request}+edit`, ["empty", "one", "long"]])),
      ["q1-open", "send-menu", [null]],
      ["q1", "attach-menu", [null]],
    ],
    /** A 20 px root font (text scaling): every state again at these keyboards, home indicators and drafts. */
    fonts: { 20: { insets: [[0, 34], [260, 0], [336, 34]], drafts: ["one"] } },
  },

  /** The scene a state is built over: the plan ones start from the plan approval, the rest from an idle session. */
  sceneFor(state) {
    return ["plan", "error-plan", "orphan", "send-menu"].includes(state.split("+")[0]) ? "plan-approval" : "composer-empty";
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

  /** Checks every keyboard, home indicator and draft at the current size, then the root fonts in `fonts` ({ px: { insets,
   * drafts } }). `drafts` is a list of DRAFTS names (null: leave the draft as it is). */
  async cells(insets, drafts, fonts = {}) {
    const out = [];
    const run = async (font, insetList, draftList) => {
      document.documentElement.style.fontSize = font === 16 ? "" : `${font}px`;
      for (const draft of draftList) {
        if (draft !== null) await this.type(this.DRAFTS[draft]);
        for (const [kb, safe] of insetList) {
          document.documentElement.style.setProperty("--keyboard-inset", `${kb}px`);
          document.documentElement.style.setProperty("--safe-bottom", `${safe}px`);
          await new Promise((resolve) => setTimeout(resolve, 140));
          await this.rest();
          out.push({ kb, safe, draft, font, ...this.cell(Math.max(kb, safe)) });
        }
      }
    };
    await run(16, insets, drafts);
    // The keyboard goes down between fonts, as it does when the person changes the text size.
    for (const [font, cut] of Object.entries(fonts)) await run(Number(font), cut.insets, drafts.includes(null) ? [null] : cut.drafts);
    document.documentElement.style.fontSize = "";
    return out;
  },

  /** Waits (up to a second) until the room is shared out and drawn: the same heights and the same tray twice in a row. */
  async rest() {
    const look = () => {
      const stack = document.querySelector(".sv-composer");
      const strip = document.querySelector("[data-tray] button[aria-controls]");
      return [stack?.getAttribute("style"), stack?.getAttribute("data-room"), strip?.getAttribute("aria-expanded"), document.querySelector("#sv-queue-list")?.getBoundingClientRect().height, document.querySelector("[data-composer-above]")?.getBoundingClientRect().height].join("|");
    };
    // Stable for two looks in a row, 80 ms apart: longer than the room's own second look after a change (120 ms).
    let last = look();
    let same = 0;
    for (let i = 0; i < 20 && same < 2; i++) {
      await new Promise((resolve) => setTimeout(resolve, 80));
      const now = look();
      same = now === last ? same + 1 : 0;
      last = now;
    }
  },

  /** The checks of one cell, with the keyboard (or the home indicator) `bottom` px tall. */
  cell(bottom) {
    const limit = window.innerHeight - bottom;
    const header = document.querySelector("header")?.getBoundingClientRect().bottom ?? 0;
    const form = document.querySelector("form[aria-label='Composer']")?.getBoundingClientRect();
    const above = document.querySelector("[data-composer-above]");
    const fails = [];
    // The part of the window an element can be seen in: under the header, above the keyboard (and, for what sits above the
    // bar, above the bar), and inside every ancestor that clips or scrolls it, at that ancestor's scroll position now.
    const visible = (el, overBar) => {
      let top = header;
      let bottom = overBar && form !== undefined ? Math.min(limit, form.top) : limit;
      let left = 0;
      let right = window.innerWidth;
      for (let p = el.parentElement; p !== null && p !== document.body; p = p.parentElement) {
        const style = getComputedStyle(p);
        if (style.overflowX === "visible" && style.overflowY === "visible") continue;
        const r = p.getBoundingClientRect();
        top = Math.max(top, r.top + p.clientTop);
        bottom = Math.min(bottom, r.top + p.clientTop + p.clientHeight);
        left = Math.max(left, r.left + p.clientLeft);
        right = Math.min(right, r.left + p.clientLeft + p.clientWidth);
      }
      return { top, bottom, left, right };
    };
    // Whole: its box lies inside what can be seen of it, and a press at its middle and near each corner lands on it.
    const whole = (el, overBar = true) => {
      const r = el.getBoundingClientRect();
      const v = visible(el, overBar);
      const inside = r.height > 0 && r.top >= v.top - 0.5 && r.bottom <= v.bottom + 0.5 && r.left >= v.left - 0.5 && r.right <= v.right + 0.5;
      // 30% in from each corner: inside a round button too (its corners are off its circle), and at most a few px into a wide one.
      const inset = Math.min(r.width, r.height) * 0.3;
      const points = [
        [r.left + r.width / 2, r.top + r.height / 2],
        [r.left + inset, r.top + inset],
        [r.right - inset, r.top + inset],
        [r.left + inset, r.bottom - inset],
        [r.right - inset, r.bottom - inset],
      ];
      let missed = "";
      const hits = inside && points.every(([x, y]) => {
        const at = document.elementFromPoint(x, y);
        if (at !== null && el.contains(at)) return true;
        missed = `${Math.round(x)},${Math.round(y)} hits ${at === null ? "nothing" : `${at.tagName.toLowerCase()} "${(at.getAttribute("aria-label") ?? at.textContent ?? "").trim().slice(0, 14)}"`}`;
        return false;
      });
      return { ok: inside && hits, missed, top: Math.round(r.top), bottom: Math.round(r.bottom), seenTop: Math.round(v.top), seenBottom: Math.round(v.bottom) };
    };
    const name = (el) => (el.getAttribute("aria-label") ?? (el.textContent ?? "").trim()).slice(0, 16);
    const need = (el, label, overBar = true) => {
      const w = whole(el, overBar);
      if (!w.ok) fails.push(`${label} ${name(el)} ${w.top}..${w.bottom} seen ${w.seenTop}..${w.seenBottom}${w.missed === "" ? "" : ` at ${w.missed}`}`);
    };
    // D: the area above the bar scrolls (the stack could not fit). The checks below run at its resting position.
    const scrolls = above !== null && above.scrollHeight > above.clientHeight + 1;
    const menuOpen = document.querySelector("[data-send-menu], [data-attach-menu]") !== null;
    // A queued message open in its editor, with the focus in it: the person is typing there.
    // With several open, the one with the focus (the person is typing there), else the first.
    const editor = document.activeElement?.matches?.("[data-tray] [data-queued] textarea") ? document.activeElement : document.querySelector("[data-tray] [data-queued] textarea");
    const typing = editor !== null && editor.closest("[inert]") === null;
    // B: every answer whole (in D too). With an editor open in a room too short for both (D), the editor comes first and
    // the answers must be reachable by scrolling, which a scroll area holding them is.
    const answers = Array.from(document.querySelectorAll("[data-dock-answers] [data-option]"));
    // What cannot be: in D, a part taller than the whole area above the bar cannot be in view whole. It is then owed only to
    // be in the area (reachable by scrolling), and the cell says so (`short`): a 320x568 view with the keyboard up and a
    // 20 px font, a menu open over a request on a short phone. Only once the request's text has given way completely (it is
    // not drawn, or a question's text is down to its floor, one whole choice): until then the text still had room to give,
    // and the part is owed whole as everywhere else, so this cannot hide a text that kept room it should have given up.
    const short = [];
    const rem = parseFloat(getComputedStyle(document.documentElement).fontSize) || 16;
    const textEl = document.querySelector("[data-dock-text]");
    const firstChoice = textEl?.querySelector("[data-choices] [data-option]") ?? null;
    const textGone = textEl === null || textEl.getClientRects().length === 0 || textEl.clientHeight < 1 || (firstChoice !== null && textEl.clientHeight <= firstChoice.offsetHeight + 0.5 * rem + 1);
    const fitsArea = (first, last) => !scrolls || !textGone || last.getBoundingClientRect().bottom - first.getBoundingClientRect().top <= above.clientHeight + 0.5;
    // At rest the area shows its bottom: the dock's own bottom (its padding and border under the answers) is in what must fit.
    const dockBox = document.querySelector("[data-dock]");
    const answersFit = answers.length === 0 || dockBox === null || fitsArea(answers[0], dockBox);
    if (!answersFit) short.push("answers");
    if (!(scrolls && typing) && answersFit) for (const a of answers) need(a, "answer");
    // A: the bar's control row (send or queue, and attach) whole above the keyboard, and a line of the box.
    for (const el of [document.querySelector("form[aria-label='Composer'] button[aria-label='Send message'], form[aria-label='Composer'] button[aria-label='Queue message']"), Array.from(document.querySelectorAll("button[aria-label='Attach']")).find((b) => b.getClientRects().length > 0)]) {
      if (el !== null && el !== undefined) need(el, "control", false);
    }
    const box = document.querySelector("textarea[aria-label='Message']");
    if (box !== null) {
      const r = box.getBoundingClientRect();
      if (!(r.height >= 30 && r.top >= header - 0.5 && r.bottom <= limit + 0.5)) fails.push(`box ${Math.round(r.top)}..${Math.round(r.bottom)} h=${Math.round(r.height)}`);
    }
    // B: the heading whole, and a question keeps one whole choice (in D too; a menu the person opened, or an editor being
    // typed in, may take them). In D the heading is owed only where it can be: when the dock from its heading to its answers
    // fits the area above the bar at all (a 320x568 view with the keyboard up and a 20 px font has no such room), and only
    // once the text has given way completely (as above).
    const dockEl = document.querySelector("[data-dock]");
    const headingFits = dockEl === null || !scrolls || !textGone || (() => {
      const h = dockEl.querySelector("[data-dock-heading]").getBoundingClientRect();
      return dockEl.getBoundingClientRect().bottom - h.top <= above.clientHeight + 0.5;
    })();
    if (!headingFits) short.push("heading");
    if (!(scrolls && (menuOpen || typing)) && headingFits) {
      const heading = document.querySelector("[data-dock-heading]");
      if (heading !== null) need(heading, "heading");
      const choices = Array.from(document.querySelectorAll("[data-choices] [data-option]"));
      if (choices.length > 0 && !choices.some((c) => whole(c).ok)) {
        const t = document.querySelector("[data-dock-text]");
        const seen = choices.map((c) => whole(c)).map((w) => `${w.top}..${w.bottom} seen ${w.seenTop}..${w.seenBottom}${w.missed === "" ? "" : ` at ${w.missed}`}`).join(", ");
        fails.push(`no whole choice (${seen}; text ${t?.scrollTop}/${t?.clientHeight}/${t?.scrollHeight} max ${document.querySelector(".sv-composer")?.style.getPropertyValue("--sv-text-max")})`);
      }
    }
    // A question with room for its prompt and first choice shows them from the top: it is scrolled to its choice only while
    // the room is short (nobody scrolls it in a cell).
    if (firstChoice !== null && textEl.getClientRects().length > 0 && textEl.scrollTop > 0) {
      const end = firstChoice.getBoundingClientRect().bottom - textEl.getBoundingClientRect().top + textEl.scrollTop + 0.25 * rem;
      if (end + 0.5 <= textEl.clientHeight) fails.push(`question scrolled ${Math.round(textEl.scrollTop)} px though its prompt and first choice fit (${Math.round(end)} of ${textEl.clientHeight})`);
    }
    // 1: an editor open in the tray, whole with its Save and Cancel.
    if (typing) {
      const row = editor.closest("[data-queued]");
      if (fitsArea(row, row)) {
        need(editor, "editor");
        for (const b of Array.from(row.querySelectorAll("button"))) if (b.getClientRects().length > 0) need(b, "editor button");
      } else short.push("editor");
    }
    if (scrolls && !/(auto|scroll)/.test(getComputedStyle(above).overflowY)) fails.push("overflows without scrolling");
    // A: nothing the composer draws is under the header, and room.ts's own reckoning agrees with what is drawn (it said the
    // stack fits, and the area above the bar does not have to scroll).
    const stack = document.querySelector(".sv-composer");
    if (stack !== null && stack.getBoundingClientRect().top < header - 0.5) fails.push(`composer under the header ${Math.round(stack.getBoundingClientRect().top)} < ${Math.round(header)}`);
    if (stack?.getAttribute("data-room") === "fits" && scrolls) fails.push("room.ts said it fits, and the area scrolls");
    const strip = document.querySelector("[data-tray] button[aria-controls]");
    if (strip !== null && !scrolls) need(strip, "tray strip");
    // aria-expanded says what is drawn: an open list has room for a row.
    const list = document.querySelector("#sv-queue-list");
    if (strip !== null && strip.getAttribute("aria-expanded") === "true" && list !== null && list.getBoundingClientRect().height < 20) fails.push(`open list ${Math.round(list.getBoundingClientRect().height)} px`);
    // One count of the queue: the request's heading says it only when the strip is not drawn.
    if (strip !== null && document.querySelector("[data-queued-hidden]") !== null) fails.push("queue counted twice");
    // No focusable element that is drawn has no height (a squeezed list's rows must be out of the tab order).
    for (const el of Array.from(document.querySelectorAll("button, textarea, input, select, a[href], [tabindex='0']"))) {
      if (el.closest("[inert]") !== null || el.disabled === true || el.getClientRects().length === 0) continue;
      const r = el.getBoundingClientRect();
      let clipped = false;
      for (let p = el.parentElement; p !== null && !clipped; p = p.parentElement) {
        const o = getComputedStyle(p).overflowY;
        if (o !== "visible") clipped = p.clientHeight < 1 && p.getBoundingClientRect().height < 1;
      }
      if (r.height < 1 || clipped) fails.push(`zero-height focusable ${el.tagName} ${name(el)}`);
    }
    const doc = document.documentElement;
    if (doc.scrollHeight > doc.clientHeight + 1 || window.scrollY !== 0) fails.push(`document scrolls ${doc.scrollHeight}/${doc.clientHeight} y=${window.scrollY}`);
    return { ok: fails.length === 0, scrolls, typing, short, fails, answers: answers.map((a) => `${name(a)}@${Math.round(a.getBoundingClientRect().top)}`).join(",") };
  },
};

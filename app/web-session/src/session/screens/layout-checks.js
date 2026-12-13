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
    for (const button of Array.from(document.querySelectorAll("main button[aria-expanded='false']"))) button.click();
    await settle();
    seen.push(doc());
    document.querySelector("textarea[aria-label='Message']")?.focus();
    await settle();
    seen.push(doc());
    document.querySelector("main button[aria-expanded]")?.click();
    await settle();
    seen.push(doc());
    const ok = seen.every((s) => s.scrollHeight <= s.clientHeight && s.scrollY === 0);
    return { ok, seen };
  },

  /** The timeline is at its end, and "Jump to latest" is not offered. */
  atEnd() {
    const main = document.querySelector("main[aria-label='Timeline']");
    if (main === null) return { ok: false, why: "no timeline" };
    const fromEnd = Math.round(main.scrollHeight - main.scrollTop - main.clientHeight);
    const jump = Array.from(document.querySelectorAll("button")).some((b) => (b.textContent ?? "").includes("Jump to latest"));
    return { ok: fromEnd <= 2 && !jump, fromEnd, jump };
  },
};

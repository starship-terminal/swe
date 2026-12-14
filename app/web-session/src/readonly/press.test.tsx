// What one press of Continue in SWE may do, and what the bar says after it. Every guard here has a test that fails without it.
import { act } from "react";
import { describe, expect, it, vi } from "vitest";

import { afterSettle, attachedRow, bar, barText, click, continueButton, flip, hasBox, isOff, mount, observed, posts, q, ROWS, settle, showRow, text } from "./harness";

const ok = (m: ReturnType<typeof mount>) => m.transport.on("/control", () => ({ status: 200, body: { ok: true, note: "continued in SWE" } }), "POST");
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const mounted = (continueWaitMs = 60) => mount({ props: { continueWaitMs } });
const pointerDown = (b: Element) => act(() => void b.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true })));
const mouseClick = (b: Element) => settle(() => void b.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 })));

describe("one command per press", () => {
  it("posts once when the button is pressed twice in the same moment", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    const b = continueButton(m) as HTMLButtonElement;
    await settle(() => {
      b.click();
      b.click();
    });
    expect(posts(m, "control")).toHaveLength(1);
  });

  it("posts nothing while the post is out, and keeps the focus on the button", async () => {
    const m = mounted();
    m.transport.on("/control", () => new Promise<never>(() => {}), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    const b = continueButton(m) as HTMLButtonElement;
    b.focus();
    await click(b);
    expect(isOff(b)).toBe(true);
    expect(b.disabled).toBe(false);
    expect(document.activeElement).toBe(b);
    await click(b);
    expect(posts(m, "control")).toHaveLength(1);
  });

  it("sends a fresh command id for each press", async () => {
    const m = mounted();
    m.transport.on("/control", () => ({ status: 409, body: { error: { code: "session_in_use", message: "claude still has this session open in a terminal (pid 4242); quit it there, then continue here" } } }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    await afterSettle();
    await click(continueButton(m));
    expect(posts(m, "control").map((p) => p["command_id"])).toEqual(["id1", "id2"]);
  });
});

describe("the press and settle rules", () => {
  it("keeps the button off for the settle after the bar shows, and a click then posts nothing", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    expect(isOff(continueButton(m))).toBe(true);
    await click(continueButton(m));
    expect(posts(m, "control")).toHaveLength(0);
    await afterSettle();
    expect(isOff(continueButton(m))).toBe(false);
  });

  it("settles again when the bar says something else", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    expect(isOff(continueButton(m))).toBe(false);
    await flip(m, observed({ kept: true, tmux: "swe-ab12cd" }));
    expect(isOff(continueButton(m))).toBe(true);
    await afterSettle();
    expect(isOff(continueButton(m))).toBe(false);
  });

  it("forgets what the last bar's press did when the bar says something else", async () => {
    const m = mounted();
    m.transport.on("/control", () => ({ status: 409, body: { error: { code: "not_idle", message: "session is mid-turn; try again when it is idle" } } }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(q(m.el, '[role="alert"]')).not.toBeNull();
    await flip(m, observed({ kept: true, tmux: "swe-ab12cd" }));
    expect(q(m.el, '[role="alert"]')).toBeNull();
  });

  it("does not take a click whose pointer went down somewhere else", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await mouseClick(continueButton(m) as HTMLElement);
    expect(posts(m, "control")).toHaveLength(0);
    pointerDown(continueButton(m) as HTMLElement);
    await mouseClick(continueButton(m) as HTMLElement);
    expect(posts(m, "control")).toHaveLength(1);
  });

  it("forgets a pointer that went down on the old bar's button when the bar says something else", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    pointerDown(continueButton(m) as HTMLElement);
    await flip(m, observed({ kept: true, tmux: "swe-ab12cd" }));
    await afterSettle();
    await mouseClick(continueButton(m) as HTMLElement);
    expect(posts(m, "control")).toHaveLength(0);
  });

  it("does not take a pointer that went down while the button was off", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    pointerDown(continueButton(m) as HTMLElement);
    await afterSettle();
    await mouseClick(continueButton(m) as HTMLElement);
    expect(posts(m, "control")).toHaveLength(0);
  });

  it("does not take a click from a key that went down while the button was off", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    const b = continueButton(m) as HTMLButtonElement;
    act(() => void b.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })));
    await afterSettle();
    await click(b);
    expect(posts(m, "control")).toHaveLength(0);
    await click(b);
    expect(posts(m, "control")).toHaveLength(1);
  });

  it("does not take a held key's repeats", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    const repeat = new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true, repeat: true });
    act(() => void continueButton(m)?.dispatchEvent(repeat));
    expect(repeat.defaultPrevented).toBe(true);
  });

  it("starts no wait for an answer that comes after the button is gone", async () => {
    const m = mounted(77);
    let answer: (value: { status: number; body: unknown }) => void = () => {};
    m.transport.on("/control", () => new Promise((resolve) => (answer = resolve)), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    await flip(m, attachedRow());
    const spy = vi.spyOn(globalThis, "setTimeout");
    await settle(() => answer({ status: 202, body: { ok: true, queued: true } }));
    expect(spy.mock.calls.filter((call) => call[1] === 77)).toHaveLength(0);
    spy.mockRestore();
  });

  it("drops an answer that comes after the button is gone", async () => {
    const m = mounted();
    let answer: (value: { status: number; body: unknown }) => void = () => {};
    m.transport.on("/control", () => new Promise((resolve) => (answer = resolve)), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    await flip(m, attachedRow());
    await settle(() => answer({ status: 202, body: { ok: true, queued: true } }));
    await act(async () => void (await wait(90)));
    expect(bar(m)).toBeNull();
    expect(hasBox(m)).toBe(true);
    expect(text(m.el)).not.toContain("Waiting for it to answer");
  });
});

describe("a button that changes what it does", () => {
  it("settles again when it becomes Try again, so the second click of a double click posts nothing", async () => {
    const m = mounted();
    m.transport.on("/control", () => ({ status: 409, body: { error: { code: "not_idle", message: "session is mid-turn; try again when it is idle" } } }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    const b = continueButton(m) as HTMLButtonElement;
    await settle(() => b.click());
    expect(continueButton(m)?.textContent).toBe("Try again");
    expect(isOff(continueButton(m))).toBe(true);
    await click(continueButton(m));
    expect(posts(m, "control")).toHaveLength(1);
    await afterSettle();
    expect(isOff(continueButton(m))).toBe(false);
    await click(continueButton(m));
    expect(posts(m, "control")).toHaveLength(2);
  });

  it("settles again after a lost answer too", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    m.transport.down = true;
    await click(continueButton(m));
    expect(continueButton(m)?.textContent).toBe("Try again");
    expect(isOff(continueButton(m))).toBe(true);
  });
});

describe("a post that is still out when the bar changes", () => {
  it("keeps showing it: the press is not forgotten, and its answer is still shown", async () => {
    const m = mounted();
    let answer: (value: { status: number; body: unknown }) => void = () => {};
    m.transport.on("/control", () => new Promise((resolve) => (answer = resolve)), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(barText(m)).toContain("Continuing in SWE.");
    await flip(m, observed({ kept: true, tmux: "swe-ab12cd" }));
    expect(barText(m)).toContain("Continuing in SWE.");
    await settle(() => answer({ status: 409, body: { error: { code: "not_idle", message: "session is mid-turn; try again when it is idle" } } }));
    expect(text(q(m.el, '[role="alert"]'))).toBe("session is mid-turn; try again when it is idle.");
  });

  it("clears its wait for the row when the bar goes away", async () => {
    const m = mounted(83);
    m.transport.on("/control", () => ({ status: 202, body: { ok: true, queued: true } }), "POST");
    await showRow(m, ROWS.machine());
    await afterSettle();
    const set = vi.spyOn(globalThis, "setTimeout");
    const clear = vi.spyOn(globalThis, "clearTimeout");
    await click(continueButton(m));
    const wait = set.mock.results[set.mock.calls.findIndex((call) => call[1] === 83)]?.value;
    expect(wait).toBeDefined();
    await flip(m, attachedRow());
    expect(clear.mock.calls.map((call) => call[0])).toContain(wait);
    set.mockRestore();
    clear.mockRestore();
  });
});

describe("what the bar says after a press", () => {
  it("shows the hub's refusal by name when the session has no keeper", async () => {
    const m = mounted();
    m.transport.on("/control", () => ({ status: 422, body: { error: { code: "keeper_only", message: "gemini has no structured session protocol SWE can drive" } } }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(text(q(m.el, '[role="alert"]'))).toBe("gemini has no structured session protocol SWE can drive.");
    // The code is for tests and tools, not for the person: it is on the alert as data, not in the words.
    expect(barText(m)).not.toContain("keeper_only");
    expect(q(m.el, "[data-refusal-code]")?.getAttribute("data-refusal-code")).toBe("keeper_only");
  });

  it("shows the hub's refusal as sent, its code as data only, and a Try again", async () => {
    const m = mounted();
    m.transport.on("/control", () => ({ status: 409, body: { error: { code: "session_in_use", message: "claude still has this session open in a terminal (pid 4242); quit it there, then continue here" } } }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(text(q(m.el, '[role="alert"]'))).toBe("claude still has this session open in a terminal (pid 4242); quit it there, then continue here.");
    expect(barText(m)).not.toContain("session_in_use");
    expect(q(m.el, "[data-refusal-code]")?.getAttribute("data-refusal-code")).toBe("session_in_use");
    expect(continueButton(m)?.textContent).toBe("Try again");
    await afterSettle();
    expect(isOff(continueButton(m))).toBe(false);
  });

  it("shows a hub refusal as text, never as markup", async () => {
    const m = mounted();
    const hostile = '<img src=x onerror="alert(1)"> **bold**';
    m.transport.on("/control", () => ({ status: 422, body: { error: { code: "not_attachable", message: hostile } } }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(q(m.el, "img")).toBeNull();
    expect(text(q(m.el, '[role="alert"]'))).toBe(`${hostile}`);
  });

  it("says the session may or may not have been continued when the hub did not answer", async () => {
    const m = mounted();
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    m.transport.down = true;
    await click(continueButton(m));
    expect(text(q(m.el, '[role="alert"]'))).toContain("may or may not have been continued");
    expect(continueButton(m)?.textContent).toBe("Try again");
  });

  it("does not call a server error a refusal: it says the session may or may not have been continued", async () => {
    const m = mounted();
    m.transport.on("/control", () => ({ status: 502, body: undefined }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(text(q(m.el, '[role="alert"]'))).toContain("may or may not have been continued");
    expect(text(q(m.el, '[role="alert"]'))).toContain("The hub answered 502.");
    expect(continueButton(m)?.textContent).toBe("Try again");
  });

  it("says this device is not signed in on a 401, and posts the press once", async () => {
    const m = mounted();
    m.transport.on("/control", () => ({ status: 401, body: {} }), "POST");
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(text(q(m.el, '[role="alert"]'))).toBe("This device is not signed in to the hub.");
    expect(posts(m, "control")).toHaveLength(1);
  });

  it("says another machine was asked, then that it has not answered, and lets the person press again", async () => {
    const m = mounted(50);
    m.transport.on("/control", () => ({ status: 202, body: { ok: true, queued: true } }), "POST");
    await showRow(m, ROWS.machine());
    await afterSettle();
    await click(continueButton(m));
    expect(barText(m)).toContain("Asked studio to continue this session. Waiting for it to answer.");
    expect(isOff(continueButton(m))).toBe(true);
    await act(async () => void (await wait(90)));
    expect(barText(m)).toContain("studio has not answered. Nothing has changed here yet.");
    expect(isOff(continueButton(m))).toBe(false);
  });

  it("says the hub took it but the row did not change, after the wait, and lets the person press again", async () => {
    const m = mounted(50);
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    expect(barText(m)).toContain("Continuing in SWE.");
    await act(async () => void (await wait(90)));
    expect(barText(m)).toContain("The hub said it continued this session, but this view has not seen it change.");
    expect(isOff(continueButton(m))).toBe(false);
  });

  it("goes live when the row changes while the hub's answer is still being waited for", async () => {
    const m = mounted(50);
    ok(m);
    await showRow(m, ROWS.terminal());
    await afterSettle();
    await click(continueButton(m));
    await flip(m, attachedRow());
    expect(bar(m)).toBeNull();
    expect(hasBox(m)).toBe(true);
    await act(async () => void (await wait(90)));
    expect(hasBox(m)).toBe(true);
  });
});

describe("the hub's words", () => {
  it("shows a read-only reason as text, whatever it holds", async () => {
    const m = mounted();
    const hostile = '<img src=x onerror="alert(1)"> **not bold** [a link](javascript:alert(1))';
    await showRow(m, observed({ control: "read_only", control_reason: hostile }));
    expect(q(m.el, "img")).toBeNull();
    expect(q(m.el, "a")).toBeNull();
    expect(text(q(m.el, '[data-untrusted="reason"]'))).toBe(hostile);
  });

  it("cuts a reason that is far too long, and says how much was left out", async () => {
    const m = mounted();
    await showRow(m, observed({ control: "read_only", control_reason: "x".repeat(5000) }));
    expect(text(q(m.el, '[data-untrusted="reason"]')).length).toBeLessThanOrEqual(1001);
    expect(barText(m)).toContain("4,000 more characters not shown.");
  });

  it("says the generic sentence only when the hub sent no reason", async () => {
    const m = mounted();
    await showRow(m, observed({ control: "read_only" }));
    expect(text(q(m.el, '[data-untrusted="reason"]'))).toBe("This session cannot be controlled from here.");
  });

  it("draws a machine's name as clean text, cut", async () => {
    const m = mounted();
    await showRow(m, observed({ remote: true, machine_id: `‮evil${" ".repeat(5)}studio ${"m".repeat(80)}` }));
    const said = text(q(m.el, '[data-untrusted="reason"]'));
    expect(said.startsWith("Started in a terminal on evil studio mmm")).toBe(true);
    expect(said).not.toContain("‮");
    expect(said.length).toBeLessThan(90);
  });
});

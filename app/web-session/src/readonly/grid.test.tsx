// The state table of docs/specs/G21-readonly.md: each read-only cause crossed with idle, a turn running, a lost
// connection, the first load, and a second device continuing the session first. One test per cell.
import { describe, expect, it } from "vitest";

import { NO_KEEPER, observed, afterSettle, attachedRow, bar, barText, CAUSES, click, continueButton, flip, hasBox, isOff, mount, posts, q, ROWS, SENTENCE, settle, showRow, text, type Cause } from "./harness";

const OFFERED: Record<Cause, boolean> = { hub: true, terminal: true, "terminal-no-resume": false, "terminal-no-keeper": false, tmux: true, machine: true };

function accept(m: ReturnType<typeof mount>, cause: Cause): void {
  // A session on another machine is passed on (202); a local one is taken (200).
  m.transport.on("/control", () => (cause === "machine" ? { status: 202, body: { ok: true, queued: true } } : { status: 200, body: { ok: true, note: "continued in SWE" } }), "POST");
}

describe.each(CAUSES)("read-only: %s", (cause) => {
  describe("idle", () => {
    it("says why in place of the box, with the hub's words as they arrived", async () => {
      const m = mount();
      await showRow(m, ROWS[cause]());
      expect(hasBox(m)).toBe(false);
      expect(text(q(m.el, '[data-composer="read-only"] [role="status"]'))).toBe(SENTENCE[cause]);
      expect(q(m.el, '[data-composer="read-only"]')?.getAttribute("data-composer")).toBe("read-only");
    });

    it(OFFERED[cause] ? "offers Continue in SWE, and one press posts one attach command" : "offers no button", async () => {
      const m = mount();
      accept(m, cause);
      await showRow(m, ROWS[cause]());
      await afterSettle();
      if (!OFFERED[cause]) {
        expect(continueButton(m)).toBeNull();
        return;
      }
      expect(isOff(continueButton(m))).toBe(false);
      await click(continueButton(m));
      expect(posts(m, "control")).toEqual([{ op: "attach", mode: "auto", keeper_only: true, command_id: "id1" }]);
    });

    if (OFFERED[cause]) {
      it("goes live without a reload when the row says attached, with the earlier history still above", async () => {
        const m = mount();
        accept(m, cause);
        await showRow(m, ROWS[cause]());
        await afterSettle();
        await click(continueButton(m));
        expect(barText(m)).toContain(cause === "machine" ? "Asked studio to continue this session. Waiting for it to answer." : "Continuing in SWE.");
        expect(isOff(continueButton(m))).toBe(true);
        await flip(m, attachedRow());
        expect(bar(m)).toBeNull();
        expect(hasBox(m)).toBe(true);
        expect(m.store.getState().session.items.length).toBeGreaterThan(0);
      });
    }
  });

  describe("a turn running", () => {
    it(OFFERED[cause] ? "shows the hub's refusal as sent, and a second press is a new command" : "still has no button", async () => {
      const m = mount();
      await showRow(m, ROWS[cause](), { state: "running", open_turn: "t9" });
      await afterSettle();
      if (!OFFERED[cause]) {
        expect(continueButton(m)).toBeNull();
        return;
      }
      m.transport.on("/control", () => ({ status: 409, body: { error: { code: "not_idle", message: "session is mid-turn; try again when it is idle" } } }), "POST");
      await click(continueButton(m));
      expect(text(q(m.el, '[data-composer="read-only"] [role="alert"]'))).toBe("session is mid-turn; try again when it is idle.");
      expect(text(bar(m))).not.toContain("not_idle");
      expect(q(m.el, "[data-refusal-code]")?.getAttribute("data-refusal-code")).toBe("not_idle");
      expect(continueButton(m)?.textContent).toBe("Try again");
      expect(hasBox(m)).toBe(false);
      // The button became Try again: it settles again before it can be pressed.
      await afterSettle();
      await click(continueButton(m));
      expect(posts(m, "control").map((p) => p["command_id"])).toEqual(["id1", "id2"]);
    });
  });

  describe("reconnect", () => {
    it("keeps the bar from the last row, and the button is off, with the connection's sentence, until the hub is back", async () => {
      const m = mount();
      accept(m, cause);
      await showRow(m, ROWS[cause]());
      await afterSettle();
      await settle(() => m.environment.goOffline());
      expect(text(bar(m))).toContain(SENTENCE[cause]);
      if (!OFFERED[cause]) {
        expect(continueButton(m)).toBeNull();
        return;
      }
      expect(isOff(continueButton(m))).toBe(true);
      expect(text(bar(m))).toContain("You are offline. Reconnect to do this.");
      await click(continueButton(m));
      expect(posts(m, "control")).toHaveLength(0);
    });
  });

  describe("snapshot", () => {
    it("draws no bar before the first row, then the bar with the button off until it settles", async () => {
      const m = mount();
      expect(bar(m)).toBeNull();
      await showRow(m, ROWS[cause]());
      expect(bar(m)).not.toBeNull();
      if (!OFFERED[cause]) return;
      expect(isOff(continueButton(m))).toBe(true);
      await afterSettle();
      expect(isOff(continueButton(m))).toBe(false);
    });
  });

  describe("a second device continued it first", () => {
    it("takes the bar away and forgets this device's pending press when the row flips", async () => {
      const m = mount();
      // This device's post never answers: the other device's continue wins while it waits.
      m.transport.on("/control", () => new Promise<never>(() => {}), "POST");
      await showRow(m, ROWS[cause]());
      await afterSettle();
      if (OFFERED[cause]) await click(continueButton(m));
      await flip(m, attachedRow());
      expect(bar(m)).toBeNull();
      expect(hasBox(m)).toBe(true);
    });

    it("is not undone by this device's own late answer", async () => {
      if (!OFFERED[cause]) return;
      const m = mount();
      let answer: (value: { status: number; body: unknown }) => void = () => {};
      m.transport.on("/control", () => new Promise((resolve) => (answer = resolve)), "POST");
      await showRow(m, ROWS[cause]());
      await afterSettle();
      await click(continueButton(m));
      await flip(m, attachedRow());
      await settle(() => answer({ status: 409, body: { error: { code: "not_idle", message: "session is mid-turn; try again when it is idle" } } }));
      expect(bar(m)).toBeNull();
      expect(hasBox(m)).toBe(true);
      expect(text(m.el)).not.toContain("mid-turn");
    });
  });
});

describe("read-only: a harness the hub has no keeper for", () => {
  it("shows the hub's reason as it sent it, under the sentence, and no button", async () => {
    const m = mount();
    await showRow(m, ROWS["terminal-no-keeper"]());
    await afterSettle();
    expect(continueButton(m)).toBeNull();
    expect(text(q(m.el, '[data-untrusted="continue-reason"]'))).toBe(`${NO_KEEPER}.`);
  });

  it("offers nothing when the hub does not say which path a continue takes", async () => {
    const m = mount();
    await showRow(m, observed({ continue_via: undefined }));
    await afterSettle();
    expect(continueButton(m)).toBeNull();
    expect(q(m.el, '[data-untrusted="continue-reason"]')).toBeNull();
  });

  it("shows the hub's reason as text, cut when it is far too long", async () => {
    const m = mount();
    await showRow(m, observed({ continue_via: "attach", continue_reason: `<img src=x onerror="alert(1)">${"x".repeat(3000)}` }));
    expect(q(m.el, "img")).toBeNull();
    expect(text(q(m.el, '[data-untrusted="continue-reason"]')).length).toBeLessThanOrEqual(1001);
    expect(text(bar(m))).toContain("more characters not shown.");
  });
});

describe("read-only: the person's own access", () => {
  it("has no row state: the hub has no read-only role, and a revoked device sees the connection's unauthorized state", async () => {
    const m = mount();
    await showRow(m, ROWS.terminal());
    await afterSettle();
    accept(m, "terminal");
    m.transport.on("/control", () => ({ status: 401, body: { error: { code: "unauthorized", message: "no" } } }), "POST");
    await click(continueButton(m));
    expect(text(q(m.el, '[data-composer="read-only"] [role="alert"]'))).toBe("This device is not signed in to the hub.");
  });
});


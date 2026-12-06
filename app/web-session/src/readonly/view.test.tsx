// The whole session view with a read-only session: the timeline stays, the bar replaces the box, and the view becomes live in place.
import { describe, expect, it } from "vitest";

import { attachedRow, observed, ROWS } from "./harness";
import { all, click, defaultFrames, frame, q, settle, setup, text } from "../session/test-harness";
import { loadFixture } from "../core/test-support";
import { KEY } from "../composer/harness";

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const rowFrame = (row: Record<string, unknown>) => frame("session.row", undefined, { row: { ...row, key: KEY } });

/** The default recording with its row replaced by this one. */
function framesWith(row: Record<string, unknown>) {
  return defaultFrames().map((f) => (f.type === "session.snapshot" ? ({ ...f, data: { ...(f.data as object), row: { ...row, key: KEY } } } as typeof f) : f));
}

describe("a read-only session in the whole view", () => {
  it("shows the timeline and the bar, with no message box", async () => {
    const t = setup();
    await settle(() => void t.transport.last.send(...framesWith(ROWS.terminal())));
    expect(all(t.el, "[data-row], [data-bubble]").length).toBeGreaterThan(0);
    expect(q(t.el, "textarea")).toBeNull();
    expect(text(q(t.el, '[data-composer="read-only"] [role="status"]'))).toBe("Started in a terminal.");
  });

  it("becomes the live session in place, with the earlier history still above and no new page", async () => {
    const t = setup();
    t.transport.on("/control", () => ({ status: 200, body: { ok: true, note: "continued in SWE" } }), "POST");
    await settle(() => void t.transport.last.send(...framesWith(ROWS.terminal())));
    const before = text(q(t.el, "main"));
    expect(before).toContain(text(q(t.el, '[data-bubble="user"]')));
    await act500();
    await click(q(t.el, "[data-continue]"));
    await settle(() => void t.transport.last.send(rowFrame(attachedRow())));
    expect(q(t.el, '[data-composer="read-only"]')).toBeNull();
    expect(q(t.el, "textarea")).not.toBeNull();
    expect(text(q(t.el, "main"))).toBe(before);
    expect(t.transport.openStreams).toHaveLength(1);
  });

  it("draws a continued session's next turn after the history", async () => {
    const t = setup();
    await settle(() => void t.transport.last.send(...framesWith(observed())));
    const head = loadFixture("default").snapshots[0]?.body.head ?? 0;
    await settle(() =>
      void t.transport.last.send(
        rowFrame(attachedRow()),
        frame("turn.started", head + 1, {}, { turn_id: "t-new" }),
        frame("message.completed", head + 2, { id: "um-new", kind: "user", text: "Now from SWE" }, { turn_id: "t-new" }),
      ),
    );
    const bubbles = all(t.el, '[data-bubble="user"]').map(text);
    expect(bubbles[bubbles.length - 1]).toBe("Now from SWE");
    expect(bubbles.length).toBeGreaterThan(1);
  });
});

async function act500(): Promise<void> {
  const { act } = await import("react");
  await act(async () => void (await wait(560)));
}

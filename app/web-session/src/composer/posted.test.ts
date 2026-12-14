import { afterEach, describe, expect, it, vi } from "vitest";
import { clearAllPosted, readPosted, writePosted } from "./posted";

const SCOPE = "posted-test";
const SHOWN = { requestId: "req-1", seq: 4, epoch: "e1" };

afterEach(() => {
  vi.restoreAllMocks();
  clearAllPosted();
  window.localStorage.clear();
});

describe("what was posted for a request", () => {
  it("takes this page's copy when storage refused the later of two writes in the same millisecond", () => {
    const now = 1_800_000_000_000;
    writePosted(SCOPE, SHOWN, { decision: "allow", label: "Allow", outcome: "unknown" }, undefined, now);
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("quota");
    });
    writePosted(SCOPE, SHOWN, { decision: "allow", label: "Allow", outcome: "taken", receipt: "held" }, undefined, now);
    expect(readPosted(SCOPE, SHOWN, now)).toMatchObject({ outcome: "taken", receipt: "held" });
  });

  it("keeps another tab's known answer over this page's unknown one written in the same millisecond", () => {
    const now = 1_800_000_000_000;
    writePosted(SCOPE, SHOWN, { decision: "allow", label: "Allow", outcome: "unknown" }, undefined, now);
    const stored = JSON.parse(window.localStorage.getItem(`swe.sv.answer.v1:${SCOPE}`) ?? "{}") as Record<string, Record<string, unknown>>;
    for (const row of Object.values(stored)) Object.assign(row, { o: "taken", r: "accepted", a: now });
    window.localStorage.setItem(`swe.sv.answer.v1:${SCOPE}`, JSON.stringify(stored));
    expect(readPosted(SCOPE, SHOWN, now)).toMatchObject({ outcome: "taken", receipt: "accepted" });
  });

  it("takes another tab's later write over this page's copy", () => {
    const now = 1_800_000_000_000;
    writePosted(SCOPE, SHOWN, { decision: "allow", label: "Allow", outcome: "unknown" }, undefined, now);
    const stored = JSON.parse(window.localStorage.getItem(`swe.sv.answer.v1:${SCOPE}`) ?? "{}") as Record<string, Record<string, unknown>>;
    for (const row of Object.values(stored)) Object.assign(row, { o: "taken", r: "accepted", a: now + 5 });
    window.localStorage.setItem(`swe.sv.answer.v1:${SCOPE}`, JSON.stringify(stored));
    expect(readPosted(SCOPE, SHOWN, now + 10)).toMatchObject({ outcome: "taken", receipt: "accepted" });
  });
});

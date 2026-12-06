import { describe, expect, it } from "vitest";

import { NO_REASON, readOnlyCause } from "./cause";

describe("readOnlyCause", () => {
  it("is null for a row not seen yet, an attached row, and a row that says nothing", () => {
    expect(readOnlyCause(null)).toBeNull();
    expect(readOnlyCause({ key: "k", ownership: "attached", mode: "keeper", control: "full" })).toBeNull();
    expect(readOnlyCause({ key: "k", ownership: "attached", mode: "tmux" })).toBeNull();
    expect(readOnlyCause({ key: "k" })).toBeNull();
  });

  it("puts the hub's own read-only state before where the session is", () => {
    const cause = readOnlyCause({ key: "k", ownership: "observed", remote: true, kept: true, control: "read_only", control_reason: "no protocol", attachable: true, continue_via: "keeper" });
    expect(cause).toMatchObject({ kind: "hub", sentence: "no protocol.", canContinue: true });
  });

  it("uses the generic sentence when the hub gave no reason, and any control other than full is read-only", () => {
    expect(readOnlyCause({ key: "k", control: "read_only" })?.sentence).toBe(`${NO_REASON}.`);
    expect(readOnlyCause({ key: "k", control: "nothing", control_reason: "  " })?.sentence).toBe(`${NO_REASON}.`);
    expect(readOnlyCause({ key: "k", control: "nothing", control_reason: "closed." })?.sentence).toBe("closed.");
  });

  it("keeps the hub's letters, closing a sentence only after a letter or digit", () => {
    expect(readOnlyCause({ key: "k", control: "read_only", control_reason: "npm ERR!" })?.sentence).toBe("npm ERR!");
    expect(readOnlyCause({ key: "k", control: "read_only", control_reason: "needs v2" })?.sentence).toBe("needs v2.");
  });

  it("tells a satellite's row, a kept pane and a plain terminal session apart", () => {
    expect(readOnlyCause({ key: "k", ownership: "observed", remote: true, machine_id: "studio" })).toMatchObject({ kind: "machine", machine: "studio", sentence: "Started in a terminal on studio." });
    expect(readOnlyCause({ key: "k", ownership: "observed", remote: true })).toMatchObject({ machine: "another machine" });
    expect(readOnlyCause({ key: "k", ownership: "observed", kept: true })).toMatchObject({ kind: "tmux" });
    expect(readOnlyCause({ key: "k", ownership: "observed", tmux: "swe-ab" })).toMatchObject({ kind: "tmux" });
    expect(readOnlyCause({ key: "k", ownership: "observed" })).toMatchObject({ kind: "terminal", sentence: "Started in a terminal." });
  });

  it("offers Continue only when the hub says a keeper would resume the session", () => {
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: true, continue_via: "keeper" })?.canContinue).toBe(true);
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: true, continue_via: "attach" })?.canContinue).toBe(false);
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: true, continue_via: null })?.canContinue).toBe(false);
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: true })?.canContinue).toBe(false);
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: false, continue_via: "keeper" })?.canContinue).toBe(false);
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: false })?.canContinue).toBe(false);
    expect(readOnlyCause({ key: "k", ownership: "observed" })?.canContinue).toBe(false);
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: "true", continue_via: "keeper" })?.canContinue).toBe(false);
  });

  it("carries the hub's reason for having no keeper, not on a path that has one", () => {
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: true, continue_via: "attach", continue_reason: "no protocol" })?.detail).toBe("no protocol");
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: true, continue_via: "keeper", continue_reason: "stale" })?.detail).toBe("");
    expect(readOnlyCause({ key: "k", control: "read_only", control_reason: "r", continue_via: "attach", continue_reason: "no protocol" })?.detail).toBe("");
  });

  it("says a session cannot be continued when the hub says so", () => {
    expect(readOnlyCause({ key: "k", ownership: "observed", attachable: false })?.sentence).toBe("Started in a terminal. SWE cannot continue this kind of session.");
  });

  it("changes its key when what the bar says changes", () => {
    const a = readOnlyCause({ key: "k", ownership: "observed", attachable: true });
    const b = readOnlyCause({ key: "k", ownership: "observed", attachable: true, kept: true });
    const c = readOnlyCause({ key: "k", ownership: "observed", attachable: true });
    expect(a?.key).not.toBe(b?.key);
    expect(a?.key).toBe(c?.key);
  });
});

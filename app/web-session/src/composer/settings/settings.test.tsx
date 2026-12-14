// G35: the settings chip and sheet over a real store and the real composer. One test per row of G34's table
// ("What the picker UI needs") and per safety case; each guard was removed in turn and a test fails without it.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { act } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { JsonRequest } from "../../core/transport";
import { all, btn, click, feed, frame, idle, mount, posts, q, settle, snapshotWith, text, type Mounted } from "../harness";
import { CHOICES_READ, ROWS_SHOWN } from "./choices";
import { pickOption } from "./pick";
import { filterChoices, readChoices, shortName } from "./choices";
import { hostileModels, manyModels } from "./scenes";

const CHOICES = [
  { id: "default", label: "Default (recommended)", description: "Use the default model for this account" },
  { id: "opus", label: "Claude Opus 5.5", description: "Most capable" },
  { id: "sonnet", label: "Claude Sonnet 5.5", description: "Everyday tasks" },
  { id: "haiku", label: "Claude Haiku 5.5" },
];
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

type Mid = "next_turn" | "reply_finishes" | "unverified";
interface Offer {
  model?: { value: string; choices?: unknown[]; mid?: Mid; reported?: string };
  effort?: { value: string; choices?: unknown[]; mid?: Mid };
  plan?: { value: boolean; mid?: Mid };
  mode?: string;
  /** What the caps let the page change (default: whatever is offered). */
  caps?: string[];
  planCaps?: boolean;
}

const optionsData = (o: Offer) => ({
  options: {
    ...(o.model ? { model: { value: o.model.value, mid_turn: o.model.mid ?? "reply_finishes", ...(o.model.choices ? { choices: o.model.choices } : {}), ...(o.model.reported ? { reported: o.model.reported } : {}) } } : {}),
    ...(o.effort ? { effort: { value: o.effort.value, mid_turn: o.effort.mid ?? "next_turn", ...(o.effort.choices ? { choices: o.effort.choices } : {}) } } : {}),
    ...(o.mode ? { permission_mode: { value: o.mode, mid_turn: "reply_finishes" } } : {}),
    ...(o.plan ? { plan_mode: { value: o.plan.value, mid_turn: o.plan.mid ?? "reply_finishes" } } : {}),
  },
});

const capsFor = (o: Offer) =>
  frame("session.caps", 500, {
    caps: { steer: true, plan_mode: o.planCaps ?? o.plan !== undefined, rollback: false, fork: true, stop_task: true, options: o.caps ?? [...(o.model ? ["model"] : []), ...(o.effort ? ["effort"] : []), ...(o.mode ? ["permission_mode"] : [])] },
  });

/** A command answer: the keeper took it. */
const takes = (_path: string, request?: JsonRequest) => ({ status: 200, body: { ok: true, receipt: "accepted", command_id: (request?.body as { command_id: string }).command_id } });

/** The settle delay a test holds: its timer is caught, and runs only when the test lets it (`release`). */
const SETTLE = 12_345;
let held: (() => void)[] = [];
/** Let the sheet's settle delay end now. */
const release = (): Promise<void> => act(async () => void held.splice(0).forEach((run) => run()));
function holdSettle(): void {
  const real = globalThis.setTimeout;
  vi.spyOn(globalThis, "setTimeout").mockImplementation(((handler: TimerHandler, ms?: number, ...args: unknown[]) => {
    if (ms !== SETTLE) return real(handler, ms, ...args);
    held.push(() => (handler as (...a: unknown[]) => void)(...args));
    return 0 as never;
  }) as never);
}

/** With `settling`, the sheet's first moments are held: it is not ready until the test calls `release`. Otherwise it is ready at once. */
async function session(offer: Offer = { model: { value: "sonnet", choices: CHOICES }, mode: "default" }, answer: (path: string, request?: JsonRequest) => unknown = takes, settling = false): Promise<Mounted> {
  held = [];
  if (settling) holdSettle();
  const m = mount({ props: { settleMs: settling ? SETTLE : 0 } });
  m.transport.on("/v1/status", () => ({ status: 200, body: { ok: true, v: 1, protocols: [1, 2], features: ["sync_v2", "snapshot", "command_id", "command_lookup", "session_options"], boot_id: "b1" } }));
  m.transport.on("/command", answer as never, "POST");
  await idle(m);
  await feed(m, capsFor(offer), frame("session.options", 501, optionsData(offer)));
  await settle();
  return m;
}

const chip = (m: Mounted) => q(m.el, "[data-chip]") as HTMLButtonElement | null;
const sheet = (m: Mounted) => q(m.el, "[data-settings-sheet]");
const row = (m: Mounted, id: string) => q(m.el, `[data-id="${id}"]`) as HTMLButtonElement | null;
const options = (m: Mounted) => posts(m, "command").filter((p) => p["op"] === "set_option");

/** Open the sheet. It is ready at once unless the session was made with `settling`. */
async function open(m: Mounted): Promise<void> {
  await click(chip(m));
}

afterEach(() => vi.restoreAllMocks());
const press = (target: Element): Promise<void> =>
  settle(() => {
    target.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
    target.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
  });
const value = (m: Mounted) => m.store.getState().sessionOptions.model?.value;

describe("the chip", () => {
  it("is not drawn while the session offers no option", async () => {
    const m = mount();
    await idle(m);
    expect(chip(m)).toBeNull();
    expect(q(m.el, "[data-slot=model-chip]")).toBeNull();
  });

  it("shows the model in force, as the agent names it, with a chevron, and a name for a screen reader", async () => {
    const m = await session();
    expect(text(q(m.el, "[data-chip-name]"))).toBe("Claude Sonnet 5.5");
    expect(chip(m)?.getAttribute("aria-label")).toBe("Session settings: Claude Sonnet 5.5");
    expect(chip(m)?.getAttribute("aria-haspopup")).toBe("dialog");
    expect(chip(m)?.getAttribute("aria-expanded")).toBe("false");
  });

  it("has a short name for a phone, also while a reply runs (it has the row under the box); its accessible name is the whole name", async () => {
    const m = await session();
    expect(text(q(m.el, "[data-chip-short]"))).toBe("Claude Sonnet");
    expect(chip(m)?.getAttribute("aria-label")).toBe("Session settings: Claude Sonnet 5.5");
    await feed(m, frame("turn.started", 530, {}, { turn_id: "tz" }));
    expect(text(q(m.el, "[data-chip-short]"))).toBe("Claude Sonnet");
    expect(text(q(m.el, "[data-chip-name]"))).toBe("Claude Sonnet 5.5");
    expect(chip(m)?.getAttribute("aria-label")).toBe("Session settings: Claude Sonnet 5.5");
  });

  it("says plan mode is on, before the model, in its words and its accessible name", async () => {
    const m = await session({ model: { value: "haiku", choices: CHOICES }, plan: { value: true } });
    expect(q(m.el, "[data-chip-plan]")).not.toBeNull();
    expect(text(q(m.el, "[data-chip-plan]"))).toBe("Plan");
    expect(text(chip(m))).toMatch(/^Plan.*Claude Haiku/);
    expect(chip(m)?.getAttribute("aria-label")).toBe("Session settings: plan mode on, Claude Haiku 5.5");
    // Off: nothing of it on the chip.
    await feed(m, frame("session.options", 502, optionsData({ model: { value: "haiku", choices: CHOICES }, plan: { value: false } })));
    expect(q(m.el, "[data-chip-plan]")).toBeNull();
    expect(chip(m)?.getAttribute("aria-label")).toBe("Session settings: Claude Haiku 5.5");
  });

  it("says plan mode is on with no model named", async () => {
    const m = await session({ plan: { value: true } });
    expect(text(q(m.el, "[data-chip-plan]"))).toBe("Plan");
    expect(chip(m)?.getAttribute("aria-label")).toBe("Session settings: plan mode on");
  });

  it("cuts the short name to two words and an ellipsis", () => {
    expect(shortName("Claude Sonnet 5.5")).toBe("Claude Sonnet");
    expect(shortName("  one  ")).toBe("one");
    expect(shortName("Default (recommended) model").endsWith("…")).toBe(true);
    expect(shortName("Default (recommended) model").length).toBeLessThanOrEqual(15);
  });

  it("is not drawn when the only option is the permission mode, which a page never changes", async () => {
    const m = await session({ mode: "default" });
    expect(chip(m)).toBeNull();
  });

  it("is not drawn when the caps do not let the page change anything that is offered", async () => {
    const m = await session({ effort: { value: "high" }, caps: [] });
    expect(chip(m)).toBeNull();
  });

  it("is drawn for plan mode alone, with no name", async () => {
    const m = await session({ plan: { value: false } });
    expect(chip(m)).not.toBeNull();
    expect(q(m.el, "[data-chip-name]")).toBeNull();
    expect(chip(m)?.getAttribute("aria-label")).toBe("Session settings");
  });

  it("cuts a long name and keeps the letters it shows", async () => {
    const id = "x/" + "a".repeat(200);
    const m = await session({ model: { value: id, choices: [{ id }] } });
    const shown = text(q(m.el, "[data-chip-name]"));
    expect(shown.length).toBeLessThanOrEqual(25);
    expect(shown.endsWith("…")).toBe(true);
    expect(id.startsWith(shown.slice(0, -1))).toBe(true);
  });

  it("shows a mark while a change is out, and the value in force does not move", async () => {
    const m = await session(undefined, () => new Promise(() => {}));
    await open(m);
    await press(row(m, "opus") as Element);
    expect(chip(m)?.getAttribute("aria-busy")).toBe("true");
    expect(chip(m)?.getAttribute("aria-label")).toContain("Changing");
    expect(text(q(m.el, "[data-chip-name]"))).toBe("Claude Sonnet 5.5");
  });

  it("opens with Enter or Space, and a held key does not open and shut it again", async () => {
    const m = await session();
    const button = chip(m) as HTMLButtonElement;
    const held = new KeyboardEvent("keydown", { key: "Enter", repeat: true, bubbles: true, cancelable: true });
    act(() => void button.dispatchEvent(held));
    expect(held.defaultPrevented).toBe(true);
    await click(button);
    expect(sheet(m)).not.toBeNull();
    expect(button.getAttribute("aria-expanded")).toBe("true");
  });

  it("draws nothing when the part throws (an error boundary), and the rest of the bar stays", async () => {
    const m = await session();
    const good = m.store.getState().sessionOptions;
    const broken = { ...good, model: { get value(): string { throw new Error("hostile"); } } } as never;
    await settle(() => m.store.setState({ sessionOptions: broken }));
    // Nothing but a hidden marker stands in for it: the bar has no room for a sentence.
    expect(q(m.el, '[data-composer-failed="chip"]')?.tagName).toBe("SPAN");
    expect(text(q(m.el, "form[aria-label=Composer]"))).not.toContain("could not be shown");
    expect(q(m.el, 'textarea[aria-label="Message"]')).not.toBeNull();
    // It tries again when the options change.
    await settle(() => m.store.setState({ sessionOptions: good }));
    expect(chip(m)).not.toBeNull();
  });
});

describe("the sheet", () => {
  it("opens as a modal dialog with the focus in it, closes with Escape, and gives the focus back to the chip", async () => {
    const m = await session();
    document.body.append(m.el);
    await open(m);
    const dialog = q(m.el, '[role="dialog"]') as HTMLElement;
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.getAttribute("aria-labelledby")).toBeTruthy();
    expect(document.activeElement).toBe(dialog);
    act(() => void dialog.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })));
    await settle();
    expect(sheet(m)).toBeNull();
    expect(document.activeElement).toBe(chip(m));
  });

  it("has one control at the top, Done, which only closes (a pick already sends, so there is nothing to confirm)", async () => {
    const m = await session();
    await open(m);
    expect(btn(m, "Close settings")).toBeUndefined();
    expect(all(m.el, '[role="dialog"] header button').map((b) => b.getAttribute("aria-label"))).toEqual(["Done"]);
    await click(btn(m, "Done"));
    expect(sheet(m)).toBeNull();
    expect(posts(m, "command")).toHaveLength(0);
  });

  it("closes on a swipe down on the header, once the sheet can be used, and sends nothing", async () => {
    const m = await session(undefined, undefined, true);
    const header = () => q(m.el, "[data-swipe]") as Element;
    const swipe = (dx: number, dy: number) =>
      settle(() => {
        header().dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1, clientX: 100, clientY: 100 }));
        header().dispatchEvent(new PointerEvent("pointerup", { bubbles: true, pointerId: 1, clientX: 100 + dx, clientY: 100 + dy }));
      });
    await click(chip(m));
    await swipe(0, 120); // before the sheet could be used
    expect(sheet(m)).not.toBeNull();
    await release();
    await swipe(0, 20); // too short
    expect(sheet(m)).not.toBeNull();
    await swipe(150, 80); // more across than down
    expect(sheet(m)).not.toBeNull();
    await swipe(0, -120); // up
    expect(sheet(m)).not.toBeNull();
    await swipe(10, 120);
    expect(sheet(m)).toBeNull();
    expect(posts(m, "command")).toHaveLength(0);
  });

  it("closes on a press on the scrim, not on a press that began before the sheet could be used", async () => {
    const m = await session(undefined, undefined, true);
    await click(chip(m));
    const scrim = q(m.el, "[data-settings-sheet] > div") as HTMLElement;
    await press(scrim);
    expect(sheet(m)).not.toBeNull();
    await release();
    await press(scrim);
    expect(sheet(m)).toBeNull();
  });

  it("goes round on Tab and moves through the list with the arrow keys", async () => {
    const m = await session();
    document.body.append(m.el);
    await open(m);
    const dialog = q(m.el, '[role="dialog"]') as HTMLElement;
    const keyOn = (target: Element, key: string, extra: KeyboardEventInit = {}) => act(() => void target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...extra })));
    keyOn(dialog, "ArrowDown");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("sonnet");
    keyOn(document.activeElement as Element, "ArrowDown");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("haiku");
    keyOn(document.activeElement as Element, "ArrowDown");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("haiku");
    keyOn(document.activeElement as Element, "Home");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("default");
    keyOn(document.activeElement as Element, "End");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("haiku");
    // Tab from the last control goes back to the first.
    (btn(m, "Done") as HTMLElement).focus();
    keyOn(document.activeElement as Element, "Tab");
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(document.activeElement).not.toBe(btn(m, "Done"));
  });

  it("lists the agent's models under its name: a name, a line under it, a check on the one in force, a Default badge", async () => {
    const m = await session();
    await open(m);
    expect(text(q(m.el, "[data-agent]"))).toBe("claude");
    const rows = all(m.el, '[role="option"]');
    expect(rows.map((r) => (r as HTMLElement).dataset["id"])).toEqual(["default", "opus", "sonnet", "haiku"]);
    expect(text(row(m, "opus"))).toBe("Claude Opus 5.5Most capable");
    expect(text(row(m, "haiku"))).toBe("Claude Haiku 5.5");
    expect(rows.filter((r) => r.getAttribute("aria-selected") === "true").map((r) => (r as HTMLElement).dataset["id"])).toEqual(["sonnet"]);
    expect(all(m.el, "[data-default-badge]")).toHaveLength(1);
    expect(text(row(m, "default"))).toContain("Default (recommended)");
    expect(text(row(m, "default"))).toContain("Default");
    expect(q(row(m, "sonnet") as Element, "svg")).not.toBeNull();
    expect(q(row(m, "opus") as Element, "svg")).toBeNull();
  });

  it("names a model by its id when the agent gives no label, and keeps the agent's spelling in full", async () => {
    const m = await session({ model: { value: "openai/gpt-5.4", choices: [{ id: "openai/gpt-5.4" }, { id: "anthropic/Claude-X", description: "  kept  " }] } });
    await open(m);
    expect(text(row(m, "openai/gpt-5.4"))).toBe("openai/gpt-5.4");
    expect(text(row(m, "anthropic/Claude-X"))).toBe("anthropic/Claude-X kept");
  });

  it("filters by id and by label as the search field is typed, and says when nothing matches", async () => {
    const m = await session({ model: { value: "sonnet", choices: [...CHOICES, { id: "gpt-5", label: "Fast one" }] } });
    await open(m);
    const field = q(m.el, 'input[aria-label="Find a model"]') as HTMLInputElement;
    const type = (words: string) => settle(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, words);
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await type("OPUS");
    expect(all(m.el, '[role="option"]').map((r) => (r as HTMLElement).dataset["id"])).toEqual(["opus"]);
    await type("gpt");
    expect(all(m.el, '[role="option"]').map((r) => (r as HTMLElement).dataset["id"])).toEqual(["gpt-5"]);
    await type("fast");
    expect(all(m.el, '[role="option"]').map((r) => (r as HTMLElement).dataset["id"])).toEqual(["gpt-5"]);
    await type("nothing like it");
    expect(all(m.el, '[role="option"]')).toHaveLength(0);
    expect(text(q(m.el, "[data-no-match]"))).toContain("nothing like it");
    await type("");
    expect(all(m.el, '[role="option"]')).toHaveLength(5);
  });

  it("shows the value alone, and says the list was not available, when the agent sent none", async () => {
    const m = await session({ model: { value: "sonnet", reported: "claude-sonnet-5-5" }, mode: "default" });
    await open(m);
    expect(all(m.el, '[role="option"]')).toHaveLength(0);
    expect(text(q(m.el, '[data-choices="none"]'))).toContain("sonnet");
    expect(text(q(m.el, '[data-choices="none"]'))).toContain("The list of models was not available");
    expect(q(m.el, 'input[aria-label="Find a model"]')).toBeNull();
    expect(text(q(m.el, "[data-reported]"))).toBe("The agent calls it claude-sonnet-5-5.");
    expect(text(chip(m))).toContain("sonnet");
  });

  it("shows a value that is not in the agent's list, apart from the rows", async () => {
    const m = await session({ model: { value: "mystery", choices: CHOICES } });
    await open(m);
    expect(text(q(m.el, "[data-choice-off-list]"))).toContain("mystery");
    expect(all(m.el, '[role="option"][aria-selected="true"]')).toHaveLength(1);
  });

  it("counts the rows it shows: the agent's list, and a value in force that is not in it", async () => {
    const listed = await session({ model: { value: "sonnet", choices: CHOICES } });
    await open(listed);
    expect(text(q(listed.el, "[data-model-count]"))).toBe("4 models");
    expect(all(listed.el, '[data-choices="model"] [role="option"]')).toHaveLength(4);
    // The value in force is not in the list (an older name): it is a row of its own, so the count says five.
    const m = await session({ model: { value: "mystery", choices: CHOICES } });
    await open(m);
    expect(all(m.el, '[data-choices="model"] [role="option"]')).toHaveLength(5);
    expect(text(q(m.el, "[data-model-count]"))).toBe("5 models");
  });

  it("shows the effort alone when it is not listed, and as rows when it is", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, effort: { value: "medium" }, caps: ["model", "effort"] });
    await open(m);
    expect(text(q(m.el, '[data-section="Effort"] [data-choices="none"]'))).toContain("medium");
    const m2 = await session({ model: { value: "sonnet", choices: CHOICES }, effort: { value: "medium", choices: [{ id: "low" }, { id: "medium", label: "Medium" }, { id: "high" }] }, caps: ["model", "effort"] });
    await open(m2);
    await press(row(m2, "high") as Element);
    expect(options(m2)).toEqual([expect.objectContaining({ name: "effort", value: "high" })]);
  });

  it("shows plan mode as a switch that sends the other value, once", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, plan: { value: false } });
    await open(m);
    const toggle = q(m.el, '[role="switch"]') as HTMLButtonElement;
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    await settle(() => {
      toggle.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
      toggle.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
      toggle.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
      toggle.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
    });
    expect(options(m)).toEqual([expect.objectContaining({ name: "plan_mode", value: true })]);
    // The hub has not said so: the switch still shows what it said.
    expect(toggle.getAttribute("aria-checked")).toBe("false");
    expect(text(q(m.el, "[data-pending]"))).toContain("Turning plan mode on");
  });

  it("shows the permission mode with its reason, and nothing in the sheet can send it", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, mode: "bypassPermissions" });
    await open(m);
    const mode = q(m.el, "[data-permission-mode]") as HTMLElement;
    expect(text(mode)).toContain("bypassPermissions");
    expect(text(mode)).toContain("Change the permission mode where the session runs.");
    expect(all(mode, "button, [role=option], [role=switch]")).toHaveLength(0);
    // Every control in the sheet pressed: no post names the permission mode.
    // Done last: it closes the sheet, and every press after it would be a press on nothing.
    const controls = all(m.el, "[data-settings-sheet] button, [data-settings-sheet] [role=option], [data-settings-sheet] [role=switch]");
    const done = controls.filter((control) => control.getAttribute("aria-label") === "Done");
    for (const control of [...controls.filter((control) => !done.includes(control)), ...done]) await press(control);
    expect(sheet(m)).toBeNull();
    // The presses did reach the sheet's rows (the model changed), and none of them named the permission mode.
    expect(options(m).length).toBeGreaterThan(0);
    expect(options(m).filter((p) => p["name"] === "permission_mode")).toHaveLength(0);
  });

  it("disables every row of an option the page cannot change, with the selector's message, and sends nothing", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, effort: { value: "medium", choices: [{ id: "low" }, { id: "medium" }] }, plan: { value: true }, caps: ["model"], planCaps: false });
    await open(m);
    const effort = q(m.el, '[data-section="Effort"]') as HTMLElement;
    expect(text(q(effort, "[data-why-not]"))).toBe("This session cannot change the effort.");
    expect(all(effort, '[role="option"]').every((r) => r.getAttribute("aria-disabled") === "true")).toBe(true);
    expect(text(q(m.el, '[data-section="Plan mode"] [data-why-not]'))).toBe("This session cannot change plan mode.");
    expect(q(m.el, '[role="switch"]')?.getAttribute("aria-disabled")).toBe("true");
    for (const control of [...all(effort, '[role="option"]'), q(m.el, '[role="switch"]') as Element]) await press(control);
    expect(options(m)).toHaveLength(0);
    // The model, which can change, is not disabled.
    expect(row(m, "opus")?.getAttribute("aria-disabled")).toBe("false");
  });

  it("disables every row, with the reason, while the connection is down", async () => {
    const m = await session();
    await open(m);
    act(() => m.environment.goOffline());
    await settle();
    expect(row(m, "opus")?.getAttribute("aria-disabled")).toBe("true");
    expect(text(q(m.el, "[data-why-not]"))).not.toBe("");
    await press(row(m, "opus") as Element);
    expect(options(m)).toHaveLength(0);
  });

  it("says, under a row, why a change did not take, in the hub's words", async () => {
    const m = await session(undefined, () => ({ status: 409, body: { error: { message: "claude refused set_model: no such model" } } }));
    await open(m);
    await press(row(m, "opus") as Element);
    const note = q(row(m, "opus")?.parentElement as Element, "[data-change-error]");
    expect(text(note)).toBe("Not changed: claude refused set_model: no such model.");
    expect(note?.getAttribute("role")).toBe("alert");
    // The value in force did not move.
    expect(row(m, "sonnet")?.getAttribute("aria-selected")).toBe("true");
  });
});

describe("a change in flight", () => {
  it("is shown on its row as it goes, and the check stays on the value the hub has confirmed until the hub says otherwise", async () => {
    const m = await session();
    await open(m);
    await press(row(m, "opus") as Element);
    expect(options(m)).toEqual([expect.objectContaining({ name: "model", value: "opus" })]);
    expect(q(row(m, "opus") as Element, "svg")?.classList.contains("sv-spin")).toBe(true);
    expect(row(m, "opus")?.getAttribute("aria-selected")).toBe("false");
    expect(row(m, "sonnet")?.getAttribute("aria-selected")).toBe("true");
    expect(text(q(m.el, "[data-pending]"))).toContain("Changing the model. Waiting for the hub to confirm.");
    // The hub's event brings the value, and its result settles the change.
    const id = options(m)[0]?.["command_id"] as string;
    await feed(m, frame("session.options", 510, optionsData({ model: { value: "opus", choices: CHOICES }, mode: "default" })), frame("command.result", 511, { op: "set_option", ok: true }, { command_id: id }));
    expect(row(m, "opus")?.getAttribute("aria-selected")).toBe("true");
    expect(row(m, "sonnet")?.getAttribute("aria-selected")).toBe("false");
    expect(q(m.el, "[data-pending]")).toBeNull();
    expect(text(chip(m))).toContain("Claude Opus 5.5");
  });

  it("goes behind the change before it when another is picked, and shows which value waits", async () => {
    const m = await session(undefined, () => new Promise(() => {}));
    await open(m);
    await press(row(m, "opus") as Element);
    await press(row(m, "haiku") as Element);
    // One post so far: the second is the store's `next`, sent when the first settles.
    expect(options(m)).toHaveLength(1);
    expect(m.store.getState().sessionOptions.model?.pending).toMatchObject({ value: "haiku", commandId: null });
    expect(text(q(row(m, "haiku")?.parentElement as Element, "[data-pending]"))).toContain("Next: sent once the change before it is done.");
    // The change still out is shown too: its row has the spinner and its own line, as the one behind it does.
    expect(text(q(row(m, "opus")?.parentElement as Element, "[data-pending]"))).toContain("Changing the model. Waiting for the hub to confirm.");
    expect(q(row(m, "opus") as Element, "svg.sv-spin")).not.toBeNull();
    expect(q(row(m, "haiku") as Element, "svg.sv-spin")).not.toBeNull();
    expect(row(m, "sonnet")?.getAttribute("aria-selected")).toBe("true");
  });

  it("says why a waiting change has not gone yet, in the store's words", async () => {
    let answer: (response: { status: number; body: unknown }) => void = () => {};
    const m = await session(undefined, () => new Promise((resolve) => (answer = resolve as typeof answer)));
    await open(m);
    await press(row(m, "opus") as Element);
    await press(row(m, "haiku") as Element);
    // The first change ends while the page is offline: the one behind it waits for the connection.
    act(() => m.environment.goOffline());
    await settle(() => answer({ status: 409, body: { error: { message: "no" } } }));
    const waiting = m.store.getState().sessionOptions.model?.pending;
    expect(waiting).toMatchObject({ value: "haiku", commandId: null });
    expect(waiting?.waiting).toBeTruthy();
    const note = text(q(row(m, "haiku")?.parentElement as Element, "[data-pending]"));
    expect(note).toContain("Next: sent once the change before it is done.");
    expect(note).toContain(`Waiting: ${(waiting?.waiting ?? "").trim()}`);
    // The first change has ended: its row no longer says it is out.
    expect(q(row(m, "opus")?.parentElement as Element, "[data-pending]")).toBeNull();
    expect(q(row(m, "opus") as Element, "svg.sv-spin")).toBeNull();
  });
});

describe("one pick sends once", () => {
  it("sends once for a double tap in the same moment", async () => {
    const m = await session();
    await open(m);
    const target = row(m, "opus") as Element;
    await settle(() => {
      for (let i = 0; i < 2; i++) {
        target.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
        target.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
      }
    });
    expect(options(m)).toHaveLength(1);
  });

  it("sends once for a held Enter on a row", async () => {
    const m = await session();
    await open(m);
    const target = row(m, "opus") as HTMLButtonElement;
    target.focus();
    await settle(() => {
      target.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
      target.click();
      for (let i = 0; i < 4; i++) {
        const repeat = new KeyboardEvent("keydown", { key: "Enter", repeat: true, bubbles: true, cancelable: true });
        target.dispatchEvent(repeat);
        // A browser would click on each repeat unless the keydown was prevented.
        if (!repeat.defaultPrevented) target.click();
      }
    });
    expect(options(m)).toHaveLength(1);
  });

  it("sends once when the sheet draws again in the middle of the pick", async () => {
    const m = await session();
    await open(m);
    const target = row(m, "opus") as Element;
    await settle(() => {
      target.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
      target.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
    });
    // The first click's render has happened: a second press reads the store, not the old picture.
    await press(row(m, "opus") as Element);
    expect(options(m)).toHaveLength(1);
  });

  it("sends nothing for the value already in force", async () => {
    const m = await session();
    await open(m);
    await press(row(m, "sonnet") as Element);
    expect(options(m)).toHaveLength(0);
    expect(m.store.getState().sessionOptions.model?.pending).toBeNull();
  });

  it("sends nothing for a pick whose pointer went down before the sheet could be used", async () => {
    const m = await session(undefined, undefined, true);
    await click(chip(m));
    // The sheet has just appeared: the finger that opened it, or a second tap, lands on a row.
    await press(row(m, "opus") as Element);
    expect(options(m)).toHaveLength(0);
    await release();
    await press(row(m, "opus") as Element);
    expect(options(m)).toHaveLength(1);
  });

  it("sends nothing for a key press that began before the sheet could be used", async () => {
    const m = await session(undefined, undefined, true);
    await click(chip(m));
    const target = row(m, "opus") as HTMLButtonElement;
    await settle(() => {
      target.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    });
    await release();
    await settle(() => {
      target.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", bubbles: true }));
      target.click();
    });
    expect(options(m)).toHaveLength(0);
  });

  it("sends nothing for a pick that arrives as the sheet closes", async () => {
    const m = await session();
    await open(m);
    const target = row(m, "opus") as Element;
    await settle(() => {
      btn(m, "Done")?.click();
      target.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
      target.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
    });
    expect(options(m)).toHaveLength(0);
  });

  it("does not cancel or send anything when the sheet is closed with a change in flight", async () => {
    const m = await session(undefined, () => new Promise(() => {}));
    await open(m);
    await press(row(m, "opus") as Element);
    await click(btn(m, "Done"));
    expect(options(m)).toHaveLength(1);
    expect(m.store.getState().sessionOptions.model?.pending).toMatchObject({ value: "opus" });
    // The chip still says a change is out.
    expect(chip(m)?.getAttribute("aria-busy")).toBe("true");
  });
});

describe("while a reply is being written", () => {
  const turn = (seq: number) => frame("turn.started", seq, {}, { turn_id: "tz" });

  it("words each option by what a change does mid-turn", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES, mid: "reply_finishes" }, effort: { value: "medium", mid: "next_turn", choices: [{ id: "low" }, { id: "medium" }] }, plan: { value: false, mid: "unverified" }, caps: ["model", "effort"] });
    await feed(m, turn(530));
    await open(m);
    const note = (title: string) => text(q(m.el, `[data-section="${title}"] [data-turn-note]`));
    expect(note("Model")).toBe("The current reply finishes first.");
    expect(note("Effort")).toBe("Applies to the next turn.");
    expect(note("Plan mode")).toBe("Sent now; its effect on the current reply is not known.");
  });

  it("draws the wording as a note with a clock, under the rows it is about", async () => {
    const m = await session();
    await feed(m, turn(530));
    await open(m);
    const section = q(m.el, '[data-section="Model"]') as Element;
    const note = q(section, "[data-turn-note]") as Element;
    expect(q(note, "svg")).not.toBeNull();
    expect(q(section, '[data-choices="model"]')?.compareDocumentPosition(note)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("says nothing of the sort when no reply is being written", async () => {
    const m = await session();
    await open(m);
    expect(q(m.el, "[data-turn-note]")).toBeNull();
  });

  it("says a change takes hold after the reply when it was made during it, and from the next message for Codex's kind", async () => {
    const m = await session({ model: { value: "haiku", choices: CHOICES, mid: "reply_finishes" }, effort: { value: "low", mid: "next_turn", choices: [{ id: "low" }, { id: "high" }] }, caps: ["model", "effort"] });
    await feed(m, turn(530));
    await feed(m, frame("session.options", 531, optionsData({ model: { value: "opus", choices: CHOICES, mid: "reply_finishes" }, effort: { value: "high", mid: "next_turn", choices: [{ id: "low" }, { id: "high" }] } })));
    await open(m);
    expect(text(q(m.el, '[data-section="Model"] [data-turn-note]'))).toBe("After the current reply.");
    expect(text(q(m.el, '[data-section="Effort"] [data-turn-note]'))).toBe("From your next message.");
  });
});

describe("a list from an agent", () => {
  it("draws at most ROWS_SHOWN rows of a list of thousands, keeps the value in force in view, and says how many there are", async () => {
    const list = manyModels(5000);
    const m = await session({ model: { value: "local/model-1500", choices: list } });
    await open(m);
    const rows = all(m.el, '[role="option"]');
    expect(rows.length).toBeLessThanOrEqual(ROWS_SHOWN);
    expect(rows[0]?.getAttribute("aria-selected")).toBe("true");
    expect((rows[0] as HTMLElement).dataset["id"]).toBe("local/model-1500");
    expect(text(q(m.el, "[data-more]"))).toContain(`The agent listed 5,000; only the first ${CHOICES_READ.toLocaleString("en-US")} can be searched`);
    expect(text(q(m.el, "[data-more]"))).toContain("Type to narrow the list.");
  });

  it("searches what was read, and a search of a long list draws no more than ROWS_SHOWN either", async () => {
    const m = await session({ model: { value: "openai/model-1", choices: manyModels(1500) } });
    await open(m);
    const field = q(m.el, 'input[aria-label="Find a model"]') as HTMLInputElement;
    await settle(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, "model-14");
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const rows = all(m.el, '[role="option"]');
    expect(rows.length).toBe(ROWS_SHOWN);
    expect(rows.every((r) => (r as HTMLElement).dataset["id"]?.includes("model-14"))).toBe(true);
  });

  it("draws markup as text, keeps every letter, cuts what is long, and skips what is not an entry", async () => {
    const m = await session({ model: { value: "bulk/model-3", choices: hostileModels(300) } });
    await open(m);
    expect(q(m.el, "[data-settings-sheet] img")).toBeNull();
    expect(q(m.el, "[data-settings-sheet] script")).toBeNull();
    expect(q(m.el, "[data-settings-sheet] a")).toBeNull();
    const first = all(m.el, 'button[role="option"]')[0] as HTMLElement;
    // The id of the first entry is 5,000 characters: no attribute holds it whole.
    expect(first.dataset["id"]?.length).toBeLessThanOrEqual(81);
    expect(first.getAttribute("title")?.length).toBeLessThanOrEqual(401);
    expect(all(m.el, "[data-settings-sheet] *").every((el) => Array.from(el.attributes).every((attribute) => attribute.value.length < 1000))).toBe(true);
    expect(text(first).length).toBeLessThan(1500);
    expect(text(first)).toContain('<img src=x onerror="alert(1)"> **not bold** [a link](javascript:alert(1))');
    expect(text(row(m, "evil/<script>alert(1)</script>"))).toContain("<b>bold?</b> `code`");
    expect(row(m, "a string")).toBeNull();
    expect(all(m.el, '[role="option"]').length).toBeLessThanOrEqual(ROWS_SHOWN + 1);
  });

  it("keeps the sheet's frame when what it draws breaks, says so, and draws again when the options change", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, plan: { value: false } });
    await open(m);
    const good = m.store.getState().sessionOptions;
    // Only the sheet reads a row's message: the chip stays, and so do the sheet's close and done controls.
    const broken = { ...good, plan_mode: { ...good.plan_mode, get message(): never { throw new Error("hostile"); } } } as never;
    await settle(() => m.store.setState({ sessionOptions: broken }));
    expect(q(m.el, '[data-composer-failed="settings"]')).not.toBeNull();
    expect(btn(m, "Done")).toBeDefined();
    expect(chip(m)).not.toBeNull();
    await settle(() => m.store.setState({ sessionOptions: good }));
    expect(row(m, "opus")).not.toBeNull();
    expect(q(m.el, '[data-composer-failed="settings"]')).toBeNull();
  });
});

describe("pickOption, apart from the sheet", () => {
  const spied = async (offer?: Offer) => {
    const m = await session(offer);
    const calls: unknown[][] = [];
    m.store.setState({ setOption: ((...args: unknown[]) => (calls.push(args), Promise.resolve({ ok: true, commandId: null, receipt: "deferred" }))) as never });
    return { m, calls };
  };

  it("hands a new value to the store", async () => {
    const { m, calls } = await spied();
    expect(pickOption(m.store, "model", "opus")).toBe("sent");
    expect(calls).toEqual([["model", "opus"]]);
  });

  it("hands the store nothing for the value in force", async () => {
    const { m, calls } = await spied();
    expect(pickOption(m.store, "model", "sonnet")).toBe("same");
    expect(calls).toEqual([]);
  });

  it("hands the store nothing for an option that cannot change now", async () => {
    const { m, calls } = await spied({ model: { value: "sonnet", choices: CHOICES }, effort: { value: "low" }, caps: ["model"] });
    expect(pickOption(m.store, "effort", "high")).toBe("refused");
    expect(calls).toEqual([]);
  });

  it("hands the store nothing for a value that is already on its way", async () => {
    const m = await session(undefined, () => new Promise(() => {}));
    expect(pickOption(m.store, "model", "opus")).toBe("sent");
    expect(pickOption(m.store, "model", "opus")).toBe("pending");
    expect(options(m)).toHaveLength(1);
  });
});

describe("the press rules, one at a time", () => {
  const down = (target: Element) => target.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
  const click = (target: Element, detail: number) => target.dispatchEvent(new MouseEvent("click", { bubbles: true, detail }));

  it("a bare click (a key's, or a screen reader's) before the sheet could be used picks nothing", async () => {
    const m = await session(undefined, undefined, true);
    await click_(m);
    await settle(() => click(row(m, "opus") as Element, 0));
    expect(options(m)).toHaveLength(0);
    await release();
    await settle(() => click(row(m, "opus") as Element, 0));
    expect(options(m)).toHaveLength(1);
  });

  it("a pointer that went down before the sheet could be used picks nothing when it comes up after", async () => {
    const m = await session(undefined, undefined, true);
    await click_(m);
    const target = row(m, "opus") as Element;
    await settle(() => down(target));
    await release();
    await settle(() => click(target, 1));
    expect(options(m)).toHaveLength(0);
  });

  it("a bare click as the sheet closes picks nothing", async () => {
    const m = await session();
    await open(m);
    await settle(() => {
      btn(m, "Done")?.click();
      click(row(m, "opus") as Element, 0);
    });
    expect(options(m)).toHaveLength(0);
  });

  it("a pointer that goes down as the sheet closes picks nothing", async () => {
    const m = await session();
    await open(m);
    const target = row(m, "opus") as Element;
    await settle(() => {
      btn(m, "Done")?.click();
      down(target);
      click(target, 1);
    });
    expect(options(m)).toHaveLength(0);
  });

  it("the plan switch follows the same rules: nothing before the sheet can be used, none from a pointer that went down earlier, none as it closes", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, plan: { value: false } }, undefined, true);
    await click_(m);
    const toggle = q(m.el, '[role="switch"]') as Element;
    await settle(() => click(toggle, 0));
    expect(options(m)).toHaveLength(0);
    await settle(() => down(toggle));
    await release();
    await settle(() => click(toggle, 1));
    expect(options(m)).toHaveLength(0);
    await settle(() => {
      btn(m, "Done")?.click();
      click(toggle, 0);
    });
    expect(options(m)).toHaveLength(0);
  });

  it("the plan switch asks for the opposite of what the hub says now, not of what was last drawn", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, plan: { value: false } });
    await open(m);
    const toggle = q(m.el, '[role="switch"]') as Element;
    const good = m.store.getState().sessionOptions;
    // The hub's answer is in the store and the sheet has not drawn it yet: the press is made of the store's value.
    act(() => {
      m.store.setState({ sessionOptions: { ...good, plan_mode: { ...good.plan_mode, value: true } } as never });
      toggle.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
      click(toggle, 1);
    });
    await settle();
    expect(options(m)).toEqual([expect.objectContaining({ name: "plan_mode", value: false })]);
    // Leave the store as the hub had it for the cleanup.
    m.store.setState({ sessionOptions: good });
  });

  it("a press on the scrim closes the sheet only when its pointer went down there after the sheet could be used", async () => {
    const m = await session(undefined, undefined, true);
    await click_(m);
    const scrim = q(m.el, "[data-settings-sheet] > div") as Element;
    await settle(() => down(scrim));
    await release();
    await settle(() => click(scrim, 1));
    expect(sheet(m)).not.toBeNull();
    await settle(() => down(scrim));
    await settle(() => click(scrim, 1));
    expect(sheet(m)).toBeNull();
  });
});

describe("what an agent's list is read as", () => {
  it("is no list when it is empty or holds nothing that is an entry", () => {
    expect(readChoices(null)).toBeNull();
    expect(readChoices([])).toBeNull();
    expect(readChoices([null, 3, "x", {}, { id: "" }] as never)).toBeNull();
    expect(readChoices([{ id: "a" }])?.list.map((c) => c.id)).toEqual(["a"]);
  });
});

/** Open the sheet and do not wait: what it ignores while it is settling. */
async function click_(m: Mounted): Promise<void> {
  await click(chip(m));
}

describe("the phone's bottom edge", () => {
  const css = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "settings.css"), "utf8");

  it("lifts the whole sheet, search field included, above the home indicator and the keyboard, as the bar rides them", () => {
    const rule = css.slice(css.indexOf(".swe-sv .sv-sheet {"), css.indexOf("}", css.indexOf(".swe-sv .sv-sheet {")));
    expect(rule).toContain("padding-bottom: max(var(--safe-bottom, 0px), var(--keyboard-inset, 0px))");
  });

  it("draws the search field inside the sheet, under the scrolling list", async () => {
    const m = await session();
    await open(m);
    const field = q(m.el, 'input[aria-label="Find a model"]') as Element;
    const body = q(m.el, "[data-settings-body]") as Element;
    expect(body.contains(field)).toBe(false);
    expect(q(m.el, '[role="dialog"]')?.contains(field)).toBe(true);
    expect(body.compareDocumentPosition(field)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });
});

describe("review findings", () => {
  it("a focus that lands behind the open sheet is brought back into it", async () => {
    const m = await session();
    document.body.append(m.el);
    await open(m);
    const box = q(m.el, 'textarea[aria-label="Message"]') as HTMLTextAreaElement;
    await settle(() => box.focus());
    const dialog = q(m.el, '[role="dialog"]') as HTMLElement;
    expect(dialog.contains(document.activeElement)).toBe(true);
    // After it closes the box can take the focus again.
    await click(btn(m, "Done"));
    await settle(() => box.focus());
    expect(document.activeElement).toBe(box);
  });

  it("Home, End and the arrows skip the value that is not in the list and keep the Tab stop on the row focused", async () => {
    const m = await session({ model: { value: "mystery", choices: CHOICES } });
    document.body.append(m.el);
    await open(m);
    const keyOn = (target: Element, key: string) => act(() => void target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })));
    const first = row(m, "default") as HTMLElement;
    first.focus();
    keyOn(first, "End");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("haiku");
    keyOn(document.activeElement as Element, "Home");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("default");
    keyOn(document.activeElement as Element, "ArrowDown");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("opus");
    expect(all(m.el, 'button[role="option"][tabindex="0"]').map((r) => (r as HTMLElement).dataset["id"])).toEqual(["opus"]);
  });

  it("says a change and its failure once each when their row is filtered out", async () => {
    const m = await session(undefined, (_path, request) => (request?.body as { value?: string })?.value === "opus" ? { status: 409, body: { error: { message: "no such model" } } } : new Promise(() => {}));
    await open(m);
    await press(row(m, "opus") as Element);
    // A second pick fails and is then asked again behind it: opus has both an error and a pending note.
    const field = q(m.el, 'input[aria-label="Find a model"]') as HTMLInputElement;
    await press(row(m, "opus") as Element);
    await settle(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, "haiku");
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const view = m.store.getState().sessionOptions.model;
    expect(view?.error?.value).toBe("opus");
    // Make the same value pending and failed at once, as a retry behind a failure is.
    await settle(() => m.store.setState({ sessionOptions: { ...m.store.getState().sessionOptions, model: { ...view, pending: { value: "opus", commandId: null, waiting: null } } } as never }));
    expect(all(m.el, "[data-change-error]")).toHaveLength(1);
    expect(all(m.el, "[data-pending]")).toHaveLength(1);
  });
});

describe("the final review's findings", () => {
  const typeInto = (field: HTMLInputElement, words: string) =>
    settle(() => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field, words);
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
  const keyOn = (target: Element, key: string) => act(() => void target.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })));

  it("Arrow Down from the search field lands on the value in force, not on the row last moved to", async () => {
    const m = await session();
    document.body.append(m.el);
    await open(m);
    // Move to Haiku with the arrow keys (the list remembers where the person went), then to the search field.
    const sonnet = row(m, "sonnet") as HTMLElement;
    sonnet.focus();
    keyOn(sonnet, "ArrowDown");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("haiku");
    const field = q(m.el, 'input[aria-label="Find a model"]') as HTMLInputElement;
    field.focus();
    keyOn(field, "ArrowDown");
    expect((document.activeElement as HTMLElement).dataset["id"]).toBe("sonnet");
  });

  it("the chip keeps its short name while the session says it is running, with no turn open yet: Stop and Queue sit on the row with it, and fit", async () => {
    const m = await session();
    expect(q(m.el, "[data-chip-short]")).not.toBeNull();
    await feed(m, frame("session.state", 540, { state: "running" }));
    expect(m.store.getState().session.openTurn).toBeNull();
    expect(q(m.el, 'button[aria-label="Stop the reply"]')).not.toBeNull();
    expect(q(m.el, "[data-chip-short]")).not.toBeNull();
  });

  it("the sheet does not come back open when the chip goes away and returns", async () => {
    const m = await session();
    await open(m);
    const good = m.store.getState().sessionOptions;
    await settle(() => m.store.setState({ sessionOptions: { known: false, turnOpen: false } }));
    expect(chip(m)).toBeNull();
    expect(sheet(m)).toBeNull();
    await settle(() => m.store.setState({ sessionOptions: good }));
    expect(chip(m)).not.toBeNull();
    expect(sheet(m)).toBeNull();
  });

  it("cuts a refusal from the hub of a million characters", async () => {
    const m = await session(undefined, () => ({ status: 409, body: { error: { message: "x".repeat(1_000_000) } } }));
    await open(m);
    await press(row(m, "opus") as Element);
    const note = text(q(m.el, "[data-change-error]"));
    expect(note.length).toBeLessThan(700);
    expect(note.startsWith("Not changed: xxx")).toBe(true);
    expect(note).toContain("…");
  });

  it("draws one row, and one check, for an id the agent lists twice, and the first one's words", async () => {
    const m = await session({ model: { value: "opus", choices: [{ id: "opus", label: "First" }, { id: "haiku" }, { id: "opus", label: "Second" }] } });
    await open(m);
    expect(all(m.el, 'button[role="option"]').map((r) => (r as HTMLElement).dataset["id"])).toEqual(["opus", "haiku"]);
    expect(text(row(m, "opus"))).toBe("First");
    expect(all(m.el, '[aria-selected="true"]')).toHaveLength(1);
  });

  it("keeps the chip and the sheet when the hub's value is not text", async () => {
    const m = await session();
    await open(m);
    const good = m.store.getState().sessionOptions;
    const odd = { ...good, model: { ...good.model, value: 42, reported: 7 }, plan_mode: undefined } as never;
    await settle(() => m.store.setState({ sessionOptions: odd }));
    expect(q(m.el, "[data-composer-failed]")).toBeNull();
    expect(chip(m)).not.toBeNull();
    expect(q(m.el, "[data-chip-name]")).toBeNull();
    expect(q(m.el, "[data-reported]")).toBeNull();
    expect(all(m.el, '[aria-selected="true"]')).toHaveLength(0);
    await settle(() => m.store.setState({ sessionOptions: good }));
  });

  it("reads at most CHOICES_READ entries of a list, and says how many were sent", () => {
    const list = readChoices(manyModels(CHOICES_READ + 500));
    expect(list?.list).toHaveLength(CHOICES_READ);
    expect(list?.total).toBe(CHOICES_READ + 500);
    expect(list?.unread).toBe(500);
    expect(list?.list.some((c) => c.id === `openai/model-${CHOICES_READ + 1}`)).toBe(false);
  });

  it("searches only the first 400 characters of an id and of a label", () => {
    const long = `${"a".repeat(400)}needle`;
    const list = readChoices([{ id: long }, { id: "x", label: `${"b".repeat(399)}needle` }, { id: "y", label: `${"c".repeat(300)}needle` }]);
    expect(filterChoices(list?.list ?? [], "needle").map((c) => c.id)).toEqual(["y"]);
  });

  it("a press that began on the scrim and ended on the sheet does not leave the scrim ready to close it", async () => {
    const m = await session();
    await open(m);
    const root = q(m.el, "[data-settings-sheet]") as Element;
    const scrim = q(m.el, "[data-settings-sheet] > div") as Element;
    await settle(() => {
      scrim.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
      // The pointer went up on the sheet: the click lands on their common ancestor, the root.
      root.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
    });
    expect(sheet(m)).not.toBeNull();
    await settle(() => scrim.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 0 })));
    expect(sheet(m)).not.toBeNull();
  });

  it("says an effort the agent does not list is changed where the session runs, and draws no mid-turn note under a row that cannot change", async () => {
    const m = await session({ model: { value: "sonnet", choices: CHOICES }, effort: { value: "medium", mid: "next_turn" }, plan: { value: false }, caps: ["model", "effort"], planCaps: false });
    await feed(m, frame("turn.started", 530, {}, { turn_id: "tz" }));
    await open(m);
    expect(text(q(m.el, '[data-section="Effort"] [data-no-list]'))).toBe("This agent does not list its effort levels, so it is changed where the session runs.");
    expect(q(m.el, '[data-section="Effort"] [data-turn-note]')).toBeNull();
    // Plan mode cannot change here either (the caps), and the model can: only the model has a note.
    expect(q(m.el, '[data-section="Plan mode"] [data-turn-note]')).toBeNull();
    expect(q(m.el, '[data-section="Model"] [data-turn-note]')).not.toBeNull();
    // A model the caps do not let the page change has none either.
    const locked = await session({ model: { value: "sonnet", choices: CHOICES }, plan: { value: false }, caps: [] });
    await feed(locked, frame("turn.started", 530, {}, { turn_id: "tz" }));
    await open(locked);
    expect(text(q(locked.el, '[data-section="Model"] [data-why-not]'))).toBe("This session cannot change the model.");
    expect(q(locked.el, '[data-section="Model"] [data-turn-note]')).toBeNull();
  });
});

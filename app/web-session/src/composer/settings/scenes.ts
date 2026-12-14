// The settings chip and sheet's scenes for the screens page (src/session/screens): each one scripts the store to a
// state worth photographing, over the recorded default session plus a few hand-built frames. Dev only; the build
// never imports it (it is reached from the screens page alone).
import type { Frame } from "../../core";
import { type, type SceneContext } from "../scenes";

const CLAUDE = [
  { id: "default", label: "Default (recommended)", description: "Use the default model for this account" },
  { id: "opus", label: "Claude Opus 5.5", description: "Most capable, for complex work" },
  { id: "sonnet", label: "Claude Sonnet 5.5", description: "Best for everyday tasks" },
  { id: "haiku", label: "Claude Haiku 5.5", description: "Fastest, for quick answers" },
];

type Mid = "next_turn" | "reply_finishes" | "unverified";
interface Offered {
  model?: { value: string; choices?: unknown[]; mid?: Mid; reported?: string } | null;
  effort?: { value: string; choices?: unknown[]; mid?: Mid } | null;
  plan?: { value: boolean; mid?: Mid } | null;
  mode?: string | null;
  /** Whether the caps let the page change plan mode (default: when it is offered). */
  planCaps?: boolean;
}

const send = (c: SceneContext, ...frames: Frame[]): void => c.transport.frames(...frames);

function frame(key: string, type: string, seq: number, data: unknown, turn?: string): Frame {
  return { v: 2, type, session: key, seq, ts: 1760000300 + seq, ...(turn === undefined ? {} : { turn_id: turn }), data } as unknown as Frame;
}

/** `session.caps` and `session.options` for a session that offers what `offered` says (a null leaves the option out). */
function offer(k: string, offered: Offered, seq = 70, capsOptions?: string[]): Frame[] {
  const options: Record<string, unknown> = {};
  if (offered.model) options["model"] = { value: offered.model.value, mid_turn: offered.model.mid ?? "reply_finishes", ...(offered.model.choices ? { choices: offered.model.choices } : {}), ...(offered.model.reported ? { reported: offered.model.reported } : {}) };
  if (offered.effort) options["effort"] = { value: offered.effort.value, mid_turn: offered.effort.mid ?? "next_turn", ...(offered.effort.choices ? { choices: offered.effort.choices } : {}) };
  if (offered.mode) options["permission_mode"] = { value: offered.mode, mid_turn: "reply_finishes" };
  if (offered.plan) options["plan_mode"] = { value: offered.plan.value, mid_turn: offered.plan.mid ?? "reply_finishes" };
  const names = capsOptions ?? [...(offered.model ? ["model"] : []), ...(offered.effort ? ["effort"] : []), ...(offered.mode ? ["permission_mode"] : [])];
  return [
    frame(k, "session.caps", seq, { caps: { steer: true, plan_mode: offered.planCaps ?? offered.plan != null, rollback: false, fork: true, stop_task: true, options: names, steer_effect: "stops_reply" } }),
    frame(k, "session.options", seq + 1, { options }),
  ];
}

/** The hub lists `session_options`, as a hub that has G34 does; the screens page answers 404 to everything else. */
function features(c: SceneContext): void {
  c.transport.on("/v1/status", () => ({ status: 200, body: { ok: true, v: 1, protocols: [1, 2], features: ["sync_v2", "snapshot", "command_id", "command_lookup", "session_options"], boot_id: "screens" } }));
}

async function until(c: SceneContext, ok: () => boolean, what: string): Promise<void> {
  for (let i = 0; i < 100; i++) {
    if (ok()) return;
    await c.sleep(50);
  }
  throw new Error(`the settings scene never reached: ${what}`);
}

/** Press the chip, and wait out the sheet's settling so a press in the scene counts. */
async function openSheet(c: SceneContext): Promise<void> {
  await until(c, () => document.querySelector("[data-chip]") !== null, "the chip");
  document.querySelector<HTMLButtonElement>("[data-chip]")?.click();
  await until(c, () => document.querySelector("[data-settings-sheet]") !== null, "the sheet");
  await c.sleep(650);
}

/** A real press on a row: the pointer goes down, then its click. */
async function pickRow(c: SceneContext, id: string): Promise<void> {
  const row = document.querySelector<HTMLElement>(`[data-id="${CSS.escape(id)}"]`);
  if (row === null) throw new Error(`no row ${id}`);
  row.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, pointerId: 1 }));
  row.click();
  await c.sleep(80);
}

async function search(c: SceneContext, words: string): Promise<void> {
  const input = document.querySelector<HTMLInputElement>('input[aria-label="Find a model"]');
  if (input === null) throw new Error("no search field");
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(input, words);
  input.dispatchEvent(new Event("input", { bubbles: true }));
  await c.sleep(120);
}

/** 40 models of two providers, as an opencode server lists them. */
export function manyModels(count = 40): { id: string; label: string }[] {
  const providers = ["openai", "anthropic", "google", "local"];
  return Array.from({ length: count }, (_, i) => {
    const provider = providers[i % providers.length] ?? "openai";
    return { id: `${provider}/model-${i + 1}`, label: `${provider} model ${i + 1}` };
  });
}

/** What a hostile list holds: markup, long texts, controls, a right-to-left run, and thousands of entries. */
export function hostileModels(count = 5000): unknown[] {
  const nasty = '<img src=x onerror="alert(1)"> **not bold** [a link](javascript:alert(1)) ';
  const list: unknown[] = [
    { id: "x".repeat(5000), label: nasty.repeat(60), description: `${nasty.repeat(400)}‮reversed` },
    { id: "evil/<script>alert(1)</script>", label: "<b>bold?</b> `code`", description: "line one\nline two\n".repeat(80) },
    { id: "zero​width", label: "Zero​width \u0000 nul" },
    { id: 42, label: "a number is not an id" },
    { label: "no id at all" },
    null,
    "a string",
  ];
  for (let i = list.length; i < count; i++) list.push({ id: `bulk/model-${i}`, label: `Bulk model number ${i}`, description: `Entry ${i} of a very long list` });
  return list;
}

/** Plays a settings scene. Returns false when `scene` is not one of ours. */
export async function settingsScene(scene: string, c: SceneContext): Promise<boolean> {
  if (!scene.startsWith("settings-")) return false;
  const k = c.key;
  const base = c.fixture("default").connections[0]?.frames ?? [];
  const streaming = c.fixture("streaming").connections[0]?.frames ?? [];
  features(c);
  const claude = { value: "sonnet", choices: CLAUDE };

  switch (scene) {
    case "settings-chip":
      send(c, ...base, ...offer(k, { model: claude, mode: "default" }));
      break;
    case "settings-chip-long":
      send(c, ...base, ...offer(k, { model: { value: "x-ai/a-model-with-a-very-long-display-name-indeed", choices: [{ id: "x-ai/a-model-with-a-very-long-display-name-indeed", label: "A model with a very long display name indeed" }] } }));
      break;
    case "settings-chip-busy":
      // A reply is running: the bar holds Stop and Queue as well as the chip.
      send(c, ...streaming.slice(0, 5), ...offer(k, { model: claude }));
      break;
    // The bar with the chip as a phone draws it: the box on a row of its own, attach, the chip and send under it.
    case "settings-chip-typing":
      send(c, ...base, ...offer(k, { model: claude }));
      await type(c, "Can you also add a test for the empty-file case?");
      break;
    case "settings-chip-multiline":
      send(c, ...base, ...offer(k, { model: claude }));
      await type(c, "Two things:\n1. Rename `load_config` to `read_config` everywhere.\n2. Keep the old name as a thin wrapper that logs a deprecation warning.\n\nDo not touch the tests in tests/legacy/ yet.\nRun the linter at the end and tell me what it says.");
      break;
    case "settings-chip-busy-typing":
      send(c, ...streaming.slice(0, 5), ...offer(k, { model: claude }));
      await type(c, "Actually, use the retry helper in utils instead, and keep the old one for one release.");
      break;
    case "settings-chip-busy-multiline":
      send(c, ...streaming.slice(0, 5), ...offer(k, { model: claude }));
      await type(c, "When this is done:\n1. Run the linter.\n2. Run the upload tests three times.\n3. Write the changelog line.\n4. Open the pull request.\n5. Ask for a review.");
      break;
    case "settings-chip-plan":
      // Plan mode on: the chip says "Plan" before the model.
      send(c, ...base, ...offer(k, { model: { value: "haiku", choices: CLAUDE }, plan: { value: true } }, 70, ["model"]));
      break;
    case "settings-chip-pending":
      send(c, ...base, ...offer(k, { model: claude }));
      await until(c, () => c.store.getState().sessionOptions.model?.canChange === true, "a model that can change");
      c.transport.on("command", () => new Promise(() => {}), "POST");
      void c.store.getState().setOption("model", "opus");
      await c.sleep(100);
      break;
    case "settings-sheet":
      send(c, ...base, ...offer(k, { model: claude, mode: "default" }));
      await openSheet(c);
      break;
    case "settings-pending":
      send(c, ...base, ...offer(k, { model: claude, mode: "default" }));
      await openSheet(c);
      c.transport.on("command", () => new Promise(() => {}), "POST");
      await pickRow(c, "opus");
      break;
    case "settings-pending-next":
      send(c, ...base, ...offer(k, { model: claude, mode: "default" }));
      await openSheet(c);
      c.transport.on("command", () => new Promise(() => {}), "POST");
      await pickRow(c, "opus");
      await pickRow(c, "haiku");
      break;
    case "settings-many-search":
      send(c, ...base, ...offer(k, { model: { value: "openai/model-5", choices: manyModels(40) } }));
      await openSheet(c);
      await search(c, "anthropic");
      break;
    case "settings-safe-area":
      // A phone with a home indicator: the sheet, the search field included, stands above it.
      document.documentElement.style.setProperty("--safe-bottom", "34px");
      send(c, ...base, ...offer(k, { model: claude, mode: "default" }));
      await openSheet(c);
      break;
    case "settings-keyboard":
      // The on-screen keyboard is up for the search field (the iPhone embed sets the variable): the field and the filtered list stay above it.
      document.documentElement.style.setProperty("--keyboard-inset", "336px");
      send(c, ...base, ...offer(k, { model: { value: "openai/model-5", choices: manyModels(40) } }));
      await openSheet(c);
      await search(c, "google");
      break;
    case "settings-many":
      send(c, ...base, ...offer(k, { model: { value: "openai/model-5", choices: manyModels(40) } }));
      await openSheet(c);
      break;
    case "settings-no-list":
      send(c, ...base, ...offer(k, { model: { value: "sonnet", reported: "claude-sonnet-5-5" }, mode: "default" }));
      await openSheet(c);
      break;
    case "settings-effort-plan":
      send(c, ...base, ...offer(k, { model: claude, effort: { value: "medium" }, plan: { value: false }, mode: "on-request" }, 70, ["model", "effort", "permission_mode"]));
      await openSheet(c);
      break;
    case "settings-effort-choices":
      send(c, ...base, ...offer(k, { model: claude, effort: { value: "medium", choices: [{ id: "low" }, { id: "medium", label: "Medium" }, { id: "high", label: "High" }] }, plan: { value: true }, mode: "default" }, 70, ["model", "effort", "permission_mode"]));
      await openSheet(c);
      break;
    case "settings-disabled":
      // The agent offers an effort and plan mode but this session's caps do not let the page change them.
      send(c, ...base, ...offer(k, { model: claude, effort: { value: "medium" }, plan: { value: true }, planCaps: false, mode: "default" }, 70, ["model", "permission_mode"]));
      await openSheet(c);
      break;
    case "settings-offline":
      send(c, ...base, ...offer(k, { model: claude, plan: { value: false }, mode: "default" }));
      await until(c, () => c.store.getState().sessionOptions.known, "options");
      c.env.set(false);
      await openSheet(c);
      break;
    case "settings-error":
      send(c, ...base, ...offer(k, { model: claude, mode: "default" }));
      await openSheet(c);
      c.transport.on("command", () => ({ status: 409, body: { error: { message: "claude refused set_model: there is no model called opus on this account" } } }), "POST");
      await pickRow(c, "opus");
      break;
    case "settings-mid-turn":
      send(c, ...streaming.slice(0, 5), ...offer(k, { model: { ...claude, mid: "reply_finishes" }, effort: { value: "medium", mid: "next_turn" }, plan: { value: false, mid: "unverified" }, mode: "default" }, 70, ["model", "effort", "permission_mode"]));
      await openSheet(c);
      break;
    case "settings-mid-turn-changed": {
      // The model changed while the reply runs: the value is new and takes hold after the reply.
      send(c, ...streaming.slice(0, 5), ...offer(k, { model: { value: "haiku", choices: CLAUDE, mid: "reply_finishes" }, effort: { value: "high", mid: "next_turn" }, plan: { value: false } }, 70, ["model", "effort", "permission_mode"]));
      send(c, frame(k, "session.options", 80, { options: { model: { value: "opus", choices: CLAUDE, mid_turn: "reply_finishes" }, effort: { value: "high", mid_turn: "next_turn" }, plan_mode: { value: false, mid_turn: "reply_finishes" } } }));
      await openSheet(c);
      break;
    }
    case "settings-hostile":
      send(c, ...base, ...offer(k, { model: { value: "bulk/model-30", choices: hostileModels() } }));
      await openSheet(c);
      break;
    case "settings-hostile-search":
      send(c, ...base, ...offer(k, { model: { value: "bulk/model-30", choices: hostileModels() } }));
      await openSheet(c);
      await search(c, "script");
      break;
    default:
      throw new Error(`no settings scene ${scene}`);
  }
  await c.sleep(120);
  return true;
}

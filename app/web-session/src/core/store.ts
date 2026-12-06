// The session store: ties the reducer, the connection supervisor and the
// outbox together. It is the only thing the timeline (G12) and the composer
// (G13) import from the core.
//
//   const store = createSessionStore({ sessionKey, transport });
//   store.getState().start();
//   const items = useSessionStore(store, (s) => s.session.items);
//
// Everything with a side effect is injected (transport, timers, randomness,
// environment, IndexedDB), so a test builds a store over scripted ones.
import { createStore, type StoreApi } from "zustand/vanilla";
import { useStore } from "zustand";

import { gate, gateConnected, gateSend, type Refusal } from "./gate";
import {
  FEATURE_COMMAND_LOOKUP,
  FEATURE_REQUIRE_KEEPER,
  Outbox,
  randomOwner,
  SESSION_GONE,
  type OutboxFeatures,
  type OutboxView,
  type SendInput,
  type SendResultData,
} from "./outbox";
import {
  capsAllow,
  describeOptions,
  FEATURE_SESSION_OPTIONS,
  OPTION_NAMES,
  optionsRefusal,
  PAGE_OPTIONS,
  passing,
  sameOptions,
  type CannotChangeReason,
  type OptionName,
  type OptionsWork,
  type OptionValue,
  type OptionWork,
  type SessionOptionsView,
} from "./options";
import { describeSends, type SendView } from "./sends";
import { DeferredStorage, MemoryStorage, openOutboxStorage, type OutboxEntry, type OutboxStorage } from "./outbox-storage";
import { applyHistory, applyLive, beginConnection, reduce } from "./reducer";
import { emptySession, type SessionState } from "./state";
import {
  backoffDelay,
  browserEnvironment,
  realTimers,
  Supervisor,
  type BackoffOptions,
  type ConnectionStatus,
  type Environment,
  type Timers,
} from "./supervisor";
import { sessionPath, type JsonResponse, type Transport } from "./transport";
import type { Frame, MessagesPage, Snapshot } from "./types";

/** What `/v1/status` lists when `POST .../restore` exists (G19). */
export const FEATURE_CHECKPOINT_RESTORE = "checkpoint_restore";

export interface SessionStoreOptions {
  sessionKey: string;
  transport: Transport;
  timers?: Timers;
  random?: () => number;
  environment?: Environment;
  /** Opens the outbox's storage. Default: IndexedDB, or memory when that is missing or throws. */
  openStorage?: () => Promise<OutboxStorage>;
  /** A fresh command id: 1 to 64 characters of letters, digits, `_` and `-`. */
  newId?: () => string;
  backoff?: BackoffOptions;
  silenceMs?: number;
}

/** What an action that reaches the hub answers with. */
export type ActionResult =
  | { ok: true; commandId: string; receipt: string }
  | Refusal
  | { ok: false; reason: "refused"; message: string; status: number }
  | { ok: false; reason: "network"; message: string };

export type SendResult = { ok: true; entry: OutboxEntry } | Refusal;

/**
 * What `continueInSwe` answers (G21): the hub took it (`queued` when the session is on another machine and that
 * machine will answer later; `note` is the hub's own words), or why not, as the hub said it (`code` is its error
 * code, `message` its message).
 */
export type ContinueResult =
  | { ok: true; commandId: string; queued: boolean; note: string }
  | Refusal
  | { ok: false; reason: "refused"; message: string; status: number; code: string }
  /** No answer, or a server error (408, 5xx): the hub may have continued the session. `message` is the hub's own words when it had any. */
  | { ok: false; reason: "network"; message: string };

/** Why `setOption` did not send a change, without touching the network. */
export interface OptionRefusal {
  ok: false;
  reason: CannotChangeReason;
  message: string;
}

/**
 * What `setOption` answers: the post's outcome, or `deferred` when a change of the same option was still in
 * flight (this value is sent once that one settles, unless another replaces it first).
 */
export type SetOptionResult = ActionResult | OptionRefusal | { ok: true; commandId: null; receipt: "deferred" };

export interface SessionStoreState {
  /** What the frames add up to. */
  session: SessionState;
  /** The state of the connection. */
  connection: ConnectionStatus;
  /** Sends not yet finished, and whether they survive a reload. */
  outbox: OutboxView;
  /** What each unfinished send shows, with its reason: what a message bubble reads. */
  sends: SendView[];
  /** The session's options, the value in force for each, and the changes in flight (G34): what a picker reads. */
  sessionOptions: SessionOptionsView;
  /** `start` has run and not been stopped. */
  started: boolean;

  /** Open the stream and the outbox. Safe to call twice. */
  start(): void;
  /** Close everything. The store can be started again. */
  stop(): void;
  /** Check the connection now: the page came back, the network changed, or the native shell woke the app. */
  wake(): void;

  /** Queue a message for the session. It is kept until the hub has it, through a reload. */
  send(input: SendInput): Promise<SendResult>;
  /** Answer an approval or a question. `decision` is allow, deny, always, or the number of a menu row. Needs a live connection. */
  respond(requestId: string, decision: string): Promise<ActionResult>;
  /** Stop the turn. Needs a live connection. */
  interrupt(): Promise<ActionResult>;
  /**
   * Restore the files to a checkpoint (G19). Needs a live connection. `at` is the `seq` of the newest checkpoint or
   * change event the confirm was drawn from, and `files` how many files it listed (left out when the list was cut):
   * the keeper refuses when either no longer holds.
   */
  restore(checkpointId: string, at?: number, files?: number): Promise<ActionResult>;
  /** Whether the hub lists `checkpoint_restore` (null while not known): Restore is offered only then. */
  restoreSupported: boolean | null;
  /**
   * What the hub stored for a command (`GET .../commands/{id}`, G31): its receipt, its reason and its result. Null
   * when the hub does not know it or could not be asked. For a view waiting on a result a reconnect may have skipped.
   */
  lookupCommand(commandId: string): Promise<{ receipt?: string; reason?: string; result?: { ok: boolean; note?: string } } | null>;
  /** Stop one running subagent or background task (G20): `stop_task` through `POST .../command`, one fresh command id. Needs a live connection. */
  stopTask(taskId: string): Promise<ActionResult>;
  /**
   * Change `model`, `effort` or `plan_mode` while the session runs (G34): `set_option` through
   * `POST .../command` with a fresh command id. The shown value changes only when the hub says so; until then the
   * change is `pending` in `sessionOptions`, and a refusal or failure is its `error`, in the hub's words. Asked
   * again while a change of the same option is in flight, only the latest value is sent, after it, through the same
   * gates. `permission_mode` is refused here: it is shown, never sent from a page.
   */
  setOption<N extends OptionName>(name: N, value: OptionValue<N>): Promise<SetOptionResult>;
  /**
   * Continue a read-only session in SWE (G21): `control {op: "attach", keeper_only: true}` with a fresh command id
   * (`keeper_only`: the hub resumes it under a keeper or refuses by name, never by the old tmux attach). Needs a live
   * connection that has caught up, and is allowed on a read-only session (it is what ends that). The row says
   * when it worked: it becomes attached.
   */
  continueInSwe(): Promise<ContinueResult>;
  /** Edit, cancel, or send now (steer) a message in the queue. Needs a live connection. */
  queueAction(op: "edit" | "cancel" | "steer", commandId: string, text?: string): Promise<ActionResult>;
  /** Load the page of timeline before the oldest one held. */
  loadOlder(): Promise<void>;
  /** Forget a send (a failed one the person dismissed). */
  discardSend(commandId: string): Promise<void>;
  /** Send a failed message again as a new one. */
  retrySend(commandId: string): Promise<SendResult | undefined>;
  /** Why a gated action cannot run right now, or null when it can: for a view to disable a control and say why. */
  refusal(): Refusal | null;
}

export type SessionStore = StoreApi<SessionStoreState>;

/** A hook over a store, for the React views: `useSessionStore(store, (s) => s.session.items)`. */
export function useSessionStore<T>(store: SessionStore, selector: (state: SessionStoreState) => T): T {
  return useStore(store, selector);
}

function defaultNewId(): string {
  const bytes = new Uint8Array(12);
  const crypto = globalThis.crypto as Crypto | undefined;
  if (crypto?.getRandomValues) crypto.getRandomValues(bytes);
  else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
  // randomUUID needs a secure context, and the hub is often plain http on a LAN.
  return `w-${Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("")}`;
}

function refusedFrom(response: JsonResponse): ActionResult {
  const body = response.body as { error?: { message?: unknown } } | undefined;
  const text = body?.error?.message;
  const message = typeof text === "string" && text !== "" ? text : `The hub answered ${response.status}`;
  if (response.status === 401 || response.status === 403) {
    return { ok: false, reason: "unauthorized", message: "This device is not signed in to the hub." };
  }
  return { ok: false, reason: "refused", message, status: response.status };
}

const SNAPSHOT_TRIES = 5;
/** A failed option lookup is asked again after 2 s, doubling to at most 30 s (G34). */
const LOOKUP_RETRY_FIRST_MS = 2_000;
const LOOKUP_RETRY_MAX_MS = 30_000;
/** How long an option change the hub took may go without a result before it ends unconfirmed (G34). */
export const OPTION_RESULT_LIMIT_MS = 120_000;
export const OPTION_UNCONFIRMED = "The hub took this change but its result was not seen.";

/** What the outbox needs from a `command.result`. */
function sendResult(data: { ok: boolean; note?: string; cancelled?: boolean }): SendResultData {
  return {
    ok: data.ok,
    ...(data.note === undefined ? {} : { note: data.note }),
    ...(data.cancelled === undefined ? {} : { cancelled: data.cancelled }),
  };
}

export function createSessionStore(options: SessionStoreOptions): SessionStore {
  const timers = options.timers ?? realTimers;
  const random = options.random ?? Math.random;
  const newId = options.newId ?? defaultNewId;
  const environment = options.environment ?? browserEnvironment();
  const key = options.sessionKey;
  const transport = options.transport;

  let supervisor: Supervisor | null = null;
  let outbox: Outbox | null = null;
  // What the outbox held when the store was stopped: a store started again keeps unsent messages
  // even when there is no database to read them back from.
  let carried: OutboxEntry[] = [];
  const owner = randomOwner();
  let generation = 0;
  let wasLive = false;
  let snapshotBusy = false;
  let snapshotWanted: { reason: "hole" | "epoch" } | null = null;
  let snapshotTimer: unknown = null;
  // Messages the stream ended while a snapshot was on its way: the snapshot's text for them is old.
  let endedMeanwhile = new Set<string>();
  // What `/v1/status` lists, read each time the stream goes live and forgotten when it leaves live (G31): a hub
  // that restarts as an older version drops the stream first. Null while not known.
  let features: OutboxFeatures | null = null;
  let featuresBoot = "";
  let liveStretch = 0;
  let statusTimer: unknown = null;
  // G34: whether the hub lists `session_options` (null while not known), and the changes in flight per option.
  let optionsSupported: boolean | null = null;
  let optionWork: OptionsWork = {};
  let optionInputs: unknown[] = [];
  // Counts catch-ups and snapshots: a post answered after one may have had its result skipped by it.
  let catchUps = 0;
  // A lookup that could not settle its change is asked again after a delay while the change is in flight: a quiet
  // stream that stays up brings no catch-up to prompt it. One pass runs at a time; one asked for meanwhile follows.
  let lookupTimer: unknown = null;
  let lookupAttempt = 0;
  // The generation whose lookup pass is running (null: none). A pass left over from before a stop never holds up
  // the next start's lookups.
  let lookupRunning: number | null = null;
  let lookupAgain = false;
  // Each posted change's limit (OPTION_RESULT_LIMIT_MS).
  const resultLimits = new Set<unknown>();

  const store = createStore<SessionStoreState>()((set, get) => {
    const setSession = (session: SessionState) => set({ session });

    /** Each unfinished send with what its bubble shows (`sends`): recomputed whenever what it reads changes. */
    const refreshSends = (): void => {
      const state = get();
      set({
        sends: describeSends({
          outbox: state.outbox,
          connection: state.connection,
          loaded: state.session.loaded,
          online: environment.online(),
        }),
      });
    };

    /** `sessionOptions` again, when what it reads changed; the old object is kept when it says the same. */
    const refreshOptions = (): void => {
      const state = get();
      const { session, connection } = state;
      const inputs = [
        session.options, session.optionChangedSeq, session.turns, session.caps, session.openTurn, session.row,
        session.caughtUp, connection, optionsSupported, optionWork,
      ];
      if (inputs.length === optionInputs.length && inputs.every((value, i) => value === optionInputs[i])) return;
      optionInputs = inputs;
      const next = describeOptions({ session, connection, supported: optionsSupported, work: optionWork });
      if (!sameOptions(next, state.sessionOptions)) set({ sessionOptions: next });
      flushDeferred();
    };

    /**
     * A deferred change whose turn has come (the one before it settled) goes once the gates pass: it waits through a
     * gate that clears by itself and ends with the reason on one that does not.
     */
    const flushDeferred = (): void => {
      for (const name of OPTION_NAMES) {
        const work = optionWork[name];
        if (work === undefined || work.sending || work.next === undefined || work.waiting === undefined) continue;
        const value = work.next;
        const refused = optionRefusal(name);
        if (refused === null) {
          void sendOption(name, value);
        } else if (!passing(refused.reason, optionsSupported)) {
          setWork(name, { sending: null, error: { value, message: refused.message } });
        } else if (refused.message !== work.waiting) {
          setWork(name, { ...work, waiting: refused.message });
        }
      }
    };

    const setWork = (name: OptionName, work: OptionWork): void => {
      optionWork = { ...optionWork, [name]: work };
      refreshOptions();
    };

    /** The hub settled the change sent as `commandId`: `failure` is its reason, or null when it took. */
    const settleOption = (name: OptionName, commandId: string, failure: string | null): void => {
      const work = optionWork[name];
      if (work?.sending?.commandId !== commandId) return;
      const sent = work.sending.value;
      const next = work.next;
      setWork(name, { sending: null, error: failure === null ? null : { value: sent, message: failure } });
      // The latest value asked for goes now, unless it is the one that just took, through the same gates as a first
      // change: one that cannot go now is not sent, and says why.
      if (next === undefined || (failure === null && next === sent)) return;
      const refused = optionRefusal(name);
      if (refused === null) void sendOption(name, next);
      else if (passing(refused.reason, optionsSupported)) {
        setWork(name, { sending: null, next, waiting: refused.message, error: optionWork[name]?.error ?? null });
      } else setWork(name, { sending: null, error: { value: next, message: refused.message } });
    };

    /** A result or a refused receipt the stream (or a lookup) brought, for a change in flight. */
    const optionCommandSettled = (commandId: string): void => {
      const record = get().session.commands[commandId];
      for (const name of OPTION_NAMES) {
        if (optionWork[name]?.sending?.commandId !== commandId) continue;
        if (record?.result !== undefined) {
          settleOption(name, commandId, record.result.ok ? null : record.result.note || "The change did not take.");
        } else if (record?.receipt?.status === "rejected") {
          settleOption(name, commandId, record.receipt.reason || "The hub refused the change.");
        }
      }
    };

    /** After a catch-up, a change the hub took whose result this page has not seen is asked about (G31's lookup).
     * One pass at a time: a pass asked for while one runs is run once it ends, so no command is asked about twice at
     * once. A pass that could not settle a change (no answer, an error other than 404, or the hub's receipt with no
     * result yet) asks again after a growing delay, until the change settles or its limit ends it. */
    const lookUpOptions = async (): Promise<void> => {
      if (lookupRunning === generation) {
        lookupAgain = true;
        return;
      }
      const mine = generation;
      lookupRunning = mine;
      let failed = false;
      try {
        for (const name of OPTION_NAMES) {
          const sending = optionWork[name]?.sending;
          if (!sending?.posted || get().session.commands[sending.commandId]?.result !== undefined) continue;
          let response: JsonResponse;
          try {
            response = await transport.json(sessionPath(key, `commands/${encodeURIComponent(sending.commandId)}`));
          } catch {
            failed = true;
            continue;
          }
          if (mine !== generation) return;
          // 404: the hub does not know the command, and asking again will not change that (the limit ends it).
          if (response.status !== 200) {
            if (response.status !== 404) failed = true;
            continue;
          }
          const body = (response.body ?? {}) as { command_id?: unknown; receipt?: unknown; reason?: unknown; result?: unknown };
          if (body.command_id !== sending.commandId) continue;
          const result = body.result as { ok?: unknown; note?: unknown } | null | undefined;
          if (result !== undefined && result !== null && typeof result === "object") {
            const note = typeof result.note === "string" && result.note !== "" ? result.note : "The change did not take.";
            settleOption(name, sending.commandId, result.ok === true ? null : note);
          } else if (body.receipt === "rejected") {
            settleOption(name, sending.commandId, typeof body.reason === "string" && body.reason !== "" ? body.reason : "The hub refused the change.");
          } else {
            failed = true; // taken, no result yet
          }
        }
      } finally {
        if (lookupRunning === mine) lookupRunning = null;
      }
      if (mine !== generation) return;
      if (lookupAgain) {
        lookupAgain = false;
        void lookUpOptions();
      } else if (failed) retryLookup();
      else lookupAttempt = 0;
    };

    /** One more lookup after a growing delay (2 s doubling to 30 s); at most one is waiting. */
    const retryLookup = (): void => {
      if (lookupTimer !== null) return;
      const delay = Math.min(LOOKUP_RETRY_FIRST_MS * 2 ** lookupAttempt, LOOKUP_RETRY_MAX_MS);
      lookupAttempt++;
      const mine = generation;
      lookupTimer = timers.setTimeout(() => {
        lookupTimer = null;
        if (mine === generation) void lookUpOptions();
      }, delay);
    };

    /** A catch-up asks at once, with the retries counted afresh. */
    const lookUpAfterCatchUp = (): void => {
      if (lookupTimer !== null) timers.clearTimeout(lookupTimer);
      lookupTimer = null;
      lookupAttempt = 0;
      void lookUpOptions();
    };

    /** A change the hub took can never hold its option for ever: with no result after the limit, it ends unconfirmed
     * and the latest value asked for goes. `set_option` sets a value, so sending a newer one after it is safe, and
     * the hub's `session.options` says what holds. */
    const startResultLimit = (name: OptionName, commandId: string): void => {
      const mine = generation;
      const handle = timers.setTimeout(() => {
        resultLimits.delete(handle);
        if (mine !== generation || optionWork[name]?.sending?.commandId !== commandId) return;
        if (get().session.commands[commandId]?.result !== undefined) return;
        settleOption(name, commandId, OPTION_UNCONFIRMED);
      }, OPTION_RESULT_LIMIT_MS);
      resultLimits.add(handle);
    };

    /** Why `name` cannot be changed now, before any network call; null when it can. */
    const optionRefusal = (name: OptionName): OptionRefusal | null => {
      if (!PAGE_OPTIONS.includes(name)) {
        return { ok: false, reason: "display_only", message: "The permission mode is changed where the session runs, not from here." };
      }
      const { session, connection } = get();
      const refusal = optionsRefusal(session, connection, optionsSupported);
      if (refusal !== null) return { ok: false, ...refusal };
      if (session.options?.[name] === undefined || !capsAllow(session, name)) {
        return { ok: false, reason: "not_allowed", message: "This session cannot change that." };
      }
      return null;
    };

    const sendOption = async (name: OptionName, value: string | boolean): Promise<ActionResult> => {
      const commandId = newId();
      const mine = generation;
      const seen = catchUps;
      setWork(name, { sending: { commandId, value, posted: false }, error: optionWork[name]?.error ?? null });
      let response: JsonResponse;
      try {
        response = await post("command", { op: "set_option", name, value, command_id: commandId });
      } catch (error) {
        const message = error instanceof Error ? error.message : "The hub could not be reached";
        if (mine === generation) settleOption(name, commandId, message);
        return { ok: false, reason: "network", message };
      }
      if (response.status >= 200 && response.status < 300) {
        const body = (response.body ?? {}) as { receipt?: unknown; reason?: unknown };
        const receipt = typeof body.receipt === "string" ? body.receipt : "accepted";
        if (mine !== generation) return { ok: true, commandId, receipt };
        const work = optionWork[name];
        if (work?.sending?.commandId === commandId) setWork(name, { ...work, sending: { ...work.sending, posted: true } });
        // A result that came down the stream before this answer has settled it already (`ingest`). One a catch-up
        // or snapshot skipped while the post was out is looked up, as the catch-up could not (it was not posted yet).
        if (receipt === "rejected") {
          settleOption(name, commandId, typeof body.reason === "string" && body.reason !== "" ? body.reason : "The hub refused the change.");
        } else {
          if (optionWork[name]?.sending?.commandId === commandId) startResultLimit(name, commandId);
          if (catchUps !== seen && get().session.caughtUp) void lookUpOptions();
        }
        return { ok: true, commandId, receipt };
      }
      const refused = refusedFrom(response);
      if (mine === generation && !refused.ok) settleOption(name, commandId, refused.message);
      return refused;
    };

    const setOutbox = (view: OutboxView): void => {
      set({ outbox: view });
      refreshSends();
    };

    const ingest = (frame: Frame): void => {
      const before = get().session;
      const { state, effects } = reduce(before, frame);
      set({ session: state });
      // A catch-up ended: a result it did not replay (a snapshot carries none) can be looked up now. So can one a
      // snapshot taken on an epoch change inside a connection left out.
      if ((!before.caughtUp && state.caughtUp) || (frame.type === "session.snapshot" && state.caughtUp)) outbox?.caughtUp();
      // The session's row is known now: sends that waited for that may go.
      if (!before.loaded && state.loaded) {
        refreshSends();
        outbox?.wake();
      }
      if (snapshotBusy) {
        const still = new Set(state.live.map((entry) => entry.id));
        for (const entry of before.live) if (!still.has(entry.id)) endedMeanwhile.add(entry.id);
      }
      if (frame.type === "command.result" && frame.command_id !== undefined && frame.command_id !== "") {
        outbox?.noteResult(frame.command_id, sendResult(frame.data));
      }
      if (frame.type === "command.receipt" && frame.command_id !== undefined && frame.command_id !== "") {
        outbox?.noteReceipt(frame.command_id, frame.data.status, frame.data.reason);
      }
      if ((frame.type === "command.result" || frame.type === "command.receipt") && frame.command_id) {
        optionCommandSettled(frame.command_id);
      }
      // A catch-up, or a snapshot that replaced the state on a live stream (an overflow, an epoch change), carries
      // no command results: a change whose result it skipped is looked up.
      if ((!before.caughtUp && state.caughtUp) || (frame.type === "session.snapshot" && state.caughtUp)) {
        catchUps++;
        lookUpAfterCatchUp();
      } else if (frame.type === "session.snapshot") {
        catchUps++;
      }
      refreshOptions();
      for (const effect of effects) {
        if (effect.type === "fetch_snapshot") wantSnapshot(effect.reason);
      }
    };

    // -- the snapshot a hole or an epoch change asks for -----------------

    const wantSnapshot = (reason: "hole" | "epoch"): void => {
      // An epoch change needs the whole snapshot, which covers a hole too.
      if (snapshotBusy) {
        snapshotWanted = { reason: snapshotWanted?.reason === "epoch" ? "epoch" : reason };
        return;
      }
      void fetchSnapshot(reason, 1);
    };

    const fetchSnapshot = async (reason: "hole" | "epoch", attempt: number): Promise<void> => {
      if (!snapshotBusy || attempt === 1) endedMeanwhile = new Set();
      snapshotBusy = true;
      const mine = generation;
      let body: unknown;
      try {
        const response = await transport.json(sessionPath(key, "snapshot"));
        if (response.status >= 200 && response.status < 300) body = response.body;
      } catch {
        // Retried below.
      }
      if (mine !== generation) return;
      if (body !== undefined && body !== null && typeof body === "object") {
        const snapshot = body as Snapshot;
        const held = get().session;
        if (reason === "epoch") {
          // A snapshot older than what the stream has already given is not taken.
          if (snapshot.epoch === held.epoch && snapshot.head < held.cursor) {
            snapshotBusy = false;
            return;
          }
          ingest({ v: 2, type: "session.snapshot", session: key, ts: timers.now() / 1000, data: snapshot });
        } else {
          setSession(applyLive(held, snapshot.live, endedMeanwhile));
        }
        snapshotBusy = false;
        const next = snapshotWanted;
        snapshotWanted = null;
        if (next !== null) wantSnapshot(next.reason);
        return;
      }
      if (attempt >= SNAPSHOT_TRIES) {
        // The next catch-up's state frame restores the text; so does the message's completion.
        snapshotBusy = false;
        snapshotWanted = null;
        return;
      }
      snapshotTimer = timers.setTimeout(() => {
        snapshotTimer = null;
        if (mine === generation) void fetchSnapshot(reason, attempt + 1);
      }, backoffDelay(attempt, random, options.backoff));
    };

    // -- the hub's features (G31) -----------------------------------------

    const forgetFeatures = (): void => {
      liveStretch++;
      if (statusTimer !== null) timers.clearTimeout(statusTimer);
      statusTimer = null;
      features = null;
      featuresBoot = "";
      optionsSupported = null;
      refreshOptions();
      if (get().restoreSupported !== null) set({ restoreSupported: null });
    };

    const fetchFeatures = async (attempt: number): Promise<void> => {
      const stretch = liveStretch;
      let listed: unknown;
      let boot = "";
      try {
        const response = await transport.json("/v1/status");
        if (response.status >= 200 && response.status < 300) {
          const body = response.body as { features?: unknown; boot_id?: unknown } | undefined;
          listed = body?.features;
          boot = typeof body?.boot_id === "string" ? body.boot_id : "";
        }
      } catch {
        // Tried again below.
      }
      if (stretch !== liveStretch) return; // the stream left live meanwhile: this answer may be another hub's
      if (Array.isArray(listed)) {
        featuresBoot = boot;
        features = { requireKeeper: listed.includes(FEATURE_REQUIRE_KEEPER), lookup: listed.includes(FEATURE_COMMAND_LOOKUP) };
        optionsSupported = listed.includes(FEATURE_SESSION_OPTIONS);
        refreshOptions();
        set({ restoreSupported: listed.includes(FEATURE_CHECKPOINT_RESTORE) });
        outbox?.featuresChanged();
        return;
      }
      // Asked again on the backoff for as long as the stream stays live: a send in doubt waits on the answer.
      statusTimer = timers.setTimeout(() => {
        statusTimer = null;
        if (stretch === liveStretch) void fetchFeatures(attempt + 1);
      }, backoffDelay(attempt, random, options.backoff));
    };

    /**
     * Right before a keeper-only post: the hub answering now still lists `require_keeper` and is the process the
     * features were read from (same `boot_id`). Otherwise they are read again, and the post waits for them.
     */
    const confirmKeeperOnly = async (): Promise<boolean> => {
      const stretch = liveStretch;
      if (features === null || !features.requireKeeper) return false;
      let ok = false;
      try {
        const response = await transport.json("/v1/status");
        const body = response.body as { features?: unknown; boot_id?: unknown } | undefined;
        ok =
          response.status >= 200 &&
          response.status < 300 &&
          Array.isArray(body?.features) &&
          body.features.includes(FEATURE_REQUIRE_KEEPER) &&
          body.boot_id === featuresBoot;
      } catch {
        ok = false;
      }
      if (stretch !== liveStretch) return false;
      if (!ok) {
        forgetFeatures();
        void fetchFeatures(1);
      }
      return ok;
    };

    // -- the connection --------------------------------------------------

    const onStatus = (connection: ConnectionStatus): void => {
      const before = get().connection.state;
      set({ connection });
      refreshSends();
      refreshOptions();
      const live = connection.state === "live";
      if (live && !wasLive) {
        forgetFeatures();
        void fetchFeatures(1);
        outbox?.wake();
      } else if (!live && wasLive) {
        forgetFeatures();
      }
      wasLive = live;
      // States nothing will send out of: every send still open ends now, with the reason.
      if (connection.state !== before) {
        if (connection.state === "gone") outbox?.sessionGone(SESSION_GONE);
        else if (connection.state === "outdated") outbox?.sessionGone("Not sent: the hub is too old for this view.");
      }
    };

    const gated = async (
      send: (commandId: string) => Promise<JsonResponse>,
    ): Promise<ActionResult> => {
      const refusal = gate(get().connection, get().session);
      if (refusal !== null) return refusal;
      const commandId = newId();
      let response: JsonResponse;
      try {
        response = await send(commandId);
      } catch (error) {
        return { ok: false, reason: "network", message: error instanceof Error ? error.message : "The hub could not be reached" };
      }
      if (response.status >= 200 && response.status < 300) {
        const receipt = (response.body as { receipt?: unknown } | undefined)?.receipt;
        return { ok: true, commandId, receipt: typeof receipt === "string" ? receipt : "accepted" };
      }
      return refusedFrom(response);
    };

    const post = (tail: string, body: Record<string, unknown>) =>
      transport.json(sessionPath(key, tail), { method: "POST", body });

    return {
      session: emptySession(),
      connection: { state: "connecting", attempt: 0, since: timers.now(), retryAt: null, detail: "" },
      outbox: { entries: [], persistent: false, note: "", paused: null, inFlight: null, owner: "", loading: false, storageDown: false },
      sends: [],
      sessionOptions: { known: false, turnOpen: false },
      restoreSupported: null,
      started: false,

      start() {
        if (get().started) return;
        generation++;
        set({ started: true });
        const opening = (options.openStorage ?? (() => openOutboxStorage(undefined, () => outbox?.refresh())))();
        // `openOutboxStorage` never fails (it falls back to memory itself); a custom `openStorage` can.
        const storage = new DeferredStorage(
          Promise.resolve(opening).catch((error: unknown) => {
            const text = error instanceof Error ? error.message : String(error);
            return new MemoryStorage(`The outbox storage did not open (${text}); sends are kept in memory and will not survive a reload`);
          }),
        );
        outbox = new Outbox({
          initial: carried,
          session: key,
          storage,
          transport,
          timers,
          random,
          newId,
          // Nothing is posted before the session's row is known, while offline, or while the hub refuses.
          canPost: () =>
            environment.online() &&
            get().session.loaded &&
            !["unauthorized", "gone", "outdated", "offline"].includes(get().connection.state),
          // One owner for every outbox this store makes: a claim from before a stop() is this page's own.
          owner,
          // A post that was out when the store stopped answers to the outbox that replaced it.
          onLate: (entry, settled) => {
            // What a later start() hands over must not undo it: a settled send is not sent again.
            carried = carried.flatMap((e) => (e.commandId !== entry.commandId ? [e] : settled ? [] : [entry]));
            outbox?.adoptLate(entry, settled);
          },
          // A result this store took in before the outbox loaded its stored sends (a stop() and start(), say).
          knownReceipt: (commandId) => get().session.commands[commandId]?.receipt,
          knownResult: (commandId) => {
            const result = get().session.commands[commandId]?.result;
            return result === undefined ? undefined : sendResult(result);
          },
          features: () => features,
          confirmKeeperOnly,
          keeperRow: () => get().session.row?.mode === "keeper",
          ...(options.backoff === undefined ? {} : { backoff: options.backoff }),
          onChange: (view) => setOutbox(view),
        });
        // The new outbox's view at once, loading: the old one's would offer Discard on entries it no longer holds.
        setOutbox(outbox.view);
        void outbox.init();
        supervisor = new Supervisor({
          transport,
          timers,
          random,
          environment,
          sessionKey: key,
          cursor: () => {
            const { cursor, epoch } = get().session;
            return { last: cursor, epoch };
          },
          onFrame: ingest,
          onConnecting: () => setSession(beginConnection(get().session)),
          onStatus,
          ...(options.backoff === undefined ? {} : { backoff: options.backoff }),
          ...(options.silenceMs === undefined ? {} : { silenceMs: options.silenceMs }),
        });
        supervisor.start();
        set({ connection: supervisor.status });
      },

      stop() {
        if (!get().started) return;
        generation++;
        supervisor?.stop();
        supervisor = null;
        carried = outbox?.carry() ?? carried;
        outbox?.close();
        outbox = null;
        if (snapshotTimer !== null) timers.clearTimeout(snapshotTimer);
        snapshotTimer = null;
        snapshotBusy = false;
        snapshotWanted = null;
        wasLive = false;
        forgetFeatures();
        // A change in flight is not followed past a stop: the value the hub says is what shows.
        optionWork = {};
        if (lookupTimer !== null) timers.clearTimeout(lookupTimer);
        lookupTimer = null;
        lookupAttempt = 0;
        lookupAgain = false;
        for (const handle of resultLimits) timers.clearTimeout(handle);
        resultLimits.clear();
        refreshOptions();
        set({ started: false });
      },

      wake() {
        supervisor?.wake();
        outbox?.wake();
      },

      async send(input) {
        const refusal = gateSend(get().connection, get().session);
        if (refusal !== null) return refusal;
        if (outbox === null) {
          return { ok: false, reason: "not_live", message: "The session view has not started." };
        }
        return { ok: true, entry: await outbox.send(input) };
      },

      respond: (requestId, decision) =>
        gated((commandId) => post("approval", { request_id: requestId, decision, command_id: commandId })),

      interrupt: () => gated((commandId) => post("control", { op: "interrupt", command_id: commandId })),

      async setOption(name, value) {
        const refusal = optionRefusal(name);
        if (refusal !== null) return refusal;
        const work = optionWork[name];
        if (work?.sending) {
          // One change of an option at a time, in order: the last one asked for is the one that goes next.
          setWork(name, { ...work, next: value, error: null });
          return { ok: true, commandId: null, receipt: "deferred" };
        }
        setWork(name, { sending: null, error: null });
        return sendOption(name, value);
      },

      lookupCommand: async (commandId) => {
        let response: JsonResponse;
        try {
          response = await transport.json(sessionPath(key, `commands/${encodeURIComponent(commandId)}`));
        } catch {
          return null;
        }
        if (response.status !== 200) return null;
        const body = (response.body ?? {}) as { command_id?: unknown; receipt?: unknown; reason?: unknown; result?: unknown };
        if (body.command_id !== commandId) return null;
        const raw = body.result as { ok?: unknown; note?: unknown } | null | undefined;
        return {
          ...(typeof body.receipt === "string" ? { receipt: body.receipt } : {}),
          ...(typeof body.reason === "string" && body.reason !== "" ? { reason: body.reason } : {}),
          ...(raw !== null && typeof raw === "object"
            ? { result: { ok: raw.ok === true, ...(typeof raw.note === "string" && raw.note !== "" ? { note: raw.note } : {}) } }
            : {}),
        };
      },
      restore: (checkpointId, at, files) =>
        gated((commandId) =>
          post("restore", {
            checkpoint_id: checkpointId,
            ...(at === undefined ? {} : { at }),
            ...(files === undefined ? {} : { files }),
            command_id: commandId,
          }),
        ),

      async continueInSwe() {
        const refusal = gateConnected(get().connection, get().session);
        if (refusal !== null) return refusal;
        const commandId = newId();
        let response: JsonResponse;
        try {
          response = await post("control", { op: "attach", mode: "auto", keeper_only: true, command_id: commandId });
        } catch (error) {
          return { ok: false, reason: "network", message: error instanceof Error ? error.message : "The hub could not be reached" };
        }
        const body = response.body as { note?: unknown; error?: { code?: unknown; message?: unknown } } | undefined;
        if (response.status >= 200 && response.status < 300) {
          return { ok: true, commandId, queued: response.status === 202, note: typeof body?.note === "string" ? body.note : "" };
        }
        if (response.status === 401 || response.status === 403) {
          return { ok: false, reason: "unauthorized", message: "This device is not signed in to the hub." };
        }
        const text = body?.error?.message;
        const code = body?.error?.code;
        const message = typeof text === "string" && text !== "" ? text : `The hub answered ${response.status}`;
        // A gateway or server error does not say the attach failed: it may have run before the answer went wrong.
        if (response.status >= 500 || response.status === 408) return { ok: false, reason: "network", message };
        return {
          ok: false,
          reason: "refused",
          message,
          status: response.status,
          code: typeof code === "string" ? code : "",
        };
      },

      stopTask: (taskId) => gated((commandId) => post("command", { op: "stop_task", task_id: taskId, command_id: commandId })),

      queueAction: (op, queuedId, text) =>
        gated((commandId) =>
          post("queue", {
            client_id: queuedId,
            op,
            command_id: commandId,
            ...(op === "edit" && text !== undefined ? { text } : {}),
          }),
        ),

      async loadOlder() {
        const { hasMore, nextBefore, epoch, bootId } = get().session;
        if (!hasMore || nextBefore === null) return;
        const mine = generation;
        try {
          const response = await transport.json(`${sessionPath(key, "messages")}?v=2&before=${nextBefore}&limit=100`);
          if (mine !== generation || response.status < 200 || response.status >= 300) return;
          // A new journal began while the page was out (the page belongs to the old one), or a snapshot moved
          // the page marker (applying the page would leave a stretch later calls step over): drop the page.
          const now = get().session;
          if (now.epoch !== epoch || now.bootId !== bootId || now.nextBefore !== nextBefore) return;
          setSession(applyHistory(get().session, response.body as MessagesPage));
        } catch {
          // The button stays; try again.
        }
      },

      async discardSend(commandId) {
        await outbox?.discard(commandId);
      },

      async retrySend(commandId) {
        const refusal = gateSend(get().connection, get().session);
        if (refusal !== null) return refusal;
        const entry = await outbox?.retry(commandId);
        return entry === undefined ? undefined : { ok: true, entry };
      },

      refusal: () => gate(get().connection, get().session),
    };
  });

  return store;
}

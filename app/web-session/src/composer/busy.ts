import type { SessionStoreState } from "../core";

/**
 * Whether a reply is being written, as the bar means it: a turn is open, or the session's phase is running or
 * waiting. The bar's Stop and Queue controls and the settings chip's short name read it from here, so they never disagree.
 */
export function replyRunning(state: Pick<SessionStoreState, "session">): boolean {
  const { openTurn, phase } = state.session;
  return openTurn !== null || phase === "running" || phase === "waiting";
}

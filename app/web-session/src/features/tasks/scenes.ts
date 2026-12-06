// The task scenes for the screens page (src/session/screens), G20: subagent and background task rows running and
// finished. `task-stop-confirm` is `tasks-running` with Stop pressed once (the shoot clicks it). Dev only.
import { nowS, openSession, sceneFrame, type FeatureSceneContext } from "../plan/scenes";

export async function tasksScene(scene: string, c: FeatureSceneContext): Promise<boolean> {
  if (scene !== "tasks-running" && scene !== "tasks-finished" && scene !== "task-stop-confirm") return false;
  const now = nowS();
  const f = (type: string, seq: number, data: unknown, turn: string | null = "t1", ago = 60 - seq + 100) => sceneFrame(c.key, type, seq, data, turn, now - ago);
  const finished = scene === "tasks-finished";
  c.transport.frames(
    ...openSession(c),
    f("turn.started", 101, { by: "web" }),
    f("message.completed", 102, { id: "u1", kind: "user", text: "Find out why the upload tests are flaky, and keep the test run going meanwhile." }),
    f("tool.started", 103, { call_id: "agent-1", name: "Agent", summary: "Agent · Look for timing in the upload tests" }),
    f("task.updated", 104, { task_id: "a1", kind: "subagent", status: "running", parent_turn_id: "t1", title: "Look for timing in the upload tests", can_stop: true }, null, 95),
    f("tool.completed", 105, { call_id: "agent-1", status: "ok", output: "Started in the background." }),
    f("tool.started", 106, { call_id: "s1", name: "Grep", summary: "Grep setTimeout in tests/upload", input: { pattern: "setTimeout" }, task_id: "a1" }, "t1", 80),
    f("tool.completed", 107, { call_id: "s1", status: "ok", output: "tests/upload.test.ts:40" }),
    f("tool.started", 108, { call_id: "s2", name: "Read", summary: "Read tests/upload.test.ts", input: { path: "tests/upload.test.ts" }, task_id: "a1" }, "t1", 70),
    f("task.updated", 109, { task_id: "b1", kind: "background", status: "running", parent_turn_id: "t1", title: "pnpm test upload --repeat 50", can_stop: true }, null, 64),
    f("task.updated", 110, { task_id: "a2", kind: "subagent", status: "running", parent_turn_id: "t1", title: "Check the retry delays against the spec", can_stop: true }, null, 50),
  );
  if (finished) {
    c.transport.frames(
      f("tool.completed", 111, { call_id: "s2", status: "ok", output: "..." }),
      f("task.updated", 112, { task_id: "a1", kind: "subagent", status: "completed", parent_turn_id: "t1", title: "Look for timing in the upload tests", can_stop: false }, null, 30),
      f("task.updated", 113, { task_id: "b1", kind: "background", status: "stopped", parent_turn_id: "t1", title: "pnpm test upload --repeat 50", can_stop: false }, null, 22),
      f("task.updated", 114, { task_id: "a2", kind: "subagent", status: "failed", parent_turn_id: "t1", title: "Check the retry delays against the spec", can_stop: false }, null, 20),
      f("message.completed", 115, { id: "r1", kind: "assistant", text: "The flaky test waits a fixed 40 ms for a retry that can take up to 2 s. I stopped the repeat run once it failed twice." }),
      f("turn.ended", 116, { status: "completed", duration_s: 44 }),
      f("session.state", 117, { state: "idle" }, null),
    );
  }
  return true;
}

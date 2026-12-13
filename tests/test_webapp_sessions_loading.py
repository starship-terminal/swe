"""sessions.js while the hub is still reading a harness.

After a restart, or while a harness's parser fails, ``/v1/app/sessions``
lacks that harness's rows and names it in ``loading_harnesses`` (``*``:
nothing read yet). The page keeps the rows it held of those instead of
dropping them, says the hub is still reading, and asks again in the
background on a backoff.
"""

import shutil
import unittest

from tests import test_webapp_session_actions as actions
from tests.test_webapp_session_actions import SESSIONS_JS, _run_node


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestSessionsWhileLoading(unittest.TestCase):
    PRELUDE = actions.TestSessionActionRules.PRELUDE + (
        "const timers = [];\n"
        "globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms }); return timers.length; };\n"
        "globalThis.clearTimeout = () => {};\n"
        "let reads = 0;\nlet nextRead = () => ({ status: 200, data: { sessions: [] } });\n"
        "globalThis.api = async (path) => { reads++; return nextRead(path); };\n"
        "globalThis.pinLedger = { clock: 0 };\n")

    def run_js(self, body):
        script = (self.PRELUDE + SESSIONS_JS.read_text(encoding="utf-8")
                  + "\n(async () => { const out = await (async () => {" + body + "})();"
                  + " process.stdout.write(JSON.stringify(out)); })()"
                  + ".catch((e) => { console.error(e); process.exit(1); });\n")
        return _run_node(self, script)

    def test_a_loading_harness_keeps_its_rows(self):
        out = self.run_js("""
            const prev = [{ key: "claude:a" }, { key: "codex:b" }, { key: "claude:r@sat1" }];
            return {
              claude: keepLoading([{ key: "codex:c" }], prev, ["claude"]).map((r) => r.key),
              all: keepLoading([], prev, ["*"]).map((r) => r.key),
              none: keepLoading([{ key: "codex:c" }], prev, []).map((r) => r.key),
              listed: keepLoading([{ key: "claude:a", title: "new" }], prev, ["claude"]),
              harnesses: [loadingHarnesses({ loading_harnesses: ["claude", 3] }),
                          loadingHarnesses({}), loadingHarnesses(null)],
            };""")
        # A satellite row is never kept here: the hub keeps those itself.
        self.assertEqual(out["claude"], ["codex:c", "claude:a"])
        self.assertEqual(out["all"], ["codex:b", "claude:a"])
        self.assertEqual(out["none"], ["codex:c"])
        self.assertEqual(out["listed"], [{"key": "claude:a", "title": "new"}])
        self.assertEqual(out["harnesses"], [["claude"], [], []])

    def test_kept_rows_go_back_in_the_hubs_order(self):
        # The list groups consecutive rows by day: a kept row from today
        # must not land after yesterday's.
        out = self.run_js("""
            const prev = [{ key: "claude:new", last_active_at: 300 }, { key: "claude:tie", last_active_at: 100 }];
            const rows = [{ key: "codex:mid", last_active_at: 200 }, { key: "codex:old", last_active_at: 100 }];
            return keepLoading(rows, prev, ["claude"]).map((r) => r.key);""")
        self.assertEqual(out, ["claude:new", "codex:mid", "codex:old", "claude:tie"])

    def test_details_from_a_link_keeps_the_held_rows(self):
        out = self.run_js("""
            sessionsPage.data = { sessions: [{ key: "claude:a", last_active_at: 5 }] };
            nextRead = () => ({ status: 200, data: { sessions: [{ key: "codex:b", last_active_at: 6 }],
                                                     loading_harnesses: ["claude"] } });
            await sessionDetails("codex:zzz");
            return sessionsPage.data.sessions.map((r) => r.key);""")
        self.assertEqual(out, ["codex:b", "claude:a"])

    def _page(self):
        return """
            const panel = { innerHTML: "" };
            const sheet = { open: false, listeners: [],
                            addEventListener(t, fn) { this.listeners.push(fn); } };
            globalThis.document = { getElementById: (id) => id === "session-search" ? {}
                                      : id === "session-sheet" ? sheet : panel,
                                    activeElement: null, contains: () => true };
            let paints = 0;
            paintSessions = () => { paints++; };
        """

    def test_a_401_in_the_background_shows_the_pairing_view(self):
        out = self.run_js(self._page() + """
            sessionsPage.data = { sessions: [{ key: "claude:a" }], loading_harnesses: ["claude"] };
            nextRead = () => ({ status: 401, data: null });
            const before = timers.length;
            await refreshWhileLoading(sessionsPage.gen);
            return { gated, timers: timers.length - before };""")
        self.assertEqual(out, {"gated": 1, "timers": 0})

    def test_a_hub_that_has_read_nothing_keeps_the_page(self):
        out = self.run_js(self._page() + """
            sessionsPage.data = { sessions: [{ key: "claude:r@sat1" }, { key: "claude:a" }] };
            nextRead = () => ({ status: 503, data: { error: { code: "catalog_loading" } } });
            await refreshWhileLoading(sessionsPage.gen);
            const held = sessionsPage.data.sessions.map((r) => r.key);
            sessionsPage.data = null;
            await refreshWhileLoading(sessionsPage.gen);
            return { held, loading: sessionsPage.data.loading_harnesses,
                     first: sessionsPage.data.sessions, timers: timers.length };""")
        self.assertEqual(out["held"], ["claude:r@sat1", "claude:a"])
        self.assertEqual(out["loading"], ["*"])
        self.assertEqual(out["first"], [])
        self.assertEqual(out["timers"], 2)

    def test_an_open_details_sheet_waits_for_the_repaint(self):
        out = self.run_js(self._page() + """
            sessionsPage.data = { sessions: [] };
            sheet.open = true;
            nextRead = () => ({ status: 200, data: { sessions: [{ key: "codex:b" }], loading_harnesses: ["claude"] } });
            await refreshWhileLoading(sessionsPage.gen);
            const whileOpen = paints;
            sheet.open = false;
            sheet.listeners.forEach((fn) => fn());
            return { whileOpen, afterClose: paints };""")
        self.assertEqual(out, {"whileOpen": 0, "afterClose": 1})

    def test_the_machine_strip_comes_back_after_a_hub_that_read_nothing(self):
        out = self.run_js(self._page() + """
            sessionsHeader = () => ""; sessionsSkeleton = () => "";
            nextRead = (path) => path === "/v1/machines"
              ? { status: 200, data: { machines: [{ id: "m1" }, { id: "m2" }] } }
              : { status: 503, data: { error: { code: "catalog_loading" } } };
            await renderSessions(null);
            await new Promise((r) => setImmediate(r));
            return { machines: sessionsPage.machines, loading: sessionsPage.data.loading_harnesses,
                     timers: timers.length };""")
        self.assertEqual(out["machines"], [{"id": "m1"}, {"id": "m2"}])
        self.assertEqual(out["loading"], ["*"])
        self.assertEqual(out["timers"], 1)

    def test_the_page_says_the_hub_is_still_reading(self):
        out = self.run_js("""
            return [loadingNote({ loading_harnesses: ["*"] }),
                    loadingNote({ loading_harnesses: ["claude", "codex"] }),
                    loadingNote({ loading_harnesses: [] })];""")
        self.assertIn("still reading its sessions", out[0])
        self.assertIn("its claude, codex sessions", out[1])
        self.assertEqual(out[2], "")

    def test_a_held_row_and_its_read_mark_survive_a_loading_answer(self):
        out = self.run_js("""
            sessionsPage.data = { sessions: [{ key: "claude:a", unread: true, last_active_at: 5 }] };
            unread.marks.set("claude:a", 9);
            const loading = takeSessions({ sessions: [], loading_harnesses: ["*"] }, 0);
            return { loading, keys: sessionsPage.data.sessions.map((r) => r.key),
                     mark: unread.marks.get("claude:a") };""")
        self.assertEqual(out, {"loading": ["*"], "keys": ["claude:a"], "mark": 9})

    def test_it_asks_again_on_a_backoff_until_read(self):
        out = self.run_js("""
            globalThis.document = { getElementById: (id) => id === "session-search" ? {} : { innerHTML: "" },
                                    activeElement: null, contains: () => true };
            paintSessions = () => {};
            sessionsPage.data = { sessions: [] };
            const gen = sessionsPage.gen;
            nextRead = () => ({ status: 200, data: { sessions: [], loading_harnesses: ["*"] } });
            askAgainWhileLoading(gen, ["*"]);
            for (let i = 0; i < 5; i++) await timers[timers.length - 1].fn();
            const delays = timers.map((t) => t.ms);
            nextRead = () => ({ status: 200, data: { sessions: [{ key: "claude:a" }], loading_harnesses: [] } });
            await timers[timers.length - 1].fn();
            const after = timers.length;
            // A page left behind stops asking.
            askAgainWhileLoading(gen, ["*"]);
            sessionsPage.gen++;
            await timers[timers.length - 1].fn();
            return { delays, after, total: timers.length, reads,
                     keys: sessionsPage.data.sessions.map((r) => r.key), tries: sessionsPage.loadingTries };""")
        self.assertEqual(out["delays"], [2000, 4000, 8000, 16000, 30000, 30000])
        self.assertEqual(out["keys"], ["claude:a"])
        # Read everything: no further timer, and the backoff starts over.
        self.assertEqual(out["after"], 6)
        self.assertEqual(out["total"], 7)
        self.assertEqual(out["reads"], 6)
        self.assertEqual(out["tries"], 1)


if __name__ == "__main__":
    unittest.main()

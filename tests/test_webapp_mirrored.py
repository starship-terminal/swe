"""Mirrored sessions in the web app (#1918): a session whose harness
deleted its transcript and whose read-only copy swe kept.

``/v1/app/sessions`` rows carry ``mirrored``; the Sessions list tags such
a row and offers no Attach, Detach, Resume or Fork on it; its chat opens
with a one-line notice and falls back to a calm empty state when the hub
cannot read the copy yet. Live rows are left exactly as they were."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from swe.webapp import sessions

from tests.test_webapp_chat_queue import CHAT_JS, PRELUDE

STATIC = Path(__file__).resolve().parent.parent / "src" / "swe" / "webapp" / "static"
SESSIONS_JS = STATIC / "sessions.js"
HINT = "Its transcript was deleted by the harness. swe kept a read-only copy."


def _run_node(test, script):
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(script)
    test.addCleanup(Path(f.name).unlink)
    done = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=30)
    test.assertEqual(done.returncode, 0, done.stderr)
    return json.loads(done.stdout)


class TestMirroredRows(unittest.TestCase):
    """The page data: what the hub's catalog says reaches the row."""

    def build(self, **extra):
        row = {"key": "claude:a", "id": "a", "harness": "claude", "machine_id": "hub",
               "last_active_at": 5, "status": None, "resume": None, **extra}
        return sessions.build([row], {}, "hub", {}, scanned=True)[0]

    def test_the_row_carries_mirrored(self):
        self.assertTrue(self.build(mirrored=True)["mirrored"])
        # An older hub or satellite row has no field: a live session.
        self.assertFalse(self.build()["mirrored"])

    def test_a_mirrored_row_offers_nothing_to_resume_attach_or_fork(self):
        row = self.build(mirrored=True, attachable=True, can_fork=True,
                         resume={"argv": ["claude", "--resume", "a"], "cwd": "/w"})
        self.assertEqual((row["resume"], row["attachable"], row["can_fork"]), (None, False, False))

    def test_a_live_row_is_unchanged(self):
        row = self.build(attachable=True, can_fork=True, status="done",
                         resume={"argv": ["claude", "--resume", "a"], "cwd": "/w"})
        self.assertEqual((row["attachable"], row["can_fork"], row["status"]), (True, True, "done"))
        self.assertEqual(row["resume"]["argv"], ["claude", "--resume", "a"])

    def test_no_usage_does_not_hide_a_mirrored_session_as_accidental(self):
        # Its source is gone, so the ledger has no usage for it; after a
        # clean scan a live claude row like that is judged empty.
        live = self.build()
        self.assertTrue(live["trivial"])
        self.assertFalse(self.build(mirrored=True)["trivial"])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestMirroredList(unittest.TestCase):
    """sessions.js under node with app.js's globals stubbed."""

    PRELUDE = (
        "const esc = (s) => String(s == null ? '' : s).replace(/&/g, '&amp;')"
        ".replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\"/g, '&quot;');\n"
        "const created = [];\n"
        "const sheet = { innerHTML: '', querySelector: () => null, showModal() {} };\n"
        "globalThis.document = { getElementById: (id) => id === 'session-sheet' ? sheet : null,\n"
        "  createElement: () => { const m = { style: {}, offsetWidth: 120, offsetHeight: 80, innerHTML: '',\n"
        "    setAttribute() {}, querySelectorAll: () => [], contains: () => false, remove() {} }; created.push(m); return m; },\n"
        "  body: { appendChild() {} }, addEventListener() {}, removeEventListener() {} };\n"
        "globalThis.window = { innerWidth: 1000, innerHeight: 800, addEventListener() {}, removeEventListener() {} };\n"
        "globalThis.location = { hash: '' };\n"
        "globalThis.Fmt = { logo: () => '', harnessName: (h) => h, modelName: (m) => m || '',"
        " tokens: String, dollars: String, copyIcon: () => '', copyTick() {}, shellWord: String };\n"
        "globalThis.Sk = new Proxy({}, { get: () => () => '' });\n")

    def run_js(self, body):
        script = (self.PRELUDE + SESSIONS_JS.read_text(encoding="utf-8")
                  + "\n(async () => { const out = await (async () => {" + body + "})();"
                  + " process.stdout.write(JSON.stringify(out)); })()"
                  + ".catch((e) => { console.error(e); process.exit(1); });\n")
        return _run_node(self, script)

    ROWS = """
      const live = { key: "claude:live", id: "live", harness: "claude", title: "Live one", status: "active",
        attachable: true, can_fork: true, ownership: "observed", last_active_at: 5,
        resume: { argv: ["claude", "--resume", "live"] } };
      const gone = { key: "claude:gone", id: "gone", harness: "claude", title: "Pruned one", status: null,
        mirrored: true, attachable: true, can_fork: true, ownership: "attached", kept: true,
        last_active_at: 4, resume: null };
    """

    def test_a_mirrored_row_has_the_tag_and_no_live_marks_or_actions(self):
        out = self.run_js(self.ROWS + """
            return { gone: sessionRow(gone), live: sessionRow(live) };""")
        gone, live = out["gone"], out["live"]
        self.assertIn('class="badge mirrored"', gone)
        self.assertIn(f'title="{HINT}"', gone)
        self.assertIn(">Mirrored<", gone)
        for absent in ("row-act", "status-", "Attached", "Kept", "state-"):
            self.assertNotIn(absent, gone)
        # The other row actions stay: pin and rename still work on a copy.
        self.assertIn('class="row-more"', gone)
        # The tag sits in the badges' slot, after the title and inside it.
        self.assertRegex(gone, r'class="session-title">.*Pruned one</span><span class="badge mirrored"')

    def test_a_live_row_is_unchanged(self):
        out = self.run_js(self.ROWS + """
            return sessionRow(live);""")
        self.assertIn('class="badge status-active"', out)
        # Mid-turn, nothing to attach: the phone's rule is untouched.
        self.assertNotIn("row-act", out)
        self.assertNotIn("mirrored", out.lower())
        out = self.run_js(self.ROWS + """
            return sessionRow(Object.assign({}, live, { status: "done" }));""")
        self.assertIn('data-act="attach"', out)

    def test_no_attach_or_detach_for_a_mirrored_row_even_if_the_hub_says_so(self):
        out = self.run_js(self.ROWS + """
            return [rowAction(gone), rowAction(Object.assign({}, gone, { ownership: "attached" })),
                    rowAction(Object.assign({}, live, { status: "done" })), rowAction(live)];""")
        self.assertEqual(out, ["", "", "attach", ""])

    def test_the_menu_keeps_pin_and_rename_and_turns_fork_off_with_the_reason(self):
        out = self.run_js(self.ROWS + """
            const open = (r) => { created.length = 0; openSessionMenu(r, { getBoundingClientRect: () => ({ left: 0, right: 1, top: 0, bottom: 1 }),
              setAttribute() {}, contains: () => false }); return created[0].innerHTML; };
            return { actions: rowMenuActions(gone), goneMenu: open(gone), liveMenu: open(Object.assign({}, live, { key: "other" })) };""")
        self.assertEqual(out["actions"], ["pin", "rename"])
        self.assertIn('data-act="pin"', out["goneMenu"])
        self.assertIn('data-act="rename"', out["goneMenu"])
        self.assertRegex(out["goneMenu"], r'data-act="fork" aria-disabled="true"\s+title="' + re.escape(HINT))
        self.assertIn('data-act="fork">Fork', out["liveMenu"])
        self.assertNotIn("aria-disabled", out["liveMenu"])

    def test_fork_never_opens_for_a_mirrored_session(self):
        out = self.run_js(self.ROWS + """
            let opened = 0;
            openForkSheet = () => { opened++; };
            runSessionAction("fork", gone);
            const afterMirrored = opened;
            runSessionAction("fork", live);
            return [afterMirrored, opened];""")
        self.assertEqual(out, [0, 1])

    def test_the_details_sheet_says_why_and_offers_no_attach(self):
        out = self.run_js(self.ROWS + """
            openSheet(gone);
            const mirrored = sheet.innerHTML;
            openSheet(Object.assign({}, live, { status: "done" }));
            return { mirrored, live: sheet.innerHTML };""")
        self.assertIn(f'<p class="caption mirrored-note">{HINT}</p>', out["mirrored"])
        self.assertIn('class="badge mirrored"', out["mirrored"])
        self.assertNotIn('id="sheet-act"', out["mirrored"])
        self.assertNotIn("Resume", out["mirrored"])
        self.assertIn('id="sheet-act"', out["live"])
        self.assertNotIn("mirrored", out["live"])

    def test_a_mirrored_row_stays_in_the_list_and_its_counts(self):
        # There is no status filter on the page: tool, time, project and
        # model only, so the copy is kept by every filter a live row passes.
        out = self.run_js(self.ROWS + """
            sessionsPage.window = "all";
            sessionsPage.data = { sessions: [live, gone] };
            const { kept, trivial } = filteredSessions();
            return { kept: kept.map((r) => r.key), trivial, html: sessionsTable(kept) };""")
        self.assertEqual(out["kept"], ["claude:live", "claude:gone"])
        self.assertEqual(out["trivial"], 0)
        self.assertEqual(out["html"].count('class="badge mirrored"'), 1)

    def test_the_tag_cannot_push_the_title_off_a_phone(self):
        css = (STATIC / "styles.css").read_text(encoding="utf-8")
        # The title is the shrinking part, the tag a fixed short word, and
        # under 720 px the tag gets tighter.
        self.assertRegex(css, r"\.ellipsis \{[^}]*min-width: 0")
        self.assertRegex(css, r"\.session-title \{[^}]*min-width: 0")
        self.assertRegex(css, r"\.badge \{ flex: none;")
        self.assertRegex(css, r"@media \(max-width: 720px\) \{[^@]*\.session-title \.badge\.mirrored \{[^}]*font-size: 11px")


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestMirroredChat(unittest.TestCase):
    """pages/chat.js under node with the Queued tray tests' DOM stub."""

    def run_js(self, body):
        source = CHAT_JS.read_text(encoding="utf-8")
        script = (PRELUDE + "globalThis.Fmt = { logo: () => '', harnessName: (h) => h, modelName: (m) => m || '', copyIcon: () => '', shellWord: String, copyTick() {} };\n"
                  "globalThis.icon = () => ''; globalThis.Sk = new Proxy({}, { get: () => () => '' });\n"
                  + source + "\nconst T = SessionChat._test;\n"
                  "ids['chat-loading'] = el('p'); ids['chat-loading'].className = 'empty';\n"
                  "T.chat.key = 'claude:s1'; T.chat.gen = 1; T.chat.rowKnown = true;\n"
                  "const banner = () => ({ html: ids['chat-banner'].innerHTML, hidden: ids['chat-banner'].classList.contains('hidden'),\n"
                  "  calm: ids['chat-banner'].classList.contains('calm') });\n"
                  "(async () => {" + body + "})()"
                  ".then((r) => process.stdout.write(JSON.stringify(r)))"
                  ".catch((e) => { console.error(e); process.exit(1); });\n")
        return _run_node(self, script)

    def test_a_mirrored_chat_opens_with_the_one_line_notice_and_nothing_to_press(self):
        out = self.run_js("""
            T.chat.row = { mirrored: true, status: null, attachable: true, ownership: "observed", kept: true };
            T.updateOwnership();
            return { banner: banner(), composerOff: ids['chat-text'].disabled, placeholder: ids['chat-text'].placeholder };""")
        self.assertFalse(out["banner"]["hidden"])
        self.assertTrue(out["banner"]["calm"])
        self.assertIn(HINT, out["banner"]["html"])
        for absent in ("<button", "Attach", "Reattach", "Observed session", "tmux"):
            self.assertNotIn(absent, out["banner"]["html"])
        self.assertTrue(out["composerOff"])
        self.assertIn("Read-only", out["placeholder"])

    def test_the_notice_shows_before_the_catalog_row_lands(self):
        out = self.run_js("""
            T.chat.rowKnown = false;
            T.chat.row = { mirrored: true };
            T.updateOwnership();
            return banner();""")
        self.assertFalse(out["hidden"])
        self.assertIn(HINT, out["html"])

    def test_a_live_observed_chat_is_unchanged(self):
        out = self.run_js("""
            T.chat.row = { status: "done", attachable: true, ownership: "observed" };
            T.updateOwnership();
            return banner();""")
        self.assertFalse(out["calm"])
        self.assertIn("Observed session: read-only until attached.", out["html"])
        self.assertIn('id="chat-attach"', out["html"])
        self.assertNotIn(HINT, out["html"])

    def test_an_unreadable_copy_reads_as_a_calm_empty_state_not_an_error(self):
        out = self.run_js("""
            T.chat.row = { mirrored: true };
            globalThis.api = async () => ({ status: 404, data: null });
            const status = await T.backfill(1);
            return { status, log: ids['chat-loading'].outerHTML, error: (ids['chat-error'] || {}).innerHTML || "" };""")
        self.assertEqual(out["status"], 404)
        self.assertIn("This session&#39;s chat is not available yet.", out["log"])
        self.assertIn("chat-empty-calm", out["log"])
        self.assertNotIn("Couldn", out["log"])
        self.assertNotIn("No transcript", out["log"])
        self.assertEqual(out["error"], "")

    def test_an_empty_copy_and_a_server_error_read_the_same_way(self):
        out = self.run_js("""
            T.chat.row = { mirrored: true };
            globalThis.api = async () => ({ status: 200, data: { messages: [] } });
            await T.backfill(1);
            const empty = ids['chat-loading'].outerHTML;
            ids['chat-loading'] = el('p'); ids['chat-loading'].className = 'empty';
            globalThis.api = async () => ({ status: 500, data: null });
            await T.backfill(1);
            return [empty, ids['chat-loading'].outerHTML];""")
        for html in out:
            self.assertIn("chat is not available yet", html)

    def test_a_chat_opened_from_a_link_settles_once_the_row_says_mirrored(self):
        out = self.run_js("""
            // Unknown at backfill: the usual wording lands first.
            globalThis.api = async () => ({ status: 404, data: null });
            await T.backfill(1);
            const before = ids['chat-loading'].outerHTML;
            // The catalog row arrives afterwards.
            ids['chat-loading'].className = 'empty';
            T.chat.row = { mirrored: true };
            T.updateOwnership();
            return [before, ids['chat-loading'].outerHTML];""")
        self.assertIn("No transcript for this session.", out[0])
        self.assertIn("chat is not available yet", out[1])

    def test_a_live_chat_keeps_its_own_empty_and_error_wording(self):
        out = self.run_js("""
            T.chat.row = { status: "done", ownership: "observed" };
            globalThis.api = async () => ({ status: 404, data: null });
            await T.backfill(1);
            const missing = ids['chat-loading'].outerHTML;
            ids['chat-loading'] = el('p');
            globalThis.api = async () => ({ status: 200, data: { messages: [] } });
            await T.backfill(1);
            return [missing, ids['chat-loading'].outerHTML];""")
        self.assertIn("No transcript for this session.", out[0])
        self.assertIn("No messages yet.", out[1])

    def test_a_mirrored_session_that_is_still_attached_stays_read_only(self):
        # The supervisor can keep a headless entry after the transcript is
        # pruned: mirrored overrides ownership wherever controls enable.
        out = self.run_js("""
            ids['chat-clip'] = el('button'); ids['chat-bar'] = el('div');
            T.chat.row = { mirrored: true, ownership: "attached", attachable: true };
            T.updateOwnership();
            const lock = { text: ids['chat-text'].disabled, send: ids['chat-send'].disabled,
              stop: ids['chat-stop'].disabled, clip: ids['chat-clip'].disabled,
              mode: ids['chat-mode'].classList.contains('hidden'), detach: ids['chat-bar'].innerHTML.includes('chat-detach') };
            // The queued tray repaint must not re-enable Send either.
            T.paintTray();
            lock.sendAfterTray = ids['chat-send'].disabled;
            T.chat.row = { ownership: "attached" };
            T.updateOwnership();
            lock.liveDetach = ids['chat-bar'].innerHTML.includes('chat-detach');
            lock.liveText = ids['chat-text'].disabled;
            return lock;""")
        self.assertEqual({k: out[k] for k in ("text", "send", "stop", "clip", "mode", "detach", "sendAfterTray")},
                         {"text": True, "send": True, "stop": True, "clip": True, "mode": True,
                          "detach": False, "sendAfterTray": True})
        self.assertTrue(out["liveDetach"])
        self.assertFalse(out["liveText"])

    def test_open_from_a_fresh_url_reads_the_row_before_starting_other_requests(self):
        out = self.run_js("""
            const asked = [];
            const row = { key: "claude:s1", mirrored: true, ownership: "observed", last_active_at: 1 };
            globalThis.api = async (path) => {
              asked.push(path);
              if (path.includes("/messages")) return { status: 404, data: null };
              if (path.startsWith("/v1/sessions?")) return { status: 200, data: { sessions: [row] } };
              return { status: 200, data: { sends: [], items: [], commands: [] } };
            };
            globalThis.fetch = async (u) => { asked.push("stream " + u); return { status: 404 }; };
            globalThis.authHeaders = () => ({});
            for (const id of ["panel", "chat-bar", "chat-rail", "chat-announce", "chat-files", "chat-menu", "chat-clip", "chat-file", "chat-composer", "cr-list", "chat-error", "chat-conn", "chat-conn-label"]) ids[id] = el("div");
            // Any element the shell paints exists in this stub.
            const fake = (e) => Object.assign(e, { addEventListener() {}, removeEventListener() {}, setAttribute() {},
              getAttribute: () => null, closest: () => null, getBoundingClientRect: () => ({}) });
            for (const id in ids) fake(ids[id]);
            document.getElementById = (id) => ids[id] || (ids[id] = fake(el("div")));
            document.body = { classList: { add() {}, remove() {} } };
            await SessionChat.open("claude:s1");
            await tick();
            return asked;""")
        self.assertTrue(any("/messages" in a for a in out), out)
        for unused in ("/queue", "/v1/inbox", "/commands", "stream "):
            self.assertFalse(any(unused in a for a in out), (unused, out))

    def test_a_chat_opened_while_the_hub_is_reading_fills_in_once_it_has(self):
        out = self.run_js("""
            T.chat.key = null; T.chat.rowKnown = false;
            const asked = [];
            let reading = true, retry = null;
            const row = { key: "claude:s1", ownership: "attached", last_active_at: 1 };
            globalThis.api = async (path) => {
              asked.push(path);
              if (path.includes("/messages")) return { status: 200, data: { messages: [] } };
              if (path.startsWith("/v1/sessions?")) return reading
                ? { status: 503, data: { error: { code: "catalog_loading", message: "the hub is still reading its sessions; try again shortly" } } }
                : { status: 200, data: { sessions: [row] } };
              return { status: 200, data: { sends: [], items: [], commands: [] } };
            };
            // The stream stays connecting: its own retries are not under test.
            globalThis.fetch = () => new Promise(() => {});
            globalThis.authHeaders = () => ({});
            const realTimeout = globalThis.setTimeout;
            globalThis.setTimeout = (fn, ms) => { if ([2000, 4000, 8000, 16000].includes(ms)) { retry = fn; return 1; } return realTimeout(fn, ms); };
            for (const id of ["panel", "chat-bar", "chat-rail", "chat-announce", "chat-files", "chat-menu", "chat-clip", "chat-file", "chat-composer", "cr-list", "chat-error", "chat-conn", "chat-conn-label"]) ids[id] = el("div");
            const fake = (e) => Object.assign(e, { addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
              getAttribute: () => null, closest: () => null, getBoundingClientRect: () => ({}) });
            for (const id in ids) fake(ids[id]);
            document.getElementById = (id) => ids[id] || (ids[id] = fake(el("div")));
            document.body = { classList: { add() {}, remove() {} } };
            await SessionChat.open("claude:s1");
            await tick();
            const card = ids['chat-error'];
            const before = { known: T.chat.rowKnown, placeholder: ids['chat-text'].placeholder,
              error: card.classList.contains('hidden') ? '' : card.innerHTML, retrying: !!retry,
              queue: asked.filter((a) => a.includes('/queue')).length };
            // A dropped connection on the way keeps the retries going.
            const realApi = globalThis.api;
            globalThis.api = async (path) => path.startsWith("/v1/sessions?") ? { status: 0, data: null } : realApi(path);
            const first = retry; retry = null;
            await first();
            await tick();
            let keptOn = !!retry;
            // So does a 200 whose body couldn't be read, and its note stays.
            globalThis.api = async (path) => path.startsWith("/v1/sessions?") ? { status: 200, data: null } : realApi(path);
            const second = retry; retry = null;
            await second();
            await tick();
            keptOn = keptOn && !!retry && !card.classList.contains('hidden') && !T.chat.rowKnown;
            globalThis.api = realApi;
            reading = false;
            await retry();
            await tick();
            return { before, keptOn, known: T.chat.rowKnown, placeholder: ids['chat-text'].placeholder,
              errorHidden: card.classList.contains('hidden'),
              queue: asked.filter((a) => a.includes('/queue')).length };""")
        self.assertFalse(out["before"]["known"])
        self.assertEqual(out["before"]["placeholder"], "Loading…")
        self.assertIn("still reading its sessions", out["before"]["error"])
        self.assertTrue(out["before"]["retrying"])
        self.assertTrue(out["keptOn"])
        self.assertEqual(out["before"]["queue"], 0)
        self.assertTrue(out["known"])
        self.assertEqual(out["placeholder"], "Message the session")
        self.assertTrue(out["errorHidden"])
        self.assertEqual(out["queue"], 1)

    def test_a_mirrored_chat_whose_history_met_a_hub_still_reading_reads_it_again(self):
        out = self.run_js("""
            T.chat.key = null; T.chat.rowKnown = false;
            const asked = [];
            let history = 0;
            const row = { key: "claude:s1", mirrored: true, ownership: "observed", last_active_at: 1 };
            globalThis.api = async (path) => {
              asked.push(path);
              if (path.includes("/messages")) return ++history === 1
                ? { status: 503, data: { error: { code: "catalog_loading", message: "still reading" } } }
                : { status: 200, data: { messages: [] } };
              if (path.startsWith("/v1/sessions?")) return { status: 200, data: { sessions: [row] } };
              return { status: 200, data: { sends: [], items: [], commands: [] } };
            };
            globalThis.fetch = () => new Promise(() => {});
            globalThis.authHeaders = () => ({});
            for (const id of ["panel", "chat-bar", "chat-rail", "chat-announce", "chat-files", "chat-menu", "chat-clip", "chat-file", "chat-composer", "cr-list", "chat-error", "chat-conn", "chat-conn-label"]) ids[id] = el("div");
            const fake = (e) => Object.assign(e, { addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
              getAttribute: () => null, closest: () => null, getBoundingClientRect: () => ({}) });
            for (const id in ids) fake(ids[id]);
            document.getElementById = (id) => ids[id] || (ids[id] = fake(el("div")));
            document.body = { classList: { add() {}, remove() {} } };
            await SessionChat.open("claude:s1");
            await tick();
            return { history: asked.filter((a) => a.includes("/messages")).length };""")
        self.assertEqual(out["history"], 2)

    def test_a_row_retry_that_finds_a_mirror_ends_the_stream_and_reads_the_copy_once(self):
        out = self.run_js("""
            T.chat.key = null; T.chat.rowKnown = false;
            const asked = [];
            let reading = true, retry = null, streams = 0;
            const row = { key: "claude:s1", mirrored: true, ownership: "observed", last_active_at: 1 };
            globalThis.api = async (path) => {
              asked.push(path);
              if (path.includes("/messages")) return reading
                ? { status: 503, data: { error: { code: "catalog_loading", message: "still reading" } } }
                : { status: 200, data: { messages: [] } };
              if (path.startsWith("/v1/sessions?")) return reading
                ? { status: 503, data: { error: { code: "catalog_loading", message: "still reading" } } }
                : { status: 200, data: { sessions: [row] } };
              return { status: 200, data: { sends: [], items: [], commands: [] } };
            };
            globalThis.fetch = (u, opts) => { streams++; return new Promise(() => {}); };
            globalThis.authHeaders = () => ({});
            const realTimeout = globalThis.setTimeout;
            globalThis.setTimeout = (fn, ms) => { if (ms === 2000) { retry = fn; return 1; } return realTimeout(fn, ms); };
            for (const id of ["panel", "chat-bar", "chat-rail", "chat-announce", "chat-files", "chat-menu", "chat-clip", "chat-file", "chat-composer", "cr-list", "chat-error", "chat-conn", "chat-conn-label"]) ids[id] = el("div");
            const fake = (e) => Object.assign(e, { addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
              getAttribute: () => null, closest: () => null, getBoundingClientRect: () => ({}) });
            for (const id in ids) fake(ids[id]);
            document.getElementById = (id) => ids[id] || (ids[id] = fake(el("div")));
            document.body = { classList: { add() {}, remove() {} } };
            await SessionChat.open("claude:s1");
            await tick();
            const streaming = !!T.chat.stream;
            reading = false;
            await retry();
            await tick();
            return { streaming, streams, streamAfter: !!T.chat.stream,
              history: asked.filter((a) => a.includes("/messages")).length };""")
        self.assertTrue(out["streaming"])
        self.assertEqual(out["streams"], 1)
        self.assertFalse(out["streamAfter"])
        self.assertEqual(out["history"], 2)

    def test_a_mirror_found_after_its_stream_showed_part_of_it_is_redrawn_whole(self):
        out = self.run_js("""
            T.chat.key = null; T.chat.rowKnown = false;
            const asked = [];
            let reading = true, retry = null;
            const row = { key: "claude:s1", mirrored: true, ownership: "observed", last_active_at: 1 };
            const msg = (seq) => ({ type: "message.appended", seq, data: { kind: "assistant", text: "m" + seq } });
            globalThis.api = async (path) => {
              asked.push(path);
              if (reading && (path.includes("/messages") || path.startsWith("/v1/sessions?")))
                return { status: 503, data: { error: { code: "catalog_loading", message: "still reading" } } };
              if (path.includes("/messages")) return { status: 200, data: { messages: [msg(1), msg(2), msg(3)] } };
              if (path.startsWith("/v1/sessions?")) return { status: 200, data: { sessions: [row] } };
              return { status: 200, data: { sends: [], items: [], commands: [] } };
            };
            globalThis.fetch = () => new Promise(() => {});
            globalThis.authHeaders = () => ({});
            const realTimeout = globalThis.setTimeout;
            globalThis.setTimeout = (fn, ms) => { if (ms === 2000) { retry = fn; return 1; } return realTimeout(fn, ms); };
            for (const id of ["panel", "chat-bar", "chat-rail", "chat-announce", "chat-files", "chat-menu", "chat-clip", "chat-file", "chat-composer", "cr-list", "chat-error", "chat-conn", "chat-conn-label"]) ids[id] = el("div");
            const fake = (e) => Object.assign(e, { addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
              getAttribute: () => null, closest: () => null, getBoundingClientRect: () => ({}) });
            for (const id in ids) fake(ids[id]);
            document.getElementById = (id) => ids[id] || (ids[id] = fake(el("div")));
            document.body = { classList: { add() {}, remove() {} } };
            // Enough of an element for a drawn message.
            const make = document.createElement;
            document.createElement = (t) => Object.assign(make(t), { insertAdjacentHTML() {}, setAttribute() {},
              removeAttribute() {}, addEventListener() {}, getAttribute: () => null, closest: () => null,
              querySelector: () => null, matches: () => false, getBoundingClientRect: () => ({}) });
            const log = ids['chat-log'], logQsa = log.querySelectorAll;
            log.querySelectorAll = (sel) => sel.startsWith('details.') ? [] : logQsa(sel);
            await SessionChat.open("claude:s1");
            await tick();
            // The stream showed message 1; 2 and 3 were still queued.
            T.appendEvent(msg(1));
            T.chat.seq = 1;
            reading = false;
            // The first reread drops its connection: it is read again.
            let dropped = 0;
            const realApi = globalThis.api;
            globalThis.api = async (path) => path.includes("/messages") && !dropped++
              ? (asked.push(path), { status: 0, data: null }) : realApi(path);
            await retry();
            await tick();
            const again = retry; retry = null;
            await again();
            await tick();
            return { history: asked.filter((a) => a.includes("/messages")).length,
              seq: T.chat.seq, stream: !!T.chat.stream,
              shown: ids['chat-log'].children.filter((c) => c.dataset.seq).map((c) => c.dataset.seq) };""")
        self.assertEqual(out["history"], 3)
        self.assertEqual(out["seq"], 3)
        self.assertFalse(out["stream"])
        # Redrawn whole after the failed try: each message once.
        self.assertEqual(out["shown"], ["1", "2", "3"])

    def test_a_cached_mirror_retries_its_row_and_its_history_apart(self):
        out = self.run_js("""
            T.chat.key = null; T.chat.rowKnown = false;
            let reading = true;
            const due = [];
            const row = { key: "claude:s1", mirrored: true, ownership: "observed", last_active_at: 1 };
            const loadingAnswer = { status: 503, data: { error: { code: "catalog_loading", message: "still reading" } } };
            globalThis.api = async (path) => {
              if (reading && (path.includes("/messages") || path.startsWith("/v1/sessions?"))) return loadingAnswer;
              if (path.includes("/messages")) return { status: 200, data: { messages: [] } };
              if (path.startsWith("/v1/sessions?")) return { status: 200, data: { sessions: [row] } };
              return { status: 200, data: { sends: [], items: [], commands: [] } };
            };
            globalThis.fetch = () => new Promise(() => {});
            globalThis.authHeaders = () => ({});
            const realTimeout = globalThis.setTimeout, realClear = globalThis.clearTimeout;
            globalThis.setTimeout = (fn, ms) => { if (ms === 2000) { due.push(fn); return due.length; } return realTimeout(fn, ms); };
            globalThis.clearTimeout = (id) => { if (typeof id === "number" && id <= due.length) due[id - 1] = null; else realClear(id); };
            for (const id of ["panel", "chat-bar", "chat-rail", "chat-announce", "chat-files", "chat-menu", "chat-clip", "chat-file", "chat-composer", "cr-list", "chat-error", "chat-conn", "chat-conn-label"]) ids[id] = el("div");
            const fake = (e) => Object.assign(e, { addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
              getAttribute: () => null, closest: () => null, getBoundingClientRect: () => ({}) });
            for (const id in ids) fake(ids[id]);
            document.getElementById = (id) => ids[id] || (ids[id] = fake(el("div")));
            document.body = { classList: { add() {}, remove() {} } };
            // Opened from a cached Sessions row that already says mirrored.
            await SessionChat.open("claude:s1", { row });
            await tick();
            const pending = due.filter(Boolean).length;
            reading = false;
            for (const fn of due.filter(Boolean)) await fn();
            await tick();
            return { pending, known: T.chat.rowKnown, errorHidden: ids['chat-error'].classList.contains('hidden') };""")
        self.assertEqual(out["pending"], 2, "the row retry and the history retry are both due")
        self.assertTrue(out["known"])
        self.assertTrue(out["errorHidden"])

    def test_a_mirrored_chat_whose_history_read_was_lost_reads_it_again(self):
        out = self.run_js("""
            T.chat.key = null; T.chat.rowKnown = false;
            const asked = [];
            let history = 0;
            const row = { key: "claude:s1", mirrored: true, ownership: "observed", last_active_at: 1 };
            globalThis.api = async (path) => {
              asked.push(path);
              if (path.includes("/messages")) return ++history === 1
                ? { status: 0, data: null }
                : { status: 200, data: { messages: [] } };
              if (path.startsWith("/v1/sessions?")) return { status: 200, data: { sessions: [row] } };
              return { status: 200, data: { sends: [], items: [], commands: [] } };
            };
            globalThis.fetch = () => new Promise(() => {});
            globalThis.authHeaders = () => ({});
            for (const id of ["panel", "chat-bar", "chat-rail", "chat-announce", "chat-files", "chat-menu", "chat-clip", "chat-file", "chat-composer", "cr-list", "chat-error", "chat-conn", "chat-conn-label"]) ids[id] = el("div");
            const fake = (e) => Object.assign(e, { addEventListener() {}, removeEventListener() {}, setAttribute() {}, removeAttribute() {},
              getAttribute: () => null, closest: () => null, getBoundingClientRect: () => ({}) });
            for (const id in ids) fake(ids[id]);
            document.getElementById = (id) => ids[id] || (ids[id] = fake(el("div")));
            document.body = { classList: { add() {}, remove() {} } };
            await SessionChat.open("claude:s1");
            await tick();
            return { history: asked.filter((a) => a.includes("/messages")).length };""")
        self.assertEqual(out["history"], 2)

    def test_attach_does_nothing_for_a_mirrored_session(self):
        out = self.run_js("""
            T.chat.row = { mirrored: true, attachable: true, ownership: "observed" };
            await T.attach();
            return posts.length;""")
        self.assertEqual(out, 0)


if __name__ == "__main__":
    unittest.main()

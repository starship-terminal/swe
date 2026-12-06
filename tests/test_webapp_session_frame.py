"""The web app's choice between the new session view and the old chat (G14):
pages/session-frame.js and the dispatch in sessions.js under node with a small
DOM stub, and the hub side it reads (``GET /v1/status``'s ``session_view``, the
pages the bundle carries, the page the frame loads when there is no bundle).

docs/specs/G14-webapp-flag.md has the rules these tests hold."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from swe.webapp import static

from tests._tempdir import temp_dir
from tests.test_remote_hub_keeper import KeeperHubCase
from tests.test_webapp_session_view import REPO

STATIC = Path(__file__).resolve().parent.parent / "src" / "swe" / "webapp" / "static"
FRAME_JS = STATIC / "pages" / "session-frame.js"
SESSIONS_JS = STATIC / "sessions.js"
CHAT_JS = STATIC / "pages" / "chat.js"
DRAFT_TS = REPO / "app" / "web-session" / "src" / "composer" / "draft.ts"

# A page with no DOM: just what session-frame.js touches.
PRELUDE = r"""
const esc = (s) => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
  .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => { store.set(k, String(v)); }, removeItem: (k) => { store.delete(k); } };
globalThis.location = { hash: '' };
const classes = new Set();
const elements = {};
const windowHandlers = {}, documentHandlers = {};
const created = [];
globalThis.document = {
  body: { classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) } },
  getElementById: (id) => elements[id] || null,
  createElement: () => { const e = { setAttribute() {}, insertAdjacentElement(where, el) { created.push(el); } }; return e; },
  addEventListener: (type, fn) => { documentHandlers[type] = fn; }, visibilityState: 'visible',
};
globalThis.window = { addEventListener: (type, fn) => { windowHandlers[type] = fn; } };
globalThis.Event = class { constructor(type) { this.type = type; } };
// What the hub answers to GET /v1/status, and how often it was asked.
let statusBody = { ok: true, v: 1, protocols: [1, 2], features: [], session_view: true };
let statusFails = false, statusAsked = 0;
globalThis.fetch = async (url) => {
  if (url !== '/v1/status') throw new Error('unexpected fetch ' + url);
  statusAsked++;
  if (statusFails) throw new Error('hub down');
  return { ok: true, json: async () => statusBody };
};
// What the hub answers to GET /v1/sessions?key=.
let rowAnswer = (key) => ({ status: 200, data: { sessions: [{ key }] } });
const rowReads = [];
globalThis.api = async (path) => { rowReads.push(path); return rowAnswer(decodeURIComponent(path.split('key=')[1])); };
const unreadCalls = [];
globalThis.SessionUnread = { opened: (...a) => { unreadCalls.push(['opened', ...a]); }, closed: (...a) => { unreadCalls.push(['closed', ...a]); },
  activity: (...a) => { unreadCalls.push(['activity', ...a]); } };
"""

# Timers by hand, and a clock the test sets.
TIMERS = r"""
let clock = 1000000;
Date.now = () => clock;
const intervals = [];
globalThis.setInterval = (fn) => { intervals.push({ fn, live: true }); return intervals.length; };
globalThis.clearInterval = (id) => { if (intervals[id - 1]) intervals[id - 1].live = false; };
const tickIntervals = () => intervals.filter((i) => i.live).forEach((i) => i.fn());
// setTimeout only queues; fireTimers(ms) runs every live one that waits that long or less.
const timeouts = [];
globalThis.setTimeout = (fn, ms) => { timeouts.push({ fn, ms, live: true }); return timeouts.length; };
globalThis.clearTimeout = (id) => { if (timeouts[id - 1]) timeouts[id - 1].live = false; };
const fireTimers = (ms) => timeouts.filter((t) => t.live && t.ms <= ms).forEach((t) => { t.live = false; t.fn(); });
const liveTimers = () => timeouts.filter((t) => t.live).map((t) => t.ms);
"""


def node_available():
    return shutil.which("node") is not None


class NodeCase(unittest.TestCase):
    sources: tuple = ()

    def run_js(self, body: str):
        script = (PRELUDE + TIMERS + "\n".join(p.read_text(encoding="utf-8") for p in self.sources)
                  + "\n(async () => { const out = await (async () => {" + body + "})();"
                  + " process.stdout.write(JSON.stringify(out)); })()"
                  + ".catch((e) => { console.error(e); process.exit(1); });\n")
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(script)
        self.addCleanup(Path(f.name).unlink)
        done = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)


@unittest.skipUnless(node_available(), "node is not installed")
class TestTheFlag(NodeCase):
    sources = (FRAME_JS,)

    def test_only_a_hub_that_says_so_and_speaks_v2_turns_the_view_on(self):
        out = self.run_js("""
            const f = SessionFrame._test.flagOf;
            return [f({ session_view: true, protocols: [1, 2] }), f({ session_view: false, protocols: [1, 2] }),
              f({ protocols: [1, 2] }), f({ session_view: true, protocols: [1] }), f({ session_view: true }),
              f({ session_view: "yes", protocols: [1, 2] }), f(null), f(undefined)];""")
        # An older hub leaves the field out: off.
        self.assertEqual(out, [True, False, False, False, False, False, False, False])

    def test_the_read_is_kept_for_thirty_seconds_and_shared_by_callers_in_flight(self):
        out = self.run_js("""
            const t = SessionFrame._test;
            let now = 0;
            const clockNow = () => now;
            const both = await Promise.all([t.readFlag(clockNow), t.readFlag(clockNow)]);
            const afterBoth = statusAsked;
            now = 29000; await t.readFlag(clockNow);
            const within = statusAsked;
            now = 31000; await t.readFlag(clockNow);
            return { both, afterBoth, within, after: statusAsked, ttl: t.FLAG_TTL_MS };""")
        self.assertEqual(out, {"both": [True, True], "afterBoth": 1, "within": 1, "after": 2, "ttl": 30000})

    def test_a_change_shows_on_the_next_read_after_the_cache_runs_out(self):
        out = self.run_js("""
            const t = SessionFrame._test;
            let now = 0;
            const clockNow = () => now;
            const first = await t.readFlag(clockNow);
            statusBody = { ok: true, v: 1, protocols: [1, 2], features: [], session_view: false };
            now = 5000; const stale = await t.readFlag(clockNow);
            now = 31000; const fresh = await t.readFlag(clockNow);
            return { first, stale, fresh, on: SessionFrame.flagOn() };""")
        self.assertEqual(out, {"first": True, "stale": True, "fresh": False, "on": False})

    def test_a_hub_that_stalls_ends_the_read_and_a_later_chat_asks_again_without_waiting(self):
        out = self.run_js("""
            const t = SessionFrame._test;
            let signal = null;
            globalThis.fetch = (url, opts) => { statusAsked++; signal = opts && opts.signal;
              return new Promise((_, reject) => { signal.addEventListener('abort', () => reject(new Error('aborted'))); }); };
            const waiting = t.readFlag(() => 0);
            const shared = t.readFlag(() => 0);
            const armed = liveTimers();
            fireTimers(t.STATUS_MS);
            const result = await waiting;
            const sharedResult = await shared;
            const cleared = t.view.reading;
            // Off is kept for the cache's life; after it, a chat does not wait: it opens as off and the hub is asked again.
            globalThis.fetch = async () => { statusAsked++; return { ok: true, json: async () => statusBody }; };
            const within = await t.readFlag(() => 1000);
            const askedWithin = statusAsked;
            const stale = await t.readFlag(() => 40000);
            await t.view.reading;
            const later = await t.readFlag(() => 40001);
            return { armed, result, sharedResult, aborted: signal.aborted, cleared, within, askedWithin, stale, later,
              asked: statusAsked, ms: t.STATUS_MS };""")
        self.assertEqual(out, {"armed": [3000], "result": False, "sharedResult": False, "aborted": True,
                               "cleared": None, "within": False, "askedWithin": 1, "stale": False, "later": True,
                               "asked": 2, "ms": 3000})

    def test_a_failed_read_is_kept_as_off_so_it_does_not_hold_every_chat(self):
        out = self.run_js("""
            globalThis.fetch = async () => { statusAsked++; return { ok: false, json: async () => ({}) }; };
            await SessionFrame.choose('claude:a', null);
            await SessionFrame.choose('claude:b', null);
            await SessionFrame.choose('claude:c', null);
            return { asked: statusAsked, kept: SessionFrame._test.view.flag.on };""")
        self.assertEqual(out, {"asked": 1, "kept": False})

    def test_an_answer_that_is_not_ok_is_off_whatever_its_body_says(self):
        out = self.run_js("""
            globalThis.fetch = async () => ({ ok: false, json: async () => ({ ok: true, v: 1, protocols: [1, 2], session_view: true }) });
            return await SessionFrame._test.readFlag(() => 0);""")
        self.assertIs(out, False)

    def test_with_the_setting_off_only_the_first_chat_of_a_page_load_waits_on_the_hub(self):
        out = self.run_js("""
            statusBody = { ok: true, v: 1, protocols: [1, 2], features: [], session_view: false };
            let release;
            globalThis.fetch = () => new Promise((r) => { statusAsked++; release = () => r({ ok: true, json: async () => statusBody }); });
            const first = SessionFrame.choose('claude:a', null);
            await new Promise((r) => setImmediate(r));
            const waiting = statusAsked;
            release();
            await first;
            // The answer is cached off: later chats do not wait, not even when it is stale, and the hub is asked again behind them.
            let settled = false;
            clock += 31000;
            const second = SessionFrame.choose('claude:b', null).then((v) => { settled = true; return v; });
            await new Promise((r) => setImmediate(r));
            const secondDoneBeforeHub = settled;
            release();
            await second;
            return { waiting, secondDoneBeforeHub, asked: statusAsked };""")
        self.assertEqual(out, {"waiting": 1, "secondDoneBeforeHub": True, "asked": 2})


@unittest.skipUnless(node_available(), "node is not installed")
class TestTheChoice(NodeCase):
    sources = (FRAME_JS,)

    def choose(self, setup: str, key="claude:a", row="null"):
        return self.run_js(setup + f"""
            const verdict = await SessionFrame.choose({json.dumps(key)}, {row});
            return {{ verdict, rowReads: rowReads.length, asked: statusAsked }};""")

    def test_with_the_setting_off_it_is_the_old_chat_and_nothing_else_is_asked(self):
        out = self.choose("statusBody = { ok: true, v: 1, protocols: [1, 2], session_view: false };")
        self.assertEqual(out, {"verdict": {"use": "old", "note": ""}, "rowReads": 0, "asked": 1})

    def test_an_older_hub_is_the_old_chat(self):
        out = self.choose("statusBody = { ok: true, v: 1 };")
        self.assertEqual(out["verdict"], {"use": "old", "note": ""})

    def test_an_unreachable_status_is_the_old_chat(self):
        out = self.choose("statusFails = true;")
        self.assertEqual(out["verdict"], {"use": "old", "note": ""})

    def test_with_the_setting_on_a_row_from_the_list_opens_the_view_with_no_row_read(self):
        out = self.choose("", row='{ key: "claude:a", mirrored: false }')
        self.assertEqual(out["verdict"], {"use": "new", "row": {"key": "claude:a", "mirrored": False}})
        self.assertEqual(out["rowReads"], 0)

    def test_a_deep_link_reads_the_row_first_and_opens_the_view(self):
        out = self.choose("")
        self.assertEqual(out["verdict"], {"use": "new", "row": {"key": "claude:a"}})
        self.assertEqual(out["rowReads"], 1)

    def test_a_session_the_hub_does_not_list_is_the_old_chat_which_says_so(self):
        for answer in ("({ status: 404, data: null })", "({ status: 200, data: { sessions: [] } })"):
            out = self.choose(f"rowAnswer = () => {answer};")
            self.assertEqual(out["verdict"], {"use": "old", "note": ""}, answer)

    def test_a_hub_that_refuses_the_browser_goes_to_the_pair_card(self):
        out = self.choose("rowAnswer = () => ({ status: 401, data: null });")
        self.assertEqual(out["verdict"], {"use": "gate"})

    def test_a_hub_that_does_not_answer_the_row_read_still_gets_the_view_which_retries(self):
        out = self.choose("rowAnswer = () => ({ status: 0, data: null });")
        self.assertEqual(out["verdict"], {"use": "new", "row": None})

    def test_a_mirrored_copy_is_the_old_chat(self):
        out = self.choose("", row='{ key: "claude:a", mirrored: true }')
        self.assertEqual(out["verdict"], {"use": "old", "note": ""})
        out = self.choose("rowAnswer = (k) => ({ status: 200, data: { sessions: [{ key: k, mirrored: true }] } });")
        self.assertEqual(out["verdict"], {"use": "old", "note": ""})

    def test_view_old_in_the_address_is_the_old_chat_and_view_new_changes_nothing(self):
        out = self.choose("location.hash = '#/sessions?chat=claude%3Aa&view=old';", row='{ key: "claude:a" }')
        self.assertEqual(out["verdict"], {"use": "old", "note": ""})
        out = self.choose("location.hash = '#/sessions?chat=claude%3Aa&view=new';", row='{ key: "claude:a" }')
        self.assertEqual(out["verdict"]["use"], "new")
        # view=new does not switch the setting on.
        out = self.choose("location.hash = '#/sessions?chat=claude%3Aa&view=new';"
                          "statusBody = { ok: true, v: 1, protocols: [1, 2], session_view: false };",
                          row='{ key: "claude:a" }')
        self.assertEqual(out["verdict"], {"use": "old", "note": ""})

    def test_a_view_that_failed_to_load_stays_the_old_chat_for_the_rest_of_the_page_load(self):
        out = self.choose("SessionFrame._test.view.broken = 'failed';", row='{ key: "claude:a" }')
        self.assertEqual(out["verdict"]["use"], "old")
        self.assertIn("did not load", out["verdict"]["note"])
        out = self.choose("SessionFrame._test.view.broken = 'unbuilt';", row='{ key: "claude:a" }')
        self.assertIn("not built", out["verdict"]["note"])

    def test_a_row_read_that_stalls_is_cut_and_the_view_opens_to_retry(self):
        out = self.run_js("""
            let signal = null;
            globalThis.api = (path, opts) => { signal = opts.signal;
              return new Promise((resolve) => { signal.addEventListener('abort', () => resolve({ status: 0, data: null })); }); };
            const pending = SessionFrame.choose('claude:a', null);
            // The status read answers first, so the row read is the one waiting.
            await new Promise((r) => setImmediate(r));
            await new Promise((r) => setImmediate(r));
            const armed = liveTimers();
            fireTimers(SessionFrame._test.STATUS_MS);
            const verdict = await pending;
            return { armed, verdict, aborted: signal.aborted };""")
        self.assertEqual(out, {"armed": [3000], "verdict": {"use": "new", "row": None}, "aborted": True})

    def test_the_address_parts(self):
        out = self.run_js("""
            const t = SessionFrame._test;
            return [t.viewParam('#/sessions?chat=k&view=old'), t.viewParam('#/sessions?view=new&chat=k'),
              t.viewParam('#/sessions?chat=k&view=other'), t.viewParam('#/sessions?chat=k'), t.viewParam('#/overview'),
              t.chatKey('#/sessions?chat=claude%3Aa%40mini&view=old'), t.chatKey('#/sessions'), t.chatKey('#/overview?chat=x'),
              t.chatHash('claude:a@mini'), t.chatHash('k', 'old')];""")
        self.assertEqual(out, ["old", "new", "", "", "", "claude:a@mini", None, None,
                               "#/sessions?chat=claude%3Aa%40mini", "#/sessions?chat=k&view=old"])


@unittest.skipUnless(node_available(), "node is not installed")
class TestTheLinkInTheOldChat(NodeCase):
    sources = (FRAME_JS,)

    def test_the_link_shows_only_while_the_setting_is_on_and_the_view_works(self):
        out = self.run_js("""
            const t = SessionFrame._test;
            const before = SessionFrame.offerHtml('claude:a', {});
            await t.readFlag(() => 0);
            const on = SessionFrame.offerHtml('claude:a', {});
            const mirrored = SessionFrame.offerHtml('claude:a', { mirrored: true });
            const none = SessionFrame.offerHtml('', {});
            t.view.broken = 'failed';
            const broken = SessionFrame.offerHtml('claude:a', {});
            return { before, on, mirrored, none, broken };""")
        self.assertEqual(out["before"], "")
        self.assertIn('href="#/sessions?chat=claude%3Aa&amp;view=new"', out["on"])
        self.assertIn('id="chat-switch"', out["on"])
        self.assertEqual((out["mirrored"], out["none"], out["broken"]), ("", "", ""))


@unittest.skipUnless(node_available(), "node is not installed")
class TestDrafts(NodeCase):
    """Two stores: the view keeps the message being typed per session in
    localStorage; the old chat keeps none. Text goes both ways, copied, and
    never overwrites or drops what the other side holds."""

    sources = (FRAME_JS,)

    def go(self, body: str):
        return self.run_js("""
            const t = SessionFrame._test, K = 'claude:a';
            const put = (text, files = [], at = Date.now()) => store.set(t.DRAFT_PREFIX + K, JSON.stringify({ t: text, f: files, a: at }));
            const draft = () => t.readViewDraft(K);
            // The old chat opens and takes the view's draft into its empty box.
            const give = () => { t.carryFromView(K); elements['chat-text'] = { value: '', dispatchEvent() {} }; SessionFrame.carryIn(K); };
            """ + body)

    def test_the_prefix_is_the_one_the_view_reads(self):
        ts = DRAFT_TS.read_text(encoding="utf-8")
        view = re.search(r'const PREFIX = "([^"]+)"', ts).group(1)
        frame = re.search(r'const DRAFT_PREFIX = "([^"]+)"', FRAME_JS.read_text(encoding="utf-8")).group(1)
        self.assertEqual(frame, view)
        age = re.search(r"DRAFT_MAX_AGE_MS = (\d+) \* (\d+) \* (\d+) \* (\d+)", ts).groups()
        mine = re.search(r"DRAFT_MAX_AGE_MS = (\d+) \* (\d+) \* (\d+) \* (\d+)", FRAME_JS.read_text(encoding="utf-8")).groups()
        self.assertEqual(age, mine)

    def test_an_empty_view_draft_takes_the_old_text(self):
        out = self.go("SessionFrame.carryToView(K, 'typed in the old chat'); return draft();")
        self.assertEqual(out, {"text": "typed in the old chat", "files": []})

    def test_the_same_text_changes_nothing_and_blank_text_sends_nothing(self):
        out = self.go("""
            put('same', [{ ref: 'r', name: 'n' }]);
            SessionFrame.carryToView(K, 'same');
            const same = draft();
            SessionFrame.carryToView(K, '   ');
            SessionFrame.carryToView(K, '');
            return { same, after: draft() };""")
        self.assertEqual(out["same"], out["after"])
        self.assertEqual(out["same"]["text"], "same")

    def test_two_different_drafts_are_both_kept_the_views_first_with_its_files(self):
        out = self.go("""
            put('from the view', [{ ref: 'r', name: 'n.txt', size: 3 }]);
            SessionFrame.carryToView(K, 'from the old chat');
            return draft();""")
        self.assertEqual(out["text"], "from the view\n\nfrom the old chat")
        self.assertEqual([f["name"] for f in out["files"]], ["n.txt"])

    def test_text_the_view_gave_the_old_chat_and_that_was_then_edited_replaces_it_not_repeats_it(self):
        out = self.go("""
            put('draft one');
            SessionFrame._test.carryFromView(K);
            const waiting = SessionFrame._test.view.toOld;
            elements['chat-text'] = { value: '', dispatchEvent() {} };
            SessionFrame.carryIn(K);
            SessionFrame.carryToView(K, 'draft one, and more');
            return { waiting, now: draft() };""")
        self.assertEqual(out["waiting"], {"key": "claude:a", "text": "draft one"})
        self.assertEqual(out["now"]["text"], "draft one, and more")

    def test_text_the_view_gave_the_old_chat_and_that_came_back_unchanged_stays_one_copy(self):
        out = self.go("""
            put('draft one');
            give();
            SessionFrame.carryToView(K, 'draft one');
            return draft();""")
        self.assertEqual(out["text"], "draft one")

    def test_the_view_changed_meanwhile_so_both_are_kept(self):
        out = self.go("""
            put('draft one');
            give();
            put('draft one, typed on in another tab');
            SessionFrame.carryToView(K, 'draft one, edited in the old chat');
            return draft();""")
        self.assertEqual(out["text"], "draft one, typed on in another tab\n\ndraft one, edited in the old chat")

    def test_text_that_cannot_be_stored_cancels_the_switch_and_says_so(self):
        out = self.go("""
            const ok = SessionFrame.carryToView(K, 'fine');
            localStorage.setItem = () => { throw new Error('quota'); };
            const failed = SessionFrame.carryToView(K + '2', 'lost?');
            const blank = SessionFrame.carryToView(K + '2', '  ');
            return { ok, failed, blank };""")
        self.assertEqual(out, {"ok": True, "failed": False, "blank": True})

    def test_a_failed_store_keeps_the_record_so_a_retry_replaces_not_repeats(self):
        out = self.go("""
            put('draft one');
            give();
            const real = localStorage.setItem;
            localStorage.setItem = () => { throw new Error('quota'); };
            const first = SessionFrame.carryToView(K, 'draft one, edited');
            localStorage.setItem = real;
            const second = SessionFrame.carryToView(K, 'draft one, edited');
            return { first, second, now: draft().text, left: SessionFrame._test.view.boxed };""")
        self.assertEqual(out, {"first": False, "second": True, "now": "draft one, edited", "left": None})

    def test_a_draft_given_to_an_earlier_old_chat_is_not_replaced_by_text_typed_in_a_later_one(self):
        out = self.go("""
            put('draft A');
            give();                                                  // A is in the old chat's box; the person leaves unsent
            elements['chat-text'] = { value: '', dispatchEvent() {} };
            SessionFrame.carryIn(K);                                 // the same address opened again: an empty box
            const stored = SessionFrame.carryToView(K, 'unrelated B');
            return { stored, now: draft().text };""")
        self.assertEqual(out, {"stored": True, "now": "draft A\n\nunrelated B"})

    def test_a_draft_sent_from_the_old_chat_is_not_offered_again_by_the_view(self):
        out = self.go("""
            put('hello', [{ ref: 'r', name: 'n.txt', size: 1 }]);
            SessionFrame._test.carryFromView(K);
            const box = { value: '', dispatchEvent() {} };
            elements['chat-text'] = box;
            SessionFrame.carryIn(K);
            const inBox = box.value;
            const whileUnsent = draft().text;     // copied, not moved: it stays until the old chat sends it
            const given = SessionFrame.claim(K, 'hello');   // chat.js, as the message leaves
            box.value = '';
            SessionFrame.sent(K, given);          // the hub took it
            const files = draft().files.length;
            put('hello');
            SessionFrame._test.carryFromView(K);
            SessionFrame.carryIn(K);
            SessionFrame.sent(K, SessionFrame.claim(K, 'hello, and more'));   // edited and sent: still this draft
            return { inBox, whileUnsent, files, after: draft(), stored: store.has(t.DRAFT_PREFIX + K) };""")
        self.assertEqual((out["inBox"], out["whileUnsent"]), ("hello", "hello"))
        self.assertEqual(out["files"], 1)   # a draft with files keeps them, without the sent text
        self.assertEqual(out["after"], {"text": "", "files": []})
        self.assertFalse(out["stored"])

    def test_a_send_does_not_touch_a_draft_that_was_not_carried_or_has_changed_since(self):
        out = self.go("""
            put('typed in the view');
            const notCarried = SessionFrame.claim(K, 'typed in the view');   // no box received it
            SessionFrame.sent(K, notCarried);
            const kept = draft().text;
            SessionFrame._test.carryFromView(K);
            elements['chat-text'] = { value: '', dispatchEvent() {} };
            SessionFrame.carryIn(K);
            const given = SessionFrame.claim(K, 'typed in the view');
            put('typed on in another tab');
            SessionFrame.sent(K, given);                                      // the view's draft is not what was given
            const changed = draft().text;
            SessionFrame.sent(K, given);                                      // and nothing is spent twice
            return { notCarried, kept, changed, again: draft().text };""")
        self.assertEqual(out, {"notCarried": None, "kept": "typed in the view", "changed": "typed on in another tab",
                               "again": "typed on in another tab"})

    def test_a_send_from_a_box_opened_empty_since_spends_nothing_one_from_the_box_that_has_the_text_does(self):
        out = self.go("""
            put('unsent draft');
            SessionFrame._test.carryFromView(K);
            elements['chat-text'] = { value: '', dispatchEvent() {} };
            SessionFrame.carryIn(K);                                  // the old chat showed it; the person left without sending
            SessionFrame.carryIn(K);                                  // the same address opened again: an empty box
            const afterReopen = SessionFrame.claim(K, 'something else entirely');
            SessionFrame.sent(K, afterReopen);
            const kept = draft().text;
            // The box that was given the text: whatever it sends, edited, shortened or replaced, spends the copy.
            SessionFrame._test.carryFromView(K);
            SessionFrame.carryIn(K);
            const given = SessionFrame.claim(K, 'something else entirely');
            SessionFrame.sent(K, given);
            return { afterReopen, kept, given, draft: draft().text };""")
        self.assertEqual(out, {"afterReopen": None, "kept": "unsent draft", "given": "unsent draft", "draft": ""})

    def test_an_edited_send_spends_the_views_copy_too(self):
        out = self.go("""
            put('fix the login tset'); give();
            const claimed = SessionFrame.claim(K, 'fix the login test');
            SessionFrame.sent(K, claimed);
            return { claimed, view: draft().text };""")
        self.assertEqual(out, {"claimed": "fix the login tset", "view": ""})

    def test_a_shortened_send_spends_the_views_copy_too(self):
        out = self.go("""
            put('fix the login test\\nand check CI'); give();
            SessionFrame.sent(K, SessionFrame.claim(K, 'fix the login test'));
            return draft().text;""")
        self.assertEqual(out, "")

    def test_later_typing_in_the_view_is_never_thrown_away_by_a_send(self):
        out = self.go("""
            put('carried'); give();
            const given = SessionFrame.claim(K, 'carried');
            put('carried, and typed on in the view');
            SessionFrame.sent(K, given);
            return draft().text;""")
        self.assertEqual(out, "carried, and typed on in the view")

    def test_a_claim_needs_the_same_session_and_text_that_is_not_blank(self):
        out = self.go("""
            put('carried'); give();
            const other = SessionFrame.claim('claude:other', 'x');
            t.view.boxed = { key: K, text: '   ' };
            const blank = SessionFrame.claim(K, 'x');
            t.view.boxed = null;
            return { other, blank, none: SessionFrame.claim(K, 'x') };""")
        self.assertEqual(out, {"other": None, "blank": None, "none": None})

    def test_sent_ignores_anything_that_is_not_the_text_a_claim_returned_and_forgets_the_box_record(self):
        out = self.go("""
            put('carried'); give();
            SessionFrame.sent(K, undefined); SessionFrame.sent(K, null); SessionFrame.sent(K, 5);
            const untouched = { draft: draft().text, boxed: t.view.boxed && t.view.boxed.text };
            SessionFrame.sent(K, 'carried');
            return { untouched, after: draft().text, boxed: t.view.boxed };""")
        self.assertEqual(out, {"untouched": {"draft": "carried", "boxed": "carried"}, "after": "", "boxed": None})

    def test_a_replace_needs_the_box_record_of_this_session(self):
        out = self.go("""
            put('draft one');
            t.view.boxed = { key: 'claude:other', text: 'draft one' };    // another session's box was given this same text
            SessionFrame.carryToView(K, 'edited');
            return draft().text;""")
        self.assertEqual(out, "draft one\n\nedited")

    def test_forget_drops_the_waiting_text_and_the_box_record(self):
        out = self.go("""
            put('x'); t.carryFromView(K);
            t.view.boxed = { key: K, text: 'x' };
            SessionFrame.forget();
            return { toOld: t.view.toOld, boxed: t.view.boxed, pending: t.view.pending };""")
        self.assertEqual(out["toOld"], None)
        self.assertEqual(out["boxed"], None)

    def test_settling_needs_a_copy_made_for_this_session_and_spends_it(self):
        out = self.go("""
            const box = { value: 'typed', dispatchEvent() {} };
            elements['chat-text'] = box;
            SessionFrame.carryToView(K, 'typed');                           // the click's copy, for K
            SessionFrame.settle('claude:other');                            // another session: nothing
            const other = { draft: draft().text, toOld: t.view.toOld };
            SessionFrame.carryToView(K, 'typed');
            box.value = 'typed, then more';
            SessionFrame.settle(K);
            const once = draft().text;
            box.value = 'changed after the settle';
            SessionFrame.settle(K);                                         // the pending copy is spent: no second pass
            return { other, once, again: draft().text };""")
        self.assertEqual(out["other"], {"draft": "typed", "toOld": None})
        self.assertEqual(out["once"], "typed, then more")
        self.assertEqual(out["again"], "typed, then more")

    def test_a_switch_that_was_abandoned_cannot_erase_a_draft_later(self):
        out = self.go("""
            const box = { value: 'typed', dispatchEvent() {} };
            elements['chat-text'] = box;
            // The link was clicked and the choice is out; the person goes to the list instead.
            SessionFrame.carryToView(K, 'typed');
            location.hash = '#/sessions';
            windowHandlers.hashchange();
            const leftByAddress = t.view.pending;
            // Another switch, abandoned by the list's own close().
            SessionFrame.carryToView(K, 'typed');
            SessionFrame.close();
            const leftByList = t.view.pending;
            // The same session opened empty (view=old), then view=new: settling must not read that empty box.
            box.value = '';
            SessionFrame.settle(K);
            return { leftByAddress, leftByList, draft: draft().text };""")
        self.assertEqual(out, {"leftByAddress": None, "leftByList": None, "draft": "typed"})

    def test_a_switch_within_the_same_session_stays_pending_through_its_own_hashchange(self):
        out = self.go("""
            SessionFrame.carryToView(K, 'typed');
            location.hash = '#/sessions?chat=claude%3Aa&view=new';   // the link's own address change
            windowHandlers.hashchange();
            return t.view.pending && t.view.pending.key;""")
        self.assertEqual(out, "claude:a")

    def test_a_sign_out_while_the_switch_waited_leaves_the_deleted_draft_deleted(self):
        out = self.go("""
            const box = { value: 'private text', dispatchEvent() {} };
            elements['chat-text'] = box;
            SessionFrame.carryToView(K, box.value);                          // the link is clicked; the choice is out
            store.delete(t.DRAFT_PREFIX + K);                                // another tab signs out: pairForget removes every draft
            store.delete('swe.remote');
            windowHandlers.storage({ key: 'swe.remote', newValue: null });   // and this tab hears of it
            fireTimers(0);
            const ended = t.view.pending;
            SessionFrame.settle(K);                                          // the choice comes back
            return { ended, stored: store.has(t.DRAFT_PREFIX + K), toOld: t.view.toOld };""")
        self.assertEqual(out, {"ended": None, "stored": False, "toOld": None})

    def test_a_credential_key_removed_while_another_is_kept_is_not_a_sign_out(self):
        out = self.go("""
            store.set('swe.remote', JSON.stringify({ credential: 'c' }));     // a re-pair banked the new key
            SessionFrame.carryToView(K, 'typed');
            windowHandlers.storage({ key: 'quiver.remote', newValue: null });
            fireTimers(0);
            windowHandlers.storage({ key: 'swe.appearance', newValue: null });  // another key: nothing
            fireTimers(0);
            return t.view.pending && t.view.pending.key;""")
        self.assertEqual(out, "claude:a")

    def test_this_tabs_own_sign_out_also_ends_a_waiting_switch(self):
        out = self.go("""
            const box = { value: 'private', dispatchEvent() {} };
            elements['chat-text'] = box;
            SessionFrame.carryToView(K, box.value);
            store.delete(t.DRAFT_PREFIX + K);
            SessionFrame.forget();                                           // app.js pairForget
            SessionFrame.settle(K);
            return store.has(t.DRAFT_PREFIX + K);""")
        self.assertFalse(out)

    def test_a_box_emptied_while_the_switch_waited_takes_its_copy_back_out_and_removes_an_empty_draft(self):
        out = self.go("""
            const box = { value: 'only text', dispatchEvent() {} };
            elements['chat-text'] = box;
            SessionFrame.carryToView(K, box.value);
            box.value = '';
            SessionFrame.settle(K);
            return { stored: store.has(t.DRAFT_PREFIX + K), toOld: t.view.toOld };""")
        self.assertEqual(out, {"stored": False, "toOld": None})

    def test_a_send_accepted_after_the_old_chat_was_left_still_spends_the_draft(self):
        out = self.go("""
            put('send me');
            SessionFrame._test.carryFromView(K);
            elements['chat-text'] = { value: '', dispatchEvent() {} };
            SessionFrame.carryIn(K);
            const given = SessionFrame.claim(K, 'send me');           // the message leaves
            SessionFrame.carryIn(K);                                  // the person is already in another old chat
            SessionFrame.sent(K, given);                              // the hub's 202 arrives late
            return draft().text;""")
        self.assertEqual(out, "")

    def test_text_waiting_for_the_old_chat_does_not_survive_sign_out(self):
        out = self.go("""
            put('secret');
            SessionFrame._test.carryFromView(K);
            store.delete(t.DRAFT_PREFIX + K);          // app.js pairForget removes every draft
            SessionFrame.forget();
            const box = { value: '', dispatchEvent() {} };
            elements['chat-text'] = box;
            SessionFrame.carryIn(K);
            const afterForget = box.value;
            put('secret');
            SessionFrame._test.carryFromView(K);
            store.delete(t.DRAFT_PREFIX + K);          // the draft went, though forget() was not called
            SessionFrame.carryIn(K);
            return { afterForget, withoutForget: box.value, kept: t.view.boxed, waiting: t.view.toOld };""")
        self.assertEqual(out, {"afterForget": "", "withoutForget": "", "kept": None, "waiting": None})

    def test_text_given_to_a_box_that_already_has_text_is_joined_after_it(self):
        out = self.go("""
            put('from the view');
            SessionFrame._test.carryFromView(K);
            const box = { value: 'already here', dispatched: 0, dispatchEvent() { box.dispatched++; } };
            elements['chat-text'] = box;
            SessionFrame.carryIn(K);
            return { value: box.value, dispatched: box.dispatched };""")
        self.assertEqual(out, {"value": "already here\n\nfrom the view", "dispatched": 1})

    def test_an_old_or_unreadable_view_draft_is_none_as_the_view_itself_reads_it(self):
        out = self.go("""
            put('stale', [], Date.now() - 15 * 24 * 3600 * 1000);
            const stale = draft();
            store.set(t.DRAFT_PREFIX + K, 'not json');
            const junk = draft();
            store.set(t.DRAFT_PREFIX + K, JSON.stringify({ t: 'no time' }));
            const untimed = draft();
            SessionFrame.carryToView(K, 'kept');
            return { stale, junk, untimed, now: draft() };""")
        for gone in ("stale", "junk", "untimed"):
            self.assertEqual(out[gone], {"text": "", "files": []}, gone)
        self.assertEqual(out["now"]["text"], "kept")

    def test_the_view_text_waits_for_the_old_chat_and_goes_into_its_empty_box_once(self):
        out = self.go("""
            put('keep me');
            SessionFrame._test.carryFromView(K);
            const box = { value: '', dispatched: [], dispatchEvent(e) { box.dispatched.push(e.type); } };
            elements['chat-text'] = box;
            SessionFrame.carryIn('claude:other');
            const wrongKey = box.value;
            SessionFrame._test.carryFromView(K);
            SessionFrame.carryIn(K);
            const once = box.value;
            SessionFrame.carryIn(K);
            return { wrongKey, once, again: box.value, events: box.dispatched, view: draft().text };""")
        self.assertEqual(out["wrongKey"], "")
        self.assertEqual((out["once"], out["again"]), ("keep me", "keep me"))
        self.assertEqual(out["events"], ["input"])
        # Copied, not moved: the view's draft is where it was.
        self.assertEqual(out["view"], "keep me")


@unittest.skipUnless(node_available(), "node is not installed")
class TestTheFrame(NodeCase):
    sources = (FRAME_JS,)

    SETUP = """
        const handlers = {}, oldClicks = [], pagehides = [];
        let onPagehide = null;
        // The view's message box, a textarea whose value the page may set only through the prototype's setter.
        class FakeTextarea { constructor(v) { this._v = v; this.events = []; } get value() { return this._v; } set value(x) { this._v = x; }
          dispatchEvent(e) { this.events.push(e.type); return true; } }
        let viewBox = null;
        let drawn = false, hasRoot = true, hasView = true, pathname = '/session/', noDocument = false;
        const frame = { dataset: {}, addEventListener: (t, f) => { handlers[t] = f; },           get contentWindow() { return { location: { pathname }, SWESessionView: hasView ? {} : undefined,
            dispatchEvent: (e) => { pagehides.push(e.type); if (onPagehide) onPagehide(); },
            HTMLTextAreaElement: FakeTextarea, Event }; },
          get contentDocument() { return noDocument ? null : { getElementById: (id) => (id === 'root' && hasRoot ? {} : null),
            querySelector: (sel) => (sel === '.swe-sv' ? (drawn ? {} : null) : (sel.startsWith('textarea') ? viewBox : null)) }; } };
        const panel = { innerHTML: '' };
        elements.panel = panel; elements['sv-frame'] = frame;
        elements['sv-frame-old'] = { addEventListener: (t, f) => { oldClicks.push(f); } };
        const fallbacks = [];
        const open = (key = 'claude:a', row = { last_active_at: 7 }) => SessionFrame.open(key, { row, fallback: (n) => fallbacks.push(n) });
    """

    def go(self, body: str):
        return self.run_js(self.SETUP + body)

    def test_opening_paints_the_bar_and_the_frame_and_moves_the_read_cursor(self):
        out = self.go("""
            open('claude:a@mini');
            return { html: panel.innerHTML, shell: classes.has('chat-open'), key: SessionFrame.key, unread: unreadCalls };""")
        self.assertIn('src="/session/?key=claude%3Aa%40mini"', out["html"])
        self.assertIn('href="#/sessions"', out["html"])
        self.assertIn('href="#/sessions?chat=claude%3Aa%40mini&amp;view=old"', out["html"])
        self.assertIn("Old chat", out["html"])
        self.assertTrue(out["shell"])
        self.assertEqual(out["key"], "claude:a@mini")
        self.assertEqual(out["unread"], [["opened", "claude:a@mini", 7]])

    def test_a_view_that_draws_is_marked_ready(self):
        out = self.go("""
            open();
            handlers.load();
            tickIntervals();
            const early = frame.dataset.ready === undefined;
            drawn = true; tickIntervals();
            return { early, ready: frame.dataset.ready, fallbacks, broken: SessionFrame._test.view.broken };""")
        self.assertEqual(out, {"early": True, "ready": "1", "fallbacks": [], "broken": ""})

    def test_the_page_before_the_real_load_is_not_judged(self):
        out = self.go("""
            open();
            pathname = 'about:blank'; hasRoot = false;
            handlers.load();
            return { fallbacks, broken: SessionFrame._test.view.broken, key: SessionFrame.key };""")
        self.assertEqual(out, {"fallbacks": [], "broken": "", "key": "claude:a"})

    def test_no_bundle_the_page_has_no_root_so_the_old_chat_opens_with_the_note(self):
        out = self.go("""
            open(); hasRoot = false;
            handlers.load();
            return { fallbacks, broken: SessionFrame._test.view.broken, key: SessionFrame.key, shell: classes.has('chat-open'),
              unread: unreadCalls };""")
        self.assertEqual(out["broken"], "unbuilt")
        self.assertEqual(len(out["fallbacks"]), 1)
        self.assertIn("not built", out["fallbacks"][0])
        self.assertIsNone(out["key"])
        self.assertFalse(out["shell"])
        self.assertEqual(out["unread"][-1], ["closed", "claude:a"])

    def test_scripts_that_failed_leave_no_view_object_so_the_old_chat_opens(self):
        out = self.go("""
            open(); hasView = false;
            handlers.load();
            return { fallbacks, broken: SessionFrame._test.view.broken };""")
        self.assertEqual(out["broken"], "failed")
        self.assertIn("did not load", out["fallbacks"][0])

    def test_a_view_that_never_draws_falls_back_after_six_seconds(self):
        out = self.go("""
            open();
            handlers.load();
            clock += 5900; tickIntervals();
            const waiting = fallbacks.length;
            clock += 200; tickIntervals();
            return { waiting, fallbacks, broken: SessionFrame._test.view.broken, ms: SessionFrame._test.READY_MS };""")
        self.assertEqual(out["waiting"], 0)
        self.assertEqual(out["broken"], "failed")
        self.assertEqual((len(out["fallbacks"]), out["ms"]), (1, 6000))

    def test_the_browsers_own_error_page_is_a_failed_load(self):
        out = self.run_js(self.SETUP + """
            const bad = { dataset: {}, addEventListener: (t, f) => { handlers[t] = f; },
              get contentWindow() { throw new Error('cross-origin'); }, get contentDocument() { throw new Error('cross-origin'); } };
            elements['sv-frame'] = bad;
            open();
            handlers.load();
            return { fallbacks, broken: SessionFrame._test.view.broken };""")
        self.assertEqual(out["broken"], "failed")
        self.assertEqual(len(out["fallbacks"]), 1)

    def test_a_page_that_never_loads_falls_back_after_fifteen_seconds(self):
        out = self.go("""
            open();
            const armed = liveTimers();
            fireTimers(SessionFrame._test.LOAD_MS);
            return { armed, fallbacks, broken: SessionFrame._test.view.broken, key: SessionFrame.key,
              ms: SessionFrame._test.LOAD_MS };""")
        self.assertEqual(out["armed"], [15000])
        self.assertEqual(out["broken"], "failed")
        self.assertEqual((len(out["fallbacks"]), out["key"], out["ms"]), (1, None, 15000))

    def test_the_load_deadline_goes_when_the_page_loads_or_the_route_closes(self):
        out = self.go("""
            open();
            handlers.load();
            const afterLoad = liveTimers();
            fireTimers(60000);
            const first = fallbacks.length;
            clock += 0;
            drawn = true; tickIntervals();
            open('claude:b');
            SessionFrame.close();
            const afterClose = liveTimers();
            fireTimers(60000);
            return { afterLoad, first, afterClose, fallbacks: fallbacks.length };""")
        self.assertEqual(out, {"afterLoad": [], "first": 0, "afterClose": [], "fallbacks": 0})

    def test_a_frame_with_no_document_is_a_failed_load_at_once_not_after_fifteen_seconds(self):
        # Chromium gives a frame whose request failed no document at all.
        out = self.go("""
            open();
            noDocument = true;
            handlers.load();
            return { fallbacks, broken: SessionFrame._test.view.broken, key: SessionFrame.key, live: liveTimers() };""")
        self.assertEqual(out["broken"], "failed")
        self.assertEqual((len(out["fallbacks"]), out["key"], out["live"]), (1, None, []))

    def test_text_carried_to_a_view_that_fails_comes_back_to_the_old_chat(self):
        out = self.go("""
            const K = 'claude:a';
            SessionFrame._test.view.flag = { on: true, at: Date.now() };
            const stored = SessionFrame.carryToView(K, 'typed in the old chat');
            const box = { value: '', dispatchEvent() {} };
            SessionFrame.open(K, { row: null, fallback: () => { SessionFrame.close(); elements['chat-text'] = box; SessionFrame.carryIn(K); } });
            hasRoot = false; handlers.load();
            return { stored, box: box.value, link: SessionFrame.offerHtml(K, null),
              draft: JSON.parse(store.get(SessionFrame._test.DRAFT_PREFIX + K)).t };""")
        self.assertTrue(out["stored"])
        self.assertEqual(out["box"], "typed in the old chat")
        self.assertEqual(out["link"], "")   # no way back to a view that failed in this page load
        self.assertEqual(out["draft"], "typed in the old chat")   # copied: it stays in the view's draft

    def test_a_stale_load_and_a_stale_deadline_do_nothing_once_another_frame_is_open(self):
        out = self.go("""
            open('claude:a');
            const staleLoad = handlers.load;
            const staleDeadline = timeouts[timeouts.length - 1].fn;
            open('claude:b');
            hasRoot = false;
            staleLoad();
            staleDeadline();
            return { fallbacks, broken: SessionFrame._test.view.broken, key: SessionFrame.key };""")
        self.assertEqual(out, {"fallbacks": [], "broken": "", "key": "claude:b"})

    def test_leaving_the_chat_route_closes_the_frame_and_the_same_route_does_not(self):
        out = self.go("""
            open('claude:a');
            location.hash = '#/sessions?chat=claude%3Aa&view=old';
            windowHandlers.hashchange();
            const same = SessionFrame.key;
            location.hash = '#/sessions?chat=claude%3Ab';
            windowHandlers.hashchange();
            const other = SessionFrame.key;
            open('claude:a');
            location.hash = '#/overview';
            windowHandlers.hashchange();
            return { same, other, away: SessionFrame.key, shell: classes.has('chat-open') };""")
        self.assertEqual(out, {"same": "claude:a", "other": None, "away": None, "shell": False})

    def test_the_read_cursor_moves_again_when_the_tab_is_shown_with_a_frame_open(self):
        out = self.go("""
            documentHandlers.visibilitychange();                      // no frame: nothing
            const none = unreadCalls.length;
            open();
            unreadCalls.length = 0;
            document.visibilityState = 'hidden';
            documentHandlers.visibilitychange();
            const hidden = unreadCalls.length;
            document.visibilityState = 'visible';
            documentHandlers.visibilitychange();
            return { none, hidden, shown: unreadCalls };""")
        self.assertEqual(out, {"none": 0, "hidden": 0, "shown": [["activity", "claude:a"]]})

    def test_a_load_from_an_earlier_frame_starts_no_draw_check(self):
        out = self.go("""
            open('claude:a');
            const staleLoad = handlers.load;
            open('claude:b');
            staleLoad();                                        // a real, healthy page: a stale call must not start polling for it
            return { polling: intervals.filter((i) => i.live).length, fallbacks: fallbacks.length };""")
        self.assertEqual(out, {"polling": 0, "fallbacks": 0})

    def test_a_send_accepted_while_the_view_is_open_empties_its_box_as_typing_would_and_keeps_the_frame(self):
        out = self.go("""
            const K = 'claude:a';
            const P = SessionFrame._test.DRAFT_PREFIX;
            store.set(P + K, JSON.stringify({ t: 'sent text', f: [], a: Date.now() }));
            open(K);
            viewBox = new FakeTextarea('sent text');                  // the view's box still shows it
            SessionFrame.sent(K, 'sent text');
            return { pagehides, value: viewBox.value, events: viewBox.events, stored: store.has(P + K), key: SessionFrame.key,
              opened: unreadCalls.filter((c) => c[0] === 'opened').length };""")
        self.assertEqual(out["pagehides"], ["pagehide"])
        self.assertEqual((out["value"], out["events"]), ("", ["input"]))
        self.assertFalse(out["stored"])
        # The frame stays: uploads and scroll are the view's own.
        self.assertEqual((out["key"], out["opened"]), ("claude:a", 1))

    def test_a_send_accepted_while_the_view_is_open_leaves_text_typed_in_it_since(self):
        out = self.go("""
            const K = 'claude:a';
            const P = SessionFrame._test.DRAFT_PREFIX;
            store.set(P + K, JSON.stringify({ t: 'sent text', f: [], a: Date.now() }));
            open(K);
            viewBox = new FakeTextarea('sent text, typed on in the view');
            onPagehide = () => store.set(P + K, JSON.stringify({ t: 'sent text, typed on in the view', f: [], a: Date.now() }));
            SessionFrame.sent(K, 'sent text');
            return { value: viewBox.value, events: viewBox.events, draft: JSON.parse(store.get(P + K)).t };""")
        self.assertEqual(out, {"value": "sent text, typed on in the view", "events": [],
                               "draft": "sent text, typed on in the view"})

    def test_newer_text_the_view_could_not_save_is_not_lost_to_the_refresh(self):
        # Storage full or off, or a draft too long to keep: the view's box alone holds the newer text, and storage
        # still equals what was given. The box is what counts.
        out = self.go("""
            const K = 'claude:a';
            const P = SessionFrame._test.DRAFT_PREFIX;
            store.set(P + K, JSON.stringify({ t: 'sent text', f: [], a: Date.now() }));
            open(K);
            viewBox = new FakeTextarea('sent text, and more that was never saved');
            SessionFrame.sent(K, 'sent text');                      // the save did not reach storage
            return { value: viewBox.value, events: viewBox.events, kept: JSON.parse(store.get(P + K)).t };""")
        self.assertEqual(out, {"value": "sent text, and more that was never saved", "events": [], "kept": "sent text"})

    def test_a_view_whose_box_is_not_drawn_yet_just_loses_the_stored_copy(self):
        out = self.go("""
            const K = 'claude:a';
            const P = SessionFrame._test.DRAFT_PREFIX;
            store.set(P + K, JSON.stringify({ t: 'sent text', f: [], a: Date.now() }));
            open(K);                                               // no textarea yet: box stays null
            SessionFrame.sent(K, 'sent text');
            return { stored: store.has(P + K), key: SessionFrame.key };""")
        self.assertEqual(out, {"stored": False, "key": "claude:a"})

    def test_an_upload_under_way_in_the_view_is_never_dropped_by_a_send_elsewhere(self):
        # The page reaches only the view's message box: it never reloads the frame, so an attachment being
        # uploaded (which lives outside the draft) stays.
        text = FRAME_JS.read_text(encoding="utf-8")
        self.assertNotIn("frame.remove", text)
        self.assertNotIn(".src =", text)

    def test_a_late_load_after_the_frame_was_left_does_nothing(self):
        out = self.go("""
            open(); hasRoot = false;
            SessionFrame.close();
            handlers.load();
            return { fallbacks, broken: SessionFrame._test.view.broken };""")
        self.assertEqual(out, {"fallbacks": [], "broken": ""})

    def test_closing_gives_the_window_back_and_closes_the_read_cursor_once(self):
        out = self.go("""
            open();
            SessionFrame.close(); SessionFrame.close();
            return { shell: classes.has('chat-open'), key: SessionFrame.key, unread: unreadCalls };""")
        self.assertEqual(out["shell"], False)
        self.assertEqual(out["unread"], [["opened", "claude:a", 7], ["closed", "claude:a"]])

    def test_close_leaves_the_old_chats_own_shell_alone(self):
        out = self.go("""
            classes.add('chat-open');
            SessionFrame.close();
            return classes.has('chat-open');""")
        self.assertTrue(out)

    def test_the_old_chat_link_flushes_the_views_draft_first_and_takes_it_along(self):
        out = self.go("""
            store.set(SessionFrame._test.DRAFT_PREFIX + 'claude:a', JSON.stringify({ t: 'half a thought', f: [], a: Date.now() }));
            open();
            oldClicks[0]();
            return { pagehides, waiting: SessionFrame._test.view.toOld };""")
        self.assertEqual(out["pagehides"], ["pagehide"])
        self.assertEqual(out["waiting"], {"key": "claude:a", "text": "half a thought"})

    def test_a_note_goes_under_the_old_chats_bar(self):
        out = self.run_js("""
            const placed = [];
            elements['chat-bar'] = { insertAdjacentElement: (where, el) => placed.push([where, el.id, el.className, el.textContent]) };
            document.createElement = () => ({ setAttribute() {}, set id(v) { this._id = v; }, get id() { return this._id; } });
            SessionFrame.note('');
            SessionFrame.note('why');
            return placed.map((p) => [p[0], p[1], p[2], p[3]]);""")
        self.assertEqual(out, [["afterend", "chat-view-note", "card chat-view-note", "why"]])


@unittest.skipUnless(node_available(), "node is not installed")
class TestTheDispatch(NodeCase):
    """sessions.js's openChatRoute: every link to a chat comes through it."""

    sources = (SESSIONS_JS,)

    def run_js(self, body: str):
        # sessions.js wants app.js's helpers only when called, and the unread test's stubs.
        return super().run_js("""
            globalThis.Fmt = { logo: () => '', harnessName: (h) => h, modelName: (m) => m || '', tokens: String, dollars: String };
            const calls = [];
            const chat = { open: (...a) => calls.push(['chat.open', a[0]]), close: () => calls.push(['chat.close']), key: null };
            let renderGate = () => calls.push(['gate']);
            let verdict = { use: 'old', note: 'a note' };
            let release = null;
            const frame = {
              choose: (key, row) => { calls.push(['choose', key, row]); return new Promise((r) => { release = () => r(verdict); if (!globalThis.holdChoose) release(); }); },
              open: (key, o) => { calls.push(['frame.open', key, !!o.fallback]); frame.opened = o; },
              close: () => calls.push(['frame.close']), note: (n) => calls.push(['note', n]), carryIn: (k) => calls.push(['carryIn', k]),
              settle: (k) => calls.push(['settle', k]),
            };
            """ + body)

    def test_with_no_frame_script_it_is_the_old_chat_exactly_as_before(self):
        out = self.run_js("""
            const done = openChatRoute(chat, 'claude:a');
            await done;
            return calls;""")
        self.assertEqual(out, [["chat.open", "claude:a"]])

    def test_the_old_chat_closes_the_frame_opens_hands_over_the_text_then_the_note(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            await openChatRoute(chat, 'claude:a');
            return calls.map((c) => c[0]);""")
        self.assertEqual(out, ["choose", "frame.close", "chat.open", "carryIn", "note"])

    def test_the_box_is_settled_only_when_this_sessions_old_chat_is_open(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            await openChatRoute(chat, 'claude:a');
            const closed = calls.map((c) => c[0]);
            calls.length = 0;
            chat.key = 'claude:a';
            await openChatRoute(chat, 'claude:a');
            const open = calls.map((c) => c[0]);
            calls.length = 0;
            chat.key = 'claude:other';
            await openChatRoute(chat, 'claude:a');
            return { closed, open, other: calls.map((c) => c[0]) };""")
        self.assertNotIn("settle", out["closed"])
        self.assertEqual(out["open"][:2], ["choose", "settle"])
        self.assertNotIn("settle", out["other"])

    def test_the_new_view_closes_the_old_chat_first(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            verdict = { use: 'new', row: { key: 'claude:a' } };
            await openChatRoute(chat, 'claude:a');
            return calls;""")
        self.assertEqual(out, [["choose", "claude:a", None], ["chat.close"], ["frame.open", "claude:a", True]])

    def test_the_list_row_is_what_choose_sees(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            sessionsPage.data = { sessions: [{ key: 'claude:a', mirrored: false }] };
            verdict = { use: 'new', row: { key: 'claude:a' } };
            await openChatRoute(chat, 'claude:a');
            return calls[0];""")
        self.assertEqual(out, ["choose", "claude:a", {"key": "claude:a", "mirrored": False}])

    def test_a_refused_browser_gets_the_pair_card(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            globalThis.renderGate = () => calls.push(['gate']);
            verdict = { use: 'gate' };
            await openChatRoute(chat, 'claude:a');
            return calls.map((c) => c[0]);""")
        self.assertEqual(out, ["choose", "gate"])

    def test_the_user_moving_on_while_the_choice_is_out_opens_nothing(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            globalThis.holdChoose = true;
            const done = openChatRoute(chat, 'claude:a');
            sessionsPage.gen++;
            release();
            await done;
            return calls.map((c) => c[0]);""")
        self.assertEqual(out, ["choose"])

    def test_a_view_that_fails_opens_the_old_chat_with_the_note_unless_the_user_left(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            verdict = { use: 'new', row: null };
            await openChatRoute(chat, 'claude:a');
            calls.length = 0;
            frame.opened.fallback('it did not load');
            const here = calls.map((c) => c[0]);
            calls.length = 0;
            sessionsPage.gen++;
            frame.opened.fallback('too late');
            return { here, left: calls.length, note: null };""")
        self.assertEqual(out["here"], ["frame.close", "chat.open", "carryIn", "note"])
        self.assertEqual(out["left"], 0)

    def test_a_stale_new_or_gate_verdict_opens_nothing(self):
        out = self.run_js("""
            globalThis.SessionFrame = frame;
            globalThis.holdChoose = true;
            const results = [];
            for (const v of [{ use: 'new', row: null }, { use: 'gate' }]) {
              verdict = v; calls.length = 0;
              const done = openChatRoute(chat, 'claude:A');
              sessionsPage.gen++;                    // the person opened session B meanwhile
              release(); await done;
              results.push(calls.map((c) => c[0]));
            }
            return results;""")
        self.assertEqual(out, [["choose"], ["choose"]])

    def test_the_list_closes_the_frame(self):
        text = SESSIONS_JS.read_text(encoding="utf-8")
        self.assertIn("if (globalThis.SessionFrame) globalThis.SessionFrame.close();", text)


@unittest.skipUnless(node_available(), "node is not installed")
class TestTheDispatchWithTheRealChoice(NodeCase):
    """sessions.js's dispatch over the real session-frame.js: the cost of the setting being off."""

    sources = (SESSIONS_JS, FRAME_JS)

    def run_js(self, body: str):
        return super().run_js("""
            globalThis.Fmt = { logo: () => '', harnessName: (h) => h, modelName: (m) => m || '', tokens: String, dollars: String };
            const calls = [];
            const chat = { open: (k) => calls.push(['chat.open', k]), close: () => calls.push(['chat.close']) };
            let release = null;
            const hang = () => { globalThis.fetch = () => new Promise((r) => { statusAsked++; release = () => r({ ok: true, json: async () => statusBody }); }); };
            """ + body)

    def test_with_the_setting_off_the_old_chat_opens_without_waiting_on_the_hub(self):
        out = self.run_js("""
            statusBody = { ok: true, v: 1, protocols: [1, 2], features: [], session_view: false };
            await openChatRoute(chat, 'claude:first');          // the first chat of the page load reads the status
            calls.length = 0;
            clock += 31000;                                      // the answer is stale now
            hang();
            const pending = openChatRoute(chat, 'claude:a');
            await Promise.resolve(); await Promise.resolve(); await Promise.resolve();
            const before = calls.slice();                        // the hub has not answered
            release(); await pending;
            return { before, asked: statusAsked };""")
        self.assertEqual(out["before"], [["chat.open", "claude:a"]])
        self.assertEqual(out["asked"], 2)   # the first read, and the one behind the second chat

    SWITCH = """
        // The person is in the old chat of claude:a with the setting's answer stale (on), types, clicks the link,
        // and types on while the status read is out.
        const K = 'claude:a';
        const t = SessionFrame._test;
        const box = { value: 'first text', dispatchEvent() {} };
        elements['chat-text'] = box;
        chat.key = K;
        t.view.flag = { on: true, at: Date.now() - 100000 };
        const opened = [];
        const frameOpen = SessionFrame.open;
        SessionFrame.open = (k, o) => { opened.push(k); return frameOpen(k, o); };
        elements.panel = { innerHTML: '' }; elements['sv-frame'] = { dataset: {}, addEventListener() {} };
        elements['sv-frame-old'] = { addEventListener() {} };
        globalThis.fetch = (url) => new Promise((r) => { statusAsked++; globalThis.answerStatus = () => r({ ok: true, json: async () => statusBody }); });
        const draftText = () => (t.readViewDraft(K).text);
        // the click: chat.js copies the box before the link is followed
        const stored = SessionFrame.carryToView(K, box.value);
        const pending = openChatRoute(chat, K);
        await new Promise((r) => setImmediate(r));
        box.value = 'first text, and more typed while waiting';
    """

    def test_text_typed_while_the_switch_waits_on_the_hub_goes_to_the_view_and_replaces_the_first_copy(self):
        out = self.run_js(self.SWITCH + """
            row = null;
            statusBody = { ok: true, v: 1, protocols: [1, 2], features: [], session_view: true };
            globalThis.api = async () => ({ status: 200, data: { sessions: [{ key: K }] } });
            answerStatus();
            await pending;
            return { stored, opened, draft: draftText() };""")
        self.assertEqual(out, {"stored": True, "opened": ["claude:a"],
                               "draft": "first text, and more typed while waiting"})

    def test_a_switch_the_hub_refuses_brings_the_latest_text_back_into_the_reopened_old_chat(self):
        out = self.run_js(self.SWITCH + """
            statusBody = { ok: true, v: 1, protocols: [1, 2], features: [], session_view: false };
            chat.open = (k) => { calls.push(['chat.open', k]); box.value = ''; };   // the shell is painted again, empty
            answerStatus();
            await pending;
            return { stored, calls, boxAfter: box.value, draft: draftText() };""")
        self.assertEqual(out["boxAfter"], "first text, and more typed while waiting")
        self.assertEqual(out["draft"], "first text, and more typed while waiting")
        self.assertEqual(out["calls"], [["chat.open", "claude:a"]])

    def test_a_switch_beside_an_earlier_view_draft_keeps_that_draft_once_and_the_latest_text_once(self):
        out = self.run_js("""
            const K = 'claude:a';
            const t = SessionFrame._test;
            store.set(t.DRAFT_PREFIX + K, JSON.stringify({ t: 'view draft', f: [], a: Date.now() }));
            const box = { value: 'old chat text', dispatchEvent() {} };
            elements['chat-text'] = box;
            chat.key = K;
            SessionFrame.carryToView(K, box.value);
            const afterClick = t.readViewDraft(K).text;
            box.value = 'old chat text, edited';
            SessionFrame.settle(K);
            const settled = t.readViewDraft(K).text;
            // The view was changed elsewhere meanwhile: the latest text is added, nothing is overwritten.
            SessionFrame.carryToView(K, 'again');
            store.set(t.DRAFT_PREFIX + K, JSON.stringify({ t: 'changed elsewhere', f: [], a: Date.now() }));
            box.value = 'again, more';
            SessionFrame.settle(K);
            // And a box emptied while waiting takes its copy back out, leaving the view's own text.
            store.set(t.DRAFT_PREFIX + K, JSON.stringify({ t: 'view draft', f: [], a: Date.now() }));
            SessionFrame.carryToView(K, 'to be removed');
            box.value = '';
            SessionFrame.settle(K);
            return { afterClick, settled, elsewhere: 'see below', final: t.readViewDraft(K).text };""")
        self.assertEqual(out["afterClick"], "view draft\n\nold chat text")
        self.assertEqual(out["settled"], "view draft\n\nold chat text, edited")
        self.assertEqual(out["final"], "view draft")

    def test_a_hub_that_never_answers_holds_only_the_first_chat_and_only_for_the_status_deadline(self):
        out = self.run_js("""
            globalThis.fetch = (url, opts) => { statusAsked++;
              return new Promise((_, reject) => { opts.signal.addEventListener('abort', () => reject(new Error('aborted'))); }); };
            const first = openChatRoute(chat, 'claude:a');
            await Promise.resolve(); await Promise.resolve();
            const waiting = calls.slice();
            const armed = liveTimers();
            fireTimers(SessionFrame._test.STATUS_MS);           // the status read is cut: off
            await first;
            const afterFirst = calls.slice();
            await openChatRoute(chat, 'claude:b');
            await openChatRoute(chat, 'claude:c');
            return { waiting, armed, afterFirst, all: calls.map((c) => c[1]) };""")
        self.assertEqual(out["waiting"], [])
        self.assertEqual(out["armed"], [3000])
        self.assertEqual(out["afterFirst"], [["chat.open", "claude:a"]])
        self.assertEqual(out["all"], ["claude:a", "claude:b", "claude:c"])


@unittest.skipUnless(node_available(), "node is not installed")
class TestTheOldChatSide(unittest.TestCase):
    """chat.js with the stub DOM of the queued-tray tests: its link to the view and the hook on a sent message."""

    def run_js(self, body):
        from tests.test_webapp_chat_queue import PRELUDE as CHAT_PRELUDE
        source = CHAT_JS.read_text(encoding="utf-8")
        script = (CHAT_PRELUDE
                  + "globalThis.Fmt = { logo: () => '', harnessName: (h) => h, modelName: (m) => m || '', copyIcon: () => '', copyTick() {}, shellWord: (x) => x };\n"
                  + source + "\nconst T = SessionChat._test;\n"
                  + "T.chat.key = 'claude:s1'; T.chat.gen = 1; T.chat.rowKnown = true;\n"
                  + "T.chat.row = { status: 'active', ownership: 'attached' };\n"
                  + "(async () => {" + body + "})()"
                  + ".then((r) => process.stdout.write(JSON.stringify(r)))"
                  + ".catch((e) => { console.error(e); process.exit(1); });\n")
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(script)
        self.addCleanup(Path(f.name).unlink)
        done = subprocess.run(["node", f.name], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_the_bar_works_without_the_frame_script_and_has_no_link(self):
        out = self.run_js("""
            ids['chat-bar'] = el('div'); ids['chat-switch'] = null;
            T.paintBar();
            return { html: ids['chat-bar'].innerHTML.includes('chat-switch') };""")
        self.assertEqual(out, {"html": False})

    def test_the_link_hands_the_box_to_the_view_and_a_failed_store_cancels_it(self):
        out = self.run_js("""
            const handed = [], notes = [];
            let stores = true;
            globalThis.SessionFrame = { offerHtml: (k) => '<a id="chat-switch">' + k + '</a>',
              carryToView: (k, text) => { handed.push([k, text]); return stores; }, note: (n) => notes.push(n), sent() {} };
            ids['chat-bar'] = el('div'); ids['chat-switch'] = el('a');
            ids['chat-text'].value = 'half a thought';
            T.paintBar();
            const html = ids['chat-bar'].innerHTML.includes('id="chat-switch"');
            let prevented = 0;
            ids['chat-switch'].onclick({ preventDefault: () => { prevented++; } });
            const ok = { handed: handed.slice(), prevented, notes: notes.length };
            stores = false;
            ids['chat-switch'].onclick({ preventDefault: () => { prevented++; } });
            return { html, ok, handed, prevented, notes };""")
        self.assertTrue(out["html"])
        self.assertEqual(out["ok"], {"handed": [["claude:s1", "half a thought"]], "prevented": 0, "notes": 0})
        self.assertEqual(out["prevented"], 1)
        self.assertIn("could not be saved", out["notes"][0])

    def test_an_accepted_send_tells_the_view_even_when_the_chat_was_left_and_a_refused_one_does_not(self):
        out = self.run_js("""
            const spent = [];
            let boxed = true;
            globalThis.SessionFrame = { claim: () => (boxed ? 'the draft' : null), sent: (k, given) => spent.push([k, given]) };
            await T.sendText("carried", "steer");
            const accepted = spent.slice();
            boxed = false;
            await T.sendText("unrelated", "steer");                // not from a box that was given the draft: nothing claimed
            boxed = true;
            const unrelated = spent.length;
            answer = () => ({ status: 409, data: { error: { message: "nope" } } });
            await T.sendText("carried", "steer");                  // refused: nothing spent
            const refused = spent.length;
            answer = () => { T.chat.gen++; return { status: 202, data: {} }; };
            await T.sendText("carried", "steer");                  // accepted after the chat was left
            const afterLeaving = spent.length;
            delete globalThis.SessionFrame;
            answer = () => ({ status: 202, data: {} });
            await T.sendText("three", "steer");                    // no frame script: the old chat still sends
            return { accepted, unrelated, refused, afterLeaving, posts: posts.length };""")
        self.assertEqual(out, {"accepted": [["claude:s1", "the draft"]], "unrelated": 1, "refused": 1,
                               "afterLeaving": 2, "posts": 5})


@unittest.skipUnless(node_available(), "node is not installed")
class TestSignOutInApp(unittest.TestCase):
    """app.js pairForget tells the frame script to drop what waits for the old chat."""

    def run_forget(self, prelude: str):
        from tests.test_webapp import app_js_function
        src = ('const LEGACY_CREDENTIAL_KEY = "quiver.remote";\nconst m = new Map([["swe.remote", "{}"], ["swe.sv.draft.v1:k", "{}"]]);\n'
               "const localStorage = { get length() { return m.size; }, key: (i) => [...m.keys()][i] ?? null,"
               " getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k) };\n"
               + prelude + app_js_function("pairForget")
               + "\npairForget();\nprocess.stdout.write(JSON.stringify({ left: [...m.keys()], called }));")
        done = subprocess.run(["node", "-e", src], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_forgetting_the_credential_tells_the_frame_script(self):
        out = self.run_forget("const called = []; globalThis.SessionFrame = { forget: () => called.push(1) };\n")
        self.assertEqual(out, {"left": [], "called": [1]})

    def test_a_missing_or_failing_frame_script_does_not_stop_the_sign_out(self):
        out = self.run_forget("const called = [];\n")
        self.assertEqual(out, {"left": [], "called": []})
        out = self.run_forget("const called = []; globalThis.SessionFrame = { forget() { throw new Error('boom'); } };\n")
        self.assertEqual(out["left"], [])


class TestOldChatLink(unittest.TestCase):
    """chat.js asks session-frame.js for its link and hands it the typed text."""

    def test_the_bar_offers_the_link_and_carries_the_box_when_it_is_used(self):
        text = CHAT_JS.read_text(encoding="utf-8")
        self.assertIn("sessionFrame().offerHtml(chat.key, chat.row)", text)
        self.assertIn('$("chat-switch")', text)
        self.assertIn('sessionFrame().carryToView(chat.key, ($("chat-text") || {}).value || "")', text)
        self.assertIn("sessionFrame().sent(key, carriedText)", text)
        # The old chat works without the new script.
        self.assertIn('const sessionFrame = () => globalThis.SessionFrame || null;', text)


class TestHubSide(KeeperHubCase):
    def status(self, srv=None):
        status, data = (srv or self.srv).request("GET", "/v1/status")
        self.assertEqual(status, 200)
        return json.loads(data)

    def test_status_says_the_setting_is_on_when_the_runtime_is_open(self):
        body = self.status()
        self.assertIs(body["session_view"], True)
        self.assertIn("session_runtime", body["features"])
        self.assertEqual(body["protocols"], [1, 2])

    def test_status_says_off_with_the_setting_off_and_no_keeper(self):
        srv = self.hub(on=False)
        body = self.status(srv)
        self.assertIs(body["session_view"], False)
        self.assertNotIn("session_runtime", body["features"])

    def test_a_keeper_left_running_does_not_turn_the_view_on(self):
        # The runtime serves a running keeper with the setting off (G8), so it lists
        # session_runtime; the web app still opens its old chat.
        key = self.launch([__import__("swe.remote.adapters.fake", fromlist=["say"]).say("hi")])
        self.kill_hub(self.srv)
        srv = self.hub(on=False)
        self.assertTrue(srv.state.runtime.owns(key))
        body = self.status(srv)
        self.assertIn("session_runtime", body["features"])
        self.assertIs(body["session_view"], False)

    def test_the_status_schema_lists_the_field_and_the_answer_matches_it(self):
        from swe.remote import schema
        body = self.status()
        self.assertEqual(schema.validate(body, "Status"), [])
        listed = schema.build()["$defs"]["Status"]["properties"]
        self.assertEqual(listed["session_view"], {"type": "boolean"})
        # Optional: a hub from before G14 leaves it out and is still a valid status.
        self.assertNotIn("session_view", schema.build()["$defs"]["Status"]["required"])
        self.assertEqual(schema.validate({k: v for k, v in body.items() if k != "session_view"}, "Status"), [])

    def test_the_status_stays_public_and_names_nothing_new(self):
        body = self.status()
        self.assertEqual(sorted(body), ["boot_id", "features", "ok", "protocols", "session_view", "v"])

    def test_the_bundles_carry_the_frame_script_and_its_styles(self):
        status, body = self.srv.request("GET", "/pages.js")
        self.assertEqual(status, 200)
        self.assertIn(b"globalThis.SessionFrame", body)
        status, body = self.srv.request("GET", "/pages.css")
        self.assertIn(b".sv-frame-bar", body)

    def test_the_page_the_frame_loads_has_the_root_and_the_stand_in_for_a_missing_bundle_has_none(self):
        # session-frame.js tells a missing bundle by there being no #root in the frame's page,
        # and a bundle whose scripts failed by there being no SWESessionView.
        status, body = self.srv.request("GET", "/session/?key=claude:s1")
        self.assertEqual(status, 200)
        self.assertIn(b'id="root"', body)
        self.assertNotIn(b'id="root"', static.SESSION_MISSING)
        entry = (static.SESSION_DIR / "session-view.js").read_text(encoding="utf-8")
        self.assertIn("SWESessionView", entry)
        empty = temp_dir(self) / "session"
        empty.mkdir()
        with patch.object(static, "SESSION_DIR", empty):
            status, body = self.srv.request("GET", "/session/?key=claude:s1")
        self.assertEqual(status, 503)
        self.assertNotIn(b'id="root"', body)

    def test_the_frame_may_be_framed_by_the_web_app(self):
        # Same origin: the hub's default policy and the session view's own both allow it.
        self.assertIn("frame-ancestors 'self'", static.SESSION_CSP)

    def test_the_old_chat_route_is_unchanged(self):
        # #/sessions?chat=<key> is the one route; its pieces are what the hub already serves.
        for path in ("/sessions.js", "/app.js", "/pages.js", "/pages.css", "/tokens.css"):
            self.assertEqual(self.srv.request("GET", path)[0], 200, path)


if __name__ == "__main__":
    unittest.main()

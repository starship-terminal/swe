import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from swe.sessions.aggregator import PARSER_REGISTRY, get_all_sessions
from swe.sessions.models import Session


class SessionsAggregatorTest(unittest.TestCase):
    def test_parser_registry_has_expected_tools(self):
        names = {name for name, _parser, _keys in PARSER_REGISTRY}
        for expected in (
            "claude",
            "codex",
            "opencode",
            "droid",
            "copilot",
            "continue",
            "crush",
            "grok",
            "cline",
            "forge",
            "kilo",
        ):
            self.assertIn(expected, names)

    def test_get_all_sessions_sorts_by_timestamp_desc(self):
        fake = [
            Session(timestamp=100, agent="a", path="/a", tool_name="claude"),
            Session(timestamp=300, agent="b", path="/b", tool_name="codex"),
            Session(timestamp=200, agent="c", path="/c", tool_name="opencode"),
        ]

        def one_parser():
            return list(fake)

        registry = [("fake", one_parser, ("fake",))]

        with patch("swe.sessions.aggregator.PARSER_REGISTRY", registry):
            sessions = get_all_sessions(limit=None)
        self.assertEqual([s.timestamp for s in sessions], [300, 200, 100])

    def test_get_all_sessions_filters_by_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            nested = project / "nested"
            nested.mkdir(parents=True)

            fake = [
                Session(timestamp=100, agent="a", path=str(project), tool_name="claude"),
                Session(timestamp=200, agent="b", path=str(nested), tool_name="codex"),
                Session(timestamp=300, agent="c", path="/elsewhere", tool_name="gemini"),
            ]

            def one_parser():
                return list(fake)

            registry = [("fake", one_parser, ("fake",))]

            with patch("swe.sessions.aggregator.PARSER_REGISTRY", registry):
                sessions = get_all_sessions(limit=None, cwd=str(project))

            paths = {s.path for s in sessions}
            self.assertIn(str(project), paths)
            self.assertIn(str(nested), paths)
            self.assertNotIn("/elsewhere", paths)

    def test_get_all_sessions_agent_filter(self):
        fake_claude = Session(timestamp=100, agent="claude", path="/a", tool_name="claude")
        fake_codex = Session(timestamp=200, agent="codex", path="/b", tool_name="codex")

        registry = [
            ("claude", lambda: [fake_claude], ("claude", "cc")),
            ("codex", lambda: [fake_codex], ("codex", "cx")),
        ]

        with patch("swe.sessions.aggregator.PARSER_REGISTRY", registry):
            sessions = get_all_sessions(limit=None, agent="cc")

        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0].tool_name, "claude")

    def test_cache_roundtrip(self):
        """Cache stores sessions to disk and loads them back."""
        import json
        from swe.sessions.aggregator import _save_cached_sessions, _load_cached_sessions

        fake = [
            Session(timestamp=100, agent="a", path="/a", title="t1", session_id="s1", tool_name="claude"),
            Session(timestamp=200, agent="b", path="/b", title="t2", session_id="s2", tool_name="codex"),
        ]

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "session_cache.json"
            with patch("swe.sessions.aggregator.SESSION_CACHE_FILE", cache_file):
                _save_cached_sessions(fake)
                self.assertTrue(cache_file.exists())

                loaded = _load_cached_sessions()
                self.assertIsNotNone(loaded)
                self.assertEqual(len(loaded), 2)
                self.assertEqual(loaded[0].tool_name, "claude")
                self.assertEqual(loaded[1].timestamp, 200)

    def test_cache_file_is_private(self):
        # It holds every session's first prompt and project path.
        import os
        import stat
        from swe.sessions.aggregator import _save_cached_sessions

        fake = [Session(timestamp=1, agent="a", path="/a", title="secret plan",
                        session_id="s1", tool_name="claude")]
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "session_cache.json"
            cache_file.write_text("{}")
            os.chmod(cache_file, 0o644)  # left by an older swe
            with patch("swe.sessions.aggregator.SESSION_CACHE_FILE", cache_file):
                _save_cached_sessions(fake)
            self.assertEqual(stat.S_IMODE(os.stat(cache_file).st_mode), 0o600)

    def test_cache_keeps_title_source_and_tolerates_old_payloads(self):
        import json
        from swe.sessions.aggregator import _save_cached_sessions, _load_cached_sessions

        fake = [
            Session(timestamp=100, agent="a", path="/a", title="t1", session_id="s1",
                    tool_name="claude", title_source="rename"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "session_cache.json"
            with patch("swe.sessions.aggregator.SESSION_CACHE_FILE", cache_file):
                _save_cached_sessions(fake)
                loaded = _load_cached_sessions()
                self.assertEqual(loaded[0].title_source, "rename")

                # A cache written before title_source existed still loads.
                data = json.loads(cache_file.read_text())
                del data["sessions"][0]["title_source"]
                cache_file.write_text(json.dumps(data))
                loaded = _load_cached_sessions()
                self.assertEqual(loaded[0].title_source, "")

    def test_cache_expires_after_ttl(self):
        """Stale cache returns None, forcing re-parse."""
        import json
        import time as _time
        from swe.sessions.aggregator import _save_cached_sessions, _load_cached_sessions

        fake = [Session(timestamp=100, agent="a", path="/a", tool_name="claude")]

        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "session_cache.json"
            with patch("swe.sessions.aggregator.SESSION_CACHE_FILE", cache_file):
                _save_cached_sessions(fake)
                # Backdate the cache
                with open(cache_file) as f:
                    data = json.load(f)
                data["cached_at"] = _time.time() - 999
                with open(cache_file, "w") as f:
                    json.dump(data, f)

                loaded = _load_cached_sessions()
                self.assertIsNone(loaded)

    def test_a_scan_with_a_failing_parser_caches_the_failure(self):
        # A cache read must report the failure as the scan did: the
        # footer names it, and the hub keeps that harness's last rows
        # rather than drop them for the cache's whole minute.
        from swe.sessions import failures

        def broken():
            raise RuntimeError("bad transcript")
        registry = [
            ("claude", lambda: [Session(timestamp=1, agent="a", path="/a",
                                        session_id="s1",
                                        tool_name="claude")], ("claude",)),
            ("codex", broken, ("codex",)),
        ]
        failures.clear()
        self.addCleanup(failures.clear)
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "session_cache.json"
            with patch("swe.sessions.aggregator.SESSION_CACHE_FILE",
                       cache_file), \
                    patch("swe.sessions.aggregator.PARSER_REGISTRY",
                          registry):
                mark = failures.generation()
                got = get_all_sessions(limit=None, use_cache=True)
                self.assertEqual([s.session_id for s in got], ["s1"])
                self.assertEqual(set(failures.failed_since(mark)),
                                 {"codex"})
                failures.clear()
                mark = failures.generation()
                # From the cache: no parser runs, the failure comes back.
                again = get_all_sessions(limit=None, use_cache=True)
                self.assertEqual([s.session_id for s in again], ["s1"])
                self.assertEqual(
                    failures.failed_since(mark),
                    {"codex": "RuntimeError: bad transcript"})
                self.assertIn("codex", failures.snapshot())

    def test_a_cache_read_for_one_agent_reports_only_its_failures(self):
        from swe.sessions import failures

        def broken():
            raise RuntimeError("bad transcript")
        registry = [("claude", lambda: [], ("claude",)),
                    ("codex", broken, ("codex",))]
        failures.clear()
        self.addCleanup(failures.clear)
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "session_cache.json"
            with patch("swe.sessions.aggregator.SESSION_CACHE_FILE",
                       cache_file), \
                    patch("swe.sessions.aggregator.PARSER_REGISTRY",
                          registry):
                get_all_sessions(limit=None, use_cache=True)
                mark = failures.generation()
                get_all_sessions(limit=None, use_cache=True, agent="claude")
                self.assertEqual(failures.failed_since(mark), {})
                get_all_sessions(limit=None, use_cache=True, agent="codex")
                self.assertEqual(set(failures.failed_since(mark)),
                                 {"codex"})

    def test_a_clean_scan_caches_no_failures(self):
        import json
        from swe.sessions import failures

        registry = [("claude", lambda: [], ("claude",))]
        failures.clear()
        self.addCleanup(failures.clear)
        with tempfile.TemporaryDirectory() as tmp:
            cache_file = Path(tmp) / "session_cache.json"
            with patch("swe.sessions.aggregator.SESSION_CACHE_FILE",
                       cache_file), \
                    patch("swe.sessions.aggregator.PARSER_REGISTRY",
                          registry):
                get_all_sessions(limit=None, use_cache=True)
                self.assertEqual(
                    json.loads(cache_file.read_text())["failed"], {})
                mark = failures.generation()
                get_all_sessions(limit=None, use_cache=True)
                self.assertEqual(failures.failed_since(mark), {})


class FailuresSinceTest(unittest.TestCase):
    def setUp(self):
        from swe.sessions import failures
        self.failures = failures
        failures.clear()
        self.addCleanup(failures.clear)

    def test_failed_since_names_only_newer_failures(self):
        f = self.failures
        f.record("cursor", NameError("uuid_dir"))
        mark = f.generation()
        self.assertEqual(f.failed_since(mark), {})
        f.record("codex", ValueError("x"))
        # The same tool failing again counts again.
        f.record("cursor", NameError("enc_dir"))
        self.assertEqual(f.failed_since(mark), {
            "codex": "ValueError: x", "cursor": "NameError: enc_dir"})
        # A clear on another thread mid-scan (usage.session_counts) must
        # not hide this scan's failures; it empties the footer only.
        f.clear()
        self.assertEqual(f.snapshot(), {})
        self.assertEqual(set(f.failed_since(mark)), {"codex", "cursor"})


if __name__ == "__main__":
    unittest.main()

"""G39: each harness reaches its own services through the one ``warp-gate``
entry (docs/specs/G38-mcp-two-panes.md, "Sync in single mode").

With warp-gate's G22 a harness's entry names it (``/mcp?for=<harness>``)
and warp-gate withholds what is on that harness's off list
(``swe.disabled.<harness>``). These tests hold swe's side of that:

- turning ``single`` mode on, and back, keeps what each harness reaches;
- ``enable`` and ``disable --for`` of a shared server change the off list
  and that harness's allow rules, in the order that never leaves a
  service reachable under a grant it should not have, and never touch
  the entry;
- ``swe mcp list --json`` says who is given each server (``given_to``);
- the commands around them (connect, disconnect, rename, remove,
  discover, share, unshare) keep the same rule: a connected harness
  reaches a shared server if and only if it is not turned off for it.

In process, against a temp home; nothing runs a real ``warp-gate``. What
the gateway says on ``/health`` and its tool index are stubs, except in
``HealthProbeTest``, which serves ``/health`` on a loopback port.
"""

from __future__ import annotations

import io
import json
import os
import pathlib
import stat
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from swe.mcp import gateway
from swe.mcp.codex_io import load_codex_servers
from swe.mcp.formats import get_format_handler

SYSTEM_PATH = "/usr/bin:/bin"
PORT = 9101
PLAIN = f"http://127.0.0.1:{PORT}/mcp"
SHARED = ("api", "docs", "svc")
# Stub tool index: ``api`` and ``docs`` have one read and one write each.
KINDS = {"api": {"get": "reads", "put": "writes"},
         "docs": {"find": "reads", "edit": "writes"},
         "svc": {"look": "reads", "send": "writes"}}
READ_RULE = "mcp__warp-gate__call_read_tool"
DISCOVERY_RULE = "mcp__warp-gate__list_services"


def named_by(url: str | None) -> str | None:
    if not isinstance(url, str):
        return None
    values = parse_qs(urlsplit(url).query).get("for")
    return values[0] if values and len(values) == 1 else None


def is_single(entry) -> bool:
    url = entry.get("url") if isinstance(entry, dict) else None
    if not isinstance(url, str) or entry.get("command"):
        return False
    parts = urlsplit(url)
    return parts.hostname == "127.0.0.1" and parts.path in ("/mcp", "/mcp/")


class AccessCase(unittest.TestCase):
    """A hub with three shared services and one server of its own, and
    four harnesses: Claude Code (rules in ``~/.claude/settings.json``),
    Cursor (rules in ``~/.cursor/cli-config.json``), Codex (rules inside
    its entries) and Claude Desktop (local servers only)."""

    FEATURES = ["harness", "per_session"]

    def setUp(self):
        from swe.mcp import cli, permissions

        self.cli = cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.paths = {
            "claude": self.home / ".claude.json",
            "cursor": self.home / ".cursor" / "mcp.json",
            "codex": self.home / ".codex" / "config.toml",
            "claude-desktop": self.home / "Library/Application Support/Claude/config.json",
        }
        for path in self.paths.values():
            path.parent.mkdir(parents=True, exist_ok=True)
        self.claude_rules = self.home / ".claude" / "settings.json"
        config_map = {
            "claude": {"path": self.paths["claude"], "key": "mcpServers",
                       "label": "Claude Code", "format": "claude"},
            "cursor": {"path": self.paths["cursor"], "key": "mcpServers", "label": "Cursor"},
            "codex": {"path": self.paths["codex"], "key": "mcp_servers", "label": "Codex",
                      "format": "codex", "io_type": "toml_region"},
            "claude-desktop": {"path": self.paths["claude-desktop"], "key": "mcpServers",
                               "label": "Claude Desktop", "local_only": True},
        }
        self.features = list(self.FEATURES)
        # warp-gate's reload wait: recorded with the rules in place at
        # that moment, never slept through.
        self.waits = []
        self.reload_answers = True  # what wait_for_reload says: confirmed
        registry = {name: {} for name in config_map}
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}),
                  patch.object(cli, "MCP_SOURCE_FILE", self.hub),
                  patch.object(cli, "MCP_CONFIG_MAP", config_map),
                  patch.object(cli, "_EXTRA_ALIASES", {}),
                  patch.object(cli, "load_registry", return_value=registry),
                  patch.object(permissions, "kinds_from_gate",
                               side_effect=lambda sid: KINDS.get(sid)),
                  patch.object(gateway, "health_features", create=True,
                               side_effect=lambda port, *a, **k: self.features),
                  patch.object(gateway, "wait_for_reload", create=True,
                               side_effect=lambda port, token=None: (
                                   self.waits.append(
                                       (READ_RULE in self.rules(), dict(self.off())))
                                   or (bool(self.reload_answers)
                                       and port == self.hub_data()["gateway"]["port"])))):
            p.start()
            self.addCleanup(p.stop)
        self.write_hub(mode="per_server")

    # -- state ---------------------------------------------------------------

    def write_hub(self, mode="single", enabled=True, off=None, services=None, extra=None):
        servers = {"api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
                   "docs": {"command": "node", "args": ["/srv/docs.js"], "shared": True},
                   "svc": {"url": "https://svc.example.com/mcp", "shared": True},
                   "notes": {"command": "node", "args": ["/srv/notes.js"]}}
        servers.update(extra or {})
        hub = {"gateway": {"enabled": enabled, "port": PORT, "mode": mode,
                           "services": services or {}},
               "mcpServers": servers}
        if off:
            hub["swe"] = {"disabled": off}
        self.hub.write_text(json.dumps(hub) + "\n")

    def hub_data(self) -> dict:
        return json.loads(self.hub.read_text())

    def edit_hub(self, change) -> None:
        data = self.hub_data()
        change(data)
        self.hub.write_text(json.dumps(data) + "\n")

    def off(self) -> dict:
        return (self.hub_data().get("swe") or {}).get("disabled") or {}

    def write(self, harness: str, servers: dict) -> None:
        path = self.paths[harness]
        if harness == "codex":
            from swe.mcp.cli import get_tool_saver
            get_tool_saver("codex")(servers, path)
            return
        path.write_text(json.dumps({"mcpServers": servers}) + "\n")

    def servers(self, harness: str) -> dict:
        path = self.paths[harness]
        if not path.exists():
            return {}
        if harness == "codex":
            raw = load_codex_servers(path)
        else:
            raw = json.loads(path.read_text()).get("mcpServers", {})
        fmt = {"claude": "claude", "codex": "standard"}.get(harness, "standard")
        handler = get_format_handler(fmt)
        return {name: handler.parse(entry) for name, entry in raw.items()}

    def reach(self, harness: str, names=None) -> set:
        """What ``harness`` reaches of ``names`` (the shared services, by
        default), from its file and the off list alone."""
        held = self.servers(harness)
        shared = {n for n, s in self.hub_data()["mcpServers"].items() if gateway.is_shared(s)}
        out = {n for n in (shared if names is None else names) if n in held}
        gate = held.get("warp-gate")
        if is_single(gate) and self.hub_data()["gateway"]["enabled"]:
            named = named_by(gate["url"])
            off = set(self.off().get(named, [])) if named else set()
            out |= {n for n in shared if n not in off}
        return out

    def rules(self) -> list:
        if not self.claude_rules.exists():
            return []
        return (json.loads(self.claude_rules.read_text()).get("permissions") or {}).get(
            "allow") or []

    # -- running swe -------------------------------------------------------

    def run_cli(self, *argv) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def sync(self, *flags) -> dict:
        report = {"source": None, "dry_run": "--dry-run" in flags, "selected": [], "targets": []}
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(["swe", "--all", "--no-interactive", "--no-adopt", *flags],
                                  report)
        self.assertEqual(code, 0, out.getvalue())
        return {row["name"]: row for row in report["targets"]}

    def given(self) -> dict:
        code, out, err = self.run_cli("list", "--json")
        self.assertEqual(code, 0, err)
        rows = json.loads(out)["data"]["servers"]
        return {row["name"]: row for row in rows}

    def go_single(self, **holdings) -> dict:
        """Per-server entries for what each harness is given, then the mode
        change to ``single`` with its sync. Returns that sync's report."""
        for harness, names in holdings.items():
            self.write(harness, {n: {"url": f"http://127.0.0.1:{PORT}/mcp/{n}"} for n in names})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        return self.sync("--gateway-only")


class ModeChangeTest(AccessCase):
    def test_turning_single_mode_on_and_back_keeps_what_each_harness_reaches(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.write("cursor", {"docs": {"url": f"http://127.0.0.1:{PORT}/mcp/docs"},
                              "svc": {"url": f"http://127.0.0.1:{PORT}/mcp/svc"}})
        before = {h: self.reach(h) for h in ("claude", "cursor")}
        # The dialog's preview: per harness, the shared servers turned off
        # to keep its reach.
        preview = self.sync("--gateway-only", "--dry-run", "--assume-mode=single")
        self.assertEqual(preview["claude"]["gateway_kept_off"], ["docs", "svc"])
        self.assertEqual(preview["cursor"]["gateway_kept_off"], ["api"])
        self.assertEqual(preview["codex"]["gateway_kept_off"], ["api", "docs", "svc"])
        self.assertEqual(preview["claude-desktop"]["gateway_kept_off"], [])
        self.assertEqual(self.off(), {})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        report = self.sync("--gateway-only")
        for harness in ("claude", "cursor"):
            self.assertEqual(report[harness]["gateway_kept_off"],
                             preview[harness]["gateway_kept_off"])
            self.assertEqual(self.servers(harness)["warp-gate"],
                             {"url": f"{PLAIN}?for={harness}"})
            self.assertEqual(self.reach(harness), before[harness], harness)
        self.assertEqual(self.off(), {"claude": ["docs", "svc"], "cursor": ["api"],
                                      "codex": ["api", "docs", "svc"]})
        # And back: an entry per shared server each is given, nothing more.
        self.edit_hub(lambda d: d["gateway"].update(mode="per_server"))
        self.sync("--gateway-only")
        self.assertEqual(sorted(self.servers("claude")), ["api"])
        self.assertEqual(sorted(self.servers("cursor")), ["docs", "svc"])
        for harness in ("claude", "cursor"):
            self.assertEqual(self.reach(harness), before[harness], harness)

    def test_the_text_report_says_what_it_keeps_off(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.cli._sync(["swe", "claude", "--no-interactive", "--gateway-only", "--dry-run",
                            "--assume-mode=single"], None)
        self.assertIn("would turn off docs, svc to keep what it reaches (1 of 3)", out.getvalue())

    def test_any_run_that_puts_the_entry_in_keeps_reach(self):
        # Whatever the flags: the mode dialog's gateway-only run, the full
        # sync its "Also out of sync" box runs (the Mac's --all --force
        # --no-adopt), a narrowed one.
        for flags in (("--gateway-only",), (), ("--force",), ("--only=warp-gate,docs",)):
            with self.subTest(flags=flags):
                self.write_hub(mode="per_server")
                for path in self.paths.values():
                    path.unlink(missing_ok=True)
                self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
                before = self.reach("claude")
                preview = self.sync(*flags, "--dry-run", "--assume-mode=single")
                self.edit_hub(lambda d: d["gateway"].update(mode="single"))
                report = self.sync(*flags)
                self.assertEqual(report["claude"]["gateway_kept_off"], ["docs", "svc"])
                self.assertEqual(preview["claude"]["gateway_kept_off"], ["docs", "svc"])
                self.assertEqual(self.reach("claude"), before)
                # And a later full forced sync keeps it.
                self.sync("--force")
                self.assertEqual(self.reach("claude"), before)

    def test_the_catch_up_preview_names_what_the_full_run_hands_out(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        before = self.reach("claude")
        args = ["swe", "--all", "--no-interactive", "--gateway-only", "--dry-run",
                "--assume-mode=single"]
        report = {"source": None, "dry_run": True, "selected": [], "targets": []}
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.cli._sync(args, report)
            catch = self.cli._catch_up(args, report)
        named = {n for row in catch["targets"] if row["name"] == "claude" for n in row["added"]}
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        self.sync("--force", "--no-adopt")
        self.assertEqual(self.reach("claude") - before, named & set(SHARED))
        self.assertEqual(self.reach("claude"), before)
        # It hands out the hub's own server, as in per_server mode.
        self.assertIn("notes", named)
        self.assertIn("notes", self.servers("claude"))

    def test_a_target_whose_file_fails_takes_back_the_marks_of_every_target_after(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.write("cursor", {"docs": {"url": f"http://127.0.0.1:{PORT}/mcp/docs"}})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        saver = self.cli.get_tool_saver

        def failing(target):
            if target != "cursor":
                return saver(target)

            def boom(servers, path):
                raise OSError(28, "No space left on device")
            return boom

        with patch.object(self.cli, "get_tool_saver", side_effect=failing), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                self.cli._sync(["swe", "claude", "cursor", "codex", "--no-interactive",
                                "--gateway-only"], None)
        # claude's entry went in, so its marks stand; cursor's save failed
        # and codex was never reached: theirs come back out.
        self.assertEqual(self.off(), {"claude": ["docs", "svc"]})
        self.assertIn("warp-gate", self.servers("claude"))
        self.assertNotIn("warp-gate", self.servers("cursor"))
        self.assertNotIn("warp-gate", self.servers("codex"))

    def test_the_marks_go_in_before_any_file_and_warp_gate_reads_them(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        seen = {}
        saver = self.cli.get_tool_saver

        def recording(target):
            save = saver(target)

            def wrapped(servers, path):
                seen.setdefault(target, sorted(self.off().get(target, [])))
                return save(servers, path)
            return wrapped if save else save

        with patch.object(self.cli, "get_tool_saver", side_effect=recording):
            self.sync("--gateway-only")
        self.assertEqual(seen["claude"], ["docs", "svc"])
        self.assertEqual(seen["cursor"], ["api", "docs", "svc"])
        # One wait, after every mark and before any file.
        self.assertEqual(len(self.waits), 1)
        self.assertEqual(self.waits[0][1]["claude"], ["docs", "svc"])

    def test_a_harness_whose_file_is_not_written_gets_its_marks_back(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        saver = self.cli.get_tool_saver

        def failing(target):
            if target != "claude":
                return saver(target)

            def boom(servers, path):
                raise OSError(28, "No space left on device")
            return boom

        with patch.object(self.cli, "get_tool_saver", side_effect=failing), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                self.cli._sync(["swe", "claude", "--no-interactive", "--gateway-only"], None)
        self.assertNotIn("claude", self.off())
        self.assertEqual(sorted(self.servers("claude")), ["api"])

    def test_a_gateway_that_does_not_answer_at_the_mode_change_keeps_reach(self):
        for features in (None, [], ["per_session"]):
            with self.subTest(features=features):
                self.write_hub(mode="per_server")
                for path in self.paths.values():
                    path.unlink(missing_ok=True)
                self.features = ["harness"]
                self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
                before = self.reach("claude")
                preview = self.sync("--gateway-only", "--dry-run", "--assume-mode=single")
                self.features = features
                self.edit_hub(lambda d: d["gateway"].update(mode="single"))
                run = self.sync("--gateway-only")
                self.assertEqual(run["claude"]["gateway_kept_off"],
                                 preview["claude"]["gateway_kept_off"])
                self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})
                self.features = ["harness"]
                self.sync()
                self.assertEqual(self.servers("claude")["warp-gate"],
                                 {"url": f"{PLAIN}?for=claude"})
                self.assertEqual(self.reach("claude"), before)

    def test_a_save_that_fails_never_leaves_a_wider_grant(self):
        # A plain entry and svc (reads ask) off: the rules follow every
        # service, so no call_read_tool. The sync that names the entry
        # would allow it; its save fails, so the grant must not be there.
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.features = None
        self.go_single()
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})
        self.assertNotIn(READ_RULE, self.rules())
        self.features = ["harness"]
        saver = self.cli.get_tool_saver

        def failing(target):
            if target != "claude":
                return saver(target)

            def boom(servers, path):
                raise OSError(28, "No space left on device")
            return boom

        with patch.object(self.cli, "get_tool_saver", side_effect=failing), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(OSError):
                self.cli._sync(["swe", "claude", "--no-interactive", "--gateway-only"], None)
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})
        self.assertNotIn(READ_RULE, self.rules())
        # Saved, the grant follows.
        self.sync("--gateway-only")
        self.assertIn(READ_RULE, self.rules())

    def test_a_sync_whose_marks_are_not_confirmed_read_writes_no_wider_grant(self):
        # cursor held api; going single keeps svc (reads ask) and docs off,
        # which would allow call_read_tool: not before warp-gate has read it.
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.edit_hub(lambda d: d["gateway"].update(mode="single"))
        self.reload_answers = False
        self.sync("--gateway-only")
        self.assertEqual(sorted(self.off()["claude"]), ["docs", "svc"])
        self.assertNotIn(READ_RULE, self.rules())
        # A retry finds the marks in place, and still asks: unconfirmed,
        # still no grant.
        self.waits.clear()
        self.sync("--gateway-only")
        self.assertEqual(len(self.waits), 1)
        self.assertNotIn(READ_RULE, self.rules())
        # Confirmed in its own run, the grant follows.
        self.reload_answers = True
        self.waits.clear()
        self.sync("--gateway-only")
        self.assertEqual(len(self.waits), 1)
        # The wait came first: the grant was not there while it ran.
        self.assertFalse(self.waits[0][0])
        self.assertIn(READ_RULE, self.rules())

    def test_the_text_says_a_plain_entry_keeps_reach_once_named(self):
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        self.features = None
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            self.cli._sync(["swe", "claude", "--no-interactive", "--gateway-only", "--dry-run",
                            "--assume-mode=single"], None)
        self.assertIn("would turn off docs, svc to keep what it reaches "
                      "(1 of 3 once the entry names it)", out.getvalue())

    def test_a_server_already_off_is_not_kept_off_twice(self):
        self.write_hub(mode="per_server", off={"claude": ["docs"]})
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        report = self.go_single()
        self.assertEqual(report["claude"]["gateway_kept_off"], ["svc"])
        self.assertEqual(self.off()["claude"], ["docs", "svc"])


class EntryFormTest(AccessCase):
    def test_the_entry_names_the_harness_only_for_a_gateway_that_says_so(self):
        self.write_hub(mode="single")
        for features, url in ((["harness"], f"{PLAIN}?for=claude"), ([], PLAIN),
                              (["per_session"], PLAIN)):
            with self.subTest(features=features):
                self.features = features
                self.write("claude", {})
                self.sync()
                self.assertEqual(self.servers("claude")["warp-gate"], {"url": url})

    def test_a_gateway_that_does_not_answer_keeps_the_form_each_harness_holds(self):
        self.write_hub(mode="single")
        self.sync()
        self.features = None
        self.write("cursor", {})
        report = self.sync()
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": f"{PLAIN}?for=claude"})
        self.assertEqual(report["claude"]["gateway_entry"], "kept")
        # A new entry is written in the form every gateway reads. What
        # cursor never held went on its off list with its first entry, and
        # stays there.
        self.assertEqual(self.servers("cursor")["warp-gate"], {"url": PLAIN})
        self.assertEqual(report["cursor"]["gateway_kept_off"], [])
        self.assertEqual(sorted(self.off()["cursor"]), ["api", "docs", "svc"])

    def test_an_older_gateway_gets_the_plain_entry_back(self):
        self.write_hub(mode="single")
        self.sync()
        self.features = []
        report = self.sync()
        self.assertEqual(report["claude"]["gateway_entry"], "updated")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})

    def test_the_token_header_rides_on_the_named_entry(self):
        token = "sk-test-" + "x" * 40
        (self.home / ".warp-gate").mkdir()
        (self.home / ".warp-gate" / "token").write_text(token + "\n")
        self.write_hub(mode="single")
        self.edit_hub(lambda d: d["gateway"].update(token=True))
        self.sync()
        entry = self.servers("claude")["warp-gate"]
        self.assertEqual(entry["url"], f"{PLAIN}?for=claude")
        self.assertEqual(entry["headers"], {"Authorization": f"Bearer {token}"})

    def test_an_entry_naming_another_harness_is_set_right(self):
        self.write_hub(mode="single")
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        report = self.sync()
        self.assertEqual(report["claude"]["gateway_entry"], "updated")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": f"{PLAIN}?for=claude"})

    def test_a_gateway_that_does_not_answer_keeps_the_harness_the_entry_names(self):
        # Only a gateway that says it filters has the name set right:
        # with no answer, rewriting it would change whose off list serves
        # the entry. A port change moves the entry and keeps the name.
        self.write_hub(mode="single", off={"cursor": ["docs"]})
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        self.features = None
        report = self.sync()
        self.assertEqual(report["claude"]["gateway_entry"], "kept")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": f"{PLAIN}?for=cursor"})
        self.edit_hub(lambda d: d["gateway"].update(port=PORT + 1))
        report = self.sync()
        self.assertEqual(report["claude"]["gateway_entry"], "updated")
        self.assertEqual(self.servers("claude")["warp-gate"],
                         {"url": f"http://127.0.0.1:{PORT + 1}/mcp?for=cursor"})

    def test_a_narrowed_run_keeps_a_copy_the_entry_does_not_reach(self):
        # cursor's entry names claude, whose list has docs off: its own
        # /mcp/docs entry is its only road to docs, and a run narrowed to
        # docs (the entry not settled) keeps it.
        self.write_hub(mode="single", off={"claude": ["docs"]})
        self.write("cursor", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=claude"},
                              "docs": {"url": f"http://127.0.0.1:{PORT}/mcp/docs"}})
        report = self.sync("--only=docs", "--force")
        self.assertIn("docs", self.servers("cursor"))
        self.assertEqual(report["cursor"]["gateway_removed"], [])
        self.assertIn("docs", self.reach("cursor"))

    def test_entries_naming_each_harness_are_no_conflict(self):
        self.write_hub(mode="single")
        self.sync()
        row = self.given()["warp-gate"]
        self.assertFalse(row["conflict"])
        self.assertEqual(row["variants"], [["claude", "cursor", "codex"]])
        # Another port, or a server of the harness's own under the name,
        # still is one.
        self.write("cursor", {"warp-gate": {"type": "http",
                                            "url": f"http://127.0.0.1:{PORT + 1}/mcp?for=cursor"}})
        self.assertTrue(self.given()["warp-gate"]["conflict"])
        self.write("cursor", {"warp-gate": {"command": "node", "args": ["/srv/my-gate.js"]}})
        self.assertTrue(self.given()["warp-gate"]["conflict"])


class ToggleTest(AccessCase):
    def setUp(self):
        super().setUp()
        self.go_single(claude=["api", "docs"], cursor=["api"])

    def entry_bytes(self, harness: str):
        return json.loads(self.paths[harness].read_text())["mcpServers"]["warp-gate"]

    def test_disable_for_a_connected_harness_changes_its_off_list_and_rules_only(self):
        entry = self.entry_bytes("claude")
        self.assertIn(DISCOVERY_RULE, self.rules())
        code, out, err = self.run_cli("disable", "api", "--for=claude", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["data"], {"name": "api", "disabled_in": ["claude"]})
        self.assertEqual(self.entry_bytes("claude"), entry)
        self.assertEqual(sorted(self.off()["claude"]), ["api", "svc"])
        self.assertEqual(self.reach("claude"), {"docs"})
        self.assertEqual(self.off()["cursor"], ["docs", "svc"])
        # The rules now follow docs alone: still a read service, still allowed.
        self.assertIn(READ_RULE, self.rules())

    def test_enable_for_a_connected_harness_changes_its_off_list_and_rules_only(self):
        entry = self.entry_bytes("cursor")
        code, out, err = self.run_cli("enable", "docs", "--for=cursor", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["data"], {"name": "docs", "enabled_in": ["cursor"]})
        self.assertEqual(self.entry_bytes("cursor"), entry)
        self.assertEqual(self.off()["cursor"], ["svc"])
        self.assertEqual(self.reach("cursor"), {"api", "docs"})

    def test_a_bare_disable_reaches_every_harness_given_the_server(self):
        code, _, err = self.run_cli("disable", "api")
        self.assertEqual(code, 0, err)
        for harness in ("claude", "cursor"):
            self.assertNotIn("api", self.reach(harness), harness)
        code, _, err = self.run_cli("enable", "api")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("claude"), {"api", "docs"})
        self.assertEqual(self.reach("cursor"), {"api"})
        # Codex never had it, so the master switch did not touch it.
        self.assertIn("api", self.off()["codex"])

    def test_enabling_an_ask_service_takes_the_read_grant_away_before_it_is_reachable(self):
        # claude reaches api and docs, every read allow: call_read_tool is
        # allowed. svc's reads are ask, so reaching it must take that away
        # before svc leaves the off list.
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.sync("--gateway-only")
        self.assertIn(READ_RULE, self.rules())
        seen = []
        original = self.cli._mark_enabled

        def mark_enabled(harness, name):
            seen.append(READ_RULE in self.rules())
            original(harness, name)

        with patch.object(self.cli, "_mark_enabled", mark_enabled):
            code, _, err = self.run_cli("enable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [False])
        self.assertNotIn(READ_RULE, self.rules())
        self.assertIn("svc", self.reach("claude"))

    def test_disabling_an_ask_service_adds_the_read_grant_only_once_it_is_withheld(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.run_cli("enable", "svc", "--for=claude")
        self.assertNotIn(READ_RULE, self.rules())
        seen = []
        original = self.cli._mark_disabled

        def mark_disabled(harness, name, raw):
            seen.append(READ_RULE in self.rules())
            original(harness, name, raw)

        with patch.object(self.cli, "_mark_disabled", mark_disabled):
            code, _, err = self.run_cli("disable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [False])
        self.assertIn(READ_RULE, self.rules())

    def test_a_rules_file_that_cannot_be_written_leaves_the_off_list_and_fails(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.sync("--gateway-only")
        before_off = self.off()
        before_file = self.paths["claude"].read_bytes()
        self.claude_rules.write_text("[]\n")  # not an object: the rules cannot go in
        for argv in (("enable", "svc", "--for=claude"), ("disable", "api", "--for=claude")):
            with self.subTest(argv=argv):
                code, out, err = self.run_cli(*argv)
                self.assertEqual(code, 1)
                self.assertIn(str(self.claude_rules), out + err)
                self.assertEqual(self.off(), before_off)
                self.assertEqual(self.paths["claude"].read_bytes(), before_file)

    def test_a_failed_last_write_puts_the_off_list_back(self):
        # svc's reads are ask and claude reaches it: no call_read_tool.
        # Withholding svc adds that grant, and that write fails.
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.run_cli("enable", "svc", "--for=claude")
        self.assertNotIn(READ_RULE, self.rules())
        before_off = self.off()
        from swe.mcp import permissions

        original = permissions.SettingsAllowList.apply

        def apply(fmt, path, servers, add, remove, ours):
            if add:
                raise OSError(28, "No space left on device")
            return original(fmt, path, servers, add, remove, ours)

        with patch.object(permissions.SettingsAllowList, "apply", apply):
            code, out, err = self.run_cli("disable", "svc", "--for=claude", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["data"], {"name": "svc", "failed_in": ["claude"]})
        self.assertIn(str(self.claude_rules), err)
        self.assertEqual(self.off(), before_off)
        self.assertIn("svc", self.reach("claude"))

    def test_a_widening_grant_waits_for_warp_gate_to_read_the_off_list(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.run_cli("enable", "svc", "--for=claude")
        self.waits.clear()
        code, _, err = self.run_cli("disable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        # The wait came after the list changed and before the grant.
        self.assertEqual(len(self.waits), 1)
        granted, off = self.waits[0]
        self.assertFalse(granted)
        self.assertIn("svc", off["claude"])
        self.assertIn(READ_RULE, self.rules())
        # Turning a service on narrows the grants: no wait.
        self.waits.clear()
        self.run_cli("enable", "svc", "--for=claude")
        self.assertEqual(self.waits, [])

    def test_an_unconfirmed_reload_writes_no_wider_grant(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.run_cli("enable", "svc", "--for=claude")
        self.reload_answers = False  # /status timed out
        code, _, err = self.run_cli("disable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertIn("svc", self.off()["claude"])
        self.assertNotIn(READ_RULE, self.rules())
        # A sync still unconfirmed asks again and holds it back.
        self.waits.clear()
        self.sync("--gateway-only")
        self.assertEqual(len(self.waits), 1)
        self.assertNotIn(READ_RULE, self.rules())
        # Once warp-gate confirms in that sync's own run, it writes it.
        self.reload_answers = True
        self.waits.clear()
        self.sync("--gateway-only")
        self.assertEqual(len(self.waits), 1)
        # The wait came first: the grant was not there while it ran.
        self.assertFalse(self.waits[0][0])
        self.assertIn(READ_RULE, self.rules())

    def test_enable_json_names_the_rules_file_on_stderr(self):
        self.claude_rules.write_text("[]\n")
        code, out, err = self.run_cli("enable", "svc", "--for=claude", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["data"], {"name": "svc", "failed_in": ["claude"]})
        self.assertIn(str(self.claude_rules), err)

    def test_a_failed_enable_keeps_the_copy_kept_at_disable(self):
        kept = {"command": "node", "args": ["/srv/svc-mine.js"]}
        self.edit_hub(lambda d: d.setdefault("swe", {}).setdefault("disabled_defs", {})
                      .setdefault("claude", {}).update(svc=kept))
        # svc is listed, so reaching it adds a rule per tool, after the
        # mark goes; that last write fails.
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"expose": "listed"}))
        from swe.mcp import permissions

        original = permissions.SettingsAllowList.apply

        def apply(fmt, path, servers, add, remove, ours):
            if add:
                raise OSError(28, "No space left on device")
            return original(fmt, path, servers, add, remove, ours)

        with patch.object(permissions.SettingsAllowList, "apply", apply):
            code, _, _ = self.run_cli("enable", "svc", "--for=claude")
        self.assertEqual(code, 1)
        state = self.hub_data()["swe"]
        self.assertIn("svc", state["disabled"]["claude"])
        self.assertEqual(state["disabled_defs"]["claude"]["svc"], kept)

    def test_a_bare_disable_retried_after_a_failure_keeps_the_first_try(self):
        good = self.claude_rules.read_text()
        self.claude_rules.write_text("[]\n")
        code, _, _ = self.run_cli("disable", "api")
        self.assertEqual(code, 0)  # cursor went off
        self.assertNotIn("api", self.off().get("claude", []))
        self.claude_rules.write_text(good)
        code, _, err = self.run_cli("disable", "api")
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(self.cli.master_off_map()["api"]), ["claude", "cursor"])
        self.run_cli("enable", "api")
        self.assertEqual(self.reach("claude"), {"api", "docs"})
        self.assertEqual(self.reach("cursor"), {"api"})

    def test_codex_holding_its_own_copy_too_loses_its_approvals(self):
        # Codex reaches docs through its entry and holds its own copy too.
        self.run_cli("enable", "docs", "--for=codex")
        servers = self.cli.get_tool_servers("codex")
        servers["docs"] = {"command": "node", "args": ["/srv/docs.js"]}
        self.cli.get_tool_saver("codex")(servers, self.paths["codex"])
        self.assertIn("call_read_tool", self.paths["codex"].read_text())
        code, _, err = self.run_cli("disable", "docs", "--for=codex")
        self.assertEqual(code, 0, err)
        self.assertNotIn("docs", self.servers("codex"))
        # It reaches nothing now: no approval may come back.
        self.assertNotIn("call_read_tool", self.paths["codex"].read_text())
        self.assertNotIn("list_services", self.paths["codex"].read_text())

    def test_a_failed_off_list_write_puts_back_the_entry_and_the_rules(self):
        own = {"command": "node", "args": ["/srv/api-mine.js"]}
        servers = self.cli.get_tool_servers("claude")
        servers["api"] = own
        self.cli.get_tool_saver("claude")(servers, self.paths["claude"])
        before_rules = self.rules()
        before_off = self.off()
        original = self.cli._mark_disabled

        def broken(harness, name, raw):
            raise OSError(28, "No space left on device")

        with patch.object(self.cli, "_mark_disabled", broken):
            code, out, err = self.run_cli("disable", "api", "--for=claude", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["data"], {"name": "api", "failed_in": ["claude"]})
        self.assertEqual(self.servers("claude")["api"], own)
        self.assertEqual(self.off(), before_off)
        self.assertEqual(sorted(self.rules()), sorted(before_rules))
        del original

    def test_a_gateway_that_does_not_filter_gets_no_wider_grant(self):
        # warp-gate rolled back to before its G22: the named entry is
        # inert there, so withholding svc must not allow call_read_tool.
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.run_cli("enable", "svc", "--for=claude")
        self.assertNotIn(READ_RULE, self.rules())
        self.features = []
        self.waits.clear()
        code, _, err = self.run_cli("disable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertNotIn(READ_RULE, self.rules())
        self.assertEqual(self.waits, [])
        # The next sync writes the plain entry, whose rules follow everything.
        self.sync("--gateway-only")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})
        self.assertNotIn(READ_RULE, self.rules())

    def test_enabling_a_copy_held_while_off_settles_the_rules_in_order(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.sync("--gateway-only")
        self.assertIn(READ_RULE, self.rules())  # claude reaches api and docs
        servers = self.cli.get_tool_servers("claude")
        servers["svc"] = {"url": "https://svc.example.com/mcp"}  # re-added by hand
        self.cli.get_tool_saver("claude")(servers, self.paths["claude"])
        seen = []
        original = self.cli._mark_enabled

        def mark_enabled(harness, name):
            seen.append(READ_RULE in self.rules())
            original(harness, name)

        with patch.object(self.cli, "_mark_enabled", mark_enabled):
            code, _, err = self.run_cli("enable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertEqual(seen, [False])
        self.assertNotIn(READ_RULE, self.rules())

    def test_a_read_only_rules_file_leaves_the_off_list(self):
        self.edit_hub(lambda d: d["gateway"]["services"].update(svc={"reads": "ask"}))
        self.sync("--gateway-only")
        before_off = self.off()
        self.claude_rules.chmod(stat.S_IRUSR)
        self.addCleanup(self.claude_rules.chmod, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(self.claude_rules, os.W_OK):
            # A runner with root's rights writes it all the same.
            self.skipTest("this runner can write a read-only file")
        code, out, err = self.run_cli("enable", "svc", "--for=claude")
        self.assertEqual(code, 1)
        self.assertIn(str(self.claude_rules), out + err)
        self.assertEqual(self.off(), before_off)

    def test_codex_keeps_its_approvals_in_line(self):
        # Codex held nothing, so it reaches nothing and is allowed nothing.
        self.assertEqual(self.reach("codex"), set())
        self.assertNotIn("call_read_tool", self.paths["codex"].read_text())
        code, _, err = self.run_cli("enable", "docs", "--for=codex")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("codex"), {"docs"})
        # Its approvals sit in the entry's own table; the URL stays.
        self.assertIn("call_read_tool", self.paths["codex"].read_text())
        self.assertEqual(self.servers("codex")["warp-gate"]["url"], f"{PLAIN}?for=codex")
        code, _, err = self.run_cli("disable", "docs", "--for=codex")
        self.assertEqual(code, 0, err)
        self.assertNotIn("call_read_tool", self.paths["codex"].read_text())

    def test_a_plain_entry_reaches_every_service_and_has_nothing_to_switch(self):
        self.features = []
        self.sync("--gateway-only")
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": PLAIN})
        self.assertEqual(self.reach("claude"), set(SHARED))
        code, _, err = self.run_cli("disable", "api", "--for=claude")
        self.assertEqual(code, 1)
        self.assertIn("not defined", err + _)
        self.assertEqual(self.given()["api"]["given_to"], ["claude", "cursor", "codex"])


class GivenToTest(AccessCase):
    def test_given_to_reads_entries_and_the_named_entry(self):
        self.write("claude-desktop", {"notes": {"command": "node", "args": ["/srv/notes.js"]}})
        self.go_single(claude=["api"], cursor=["docs"])
        rows = self.given()
        self.assertEqual(rows["api"]["given_to"], ["claude"])
        self.assertEqual(rows["api"]["harnesses"], [])
        self.assertEqual(sorted(rows["api"]["disabled_in"]), ["codex", "cursor"])
        self.assertEqual(rows["docs"]["given_to"], ["cursor"])
        self.assertEqual(rows["notes"]["given_to"], ["claude-desktop"])
        self.assertEqual(rows["warp-gate"]["given_to"], ["claude", "cursor", "codex"])
        for row in rows.values():
            self.assertNotIn("swe", row["given_to"])

    def test_a_server_added_to_the_hub_alone_is_neither_given_nor_off(self):
        self.go_single(claude=["api"])
        code, _, err = self.run_cli("add", "fresh", "--", "node", "/srv/fresh.js")
        self.assertEqual(code, 0, err)
        rows = self.given()
        self.assertEqual(rows["fresh"]["given_to"], [])
        self.assertEqual(rows["fresh"]["disabled_in"], [])
        self.assertEqual(rows["fresh"]["harnesses"], [])

    def test_a_shared_service_added_later_is_given_to_every_connected_harness(self):
        self.go_single(claude=["api"], cursor=["docs"])
        self.edit_hub(lambda d: d["mcpServers"].update(
            more={"command": "node", "args": ["/srv/more.js"], "shared": True}))
        self.assertEqual(self.given()["more"]["given_to"], ["claude", "cursor", "codex"])

    def test_an_entry_naming_another_harness_follows_that_harness_list(self):
        self.go_single(claude=["api"], cursor=["docs"])
        # A hand edit: claude's entry names cursor, so warp-gate serves it
        # what cursor is given.
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        rows = self.given()
        self.assertEqual(rows["docs"]["given_to"], ["claude", "cursor"])
        self.assertEqual(rows["api"]["given_to"], [])
        self.assertEqual(self.reach("claude"), {"docs"})

    def test_the_hub_is_never_given_a_server(self):
        code, out, err = self.run_cli("list", "swe", "--json")
        self.assertEqual(code, 0, err)
        for row in json.loads(out)["data"]["servers"]:
            self.assertEqual(row["given_to"], [], row["name"])

    def test_with_the_gateway_off_an_entry_reaches_nothing(self):
        self.go_single(claude=["api"])
        self.edit_hub(lambda d: d["gateway"].update(enabled=False))
        self.assertEqual(self.given()["api"]["given_to"], [])


class ListFixtureTest(AccessCase):
    """``swe-mcp-list-reach.json``: ``swe mcp list --json`` in ``single``
    mode with named entries, byte for byte, the shape with ``given_to``
    the Mac app's contract tests read. Write it again with
    ``SWE_REFRESH_FIXTURES=1 python3 -m unittest
    tests.test_mcp_gateway_access.ListFixtureTest``."""

    def test_list_with_given_to(self):
        fixtures = (pathlib.Path(__file__).resolve().parents[1] / "app" / "mac" / "Tests"
                    / "SWECoreTests" / "Fixtures")
        self.write("claude-desktop", {"notes": {"command": "node", "args": ["/srv/notes.js"]}})
        self.go_single(claude=["api"], cursor=["docs"])
        self.run_cli("disable", "docs", "--for=cursor")
        code, out, err = self.run_cli("list", "--json")
        self.assertEqual(code, 0, err)
        target = fixtures / "swe-mcp-list-reach.json"
        if os.environ.get("SWE_REFRESH_FIXTURES"):
            target.write_text(out)
        self.assertEqual(out, target.read_text(), "swe-mcp-list-reach.json is not what swe prints")


class NeighbourCommandsTest(AccessCase):
    """The commands that read or change the same state as sync, run in
    ``single`` mode with a gateway that filters, each followed by the sync
    it asks for. After each: every connected harness reaches a shared
    server if and only if it is not turned off for it, and reach changes
    only as the command says."""

    def setUp(self):
        super().setUp()
        self.go_single(claude=["api", "docs"], cursor=["api"])

    def assert_rule(self, label: str) -> None:
        off = self.off()
        services = {n for n, s in self.hub_data()["mcpServers"].items()
                    if gateway.is_shared(s)}
        for harness in ("claude", "cursor", "codex"):
            gate = self.servers(harness).get("warp-gate")
            if not is_single(gate):
                continue
            self.assertEqual(named_by(gate["url"]), harness, label)
            held = self.servers(harness)
            reached = {n for n in services if n in held} | {
                n for n in services if n not in off.get(harness, [])}
            self.assertEqual(reached, services - set(off.get(harness, [])),
                             f"{label}: {harness}")

    def test_connect_and_disconnect_keep_reach(self):
        before = self.reach("cursor")
        code, _, err = self.run_cli("gateway", "disconnect", "cursor")
        self.assertEqual(code, 0, err)
        self.assertNotIn("warp-gate", self.servers("cursor"))
        self.assertEqual(self.reach("cursor"), before)
        code, _, err = self.run_cli("gateway", "connect", "cursor")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("cursor"), before)
        self.assert_rule("connect")

    def test_connecting_a_harness_that_held_nothing_keeps_it_holding_nothing(self):
        self.run_cli("gateway", "disconnect", "codex")
        self.write("codex", {})
        code, _, err = self.run_cli("gateway", "connect", "codex")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.reach("codex"), set())
        self.assert_rule("connect, nothing held")

    def test_rename_and_remove_carry_the_off_list(self):
        code, _, err = self.run_cli("rename", "docs", "pages")
        self.assertEqual(code, 0, err)
        self.sync()
        self.assertIn("pages", self.off()["cursor"])
        self.assertIn("pages", self.reach("claude"))
        self.assertNotIn("pages", self.reach("cursor"))
        self.assert_rule("rename")
        code, _, err = self.run_cli("remove", "pages")
        self.assertEqual(code, 0, err)
        self.sync()
        self.assertFalse(any("pages" in names for names in self.off().values()))
        self.assert_rule("remove")

    def test_discover_prune_keeps_a_service_only_the_entry_reaches(self):
        code, _, err = self.run_cli("discover", "--apply", "--prune")
        self.assertEqual(code, 0, err)
        self.assertIn("svc", self.hub_data()["mcpServers"])
        self.assert_rule("discover --prune")

    def test_unshare_hands_each_harness_its_own_copy_of_what_it_reached(self):
        before = {h: self.reach(h) for h in ("claude", "cursor")}
        code, _, err = self.run_cli("gateway", "unshare", "api")
        self.assertEqual(code, 0, err)
        self.sync("--gateway-only", "--only=api")
        for harness in ("claude", "cursor"):
            self.assertEqual(self.reach(harness, set(SHARED)), before[harness], harness)
        self.assertEqual(self.servers("claude")["api"]["command"], "node")
        self.assertNotIn("api", self.servers("codex"))
        self.assert_rule("unshare")
        code, _, err = self.run_cli("gateway", "share", "api")
        self.assertEqual(code, 0, err)
        self.sync("--gateway-only", "--only=api")
        for harness in ("claude", "cursor"):
            self.assertEqual(self.reach(harness), before[harness], harness)
        self.assert_rule("share")

    def test_toggles_keep_the_rule(self):
        for argv in (("disable", "docs", "--for=claude"), ("enable", "svc", "--for=cursor"),
                     ("enable", "docs", "--for=claude"), ("disable", "api")):
            code, _, err = self.run_cli(*argv)
            self.assertEqual(code, 0, f"{argv}: {err}")
            self.assert_rule(" ".join(argv))
            self.sync()
            self.assert_rule(" ".join(argv) + ", then a sync")


class ShareReachTest(AccessCase):
    """``gateway share`` and ``unshare`` change how a server runs, never who
    is given it (G38: the two questions stay independent in every mode).
    Decided by the orchestrator for G39; the owner may reverse it.

    Every combination of the mode, what warp-gate says on ``/health``,
    what Claude holds of ``notes`` (an unshared hub server), its off list
    and whether Claude is disconnected. Each is shared, then unshared,
    each followed by the sync the command names. After each, every
    harness reaches ``notes`` exactly as before, and the share's preview
    (``--assume-shared``) names exactly what ``share`` turns off. Before
    G22 (or with no answer) an entry is plain and reaches every service
    whatever the off list says; there, reach is checked once a later sync
    with a warp-gate that filters has named the harness, and the marks
    must already say what the harness was given."""

    NOTES = {"command": "node", "args": ["/srv/notes.js"]}
    CHANGED = {"command": "node", "args": ["/srv/notes-mine.js"]}

    def notes_reach(self) -> dict:
        return {h: "notes" in self.reach(h, {"notes"})
                for h in ("claude", "cursor", "codex", "claude-desktop")}

    def test_share_and_unshare_leave_reach_as_it_was(self):
        import itertools

        broken = []
        runs = 0
        for mode, features, held, off, disconnected in itertools.product(
                ("per_server", "single"), (["harness"], None), ("none", "same", "changed"),
                (False, True), (False, True)):
            if off and held != "none":
                continue  # a server off for a harness is not in its file
            if disconnected and mode != "single":
                continue
            runs += 1
            case = f"mode={mode} features={features} held={held} off={off} out={disconnected}"
            self.features = features
            self.write_hub(mode="per_server", off={"claude": ["notes"]} if off else None)
            for path in self.paths.values():
                path.unlink(missing_ok=True)
            self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
            self.write("claude-desktop", {"notes": dict(self.NOTES)})
            if mode == "single":
                self.go_single()
            if disconnected:
                self.run_cli("gateway", "disconnect", "claude")
            if held != "none":
                servers = self.cli.get_tool_servers("claude")
                servers["notes"] = dict(self.NOTES if held == "same" else self.CHANGED)
                self.cli.get_tool_saver("claude")(servers, self.paths["claude"])
            before = self.notes_reach()
            preview = self.sync("--gateway-only", "--only=notes", "--dry-run",
                                "--assume-shared=notes")
            code, out, err = self.run_cli("gateway", "share", "notes", "--json")
            if code != 0:
                broken.append(f"share failed: {case}: {err}")
                continue
            shared = json.loads(out)["data"]
            said = {h: row["gateway_kept_off"] for h, row in preview.items()
                    if row["gateway_kept_off"]}
            if said != (shared.get("kept_off") or {}):
                broken.append(f"preview kept off {said}, share kept off "
                              f"{shared.get('kept_off')}: {case}")
            self.sync("--gateway-only", "--only=notes")
            if features is None:
                self.features = ["harness"]
                self.sync("--gateway-only")
            if self.notes_reach() != before:
                broken.append(f"share: {before} -> {self.notes_reach()}: {case}")
            self.run_cli("gateway", "unshare", "notes")
            self.sync("--gateway-only", "--only=notes")
            if self.notes_reach() != before:
                broken.append(f"unshare: {before} -> {self.notes_reach()}: {case}")
        self.assertEqual(runs, 24)
        self.assertEqual(broken, [])


class ShareWriteTest(AccessCase):
    def test_the_flag_and_its_marks_land_together_or_not_at_all(self):
        self.go_single(claude=["api"])
        before = self.hub.read_bytes()
        original = self.cli.save_json
        writes = []

        def second_fails(path, data):
            writes.append(path)
            if len(writes) > 1:
                raise OSError(28, "No space left on device")
            return original(path, data)

        # Any second write of the hub fails: the share must need only one.
        with patch.object(self.cli, "save_json", side_effect=second_fails):
            code, _, err = self.run_cli("gateway", "share", "notes")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(writes), 1)
        self.assertIs(self.hub_data()["mcpServers"]["notes"]["shared"], True)
        self.assertIn("notes", self.off()["claude"])
        self.hub.write_bytes(before)
        code, out, err = self.run_cli("gateway", "share", "notes", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["data"]["kept_off"],
                         {"claude": ["notes"], "cursor": ["notes"], "codex": ["notes"]})
        self.assertIs(self.hub_data()["mcpServers"]["notes"]["shared"], True)
        self.assertIn("notes", self.off()["claude"])


class ToggleRulesMatrixTest(AccessCase):
    """``enable`` and ``disable --for`` for each harness with a rule format,
    with and without an own changed copy of ``api`` beside its named
    entry (Codex keeps its approvals in the same file as its servers, so
    a write from a copy read before the rules changed would put them
    back). After every step and the sync that follows: the grants follow
    what the harness reaches, and every grant in its file is one the
    ledger records, so a later sync can take it out."""

    RULES = {"claude": ".claude/settings.json", "cursor": ".cursor/cli-config.json"}
    # Disabling docs then api takes the last service the harness reaches
    # away, so every grant has to go: the step that found a Codex file
    # written from a copy read before its approvals were taken out.
    STEPS = (("disable", "docs"), ("disable", "api"), ("enable", "svc"), ("enable", "api"),
             ("disable", "svc"), ("enable", "docs"), ("disable", "docs"))

    def granted(self, harness: str) -> set:
        """The warp-gate meta-tools the harness may run unasked."""
        if harness == "codex":
            text = self.paths["codex"].read_text() if self.paths["codex"].exists() else ""
            return {t for t in ("call_read_tool", "list_services") if t in text}
        path = self.home / self.RULES[harness]
        if not path.exists():
            return set()
        allow = (json.loads(path.read_text()).get("permissions") or {}).get("allow") or []
        out = set()
        for tool in ("call_read_tool", "list_services"):
            if f"mcp__warp-gate__{tool}" in allow or f"Mcp(warp-gate:{tool})" in allow:
                out.add(tool)
        return out

    def recorded(self, harness: str) -> set:
        from swe.mcp import permissions

        rules = permissions.load_ledger().get(harness, [])
        return {t for t in ("call_read_tool", "list_services")
                if any("warp-gate" in r and t in r for r in rules)}

    def test_grants_follow_reach_and_the_ledger_holds_them(self):
        import itertools

        broken = []
        for harness, own in itertools.product(("claude", "cursor", "codex"), (False, True)):
            self.write_hub(mode="per_server", services={"svc": {"reads": "ask"}})
            for path in self.paths.values():
                path.unlink(missing_ok=True)
            self.go_single(**{harness: ["api", "docs"]})
            if own:
                servers = self.cli.get_tool_servers(harness)
                servers["api"] = {"command": "node", "args": ["/srv/api.js", "--mine"]}
                self.cli.get_tool_saver(harness)(servers, self.paths[harness])
                self.sync()
            for verb, name in self.STEPS:
                code, _, err = self.run_cli(verb, name, f"--for={harness}")
                for when in ("after the command", "after a sync"):
                    if when == "after a sync":
                        self.sync()
                    label = f"{harness} own={own} {verb} {name}, {when}"
                    if code != 0:
                        broken.append(f"exit {code}: {label}: {err}")
                        break
                    off = set(self.off().get(harness, []))
                    reached = set(SHARED) - off
                    want = set()
                    if reached & {"api", "docs"}:
                        want.add("list_services")
                        if "svc" not in reached:
                            want.add("call_read_tool")
                    got = self.granted(harness)
                    if got != want:
                        broken.append(f"granted {sorted(got)}, reach {sorted(reached)}: {label}")
                    if got - self.recorded(harness):
                        broken.append(f"granted {sorted(got)} but the ledger holds "
                                      f"{sorted(self.recorded(harness))}: {label}")
        self.assertEqual(broken[:6], [])


class ConfirmedGrantMatrixTest(AccessCase):
    """Invariant (G39): a rule that is right only because warp-gate
    withholds a service from the harness is written in a run only if that
    run asked warp-gate and it confirmed: it filters by harness, it is the
    one at the port the harness's entry goes to, and it has read the off
    lists (``wait_for_reload``, asked in that run). A rule an earlier run
    held back is asked about again. Here: svc's reads are ``ask``, so
    ``call_read_tool`` is allowed only while svc is withheld.

    Rows: harness (rules file apart, or in the harness file for Codex) x
    how the grant comes (the mode change's own run, a later run after one
    that was not confirmed, full or narrowed, a ``disable``) x what
    warp-gate answers (confirms; does not confirm the reload; does not
    filter; the entry is on a port it no longer listens on). After each
    row a full sync against a warp-gate that confirms writes the grant."""

    granted = ToggleRulesMatrixTest.granted
    RULES = ToggleRulesMatrixTest.RULES
    ANSWERS = ("confirms", "unconfirmed", "no filter", "old port")
    WAYS = ("mode change", "retry", "narrowed retry", "disable")

    def answer(self, answer: str) -> None:
        self.features = [] if answer == "no filter" else ["harness"]
        self.reload_answers = answer != "unconfirmed"
        if answer == "old port":
            self.edit_hub(lambda d: d["gateway"].update(port=PORT + 1))

    def test_a_grant_that_relies_on_withholding_waits_for_a_confirmation_in_its_own_run(self):
        import itertools

        broken = []
        for harness, way, answer in itertools.product(("claude", "cursor", "codex"),
                                                      self.WAYS, self.ANSWERS):
            label = f"{harness} {way} {answer}"
            self.write_hub(mode="per_server", services={"svc": {"reads": "ask"}})
            for path in [*self.paths.values(), *(self.home / r for r in self.RULES.values())]:
                path.unlink(missing_ok=True)
            self.features, self.reload_answers = ["harness"], True
            if way == "mode change":
                for h in (harness,):
                    self.write(h, {n: {"url": f"http://127.0.0.1:{PORT}/mcp/{n}"}
                                   for n in ("api", "docs")})
                self.answer(answer)
                self.edit_hub(lambda d: d["gateway"].update(mode="single"))
                self.waits.clear()
                self.sync("--gateway-only")
            elif way in ("retry", "narrowed retry"):
                self.reload_answers = False
                self.go_single(**{harness: ["api", "docs"]})
                if self.granted(harness) - {"list_services"}:
                    broken.append(f"granted before any confirmation: {label}")
                    continue
                self.answer(answer)
                self.waits.clear()
                self.sync(*(("--only=api",) if way == "narrowed retry" else ("--gateway-only",)))
            else:
                self.go_single(**{harness: ["api", "docs", "svc"]})
                self.answer(answer)
                self.waits.clear()
                code, _, err = self.run_cli("disable", "svc", f"--for={harness}")
                if code != 0:
                    broken.append(f"exit {code}: {label}: {err}")
                    continue
            got = "call_read_tool" in self.granted(harness)
            # The mode change writes its entry at the port it finds, and a
            # full retry moves the entry there: only a run that leaves the
            # entry where it was meets the old port.
            moved = answer == "old port" and way in ("mode change", "retry")
            # A gateway that does not filter gets the plain entry back from
            # a run that settles it, and nothing is withheld from that.
            want = answer == "confirms" or moved
            if got != want:
                broken.append(f"call_read_tool {'granted' if got else 'held back'}: {label}")
            if got and not self.waits:
                broken.append(f"granted with no wait in its run: {label}")
            # Once warp-gate confirms, the next sync catches up, if the
            # harness still has svc withheld.
            self.features, self.reload_answers = ["harness"], True
            self.waits.clear()
            self.sync()
            withheld = "svc" in self.off().get(harness, []) and named_by(
                self.servers(harness).get("warp-gate", {}).get("url")) == harness
            if withheld and "call_read_tool" not in self.granted(harness):
                broken.append(f"the confirmed sync after did not catch up: {label}")
        self.assertEqual(broken[:8], [])


class HeldGrantTest(AccessCase):
    """The same invariant for rules already held: after a sync, a harness
    holds a rule that is right only because warp-gate withholds a service
    only if that sync saw warp-gate say it filters, at the port its entry
    goes to. And a rules file whose first read failed gets none added."""

    granted = ToggleRulesMatrixTest.granted
    RULES = ToggleRulesMatrixTest.RULES

    def confirmed_grant(self, harness: str) -> None:
        self.write_hub(mode="per_server", services={"svc": {"reads": "ask"}})
        for path in [*self.paths.values(), *(self.home / r for r in self.RULES.values())]:
            path.unlink(missing_ok=True)
        self.features, self.reload_answers = ["harness"], True
        self.go_single(**{harness: ["api", "docs"]})
        self.assertIn("call_read_tool", self.granted(harness))

    def test_a_held_grant_goes_once_warp_gate_stops_filtering(self):
        import itertools

        broken = []
        for harness, answer in itertools.product(("claude", "cursor", "codex"),
                                                 ("confirms", "no filter", "down", "old port")):
            label = f"{harness} {answer}"
            self.confirmed_grant(harness)
            self.features = {"no filter": [], "down": None}.get(answer, ["harness"])
            if answer == "old port":
                self.edit_hub(lambda d: d["gateway"].update(port=PORT + 1))
            self.waits.clear()
            # Narrowed: the entry stays as it is, named, at its port.
            self.sync("--only=api")
            got = "call_read_tool" in self.granted(harness)
            if got != (answer == "confirms"):
                broken.append(f"call_read_tool {'kept' if got else 'gone'}: {label}")
            if answer == "confirms" and self.waits:
                broken.append(f"a held grant waited for a reload: {label}")
        self.assertEqual(broken, [])

    def test_a_rules_file_whose_first_read_failed_gets_no_such_grant(self):
        from swe.mcp import permissions

        self.write_hub(mode="per_server", services={"svc": {"reads": "ask"}})
        self.reload_answers = False
        self.go_single(claude=["api", "docs"])
        self.assertNotIn(READ_RULE, self.rules())
        self.reload_answers = True
        held = permissions.SettingsAllowList.held
        calls = []

        def flaky(fmt, path, servers):
            calls.append(path)
            if len(calls) == 1:
                raise permissions.Unwritable(f"{path} is busy")
            return held(fmt, path, servers)

        with patch.object(permissions.SettingsAllowList, "held", flaky):
            self.cli._sync(["swe", "claude", "--no-interactive", "--no-adopt",
                            "--gateway-only"], None)
        self.assertNotIn(READ_RULE, self.rules())

    def test_a_grant_the_new_entry_does_not_justify_keeps_the_old_entry(self):
        # claude's entry names cursor, whose list has svc off: it reaches
        # api and docs, and call_read_tool is allowed. A sync that would
        # name claude (svc reached) must take that grant out first; with
        # the rules file read-only it cannot, so the entry stays.
        self.write_hub(mode="single", services={"svc": {"reads": "ask"}},
                       off={"cursor": ["svc"], "claude": []})
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        self.sync("--only=api")
        self.assertIn(READ_RULE, self.rules())
        self.claude_rules.chmod(stat.S_IRUSR)
        self.addCleanup(self.claude_rules.chmod, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(self.claude_rules, os.W_OK):
            self.skipTest("this runner can write a read-only file")
        before_off = self.off()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli.cmd_sync(["swe", "claude", "--no-interactive", "--no-adopt"])
        # The rule sync owes cannot come out: the run is not done (G36).
        self.assertEqual(code, 1, out.getvalue())
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": f"{PLAIN}?for=cursor"})
        self.assertIn(READ_RULE, self.rules())
        self.assertEqual(self.off(), before_off)
        self.assertIn("warp-gate entry left as it was", out.getvalue())

    def test_going_back_to_per_server_hands_back_only_what_the_entry_reached(self):
        # claude's entry names cursor, whose list has docs off: it never
        # reached docs, so the way back gives it none.
        self.write_hub(mode="single", off={"cursor": ["docs"]})
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        before = self.reach("claude")
        self.assertEqual(before, {"api", "svc"})
        self.edit_hub(lambda d: d["gateway"].update(mode="per_server"))
        self.sync("--gateway-only")
        self.assertEqual(sorted(self.servers("claude")), ["api", "svc"])
        self.assertEqual(self.reach("claude"), before)

class MarksStandWithTheirFileTest(AccessCase):
    """Invariant (G39): after a sync, a target holds the marks the run
    made for it exactly when its harness file was written with the entry
    they keep reach for. A run that fails part way takes back the marks of
    every target not written, and leaves those of every target written,
    whatever fails after its save (its allow rules, the ledger, the
    report). Rows: the target that fails (first, second, third) x where
    (its save; after its save), and a run stopped while warp-gate reads
    the marks, before any file."""

    ORDER = ("claude", "cursor", "codex")

    def test_marks_stand_exactly_for_the_files_written(self):
        import itertools

        broken = []
        saver = self.cli.get_tool_saver
        parts = self.cli._permission_parts
        rows = [*itertools.product(range(3), ("at its save", "after its save")),
                (None, "during the reload wait")]
        for failing, where in rows:
            label = (f"{self.ORDER[failing]} fails {where}" if failing is not None
                     else f"stopped {where}")
            self.write_hub(mode="per_server")
            for path in self.paths.values():
                path.unlink(missing_ok=True)
            for h in self.ORDER:
                self.write(h, {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
            self.edit_hub(lambda d: d["gateway"].update(mode="single"))
            armed = []

            def wrapped(target, failing=failing, where=where, armed=armed):
                real = saver(target)
                if real is None or failing is None or target != self.ORDER[failing]:
                    return real

                def save(servers, path):
                    if where == "at its save":
                        raise OSError(28, "No space left on device")
                    real(servers, path)
                    armed.append(target)
                return save

            def report(*a, armed=armed, **k):
                if armed:
                    raise OSError(5, "Input/output error")
                return parts(*a, **k)

            stop = (KeyboardInterrupt() if failing is None else None)
            with patch.object(self.cli, "get_tool_saver", side_effect=wrapped), \
                    patch.object(self.cli, "_permission_parts", side_effect=report), \
                    patch.object(gateway, "wait_for_reload",
                                 side_effect=stop or (lambda *a, **k: True)), \
                    redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                try:
                    self.cli._sync(["swe", "--all", "--no-interactive", "--no-adopt",
                                    "--gateway-only"], None)
                except (OSError, KeyboardInterrupt):
                    pass
                else:
                    broken.append(f"no failure: {label}")
                    continue
            for i, h in enumerate(self.ORDER):
                written = failing is not None and (
                    i < failing or (i == failing and where == "after its save"))
                holds = is_single(self.servers(h).get("warp-gate"))
                marks = sorted(self.off().get(h, []))
                if holds != written:
                    broken.append(f"{h} {'holds' if holds else 'lacks'} the entry: {label}")
                if marks != (["docs", "svc"] if written else []):
                    broken.append(f"{h} marks {marks}: {label}")
        self.assertEqual(broken[:8], [])


class FailedDisableTest(AccessCase):
    """Invariant (G39): a ``disable --for`` that fails for a harness
    leaves that harness as it was: the hub's mark and kept copy, the
    harness file and its allow rules. Rows: what the harness holds for
    ``api`` (its own copy with no warp-gate entry; the named entry alone;
    the named entry and a copy re-added while ``api`` is off) x the mark
    was there already or not x a harness with a rules format or none x
    what fails (the hub write, the harness file, the rules file, the
    ledger, keeping a copy of the harness's own entry). And the other side:
    a harness the command reports in ``disabled_in`` reaches ``api`` by no
    road (no entry of its own, on its off list)."""

    def test_a_failed_disable_leaves_the_harness_as_it_was(self):
        import itertools
        from swe.mcp import permissions

        own = {"command": "node", "args": ["/srv/api.js", "--mine"]}
        kept_before = {"command": "node", "args": ["/srv/api-old.js"]}
        broken = []
        rows = itertools.product(("copy only", "entry only", "entry and copy"),
                                 (False, True), (True, False),
                                 ("hub", "harness file", "rules file", "ledger", "backup"))
        for shape, marked, has_format, fails in rows:
            if shape == "entry only" and marked:
                continue  # off already: nothing to switch, nothing to fail
            label = f"{shape} marked={marked} format={has_format} {fails} fails"
            self.write_hub(mode="per_server")
            for path in [*self.paths.values(), self.claude_rules]:
                path.unlink(missing_ok=True)
            if shape == "copy only":
                self.write("claude", {"api": own})
            else:
                self.go_single(claude=["api", "docs"])
                if shape == "entry and copy":
                    servers = self.cli.get_tool_servers("claude")
                    servers["api"] = own
                    self.cli.get_tool_saver("claude")(servers, self.paths["claude"])
            if marked:
                def mark(d):
                    state = d.setdefault("swe", {})
                    state.setdefault("disabled", {}).setdefault("claude", []).append("api")
                    state.setdefault("disabled_defs", {}).setdefault("claude", {})[
                        "api"] = kept_before
                self.edit_hub(mark)
            state = self.hub_data().get("swe") or {}
            before = ({h: sorted(v) for h, v in (state.get("disabled") or {}).items()},
                      state.get("disabled_defs") or {},
                      self.paths["claude"].read_bytes(),
                      self.claude_rules.read_bytes() if self.claude_rules.exists() else None)
            saver = self.cli.get_tool_saver
            fmt_for = permissions.format_for
            apply = permissions.SettingsAllowList.apply

            def no_save(target):
                if target != "claude":
                    return saver(target)

                def boom(servers, path):
                    raise OSError(28, "No space left on device")
                return boom

            def broken_apply(fmt, path, servers, add, remove, ours):
                if add or remove:
                    raise OSError(28, "No space left on device")
                return apply(fmt, path, servers, add, remove, ours)

            def no_hub(state):
                raise OSError(30, "Read-only file system")

            patches = [patch.object(permissions, "format_for",
                                    side_effect=lambda h: fmt_for(h) if has_format else None)]
            if fails == "hub":
                patches.append(patch.object(self.cli, "_save_swe_state", side_effect=no_hub))
            elif fails == "harness file":
                patches.append(patch.object(self.cli, "get_tool_saver", side_effect=no_save))
            elif fails == "ledger":
                patches.append(patch.object(permissions, "save_ledger",
                                            side_effect=OSError(28, "No space left on device")))
            elif fails == "backup":
                patches.append(patch.object(self.cli, "_shielded_copy", return_value=None))
            else:
                patches.append(patch.object(permissions.SettingsAllowList, "apply",
                                            broken_apply))
            try:
                for p in patches:
                    p.start()
                code, out, err = self.run_cli("disable", "api", "--for=claude", "--json")
            except Exception as exc:  # noqa: BLE001
                broken.append(f"raised {exc!r}: {label}")
                continue
            finally:
                for p in reversed(patches):
                    p.stop()
            data = json.loads(out)["data"] if out.strip() else {}
            state = self.hub_data().get("swe") or {}
            after = ({h: sorted(v) for h, v in (state.get("disabled") or {}).items()},
                     state.get("disabled_defs") or {},
                     self.paths["claude"].read_bytes(),
                     self.claude_rules.read_bytes() if self.claude_rules.exists() else None)
            if "claude" in (data.get("disabled_in") or []):
                # Nothing it wrote failed (no rule to change, say): then the
                # harness reaches api by no road.
                if "api" in self.servers("claude") or "api" not in self.off().get("claude", []):
                    broken.append(f"reported off, still reached: {label}")
                continue
            if code == 0:
                broken.append(f"exit 0 without turning it off: {label}")
            for what, b, a in zip(("marks", "kept copies", "harness file", "rules"),
                                  before, after):
                if a != b:
                    broken.append(f"{what} changed: {label}")
        self.assertEqual(broken[:8], [])



class FailedToggleRulesTest(AccessCase):
    """Invariant (G39): a toggle that fails for a connected harness leaves
    its allow rules, the ledger, its file and its off list exactly as they
    were, the rules it took out in its first step included; nothing is
    worked out again on the way back (that could add a grant the toggle
    was never confirmed for). Rows: harness (rules apart; in the harness
    file for Codex) x verb (``disable svc`` adds ``call_read_tool``,
    ``enable svc`` takes it out first) x what fails (the rules write, the
    ledger, the hub)."""

    granted = ToggleRulesMatrixTest.granted
    RULES = ToggleRulesMatrixTest.RULES

    def test_a_failed_toggle_puts_every_file_back(self):
        import itertools
        from swe.mcp import permissions

        broken = []
        rows = itertools.product(("claude", "cursor", "codex"), ("disable", "enable"),
                                 ("rules write", "ledger", "hub"))
        for harness, verb, fails in rows:
            label = f"{harness} {verb} svc, {fails} fails"
            self.write_hub(mode="per_server", services={"svc": {"reads": "ask"}})
            for path in [*self.paths.values(), *(self.home / r for r in
                                                 ToggleRulesMatrixTest.RULES.values())]:
                path.unlink(missing_ok=True)
            self.go_single(**{harness: ["api", "docs", "svc"]})
            if verb == "enable":
                self.run_cli("disable", "svc", f"--for={harness}")
            files = [self.paths[harness], self.hub,
                     *(self.home / r for r in ToggleRulesMatrixTest.RULES.values()),
                     permissions.ledger_path()]

            def snap():
                state = self.hub_data().get("swe") or {}
                return ({f: f.read_bytes() for f in files[2:] if f.exists()},
                        self.paths[harness].read_bytes(),
                        sorted((state.get("disabled") or {}).get(harness, [])),
                        self.granted(harness))
            before = snap()
            fmt = type(permissions.format_for(harness))
            apply = fmt.apply
            orig_save_ledger = permissions.save_ledger
            orig_save_state = self.cli._save_swe_state
            fired = False

            def broken_apply(fmt_, path, servers, add, remove, ours, apply=apply):
                nonlocal fired
                if add or remove:
                    fired = True
                    raise OSError(28, "No space left on device")
                return apply(fmt_, path, servers, add, remove, ours)

            def broken_ledger(*args, **kwargs):
                nonlocal fired
                fired = True
                raise OSError(28, "No space left on device")

            def broken_state(*args, **kwargs):
                nonlocal fired
                fired = True
                raise OSError(30, "Read-only file system")

            if fails == "rules write":
                failing = patch.object(fmt, "apply", broken_apply)
            elif fails == "ledger":
                failing = patch.object(permissions, "save_ledger", side_effect=broken_ledger)
            else:
                failing = patch.object(self.cli, "_save_swe_state", side_effect=broken_state)
            try:
                with failing:
                    code, out, err = self.run_cli(verb, "svc", f"--for={harness}", "--json")
            except Exception as exc:  # noqa: BLE001
                broken.append(f"raised {exc!r}: {label}")
                continue
            data = json.loads(out)["data"] if out.strip() else {}
            if not fired:
                if code != 0 or data.get("failed_in"):
                    broken.append(f"failed without injected write ({code}, {data}): {label}")
                continue
            if code != 1 or data.get("failed_in") != [harness]:
                broken.append(f"injected failure missing from failed_in ({code}, {data}): {label}")
                continue
            after = snap()
            for what, b, a in zip(("rules and ledger", "harness file", "off list", "grants"),
                                  before, after):
                if a != b:
                    broken.append(f"{what} changed: {label}")
        self.assertEqual(broken[:8], [])

class HealthProbeTest(unittest.TestCase):
    """``gateway.health_features`` against a real loopback server."""

    def serve(self, body: bytes | None, length: int | None = None):
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                if body is None or self.path != "/health":
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                if length is not None:
                    self.send_header("Content-Length", str(length))
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                self.close_connection = True

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_what_health_says(self):
        cases = {b'{"ok": true, "version": "0.1.0", "features": ["harness", "per_session"]}':
                 ["harness", "per_session"],
                 b'{"ok": true, "version": "0.1.0"}': [],
                 b'{"ok": true, "features": "harness"}': [],
                 b"not json": None,
                 b"[1, 2]": None}
        for body, want in cases.items():
            with self.subTest(body=body):
                self.assertEqual(gateway.health_features(self.serve(body)), want)

    def test_the_loopback_probes_take_no_proxy_and_no_redirect(self):
        hits = []

        class Elsewhere(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                hits.append(self.headers.get("Authorization"))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"features": ["harness"]}')

            def log_message(self, *args):
                pass

        other = ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        target = f"http://127.0.0.1:{other.server_address[1]}/status"

        class Redirect(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                self.send_response(302)
                self.send_header("Location", target)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        # A proxy that answers nothing: the probes must not go through it.
        with patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:9", "HTTP_PROXY":
                                     "http://127.0.0.1:9", "no_proxy": "", "NO_PROXY": ""}), \
                patch.object(gateway, "RELOAD_WAIT_S", 0):
            self.assertIsNone(gateway.health_features(port))
            # A redirect is no confirmation that the gateway re-read its list.
            self.assertFalse(gateway.wait_for_reload(port, "sk-test-" + "y" * 40))
            # The listener that answers /status itself confirms it.
            self.assertTrue(gateway.wait_for_reload(other.server_address[1]))
        self.assertEqual(hits, [None])

    def test_a_body_cut_short_answers_nothing(self):
        port = self.serve(b'{"ok": true}', length=40)
        self.assertIsNone(gateway.health_features(port))

    def test_nothing_answering(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.assertEqual(gateway.health_features(port), None)
        self.assertEqual(gateway.filters_by_harness(None), None)
        self.assertEqual(gateway.filters_by_harness([]), False)
        self.assertEqual(gateway.filters_by_harness(["harness"]), True)


class EntryHelpersTest(unittest.TestCase):
    def test_the_named_entry(self):
        self.assertEqual(gateway.single_url(8478, "claude"), "http://127.0.0.1:8478/mcp?for=claude")
        self.assertEqual(gateway.single_url(8478), "http://127.0.0.1:8478/mcp")
        entry = gateway.single_entry(8478, harness="qwen-code")
        self.assertTrue(gateway.is_single_entry(entry))
        self.assertEqual(gateway.entry_harness(entry), "qwen-code")
        self.assertIsNone(gateway.entry_harness(gateway.single_entry(8478)))
        # A for that is empty, doubled or of a shape warp-gate refuses names
        # nobody: still swe's entry, which sync writes again.
        for url in ("http://127.0.0.1:1/mcp?for=", "http://127.0.0.1:1/mcp?for=a&for=b",
                    "http://127.0.0.1:1/mcp?for=-x"):
            with self.subTest(url=url):
                self.assertTrue(gateway.is_single_entry({"url": url}))
                self.assertIsNone(gateway.entry_harness({"url": url}))
        # Any other query is the harness's own server under the name.
        for url in ("http://127.0.0.1:1/mcp?workspace=docs",
                    "http://127.0.0.1:1/mcp?for=claude&workspace=docs"):
            with self.subTest(url=url):
                self.assertFalse(gateway.is_single_entry({"url": url}))
                self.assertIsNone(gateway.entry_harness({"url": url}))
        # A harness name warp-gate would refuse gets the plain entry.
        self.assertEqual(gateway.single_url(1, "bad name"), "http://127.0.0.1:1/mcp")
        # A per-server URL with the query is still that server's entry.
        self.assertFalse(gateway.is_single_entry({"url": "http://127.0.0.1:1/mcp/api?for=c"}))


class RoundSixRegressionTest(AccessCase):
    """Regressions for PR #2060 round-six findings."""

    def test_mixed_warp_gate_keeps_harness_owned_row_in_both_orders(self):
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=claude"}})
        self.write("cursor", {"warp-gate": {"command": "node", "args": ["/srv/my-gate.js"]}})
        row_forward = self.given()["warp-gate"]
        self.assertEqual(row_forward["transport"], "stdio")
        self.assertEqual(row_forward["command"], "node")
        self.assertFalse(gateway.is_single_entry({"url": row_forward.get("url"),
                                                   "command": row_forward.get("command")}))
        reversed_map = dict(reversed(list(self.cli.MCP_CONFIG_MAP.items())))
        with patch.object(self.cli, "MCP_CONFIG_MAP", reversed_map):
            row_reversed = self.given()["warp-gate"]
        self.assertEqual(row_reversed["transport"], "stdio")
        self.assertEqual(row_reversed["command"], "node")

    def test_refused_selector_replacement_keeps_direct_entries(self):
        self.write_hub(mode="single", services={"svc": {"reads": "ask"}},
                       off={"cursor": ["svc"], "claude": []})
        self.write("claude", {
            "warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"},
            "svc": {"type": "http", "url": f"http://127.0.0.1:{PORT}/mcp/svc"},
        })
        self.sync("--only=api")
        self.assertIn(READ_RULE, self.rules())
        self.claude_rules.chmod(stat.S_IRUSR)
        self.addCleanup(self.claude_rules.chmod, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(self.claude_rules, os.W_OK):
            self.skipTest("this runner can write a read-only file")
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli.cmd_sync(["swe", "claude", "--no-interactive", "--no-adopt"])
        self.assertEqual(code, 1, out.getvalue())
        self.assertEqual(self.servers("claude")["warp-gate"], {"url": f"{PLAIN}?for=cursor"})
        self.assertEqual(self.servers("claude")["svc"],
                         {"url": f"http://127.0.0.1:{PORT}/mcp/svc"})
        self.assertIn("warp-gate entry left as it was", out.getvalue())

    def test_failed_sync_keeps_concurrent_and_depended_on_marks(self):
        # 1. Mark already written by a concurrent sync is never removed on save failure.
        self.write_hub(mode="single", services={"svc": {"reads": "ask"}})
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})
        orig_mark = self.cli._mark_many
        orig_saver = self.cli.get_tool_saver

        def mark_with_concurrent_svc(names, off):
            if off and "claude" in names:
                self.edit_hub(lambda d: d.setdefault("swe", {}).setdefault(
                    "disabled", {}).setdefault("claude", []).append("svc"))
            return orig_mark(names, off)

        def fail_claude_save(target):
            if target != "claude":
                return orig_saver(target)

            def boom(servers, path):
                raise OSError(28, "No space left on device")
            return boom

        with patch.object(self.cli, "_mark_many", side_effect=mark_with_concurrent_svc), \
                patch.object(self.cli, "get_tool_saver", side_effect=fail_claude_save), \
                self.assertRaises(OSError):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.cli._sync(["swe", "claude", "--no-interactive", "--no-adopt"], None)
        self.assertEqual(self.off().get("claude"), ["svc"])

        # 2. If another sync installed a named warp-gate entry before failure cleanup,
        # _unmark_unused leaves that harness's off marks intact.
        self.write_hub(mode="single")
        self.write("claude", {"api": {"url": f"http://127.0.0.1:{PORT}/mcp/api"}})

        def install_entry_then_fail(target):
            if target != "claude":
                return orig_saver(target)

            def boom(servers, path):
                self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=claude"}})
                raise OSError(28, "No space left on device")
            return boom

        with patch.object(self.cli, "get_tool_saver", side_effect=install_entry_then_fail), \
                self.assertRaises(OSError):
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.cli._sync(["swe", "claude", "--no-interactive", "--no-adopt"], None)
        self.assertEqual(self.off().get("claude"), ["docs", "svc"])

    def test_toggle_reads_policy_inside_ledger_lock(self):
        from swe.mcp import permissions

        self.write_hub(mode="per_server", services={"svc": {"reads": "ask"}})
        self.go_single(claude=["api", "docs", "svc"])
        self.assertNotIn(READ_RULE, self.rules())
        orig_locked = permissions.locked_ledger

        def update_before_lock(*args, **kwargs):
            self.edit_hub(lambda d: d["gateway"]["services"].update(api={"reads": "ask"}))
            return orig_locked(*args, **kwargs)

        with patch.object(permissions, "locked_ledger", side_effect=update_before_lock):
            code, out, err = self.run_cli("disable", "svc", "--for=claude")
        self.assertEqual(code, 0, err)
        self.assertIn("svc", self.off().get("claude", []))
        self.assertNotIn(READ_RULE, self.rules())

    def test_interrupt_during_reload_wait_rolls_back_toggle(self):
        from swe.mcp import permissions

        self.write_hub(mode="per_server", services={"svc": {"reads": "ask"}})
        self.go_single(claude=["api", "docs", "svc"])
        off_before = self.off()
        cfg_before = self.paths["claude"].read_bytes()
        rules_before = self.claude_rules.read_bytes() if self.claude_rules.exists() else None
        ledger_before = permissions.read_ledger()

        with patch.object(gateway, "wait_for_reload", create=True, side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    self.cli.main(["disable", "svc", "--for=claude"])

        self.assertEqual(self.off(), off_before)
        self.assertEqual(self.paths["claude"].read_bytes(), cfg_before)
        rules_after = self.claude_rules.read_bytes() if self.claude_rules.exists() else None
        self.assertEqual(rules_after, rules_before)
        self.assertEqual(permissions.read_ledger(), ledger_before)

    def test_enable_cross_harness_withheld_restores_copy_and_already_on_failure_stays_on(self):
        # 1. Claude's entry names Cursor and Cursor withholds docs: enable docs --for=claude
        # restores Claude's kept copy instead of dropping the mark without reach.
        self.write_hub(mode="single", off={"cursor": ["docs"], "claude": ["docs"]})
        self.edit_hub(lambda d: d.setdefault("swe", {}).setdefault(
            "disabled_defs", {}).setdefault("claude", {}).update(
            docs={"command": "node", "args": ["/srv/docs.js"]}))
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        code, out, err = self.run_cli("enable", "docs", "--for=claude", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.servers("claude")["docs"],
                         {"command": "node", "args": ["/srv/docs.js"]})
        self.assertEqual(self.off().get("claude", []), [])
        self.assertEqual(self.off().get("cursor", []), ["docs"])

        # 2. Failed raw restore rolls back the config entry and preserves kept_copy.
        self.write_hub(mode="single", off={"cursor": ["docs"], "claude": ["docs"]})
        kept_raw = {"command": "node", "args": ["/srv/docs.js"]}
        self.edit_hub(lambda d: d.setdefault("swe", {}).setdefault(
            "disabled_defs", {}).setdefault("claude", {}).update(docs=kept_raw))
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=cursor"}})
        with patch.object(self.cli, "_save_swe_state",
                          side_effect=OSError(30, "Read-only file system")):
            code, out, err = self.run_cli("enable", "docs", "--for=claude", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["data"].get("failed_in"), ["claude"])
        self.assertNotIn("docs", self.servers("claude"))
        self.assertEqual(self.off().get("claude"), ["docs"])
        self.assertEqual(
            (self.hub_data().get("swe") or {}).get("disabled_defs", {}).get("claude", {}).get("docs"),
            kept_raw,
        )

        # 3. Failed enable for an already-on harness preserves its enabled state.
        from swe.mcp import permissions

        self.write_hub(mode="single", services={"svc": {"reads": "ask"}},
                       off={"cursor": ["svc"]})
        self.write("claude", {"warp-gate": {"type": "http", "url": f"{PLAIN}?for=claude"}})
        self.claude_rules.parent.mkdir(parents=True, exist_ok=True)
        self.claude_rules.write_text(json.dumps({"permissions": {"allow": [READ_RULE]}}) + "\n")
        permissions.save_ledger({"claude": [READ_RULE]})
        self.claude_rules.chmod(stat.S_IRUSR)
        self.addCleanup(self.claude_rules.chmod, stat.S_IRUSR | stat.S_IWUSR)
        if os.access(self.claude_rules, os.W_OK):
            self.skipTest("this runner can write a read-only file")

        code, out, err = self.run_cli("enable", "svc", "--for=claude", "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)["data"]
        self.assertEqual(data.get("failed_in"), ["claude"])
        self.assertNotIn("svc", self.off().get("claude", []))


if __name__ == "__main__":
    unittest.main()

"""Hub sync with the gateway's access token (``gateway.token``, G33).

With ``gateway.token: true`` warp-gate refuses a request that does not
send ``Authorization: Bearer <token>``. A hub sync reads the token from
warp-gate's token file (``$WARP_GATE_HOME/token``, else
``~/.warp-gate/token``) and writes the header into the ``warp-gate``
entry and every ``/mcp/<name>`` entry. The token is a secret: no test
here may see it in what swe prints or reports.

Every token file sits under a temp home. No test runs a real
``warp-gate``: the PATH holds the system folders only.
"""

import io
import itertools
import json
import os
import pathlib
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from swe.mcp import gateway
from swe.mcp.formats import get_format_handler
from tests.test_mcp_gateway_single import (
    GATE, HARNESSES, PORT, SYSTEM_PATH, SingleModeCase, _one_harness)

# Low-entropy stand-ins, long enough for warp-gate's 32-character floor.
TOKEN = "tok-" + "a" * 40
ROTATED = "tok-" + "b" * 40
HEADER = {"Authorization": f"Bearer {TOKEN}"}


def canonical(harness: str, entry: dict) -> dict:
    fmt = "codex" if harness == "codex" else HARNESSES[harness][2]
    return get_format_handler(fmt).parse(entry)


class TokenHelpersTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = pathlib.Path(self.tmp.name)

    def token_file(self, body: bytes) -> pathlib.Path:
        path = self.dir / "token"
        path.write_bytes(body)
        return path

    def test_a_usable_token_is_read_and_stripped(self):
        self.assertEqual(gateway.read_token(self.token_file(f"  {TOKEN}\n".encode())), TOKEN)

    def test_a_file_that_holds_no_usable_token_reads_as_none(self):
        for body in (b"", b"\n", b"short", ("a" * 31).encode(), f"{TOKEN} {TOKEN}".encode(),
                     b"\xff" * 40, b"a" * 5000):
            with self.subTest(body=body[:12]):
                self.assertIsNone(gateway.read_token(self.token_file(body)))
        self.assertIsNone(gateway.read_token(self.dir / "absent"))

    def test_a_file_that_is_not_regular_reads_as_none_without_waiting(self):
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        self.assertIsNone(gateway.read_token(fifo))
        (self.dir / "folder").mkdir()
        self.assertIsNone(gateway.read_token(self.dir / "folder"))

    def test_a_copy_kept_elsewhere_loses_only_the_token(self):
        entry = {"url": GATE["url"], "headers": {"X-Trace": "1", **HEADER}}
        self.assertEqual(gateway.strip_token(entry), {"url": GATE["url"], "headers": {"X-Trace": "1"}})
        self.assertEqual(gateway.strip_token({"url": GATE["url"], "http_headers": HEADER}),
                         {"url": GATE["url"]})

    def test_the_file_is_found_from_warp_gates_home_else_the_users(self):
        with patch.dict(os.environ, {"WARP_GATE_HOME": str(self.dir / "state")}):
            self.assertEqual(gateway.token_path(), self.dir / "state" / "token")
        with patch.dict(os.environ, {"HOME": str(self.dir)}):
            os.environ.pop("WARP_GATE_HOME", None)
            self.assertEqual(gateway.token_path(), self.dir / ".warp-gate" / "token")
            self.assertEqual(gateway.token_path(self.dir / "other"),
                             self.dir / "other" / ".warp-gate" / "token")

    def test_only_true_turns_the_token_on(self):
        for value, on in ((True, True), (False, False), ("true", False), (1, False), (None, False)):
            self.assertEqual(gateway.token_on({"gateway": {"token": value}}), on, value)
        self.assertFalse(gateway.token_on({}))
        self.assertFalse(gateway.token_on({"gateway": "on"}))
        self.assertNotIn("token", gateway.settings_of({"gateway": {"token": True}}))

    def test_the_header_is_set_and_other_headers_stay(self):
        entry = {"url": GATE["url"], "headers": {"X-Trace": "1", "authorization": "Bearer old"}}
        self.assertEqual(gateway.with_token(entry, TOKEN),
                         {"url": GATE["url"], "headers": {"X-Trace": "1", **HEADER}})
        self.assertEqual(gateway.token_of(gateway.with_token(entry, TOKEN)), TOKEN)
        # No token: the entry comes back as the harness holds it.
        self.assertEqual(gateway.with_token(entry, None), entry)
        self.assertEqual(gateway.single_entry(PORT, TOKEN), {**GATE, "headers": HEADER})
        self.assertEqual(gateway.entry_for("api", PORT, TOKEN),
                         {"url": f"{GATE['url']}/api", "headers": HEADER})

    def test_codex_reads_and_writes_http_headers(self):
        codex = get_format_handler("codex")
        self.assertEqual(codex.emit({"url": GATE["url"], "headers": HEADER}),
                         {"url": GATE["url"], "http_headers": HEADER})
        self.assertEqual(codex.parse({"url": GATE["url"], "http_headers": HEADER}),
                         {"url": GATE["url"], "headers": HEADER})
        # An entry swe wrote before, with ``headers``, still reads.
        self.assertEqual(codex.parse({"url": GATE["url"], "headers": HEADER}),
                         {"url": GATE["url"], "headers": HEADER})
        # A stdio server has no headers in Codex.
        self.assertEqual(codex.emit({"command": "node", "headers": HEADER}), {"command": "node"})


class TokenSyncTest(SingleModeCase):
    """End to end, every harness format, the token file under the temp home."""

    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("WARP_GATE_HOME", None)
        self.edit_hub(lambda d: d["gateway"].__setitem__("token", True))
        self.save_token(TOKEN)

    def save_token(self, token, home=None):
        path = (home or self.home / ".warp-gate") / "token"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token + "\n")

    def assert_quiet(self, result):
        for token in (TOKEN, ROTATED):
            self.assertNotIn(token, result.stdout)
            self.assertNotIn(token, result.stderr)

    def gate_entries(self, harness) -> dict:
        return {name: canonical(harness, entry) for name, entry in self.raw(harness).items()
                if name in ("warp-gate", "api", "notes")}

    def test_per_server_entries_carry_the_header_in_every_format(self):
        result = self.sync("--all", "--json")
        self.assert_quiet(result)
        report = {row["name"]: row for row in json.loads(result.stdout)["data"]["targets"]}
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.gate_entries(harness)
                self.assertEqual(got["api"], {"url": f"{GATE['url']}/api", "headers": HEADER})
                self.assertEqual(got["notes"], {"url": f"{GATE['url']}/notes", "headers": HEADER})
                self.assertEqual(report[harness]["gateway_header"], "written")
        # Codex spells it http_headers, the key it reads.
        self.assertEqual(self.raw("codex")["api"]["http_headers"], HEADER)
        self.assertNotIn("headers", self.raw("codex")["api"])
        # A server that does not run on the gateway gets no header.
        self.assertNotIn("headers", self.servers("cursor")["remote"])
        self.assertNotIn("headers", self.servers("cursor")["dv__playwright"])

    def test_the_single_entry_carries_the_header_in_every_format(self):
        self.set_mode("single")
        result = self.sync("--all", "--json")
        self.assert_quiet(result)
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assertEqual(self.gate_entries(harness), {"warp-gate": {**GATE, "headers": HEADER}})
        self.assertEqual(self.raw("codex")["warp-gate"]["http_headers"], HEADER)

    def test_a_rotated_token_rewrites_each_entry_without_force(self):
        for mode in ("per_server", "single"):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                self.save_token(TOKEN)
                self.sync()
                self.save_token(ROTATED)
                result = self.sync("--all", "--json")
                self.assert_quiet(result)
                rows = {row["name"]: row for row in json.loads(result.stdout)["data"]["targets"]}
                for harness in HARNESSES:
                    for name, entry in self.gate_entries(harness).items():
                        self.assertEqual(gateway.token_of(entry), ROTATED, (mode, harness, name))
                    row = rows[harness]
                    self.assertEqual(row["gateway_header"], "written", harness)
                    if mode == "single":
                        self.assertEqual(row["gateway_entry"], "updated", harness)
                    else:
                        self.assertEqual(row["updated"], ["api", "notes"], harness)
                # Claude Desktop takes no URL server, so holds no entry.
                self.assertIsNone(rows["claude-desktop"]["gateway_header"])
                # Run again: nothing left to change.
                again = self.sync_json()
                for harness, row in again.items():
                    self.assertEqual(row["updated"], [], (mode, harness))
                    self.assertIn(row["gateway_entry"], (None, "kept", "unsupported"),
                                  (mode, harness))

    def test_a_narrowed_run_says_an_entry_it_left_sends_an_old_token(self):
        self.sync("cursor")
        self.save_token(ROTATED)
        result = self.sync("cursor", "--only=api")
        self.assertIn("does not send the current access token", result.stdout)
        self.assert_quiet(result)
        row = self.sync_json("cursor", "--only=api")["cursor"]
        self.assertEqual(row["gateway_header"], "stale")
        self.assertEqual(gateway.token_of(self.servers("cursor")["notes"]), TOKEN)
        self.assertEqual(self.sync_json("cursor")["cursor"]["gateway_header"], "written")

    def test_a_format_with_no_place_for_a_header_is_reported(self):
        from swe.mcp import formats

        class Headless(formats.StandardMcpFormatHandler):
            def emit(self, canonical):
                out = super().emit(canonical)
                out.pop("headers", None)
                return out

        report = {"source": None, "dry_run": True, "selected": [], "targets": []}
        from swe.mcp import cli
        out = io.StringIO()
        with patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}), \
                patch.dict(formats._FORMAT_MCP_HANDLERS, {"standard": Headless()}), \
                patch.object(cli, "MCP_SOURCE_FILE", self.hub), \
                patch.object(cli, "MCP_CONFIG_MAP", {"cursor": {
                    "path": self.path_of("cursor"), "key": "mcpServers", "label": "Cursor"}}), \
                patch.object(cli, "_EXTRA_ALIASES", {}), \
                patch.object(cli, "load_registry", return_value={"cursor": {}}), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = cli._sync(["swe", "cursor", "--no-interactive", "--no-adopt", "--dry-run"],
                             report)
        self.assertEqual(code, 0, out.getvalue())
        self.assertEqual(report["targets"][0]["gateway_header"], "unsupported")
        self.assertIn("cannot hold the access token's header", out.getvalue())
        self.assertNotIn(TOKEN, out.getvalue())

    def test_switching_a_server_off_keeps_the_token_out_of_the_hub(self):
        # A gateway entry in every format, then a header secret of the
        # user's own on a URL server synced to Codex as http_headers.
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("gh", {
            "url": "https://gh.example.com/mcp",
            "headers": {"Authorization": "Bearer ${GH_TOKEN}"}}))
        secrets = self.home / ".swe" / "secrets" / "mcp" / ".api_keys"
        secrets.write_text(secrets.read_text() + "export GH_TOKEN='gho_" + "c" * 36 + "'\n")
        self.sync()
        self.assertIn("gho_", json.dumps(self.raw("codex")["gh"]))
        for harness in HARNESSES:
            result = self.run_mcp("disable", "api", f"--for={harness}")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assert_quiet(result)
        result = self.run_mcp("disable", "gh", "--for=codex")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        hub = self.hub.read_text()
        self.assertNotIn(TOKEN, hub)
        self.assertNotIn("gho_", hub)
        # Switched on again, each harness gets the current token back.
        for harness in HARNESSES:
            self.assertEqual(self.run_mcp("enable", "api", f"--for={harness}").returncode, 0)
            self.assertEqual(gateway.token_of(canonical(harness, self.raw(harness)["api"])), TOKEN,
                             harness)

    def test_an_entry_left_behind_is_neither_adopted_nor_counted(self):
        self.sync("cursor")
        servers = self.raw("cursor")
        servers["gone"] = {"url": f"{GATE['url']}/gone", "headers": {"Authorization": "Bearer x" * 2}}
        self.write("cursor", servers)
        row = self.sync_json("cursor")["cursor"]
        self.assertEqual(row["gateway_header"], "written")
        self.assertNotIn("gone", self.hub_data()["mcpServers"])
        result = self.run_mcp("discover", "--json")
        self.assertNotIn('"gone"', result.stdout)
        store = (self.home / ".swe" / "secrets" / "mcp" / ".api_keys").read_text()
        self.assertNotIn("Bearer", store)

    def test_disabling_an_entry_at_another_port_keeps_its_copy(self):
        own = {"url": "http://127.0.0.1:9999/mcp/api", "headers": {"X-Mine": "1"}}
        self.write("cursor", {"api": own})
        self.assertEqual(self.run_mcp("disable", "api", "--for=cursor").returncode, 0)
        self.assertEqual(self.hub_data()["swe"]["disabled_defs"]["cursor"]["api"]["url"], own["url"])
        self.assertEqual(self.run_mcp("enable", "api", "--for=cursor").returncode, 0)
        self.assertEqual(self.raw("cursor")["api"], own)

    def test_a_copy_kept_before_the_token_is_synced_again_on_enable(self):
        # What a disable before G33 kept: the bare gateway URL.
        self.sync("cursor")
        servers = self.raw("cursor")
        del servers["api"]
        self.write("cursor", servers)
        self.edit_hub(lambda d: d.setdefault("swe", {}).update({
            "disabled": {"cursor": ["api"]},
            "disabled_defs": {"cursor": {"api": {"url": f"{GATE['url']}/api"}}}}))
        result = self.run_mcp("enable", "api", "--for=cursor")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_quiet(result)
        self.assertEqual(self.servers("cursor")["api"], {"url": f"{GATE['url']}/api", "headers": HEADER})

    def test_disabling_an_entry_left_behind_is_refused(self):
        self.sync("cursor")
        servers = self.raw("cursor")
        servers["gone"] = {"url": f"{GATE['url']}/gone", "headers": HEADER}
        self.write("cursor", servers)
        result = self.run_mcp("disable", "gone", "--for=cursor")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("swe mcp remove gone --from=cursor", result.stdout + result.stderr)
        self.assertNotIn("gone", self.hub_data()["mcpServers"])
        self.assertNotIn(TOKEN, self.hub.read_text())

    def test_a_real_copy_beside_an_entry_left_behind_is_still_found(self):
        self.sync("cursor")
        servers = self.raw("cursor")
        servers["gone"] = {"url": f"{GATE['url']}/gone", "headers": HEADER}
        self.write("cursor", servers)
        self.write("copilot", {"gone": {"command": "node", "args": ["/srv/gone.js"]}})
        result = self.run_mcp("discover", "--json")
        self.assertIn('"gone"', result.stdout)
        self.assert_quiet(result)
        self.sync("cursor", "copilot")
        self.assertEqual(self.hub_data()["mcpServers"]["gone"]["command"], "node")
        self.assertNotIn(TOKEN, self.hub.read_text())

    def test_an_entry_at_another_port_is_not_rewritten_without_force(self):
        own = {"url": "http://127.0.0.1:9999/mcp/api", "headers": {"X-Mine": "1"}}
        self.write("cursor", {"api": own})
        row = self.sync_json("cursor")["cursor"]
        self.assertIn("api", row["skipped"])
        self.assertEqual(self.raw("cursor")["api"], own)

    def test_a_codex_headers_table_is_not_taken_as_sent(self):
        self.sync("codex")
        path = self.path_of("codex")
        text = path.read_text().replace("[mcp_servers.api.http_headers]", "[mcp_servers.api.headers]")
        path.write_text(text)
        row = self.sync_json("codex")["codex"]
        self.assertEqual(row["gateway_header"], "written")
        self.assertIn("api", row["updated"])
        self.assertEqual(self.raw("codex")["api"].get("http_headers"), HEADER)
        self.assertNotIn("headers", self.raw("codex")["api"])

    def test_a_single_entry_rewritten_for_the_token_is_written_as_sync_writes_it(self):
        self.set_mode("single")
        self.write("droid", {"warp-gate": {**GATE, "type": "sse", "headers": {"X-Trace": "1"}}})
        self.sync("droid")
        self.assertEqual(self.raw("droid")["warp-gate"],
                         {**GATE, "type": "http", "headers": {"X-Trace": "1", **HEADER}})

    def test_warp_gate_home_names_the_token_file(self):
        state = self.home / "gate-state"
        self.save_token(ROTATED, state)
        os.environ["WARP_GATE_HOME"] = str(state)
        self.sync("cursor")
        self.assertEqual(gateway.token_of(self.servers("cursor")["api"]), ROTATED)

    def test_no_usable_token_stops_the_run_before_any_write(self):
        before = {h: self.path_of(h).exists() for h in HARNESSES}
        for body in (None, "short"):
            with self.subTest(body=body):
                path = self.home / ".warp-gate" / "token"
                if body is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_text(body)
                result = self.sync("--all", ok=False)
                self.assertEqual(result.returncode, 1)
                self.assertIn("gateway.token is on", result.stdout)
                self.assertIn("warp-gate token on", result.stdout)
                self.assertEqual({h: self.path_of(h).exists() for h in HARNESSES}, before)

    def test_the_token_is_not_needed_while_the_gateway_is_off(self):
        (self.home / ".warp-gate" / "token").unlink()
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        report = self.sync_json("cursor")
        self.assertIsNone(report["cursor"]["gateway_header"])
        self.assertEqual(self.servers("cursor")["api"]["command"], "node")

    def test_turning_the_token_off_leaves_each_header_where_it_is(self):
        self.sync("cursor")
        self.edit_hub(lambda d: d["gateway"].__setitem__("token", False))
        report = self.sync_json("cursor")
        self.assertIsNone(report["cursor"]["gateway_header"])
        self.assertEqual(report["cursor"]["updated"], [])
        self.assertEqual(self.servers("cursor")["api"]["headers"], HEADER)

    def test_a_dry_run_says_what_the_run_writes_and_writes_nothing(self):
        self.sync("cursor")
        self.save_token(ROTATED)
        before = self.path_of("cursor").read_bytes()
        result = self.sync("cursor", "--dry-run", "--json")
        self.assert_quiet(result)
        row = json.loads(result.stdout)["data"]["targets"][0]
        self.assertEqual(sorted(row["updated"]), ["api", "notes"])
        self.assertEqual(row["gateway_header"], "written")
        self.assertEqual(self.path_of("cursor").read_bytes(), before)

    def test_the_printed_report_never_holds_the_token(self):
        for mode in ("per_server", "single"):
            self.set_mode(mode)
            self.assert_quiet(self.sync("--all"))
            self.assert_quiet(self.sync("--all", "--dry-run", "--force"))


class TokenMatrixTest(unittest.TestCase):
    """Every combination of the token's state, what the harness holds at
    the gateway's names, the mode and the run's flags, against the rules:

    1. Token on, file usable: every gateway entry the harness holds after
       a real run sends exactly the current token, and keeps any other
       header it had. A dry run reports the same and writes nothing.
    2. Token on, no usable file: exit 1, nothing written.
    3. Token off: a header the harness holds stays as it is.
    4. The token never shows in what swe prints or reports.
    5. A second run changes nothing.
    """

    TOKEN_STATES = ("off", "on", "missing")
    HELD = ("absent", "bare", "old", "current", "extra")
    MODES = ("per_server", "single")
    FLAGS = ((), ("--force",), ("--dry-run",))

    def setUp(self):
        _one_harness(self)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("WARP_GATE_HOME", None)
        self.token_file = self.home / ".warp-gate" / "token"

    def arrange(self, token_state, held, mode):
        self.hub.write_text(json.dumps({
            "gateway": {"enabled": True, "port": PORT, "mode": mode,
                        "token": token_state != "off"},
            "mcpServers": {"api": {"command": "node", "args": ["/srv/api.js"], "shared": True}}}))
        self.token_file.parent.mkdir(exist_ok=True)
        if token_state == "missing":
            self.token_file.unlink(missing_ok=True)
        else:
            self.token_file.write_text(TOKEN + "\n")
        name = "warp-gate" if mode == "single" else "api"
        url = GATE["url"] if mode == "single" else f"{GATE['url']}/api"
        headers = {"bare": {}, "old": {"Authorization": f"Bearer {ROTATED}"},
                   "current": dict(HEADER),
                   "extra": {"X-Trace": "1", "Authorization": f"Bearer {ROTATED}"}}.get(held)
        servers = {}
        if headers is not None:
            servers[name] = {"url": url, **({"headers": headers} if headers else {})}
        self.cursor.write_text(json.dumps({"mcpServers": servers}))
        return name, headers

    def run_sync(self, *flags):
        report = {"source": None, "dry_run": "--dry-run" in flags, "selected": [], "targets": []}
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = self.cli._sync(["swe", "cursor", "--no-interactive", "--no-adopt", *flags],
                                  report)
        said = out.getvalue() + err.getvalue() + json.dumps(report)
        for token in (TOKEN, ROTATED):
            self.assertNotIn(token, said)
        return code, (report["targets"] or [None])[0], out.getvalue()

    def held(self):
        return json.loads(self.cursor.read_text())["mcpServers"]

    def test_every_combination(self):
        for token_state, held, mode, flags in itertools.product(
                self.TOKEN_STATES, self.HELD, self.MODES, self.FLAGS):
            case = (token_state, held, mode, flags)
            with self.subTest(case=case):
                name, headers = self.arrange(token_state, held, mode)
                before = self.cursor.read_bytes()
                code, row, said = self.run_sync(*flags)
                if token_state == "missing":
                    self.assertEqual(code, 1, case)
                    self.assertIn("no usable token", said, case)
                    self.assertEqual(self.cursor.read_bytes(), before, case)
                    continue
                self.assertEqual(code, 0, (case, said))
                if "--dry-run" in flags:
                    self.assertEqual(self.cursor.read_bytes(), before, case)
                    dry_row = row
                    code, row, said = self.run_sync()
                    self.assertEqual(code, 0, (case, said))
                    for key in ("added", "updated", "skipped", "gateway_entry", "gateway_header"):
                        self.assertEqual(dry_row[key], row[key], (case, key))
                entry = self.held()[name]
                if token_state == "on":
                    self.assertEqual(entry.get("headers"),
                                     {**({"X-Trace": "1"} if held == "extra" else {}), **HEADER},
                                     case)
                    self.assertEqual(row["gateway_header"], "written", case)
                else:
                    self.assertEqual(entry.get("headers") or {}, headers or {}, case)
                    self.assertIsNone(row["gateway_header"], case)
                # A second run changes nothing.
                after = self.cursor.read_bytes()
                code, again, _ = self.run_sync()
                self.assertEqual(code, 0, case)
                self.assertEqual((again["added"], again["updated"]), ([], []), case)
                self.assertIn(again["gateway_entry"], (None, "kept"), case)
                self.assertEqual(self.cursor.read_bytes(), after, case)


class AccountHomeTokenTest(unittest.TestCase):
    """An account home's MCP file renders the hub as ``swe mcp sync swe``
    does, the token included."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = pathlib.Path(self.tmp.name)
        (self.home / ".swe").mkdir()
        (self.home / ".swe" / "mcp.json").write_text(json.dumps({
            "gateway": {"enabled": True, "port": PORT, "token": True},
            "mcpServers": {"api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
                           "own": {"command": "node", "args": ["/srv/own.js"]}}}))
        env = patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("WARP_GATE_HOME", None)

    def test_gateway_entries_carry_the_token_or_are_left_out(self):
        from swe.init.account_mcp import hub_entries as builder
        out, skipped = builder(self.home, "codex")
        self.assertEqual(skipped, {"api": "gateway.token is on but no usable token is saved "
                                          "(warp-gate token on)"})
        self.assertIn("own", out)
        token = self.home / ".warp-gate" / "token"
        token.parent.mkdir()
        token.write_text(TOKEN)
        out, skipped = builder(self.home, "codex")
        self.assertEqual(skipped, {})
        self.assertEqual(out["api"], {"url": f"{GATE['url']}/api", "http_headers": HEADER})


if __name__ == "__main__":
    unittest.main()

"""``swe mcp sync --gateway-only``: a gateway change without the catch-up.

Turning the one entry per harness on or off rewrites the gateway's own
entries: the ``warp-gate`` entry and each shared server's ``/mcp/<name>``
entry. A full hub sync would also bring every harness level with the hub
(servers it was never given, definitions it changed), which the user did
not ask for. These tests hold the scoped run to that line, one harness
format at a time, and check that its dry run reports the rest apart.

No test here may run a real ``warp-gate``: every child gets a PATH that
holds the system folders only.
"""

import json
import os

from tests.test_mcp_gateway_single import (GATE, HARNESSES, MAC_FIXTURES, PORT,
                                           SingleModeCase)

SHARED = ("api", "notes")


def url(name):
    return {"url": f"http://127.0.0.1:{PORT}/mcp/{name}"}


class ScopedCase(SingleModeCase):
    def setUp(self):
        super().setUp()
        # Every harness reaches both shared servers through its own
        # /mcp/<name> entry, as a per_server sync left it, and is behind
        # the hub otherwise: no dv__playwright, no remote, and a server of
        # its own the hub does not know.
        self.sync()
        for harness in HARNESSES:
            held = self.raw(harness)
            for name in ("dv__playwright", "remote"):
                held.pop(name, None)
            held["mine"] = self.raw(harness).get("dv__playwright")
            self.rewrite(harness, held)

    def rewrite(self, harness, servers):
        if harness == "codex":
            from swe.mcp.codex_io import save_codex_servers
            save_codex_servers(servers, self.path_of(harness))
        else:
            self.write(harness, servers)

    def scoped(self, *args, ok=True):
        result = self.run_mcp("sync", "swe", "--all", "--gateway-only", "--no-interactive", *args)
        if ok:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def scoped_json(self, *args):
        return json.loads(self.scoped(*args, "--json").stdout)["data"]

    def others(self, harness):
        """Everything in the harness but the gateway's own entries."""
        return {n: v for n, v in self.servers(harness).items()
                if n != "warp-gate" and n not in SHARED}


class TurnOnTest(ScopedCase):
    def test_each_format_gets_the_entry_and_nothing_else_changes(self):
        before = {h: self.others(h) for h in HARNESSES}
        desktop = self.path_of("claude-desktop").read_bytes()
        self.set_mode("single")
        data = self.scoped_json()
        rows = {row["name"]: row for row in data["targets"]}
        self.assertTrue(data["gateway_only"])
        self.assertEqual(data["gateway_services"], list(SHARED))
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.servers(harness)
                self.assertEqual(got["warp-gate"], GATE)
                self.assertNotIn("api", got)
                self.assertNotIn("notes", got)
                # The catch-up a full sync would do is not done.
                self.assertEqual(self.others(harness), before[harness])
                self.assertNotIn("dv__playwright", got)
                self.assertNotIn("remote", got)
                row = rows[harness]
                self.assertEqual(row["gateway_entry"], "added")
                self.assertEqual(row["gateway_removed"], list(SHARED))
                self.assertEqual((row["added"], row["updated"], row["skipped"]), ([], [], []))
                self.assertFalse(row["local_only"])
        # A harness that takes local servers only is skipped whole.
        self.assertEqual(self.path_of("claude-desktop").read_bytes(), desktop)
        self.assertTrue(rows["claude-desktop"]["local_only"])
        self.assertEqual(rows["claude-desktop"]["gateway_entry"], "unsupported")
        self.assertEqual(rows["claude-desktop"]["added"], [])

    def test_local_only_harness_gets_no_copy_of_a_shared_server(self):
        # Claude Desktop holds one copy of a shared server and lacks the
        # other: the scoped run adds nothing and changes nothing there.
        self.write("claude-desktop", {"notes": {"command": "node", "args": ["/srv/notes.js"]}})
        desktop = self.path_of("claude-desktop").read_bytes()
        for mode in ("single", "per_server"):
            with self.subTest(mode=mode):
                self.set_mode(mode)
                data = self.scoped_json()
                row = next(r for r in data["targets"] if r["name"] == "claude-desktop")
                self.assertEqual((row["added"], row["updated"], row["gateway_removed"]),
                                 ([], [], []))
                self.assertEqual(self.path_of("claude-desktop").read_bytes(), desktop)

    def test_a_definition_the_harness_changed_stays(self):
        held = self.raw("cursor")
        held["api"] = {"command": "node", "args": ["/srv/api.js", "--mine"]}
        self.write("cursor", held)
        self.set_mode("single")
        row = next(r for r in self.scoped_json()["targets"] if r["name"] == "cursor")
        self.assertEqual(row["skipped"], ["api"])
        self.assertEqual(row["gateway_removed"], ["notes"])
        self.assertEqual(self.servers("cursor")["api"]["args"], ["/srv/api.js", "--mine"])

    def test_an_unchanged_copy_is_swe_own_and_goes(self):
        held = self.raw("cursor")
        held["notes"] = {"command": "node", "args": ["/srv/notes.js"]}
        self.write("cursor", held)
        self.set_mode("single")
        row = next(r for r in self.scoped_json()["targets"] if r["name"] == "cursor")
        self.assertEqual(row["gateway_removed"], list(SHARED))
        self.assertNotIn("notes", self.servers("cursor"))

    def test_a_disconnected_harness_swaps_its_urls_for_copies_only(self):
        # Switched off the entry: its /mcp/<name> URLs become the servers'
        # own definitions, and a shared server it never held stays absent.
        held = self.raw("cursor")
        del held["notes"]
        self.write("cursor", held)
        self.switch_off("cursor", "warp-gate")
        self.set_mode("single")
        row = next(r for r in self.scoped_json()["targets"] if r["name"] == "cursor")
        self.assertEqual(row["gateway_entry"], "off")
        self.assertEqual(row["updated"], ["api"])
        got = self.servers("cursor")
        self.assertEqual(got["api"]["command"], "node")
        self.assertNotIn("notes", got)
        self.assertNotIn("warp-gate", got)


class TurnOffTest(ScopedCase):
    def setUp(self):
        super().setUp()
        self.set_mode("single")
        self.scoped()

    def test_each_format_loses_the_entry_and_gets_every_url_back(self):
        # Cursor held only one URL before; the entry reached both, so both
        # come back.
        before = {h: self.others(h) for h in HARNESSES}
        desktop = self.path_of("claude-desktop").read_bytes()
        self.set_mode("per_server")
        rows = {row["name"]: row for row in self.scoped_json()["targets"]}
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                self.assert_per_server_only(harness)
                self.assertEqual(self.others(harness), before[harness])
                self.assertEqual(rows[harness]["gateway_entry"], "removed")
                self.assertEqual(rows[harness]["added"], list(SHARED))
                self.assertEqual(rows[harness]["via_gateway"], list(SHARED))
        self.assertEqual(self.path_of("claude-desktop").read_bytes(), desktop)

    def test_the_gateway_off_hands_back_copies(self):
        before = self.others("cursor")
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        self.scoped()
        # Only what the entry reached: never a server the hub has and the
        # harness was never given.
        self.assertEqual(self.others("cursor"), before)
        got = self.servers("cursor")
        self.assertNotIn("warp-gate", got)
        self.assertEqual(got["notes"], {"command": "node", "args": ["/srv/notes.js"]})
        self.assertEqual(got["api"]["command"], "node")

    def test_a_key_with_no_value_stops_a_run_that_hands_a_copy(self):
        (self.home / ".swe" / "secrets" / "mcp" / ".api_keys").write_text("")
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        result = self.scoped(ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no value for API_TOKEN", result.stdout)
        self.assertEqual(self.servers("cursor")["warp-gate"], GATE)

    def test_a_key_with_no_value_does_not_stop_urls(self):
        (self.home / ".swe" / "secrets" / "mcp" / ".api_keys").write_text("")
        self.set_mode("per_server")
        self.scoped()
        self.assert_per_server_only("cursor")

    def assert_per_server_only(self, harness):
        got = self.servers(harness)
        self.assertNotIn("warp-gate", got)
        self.assertEqual(got["api"], url("api"))
        self.assertEqual(got["notes"], url("notes"))


class PreviewTest(ScopedCase):
    def test_the_dry_run_reports_the_catch_up_apart(self):
        self.write("claude-desktop", {})
        before = {h: self.path_of(h).read_bytes() for h in HARNESSES}
        data = self.scoped_json("--dry-run", "--assume-mode=single")
        for harness in HARNESSES:
            self.assertEqual(self.path_of(harness).read_bytes(), before[harness], harness)
        self.assertNotIn("warp-gate", self.hub_data()["mcpServers"])
        rows = {row["name"]: row for row in data["targets"]}
        self.assertEqual(rows["cursor"]["gateway_entry"], "added")
        self.assertEqual(rows["cursor"]["added"], [])
        catch_up = {row["name"]: row for row in data["catch_up"]["targets"]}
        self.assertIsNone(data["catch_up"]["error"])
        for harness in HARNESSES:
            self.assertEqual(catch_up[harness]["added"], ["dv__playwright", "remote"], harness)
            self.assertEqual(catch_up[harness]["removed"], [], harness)
        # Claude Desktop: the full sync would hand it the shared servers'
        # copies, which the scoped run never does.
        self.assertEqual(sorted(catch_up["claude-desktop"]["added"]),
                         ["api", "dv__playwright", "notes"])

    def test_the_preview_is_what_the_run_does(self):
        preview = self.scoped_json("--dry-run", "--assume-mode=single")
        self.set_mode("single")
        done = self.scoped_json()
        for key in ("added", "updated", "skipped", "gateway_removed", "gateway_entry"):
            self.assertEqual([r[key] for r in preview["targets"]],
                             [r[key] for r in done["targets"]], key)

    def test_the_full_sync_after_it_does_exactly_the_catch_up(self):
        preview = self.scoped_json("--dry-run", "--assume-mode=single")
        self.set_mode("single")
        self.scoped()
        full = self.sync_json("--all", "--force", "--no-adopt")
        catch_up = {row["name"]: row for row in preview["catch_up"]["targets"]}
        for harness, row in full.items():
            left = catch_up.get(harness, {"added": [], "updated": [], "removed": []})
            self.assertEqual(sorted(row["added"]), sorted(left["added"]), harness)
            self.assertEqual(sorted(row["updated"]), sorted(left["updated"]), harness)
            self.assertEqual(sorted(row["gateway_removed"] + row["pruned"]),
                             sorted(left["removed"]), harness)

    def test_a_changed_definition_is_catch_up(self):
        held = self.raw("cursor")
        held["api"] = {"command": "node", "args": ["/srv/api.js", "--mine"]}
        self.write("cursor", held)
        data = self.scoped_json("--dry-run", "--assume-mode=single")
        cursor = next(r for r in data["catch_up"]["targets"] if r["name"] == "cursor")
        self.assertEqual(cursor["removed"], ["api"])

    def test_a_catch_up_that_would_stop_says_why(self):
        self.edit_hub(lambda d: d["mcpServers"].__setitem__(
            "dv__sentry", {"command": "node", "env": {"K": "${SENTRY_KEY}"}}))
        data = self.scoped_json("--dry-run", "--assume-mode=single")
        self.assertEqual(data["catch_up"]["targets"], [])
        self.assertIn("SENTRY_KEY", data["catch_up"]["error"])
        # The gateway's own part does not need that key.
        self.assertEqual(next(r for r in data["targets"] if r["name"] == "cursor")["gateway_entry"],
                         "added")

    def test_without_json_it_prints_the_catch_up(self):
        result = self.scoped("--dry-run", "--assume-mode=single")
        self.assertIn("Also out of sync", result.stdout)
        self.assertIn("cursor: would add dv__playwright, remote", result.stdout)


class UnshareTest(ScopedCase):
    def test_a_preview_assuming_an_unshare_is_what_the_run_after_it_does(self):
        # per_server: cursor holds /mcp/notes. Unsharing notes leaves that URL
        # pointing at a server the gateway no longer serves.
        preview = self.scoped_json("--dry-run", "--assume-unshared=notes")
        self.edit_hub(lambda d: d["mcpServers"]["notes"].pop("shared"))
        done = self.scoped_json()
        for key in ("added", "updated", "skipped", "gateway_removed"):
            self.assertEqual([r[key] for r in preview["targets"]],
                             [r[key] for r in done["targets"]], key)
        cursor = next(r for r in done["targets"] if r["name"] == "cursor")
        self.assertEqual(cursor["updated"], ["notes"])
        self.assertEqual(self.servers("cursor")["notes"]["command"], "node")
        self.assertEqual(self.servers("cursor")["api"], url("api"))

    def test_a_server_the_harness_changed_and_never_shared_says_nothing(self):
        held = self.raw("cursor")
        held["dv__playwright"] = {"command": "node", "args": ["mine.js"]}
        self.write("cursor", held)
        self.set_mode("single")
        row = next(r for r in self.scoped_json()["targets"] if r["name"] == "cursor")
        self.assertEqual(row["skipped"], [])
        self.assertEqual(self.servers("cursor")["dv__playwright"]["args"], ["mine.js"])


class RefusalTest(ScopedCase):
    def test_it_takes_no_force_prune_or_narrowing(self):
        for flag in ("--force", "--prune", "--skip-conflicts", "--only=api", "--except=api"):
            with self.subTest(flag=flag):
                result = self.scoped(flag, ok=False)
                self.assertEqual(result.returncode, 1)
                self.assertIn("--gateway-only", result.stdout)

    def test_it_syncs_from_the_hub_only(self):
        result = self.run_mcp("sync", "cursor", "codex", "--gateway-only", "--no-interactive")
        self.assertEqual(result.returncode, 1)
        self.assertIn("sync from swe", result.stdout)

    def test_a_hub_server_named_warp_gate_stops_it(self):
        self.edit_hub(lambda d: d["mcpServers"].__setitem__("warp-gate", {"command": "node"}))
        result = self.scoped(ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Rename it first", result.stdout)


class ContractFixtureTest(ScopedCase):
    """The document the Mac app's contract test decodes. Write it again with
    ``SWE_REFRESH_FIXTURES=1 python3 -m unittest tests.test_mcp_gateway_scoped.ContractFixtureTest``.
    """

    def test_gateway_only_preview(self):
        (self.home / ".swe" / "config" / "tools.json").write_text(json.dumps(
            {"claude": {}, "cursor": {}}) + "\n")
        self.switch_off("cursor", "warp-gate")
        result = self.run_mcp("sync", "swe", "--all", "--gateway-only", "--dry-run",
                              "--assume-mode=single", "--no-interactive", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        target = MAC_FIXTURES / "swe-mcp-sync-gateway-only.json"
        if os.environ.get("SWE_REFRESH_FIXTURES"):
            target.write_text(result.stdout)
        self.assertEqual(result.stdout, target.read_text(),
                         "swe-mcp-sync-gateway-only.json is not what swe prints")

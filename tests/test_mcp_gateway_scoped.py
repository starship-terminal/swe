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
import unittest

from swe.mcp import gateway
from tests.test_mcp_gateway_single import (GATE, HARNESSES, MAC_FIXTURES, PORT,
                                           _share_marks, _without_share_marks,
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


class ServiceSwitchTest(ScopedCase):
    """``--gateway-only --only=NAME``: what a service's On switch runs."""

    def test_sharing_swaps_copies_for_urls_and_leaves_the_rest(self):
        self.edit_hub(lambda d: d["mcpServers"]["notes"].pop("shared"))
        self.full_sync_notes()
        held = self.raw("cursor")
        held["notes"] = {"command": "node", "args": ["/srv/notes.js", "--mine"]}
        self.write("cursor", held)
        held = self.raw("claude")
        del held["notes"]
        self.write("claude", held)
        preview = self.scoped_json("--only=notes", "--dry-run", "--assume-shared=notes")
        self.edit_hub(lambda d: d["mcpServers"]["notes"].__setitem__("shared", True))
        before = {h: {n: v for n, v in self.servers(h).items() if n != "notes"} for h in HARNESSES}
        rows = {row["name"]: row for row in self.scoped_json("--only=notes")["targets"]}
        self.assertEqual(rows["codex"]["updated"], ["notes"])
        self.assertEqual(self.servers("codex")["notes"], url("notes"))
        # Its own definition stays, and the harness never given it gets none.
        self.assertEqual(rows["cursor"]["skipped"], ["notes"])
        self.assertEqual(self.servers("cursor")["notes"]["args"], ["/srv/notes.js", "--mine"])
        self.assertEqual(rows["claude"]["added"], [])
        self.assertNotIn("notes", self.servers("claude"))
        for harness in HARNESSES:
            self.assertEqual({n: v for n, v in self.servers(harness).items() if n != "notes"},
                             before[harness], harness)
        # Both are the catch-up, and nothing else is.
        catch_up = {row["name"]: row for row in preview["catch_up"]["targets"]}
        self.assertEqual(catch_up["cursor"]["updated"], ["notes"])
        self.assertEqual(catch_up["claude"]["added"], ["notes"])
        self.assertEqual({n for row in catch_up.values() for k in ("added", "updated", "removed")
                          for n in row[k]}, {"notes"})

    def test_unsharing_in_single_mode_hands_each_connected_harness_its_copy(self):
        self.set_mode("single")
        self.scoped()
        self.edit_hub(lambda d: d["mcpServers"]["notes"].pop("shared"))
        rows = {row["name"]: row for row in self.scoped_json("--only=notes")["targets"]}
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.servers(harness)
                self.assertEqual(got["warp-gate"], GATE)
                self.assertEqual(got["notes"], {"command": "node", "args": ["/srv/notes.js"]})
                self.assertNotIn("api", got)
                self.assertEqual(rows[harness]["added"], ["notes"])

    def test_a_narrowed_run_keeps_the_entry(self):
        self.set_mode("single")
        self.scoped()
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        data = self.scoped_json("--only=notes")
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.servers(harness)
                self.assertEqual(got["warp-gate"], GATE)
                self.assertEqual(got["notes"]["command"], "node")
        self.assertTrue(all(row["gateway_entry"] is None for row in data["targets"]))

    def full_sync_notes(self):
        self.sync_json("--all", "--only=notes", "--force", "--no-adopt")


class RefusalTest(ScopedCase):
    def test_it_takes_no_force_prune_or_except(self):
        for flag in ("--force", "--prune", "--skip-conflicts", "--except=api"):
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


class ScopedMatrixTest(unittest.TestCase):
    """``--gateway-only``, whole or narrowed with ``--only``, over every
    combination of what one harness holds, what the hub stores, the
    gateway change being previewed and whether the shared server's key
    has a value. The strip's switch, the mode control and a service's On
    switch each preview their change this way and then run it. For each:

    1. The preview (``--assume-*``) says what a dry run says once the
       change is in the hub: exit status, report, printed lines and the
       catch-up, and writes nothing.
    2. The run after the change touches nothing but the gateway's own
       entries: the harness's own server stays, and so do a definition it
       changed and its own server named ``warp-gate``.
    3. No ``${NAME}`` with no value is written: a run that would have to
       hand one out stops and writes nothing.
    4. A narrowed run never takes the ``warp-gate`` entry out (G27), and
       never leaves the server it settles out of reach: a harness that
       could reach it before the change can after.
    5. Nothing swe writes for the server sits beside an entry that
       reaches it.
    6. The full sync after it changes exactly what the preview's
       catch-up listed.
    7. While the gateway serves the server in ``per_server`` mode,
       whatever the run writes for it is its ``/mcp/<name>`` URL.

    The shared server is a stdio server in half the runs and a hosted
    service reached at a URL in the other half: the gateway serves both.

    In process, one harness (Cursor).
    """

    OWN = {"command": "node", "args": ["/srv/api.js"]}
    CHANGED = {"command": "node", "args": ["/srv/api-mine.js"]}
    OWN_URL = {"url": "https://mcp.vendor.example/mcp"}
    CHANGED_URL = {"url": "https://mcp.vendor.example/mcp-mine"}
    FOREIGN = {"command": "node", "args": ["/srv/my-gate.js"]}
    MINE = {"command": "node", "args": ["/srv/mine.js"]}
    API_URL = {"url": f"http://127.0.0.1:{PORT}/mcp/api"}

    CHANGES = {
        "gateway on": ("--assume-gateway=on", lambda hub: hub["gateway"].update(enabled=True)),
        "gateway off": ("--assume-gateway=off", lambda hub: hub["gateway"].update(enabled=False)),
        "mode single": ("--assume-mode=single", lambda hub: hub["gateway"].update(mode="single")),
        "mode per_server": ("--assume-mode=per_server",
                            lambda hub: hub["gateway"].update(mode="per_server")),
        "share api": ("--assume-shared=api",
                      lambda hub: hub["mcpServers"]["api"].update(shared=True)),
        "unshare api": ("--assume-unshared=api",
                        lambda hub: hub["mcpServers"]["api"].pop("shared", None)),
    }

    def setUp(self):
        from tests.test_mcp_gateway_single import _one_harness
        _one_harness(self)

    def write(self, hub: dict, held: dict) -> None:
        self.hub.write_text(json.dumps(hub))
        self.cursor.write_text(json.dumps({"mcpServers": held}))

    def held(self) -> dict:
        return json.loads(self.cursor.read_text())["mcpServers"]

    def sync(self, *flags):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        args = ["swe", "cursor", "--no-interactive", *flags]
        report = {"source": None, "dry_run": "--dry-run" in flags, "selected": [], "targets": []}
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            code = self.cli._sync(args, report)
            catch_up = (self.cli._catch_up(args, report)
                        if not code and "--dry-run" in flags and "--gateway-only" in flags else None)
        return code, report, out.getvalue(), catch_up

    @staticmethod
    def reaches(held: dict, hub: dict) -> bool:
        """Whether the harness reaches ``api``: an entry of its own, or the
        warp-gate entry while the gateway serves it."""
        api = hub["mcpServers"]["api"]
        return "api" in held or (gateway.is_single_entry(held.get("warp-gate"))
                                 and hub["gateway"]["enabled"] and api.get("shared") is True)

    def test_every_combination(self):
        import copy
        import itertools

        selections = {"all": (), "only api": ("--only=api",)}
        broken = []
        runs = 0
        kept_runs = 0
        for kind, keyed, gate, api, enabled, mode, off, change, picked in itertools.product(
                ("stdio", "url"), (True, False), ("none", "ours", "foreign"),
                ("none", "url", "same", "changed"), (False, True), ("per_server", "single"),
                (False, True), self.CHANGES, selections):
            runs += 1
            case = (f"kind={kind} key={'stored' if keyed else 'missing'} entry={gate} "
                    f"api={api} enabled={enabled} mode={mode} off={off} change={change} "
                    f"run={picked}")
            own, changed_def = ((self.OWN, self.CHANGED) if kind == "stdio"
                                else (self.OWN_URL, self.CHANGED_URL))
            hub_api = (dict(own) if keyed else
                       {**own, "env": {"K": "${MCP_API_KEY}"}} if kind == "stdio" else
                       {**own, "headers": {"Authorization": "Bearer ${MCP_API_KEY}"}})
            if change != "share api":
                hub_api["shared"] = True
            hub = {"gateway": {"enabled": enabled, "port": PORT, "mode": mode},
                   "mcpServers": {"api": hub_api,
                                  "other": {"command": "node", "args": ["/srv/other.js"]}}}
            if off:
                hub["swe"] = {"disabled": {"cursor": ["warp-gate"]}}
            held = {"mine": dict(self.MINE)}
            if gate != "none":
                held["warp-gate"] = dict(GATE if gate == "ours" else self.FOREIGN)
            if api != "none":
                held["api"] = dict({"url": self.API_URL, "same": own,
                                    "changed": changed_def}[api])
            flag, apply = self.CHANGES[change]
            flags = ["--gateway-only", "--no-adopt", *selections[picked]]

            # 1. the preview is the dry run after the change
            self.write(hub, held)
            before = (self.hub.read_bytes(), self.cursor.read_bytes())
            previewed = self.sync("--dry-run", flag, *flags)
            if (self.hub.read_bytes(), self.cursor.read_bytes()) != before:
                broken.append(f"the preview wrote a file: {case}")
            changed = copy.deepcopy(hub)
            apply(changed)
            marks = (_share_marks(self.cli, hub, changed, ["api"], {"cursor": held})
                     if change == "share api" else {})
            previewed = _without_share_marks(previewed, marks)
            self.write(changed, held)
            if self.sync("--dry-run", *flags) != previewed:
                broken.append(f"preview differs: {case}")

            # The run itself.
            code, report, _, _ = self.sync(*flags)
            after = self.held()
            # 3. no ${NAME} with no value
            if "${" in json.dumps(after):
                broken.append(f"unresolved key written: {case}")
            if code:
                if keyed or after != held:
                    broken.append(f"exit {code}: {case} -> {after}")
                continue
            # The hub changes only by the marks that keep the harness's
            # reach as the entry goes in (G39), which the report names.
            kept = [n for row in report["targets"] for n in row["gateway_kept_off"]]
            kept_runs += bool(kept)
            if kept:
                off = changed.setdefault("swe", {}).setdefault("disabled", {})
                off.setdefault("cursor", []).extend(kept)
            if json.loads(self.hub.read_text()) != changed:
                broken.append(f"hub changed: {case}")
            # 2. only the gateway's entries
            if after.get("mine") != self.MINE or after.get("other") is not None:
                broken.append(f"not the gateway's: {case} -> {after}")
            if api == "changed" and after.get("api") != changed_def:
                broken.append(f"changed definition touched: {case} -> {after.get('api')}")
            if gate == "foreign" and after.get("warp-gate") != self.FOREIGN:
                broken.append(f"own warp-gate touched: {case}")
            # 4. a narrowed run keeps the entry, and the server in reach
            if picked == "only api":
                if gate == "ours" and after.get("warp-gate") != GATE:
                    broken.append(f"narrowed run took the entry: {case}")
                if self.reaches(held, hub) and not self.reaches(after, changed):
                    broken.append(f"api lost: {case} -> {sorted(after)}")
            # 5. no second road written by swe
            if (after.get("api") != held.get("api") and "api" in after
                    and self.reaches({k: v for k, v in after.items() if k != "api"}, changed)):
                broken.append(f"two roads: {case} -> {after}")
            # 7. per_server: what is written for a served server is its URL
            per_server = (changed["gateway"]["enabled"]
                          and changed["gateway"]["mode"] == "per_server"
                          and changed["mcpServers"]["api"].get("shared") is True)
            if (per_server and "api" in after and after["api"] != held.get("api")
                    and after["api"] != self.API_URL):
                broken.append(f"not its gateway URL: {case} -> {after['api']}")
            # 6. the full sync after it is the catch-up
            catch_up = previewed[3]
            if catch_up is not None and catch_up["error"] is None:
                _, full, _, _ = self.sync("--dry-run", "--force", "--no-adopt",
                                          *selections[picked])
                row = full["targets"][0]
                done = {"added": sorted(row["added"]), "updated": sorted(row["updated"]),
                        "removed": sorted(row["gateway_removed"] + row["pruned"])}
                left = next(iter(catch_up["targets"]), {"added": [], "updated": [], "removed": []})
                if done != {k: sorted(left[k]) for k in done}:
                    broken.append(f"catch-up differs: {case}\n  listed {left}\n  full   {done}")
        self.assertEqual(runs, 4608)
        self.assertEqual(broken[:8], [], f"{len(broken)} of {runs} combinations broke a rule")
        # Some runs put the entry in where cursor never held api (G39).
        self.assertGreater(kept_runs, 0)

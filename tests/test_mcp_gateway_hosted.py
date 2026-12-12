"""Hosted services on the gateway: shared hub entries reached at a URL.

warp-gate's ``add`` of a hosted catalogue entry (its G15) writes
``{"url": <vendor url>, "shared": true}`` into the hub, and for a service
it signs in to, ``gateway.services.<id>.auth: "oauth"``. warp-gate holds
the one upstream session and the only token, so a harness reaches the
service through the gateway: its ``/mcp/<id>`` URL in ``per_server``
mode, the one ``warp-gate`` entry in ``single`` mode. These tests run
``python -m swe.mcp`` against a throwaway HOME, one config file per
harness format.

No test here may run a real ``warp-gate``: every child gets a PATH that
holds the system folders only.
"""

import json
import os
from unittest.mock import patch

from swe.mcp.formats import get_format_handler
from tests.test_mcp_gateway_single import DESKTOP, GATE, HARNESSES, PORT, SingleModeCase

WISPR = {"url": "https://mcp.wispr.example/mcp"}
GITHUB = {"url": "https://api.github.example/mcp/",
          "headers": {"Authorization": "Bearer ${MCP_GITHUB_KEY}"}}
SSE = {"url": "https://legacy.example/sse", "type": "sse"}
HOSTED = ("pd__wispr", "dv__github")
TOKEN = "tok-" + "a" * 40


def url(name):
    return {"url": f"http://127.0.0.1:{PORT}/mcp/{name}"}


class HostedCase(SingleModeCase):
    def servers(self, harness) -> dict:
        """The harness's servers in the canonical shape, Codex's
        ``http_headers`` read as headers."""
        if harness != "codex":
            return super().servers(harness)
        handler = get_format_handler("codex")
        return {name: handler.parse(entry) for name, entry in self.raw(harness).items()}

    def assert_sse_as_it_is(self, got):
        # The SSE service is not the gateway's: it goes out as it is
        # (opencode has no word for SSE, so only its URL is checked).
        self.assertEqual(got["pd__legacy"]["url"], SSE["url"])

    def setUp(self):
        super().setUp()

        def add(data):
            data["mcpServers"].update({
                "pd__wispr": {**WISPR, "shared": True},
                "dv__github": {**GITHUB, "shared": True},
                # warp-gate serves streamable HTTP only: an SSE service
                # stays outside the gate, shared or not.
                "pd__legacy": {**SSE, "shared": True}})
            data["gateway"]["services"] = {"pd__wispr": {"auth": "oauth"}}
        self.edit_hub(add)
        keys = self.home / ".swe" / "secrets" / "mcp" / ".api_keys"
        keys.write_text(keys.read_text() + "export MCP_GITHUB_KEY='gh-test'\n")

    def findings(self):
        result = self.run_mcp("discover", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return {f["name"]: f["status"] for f in json.loads(result.stdout)["data"]["findings"]}


class PerServerTest(HostedCase):
    def test_every_harness_reaches_each_hosted_service_through_its_gateway_url(self):
        report = self.sync_json()
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.servers(harness)
                for name in HOSTED:
                    self.assertEqual(got[name], url(name))
                self.assertEqual(sorted(report[harness]["via_gateway"]),
                                 ["api", "dv__github", "notes", "pd__wispr"])
                self.assert_sse_as_it_is(got)
        # No vendor URL or key reaches a harness for a hosted service.
        self.assertNotIn("gh-test", (self.home / ".cursor" / "mcp.json").read_text())
        self.assertNotIn("api.github.example", self.path_of("codex").read_text())
        # Claude Desktop takes no URL server at all.
        self.assertEqual(sorted(report["claude-desktop"]["unsupported"]),
                         ["dv__github", "pd__legacy", "pd__wispr", "remote"])

    def test_a_second_sync_rewrites_nothing(self):
        self.sync()
        before = {h: self.path_of(h).read_bytes() for h in HARNESSES}
        report = self.sync_json()
        for harness in HARNESSES:
            self.assertEqual((report[harness]["added"], report[harness]["updated"]), ([], []))
            self.assertEqual(self.path_of(harness).read_bytes(), before[harness], harness)

    def test_the_gateway_token_goes_on_each_hosted_entry(self):
        with patch.dict(os.environ):
            os.environ.pop("WARP_GATE_HOME", None)
            (self.home / ".warp-gate").mkdir()
            (self.home / ".warp-gate" / "token").write_text(TOKEN + "\n")
            self.edit_hub(lambda d: d["gateway"].__setitem__("token", True))
            self.sync()
        header = {"Authorization": f"Bearer {TOKEN}"}
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.servers(harness)
                # The gateway's token, never the vendor's key.
                self.assertEqual(got["dv__github"], {**url("dv__github"), "headers": header})
                self.assertEqual(got["pd__wispr"], {**url("pd__wispr"), "headers": header})
                self.assert_sse_as_it_is(got)
        self.assertNotIn("headers", self.hub_data()["mcpServers"]["pd__wispr"])

    def test_with_the_gateway_off_each_harness_gets_the_vendor_url(self):
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        self.sync()
        got = self.servers("cursor")
        self.assertEqual(got["pd__wispr"], WISPR)
        self.assertEqual(got["dv__github"]["headers"], {"Authorization": "Bearer gh-test"})

    def test_a_harness_own_oauth_key_keeps_an_unmarked_service_off_the_gateway(self):
        # warp-gate refuses a URL entry carrying a harness's own oauth key
        # unless it runs that service's sign-in itself.
        def mark(data):
            data["mcpServers"]["pd__wispr"]["oauth"] = {"clientId": "abc"}
            data["mcpServers"]["dv__github"]["oauth"] = {"clientId": "abc"}
        self.edit_hub(mark)
        self.sync("cursor")
        got = self.servers("cursor")
        self.assertEqual(got["pd__wispr"], url("pd__wispr"))
        self.assertEqual(got["dv__github"]["url"], GITHUB["url"])


class DiscoverTest(HostedCase):
    def test_a_synced_gateway_url_is_never_pulled_over_the_vendor_url(self):
        self.sync()
        findings = self.findings()
        for name in HOSTED:
            self.assertNotIn(name, findings)
        self.run_mcp("discover", "--apply", "--prune")
        servers = self.hub_data()["mcpServers"]
        self.assertEqual(servers["pd__wispr"], {**WISPR, "shared": True})
        self.assertEqual(servers["dv__github"], {**GITHUB, "shared": True})

    def test_nor_after_an_unshare_or_the_gateway_going_off(self):
        self.sync()
        self.edit_hub(lambda d: d["mcpServers"]["pd__wispr"].pop("shared"))
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        self.assertNotIn("pd__wispr", self.findings())
        self.run_mcp("discover", "--apply", "--prune")
        self.assertEqual(self.hub_data()["mcpServers"]["pd__wispr"], WISPR)

    def test_an_edit_to_the_vendor_url_is_pulled_and_stays_shared(self):
        self.sync()
        # Claude's file is read first, so its copy is the one discover sees.
        held = self.raw("claude")
        held["pd__wispr"] = {"url": "https://mcp.wispr.example/v2/mcp"}
        self.write("claude", held)
        self.assertEqual(self.findings()["pd__wispr"], "changed")
        self.run_mcp("discover", "--apply")
        self.assertEqual(self.hub_data()["mcpServers"]["pd__wispr"],
                         {"url": "https://mcp.wispr.example/v2/mcp", "shared": True})

    def test_a_hosted_service_behind_the_single_entry_is_not_an_orphan(self):
        self.set_mode("single")
        (self.home / DESKTOP).unlink()
        self.sync(*HARNESSES)
        findings = self.findings()
        for name in HOSTED:
            self.assertNotIn(name, findings)
        self.run_mcp("discover", "--apply", "--prune")
        for name in HOSTED:
            self.assertIn(name, self.hub_data()["mcpServers"])

    def test_adoption_takes_no_gateway_url(self):
        self.sync()
        self.edit_hub(lambda d: d["mcpServers"].pop("pd__wispr"))
        result = self.sync("--all", "--json")
        self.assertEqual(json.loads(result.stdout)["data"]["adopted"], [])
        self.assertNotIn("pd__wispr", self.hub_data()["mcpServers"])


class VendorAuthKeysTest(HostedCase):
    def test_a_harness_own_vendor_sign_in_does_not_follow_onto_the_gateway_url(self):
        # Codex's bearer_token_env_var and Claude's oauth sign in to the
        # vendor: kept on the gateway entry, Codex would send the vendor's
        # token to the gateway in place of the gateway's own.
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        self.sync()
        codex = self.path_of("codex")
        codex.write_text(codex.read_text().replace(
            "[mcp_servers.pd__wispr]\n",
            '[mcp_servers.pd__wispr]\nbearer_token_env_var = "WISPR_PAT"\n'))
        claude = self.raw("claude")
        claude["pd__wispr"] = {**claude["pd__wispr"], "oauth": {"clientId": "abc"},
                               "alwaysAllow": ["search"]}
        self.write("claude", claude)
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", True))
        with patch.dict(os.environ):
            os.environ.pop("WARP_GATE_HOME", None)
            (self.home / ".warp-gate").mkdir()
            (self.home / ".warp-gate" / "token").write_text(TOKEN + "\n")
            self.edit_hub(lambda d: d["gateway"].__setitem__("token", True))
            result = self.run_mcp("sync", "swe", "--all", "--force", "--no-interactive")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        held = self.raw("codex")["pd__wispr"]
        self.assertEqual(held["url"], url("pd__wispr")["url"])
        self.assertNotIn("bearer_token_env_var", held)
        held = self.raw("claude")["pd__wispr"]
        self.assertEqual(held["url"], url("pd__wispr")["url"])
        self.assertNotIn("oauth", held)
        # The harness's other keys stay.
        self.assertEqual(held["alwaysAllow"], ["search"])


class SingleModeTest(HostedCase):
    def test_the_one_entry_stands_for_each_hosted_service(self):
        self.set_mode("single")
        self.sync()
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.servers(harness)
                self.assertEqual(got["warp-gate"], GATE)
                for name in HOSTED:
                    self.assertNotIn(name, got)
                self.assert_sse_as_it_is(got)

    def test_a_harness_off_the_gateway_gets_the_vendor_url(self):
        self.set_mode("single")
        self.switch_off("cursor", "warp-gate")
        self.sync()
        got = self.servers("cursor")
        self.assertNotIn("warp-gate", got)
        self.assertEqual(got["pd__wispr"], WISPR)


class GatewayOnlyTest(HostedCase):
    def test_a_vendor_url_an_older_sync_wrote_is_swapped_for_the_gateway_url(self):
        # Before hosted services ran on the gateway, a per_server sync
        # wrote each one's vendor URL. The scoped run swaps that unchanged
        # copy for the gateway URL without --force, and touches nothing else.
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", False))
        self.sync()
        held = self.raw("cursor")
        held["pd__wispr"] = {"url": "https://mcp.wispr.example/mine"}
        self.write("cursor", held)
        self.edit_hub(lambda d: d["gateway"].__setitem__("enabled", True))
        before = {h: self.servers(h) for h in HARNESSES}
        result = self.run_mcp("sync", "swe", "--all", "--gateway-only", "--no-interactive")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for harness in HARNESSES:
            with self.subTest(harness=harness):
                got = self.servers(harness)
                self.assertEqual(got["dv__github"], url("dv__github"))
                if harness == "cursor":
                    # A URL the harness changed is its own: it stays.
                    self.assertEqual(got["pd__wispr"], {"url": "https://mcp.wispr.example/mine"})
                else:
                    self.assertEqual(got["pd__wispr"], url("pd__wispr"))
                rest = {n: v for n, v in got.items()
                        if n not in (*HOSTED, "api", "notes")}
                self.assertEqual(rest, {n: v for n, v in before[harness].items()
                                        if n not in (*HOSTED, "api", "notes")})

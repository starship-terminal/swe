"""The Warp-Gate view of the MCP servers page (G30): its data, its writes,
and the per-row sync that must not write beside the warp-gate entry.

Every test runs against a throwaway HOME whose harness configs and hub file
live under it, with a fake ``warp-gate`` on a PATH that holds nothing else
(tests/fixtures/fake_warp_gate.py), so no real LaunchAgent, port or harness
file is ever touched.
"""

import json
import re
import os
import shutil
import socket
import subprocess
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from swe.mcp import cli as mcp_cli
from swe.mcp import gateway_commands as gc
from swe.webapp.pages import PageError, _mcp_gate, mcp

from tests._tempdir import temp_dir
from tests.test_mcp_gateway import SYSTEM_PATH, fake_gate, gate_calls
from tests.test_remote_hub import HubBase
from tests.test_webapp_mcp import REGISTRY, _SyncHome

NOTION_TOKEN = "ntn_GATEVALUE_do_not_leak_1234"


def _port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def svc(sid, **fields):
    """One ``warp-gate services --json`` row."""
    row = {"id": sid, "title": sid, "description": "", "category": "other", "source": "custom",
           "on": False, "gateable": True, "why_not": None, "state": "off", "error": None,
           "tools": None, "tools_unlisted": 0, "indexed_at": None, "expose": "on_demand",
           "keys": [], "calls": 0, "call_errors": 0, "last_call": None}
    return {**row, **fields}


def services_doc(services=(), catalogue=(), port=8478, mode="single", reachable=True):
    return json.dumps({"schema": 1, "data": {
        "endpoint": f"http://127.0.0.1:{port}/mcp", "mode": mode, "reachable": reachable,
        "services": list(services), "catalogue": list(catalogue)}})


class GateHome(_SyncHome):
    """_SyncHome's claude, cursor and codex, a hub with a shared notion and
    an unshared linear, the gateway on in ``single`` mode on a free port,
    and a fake warp-gate (the only thing on PATH)."""

    MODE = "single"
    ENABLED = True

    def setUp(self):
        super().setUp()
        self.port = _port()
        self.gate_path, self.work = fake_gate(temp_dir(self))
        self.answering = {"servers": []}
        for p in (patch.dict(os.environ, {"PATH": self.gate_path, "FAKE_WARP_GATE_DIR": str(self.work)}),
                  patch.object(gc, "_fetch", side_effect=lambda *a, **k: self.answering)):
            p.start()
            self.addCleanup(p.stop)
        self.write_hub(
            {"notion": {"command": "npx", "args": ["notion-mcp"], "shared": True, "type": "productivity",
                        "env": {"NOTION_TOKEN": "${NOTION_TOKEN}"}},
             "linear": {"command": "node", "args": ["/srv/linear.js"], "type": "dev"}},
            {"enabled": self.ENABLED, "port": self.port, "mode": self.MODE})
        self.claude.write_text(json.dumps({"mcpServers": {
            "notion": {"command": "npx", "args": ["notion-mcp"], "env": {"NOTION_TOKEN": NOTION_TOKEN}},
            "linear": {"command": "node", "args": ["/srv/linear.js"]}}}))
        self.cursor.write_text(json.dumps({"mcpServers": {
            "notion": {"command": "npx", "args": ["notion-mcp"], "env": {"NOTION_TOKEN": NOTION_TOKEN}}}}))
        self.codex.write_text('model = "o3"\n')
        self.set_secret("NOTION_TOKEN", NOTION_TOKEN)
        self.ctx = SimpleNamespace(home=self.home, machine={"name": "box"})

    def write_hub(self, servers, gateway):
        self.hub.write_text(json.dumps({"gateway": gateway, "mcpServers": servers}))

    def hub_data(self):
        return json.loads(self.hub.read_text())

    def reply(self, sub, **reply):
        path = self.work / "reply.json"
        replies = json.loads(path.read_text()) if path.exists() else {}
        replies[sub] = reply
        path.write_text(json.dumps(replies))

    def services(self, *rows, **kw):
        self.reply("services", stdout=services_doc(rows, port=self.port, **kw), code=0)

    def calls(self):
        """What swe asked warp-gate to do. Reading the services again for
        the page data after a write is no write, so it is left out, and
        neither is a sync reading a tool index for its allow rules (G36)."""
        return [c for c in gate_calls(self.work) if c[0] != "services"
                and not (c[0] == "tools" and "--refresh" not in c)]

    def get(self):
        return mcp.get(self.ctx, {"view": "gateway"})

    def post(self, action, body):
        return mcp.post(self.ctx, action, body)

    def entry_of(self, path, key="mcpServers"):
        return json.loads(path.read_text()).get(key, {})


class TestGatePayload(GateHome, unittest.TestCase):
    def test_on_and_answering(self):
        self.services(
            svc("notion", title="Notion", category="productivity", on=True, state="running", tools=3,
                keys=[{"name": "NOTION_TOKEN", "saved": True}], source="builtin", calls=4,
                last_call="2026-12-05T15:54:17"),
            svc("linear", category="dev"),
            svc("repl", gateable=False, why_not="stateful"),
            catalogue=[{"id": "dv__supabase", "title": "Supabase", "category": "dev",
                        "addable": False, "why_not": "manual"}])
        d = self.get()
        self.assertEqual(d["state"], "on")
        self.assertEqual(d["settings"], {"enabled": True, "port": self.port, "mode": "single",
                                         "endpoint": f"http://127.0.0.1:{self.port}/mcp"})
        self.assertEqual([s["id"] for s in d["services"]], ["linear", "notion"])
        notion = next(s for s in d["services"] if s["id"] == "notion")
        self.assertEqual((notion["tools"], notion["keys"], notion["calls"]),
                         (3, [{"name": "NOTION_TOKEN", "saved": True}], 4))
        self.assertEqual(notion["places"], ["swe", "claude", "cursor"])
        self.assertEqual([s["id"] for s in d["not_through"]], ["repl"])
        self.assertEqual(d["not_through"][0]["why_not"], "stateful")
        self.assertEqual([c["id"] for c in d["catalogue"]], ["dv__supabase"])
        self.assertEqual([c["id"] for c in d["categories"]],
                         ["all", "dev", "productivity", "research", "social", "search", "other"])
        self.assertEqual([c["label"] for c in d["categories"]][:3], ["All", "Dev", "Productivity"])
        self.assertEqual(d["install"]["command"], _mcp_gate.INSTALL_COMMAND)
        self.assertEqual({r["harness"] for r in d["connected"]}, {"claude", "cursor", "codex"})
        self.assertEqual((d["connected_count"], d["connectable"], d["would_connect"]), (0, 3, 3))
        self.assertTrue(d["can_add"])  # swe mcp gateway add, from G29

    def test_each_service_says_which_section_it_lists_under(self):
        """The hub entry decides Local or Remote; the catalogue's kind does
        for an entry that is not in the hub."""
        servers = self.hub_data()["mcpServers"]
        servers["web"] = {"url": "https://mcp.example.com/mcp", "type": "http"}
        self.write_hub(servers, self.hub_data()["gateway"])
        self.services(svc("web", runs="per_session"), svc("notion", on=True, kind="hosted"),
                      catalogue=[{"id": "hosted", "title": "H", "category": "dev", "addable": True, "kind": "hosted"},
                                 {"id": "built", "title": "B", "category": "dev", "addable": True}])
        d = self.get()
        rows = {r["id"]: r for r in d["services"]}
        self.assertEqual((rows["web"]["remote"], rows["web"]["runs"], rows["notion"]["remote"]),
                         (True, "per_session", False))
        self.assertEqual({c["id"]: c["kind"] for c in d["catalogue"]}, {"hosted": "hosted", "built": None})
        self.assertEqual(d["machine"], "box")

    def test_not_installed_has_no_services_and_says_how_to_install(self):
        with patch.dict(os.environ, {"PATH": SYSTEM_PATH}):
            d = self.get()
        self.assertEqual((d["state"], d["binary"], d["services"], d["catalogue"], d["not_through"]),
                         ("not_installed", False, [], [], []))
        self.assertIn("warp-gate", d["install"]["command"])
        self.assertEqual(self.calls(), [])  # no warp-gate was run

    def test_installed_but_off(self):
        self.write_hub({}, {"enabled": False, "port": self.port})
        self.services(svc("notion"))
        d = self.get()
        self.assertEqual(d["state"], "off")
        self.assertFalse(d["offers"]["switch_on"])
        self.assertFalse(d["offers"]["catalogue_enabled"])
        self.assertEqual([s["id"] for s in d["services"]], ["notion"])

    def test_on_but_not_answering_keeps_the_services_it_last_knew(self):
        self.answering = None
        self.services(svc("notion", on=True, state="idle", tools=3, indexed_at="2026-12-05T15:54:17"))
        d = self.get()
        self.assertEqual((d["state"], d["reachable"], d["settings"]["port"]), ("not_answering", False, self.port))
        self.assertEqual(d["services"][0]["tools"], 3)
        self.assertTrue(d["offers"]["catalogue_enabled"])

    def test_a_warp_gate_that_will_not_list_services_is_an_error_not_an_empty_page(self):
        self.reply("services", stderr="the warp-gate on PATH has no `services` command", code=2)
        d = self.get()
        self.assertEqual(d["state"], "on")
        self.assertEqual(d["services"], [])
        self.assertIn("services", d["error"])

    def test_a_hosted_service_warp_gate_serves_is_offered_like_a_stdio_server(self):
        """swe's share takes a URL entry warp-gate serves, so an off one is
        listed with the services and its On switch works."""
        servers = self.hub_data()["mcpServers"]
        servers["web"] = {"url": "https://mcp.example.com/mcp", "type": "http"}
        self.write_hub(servers, self.hub_data()["gateway"])
        self.services(svc("web"), svc("notion", on=True))
        d = self.get()
        self.assertEqual([s["id"] for s in d["services"]], ["notion", "web"])
        self.assertEqual(d["not_through"], [])

    def test_a_url_entry_share_refuses_is_not_through_the_gate_with_swes_reason(self):
        """A URL marked sse, or one with its own oauth key that warp-gate
        does not sign in to, is not gateable whatever warp-gate says."""
        servers = self.hub_data()["mcpServers"]
        servers["old"] = {"url": "https://old.example.com/sse", "type": "sse"}
        servers["signin"] = {"url": "https://signin.example.com/mcp", "oauth": {"clientId": "x"}}
        servers["both"] = {"command": "node", "url": "https://both.example.com/mcp"}
        self.write_hub(servers, self.hub_data()["gateway"])
        self.services(svc("old"), svc("signin"), svc("both"))
        d = self.get()
        self.assertEqual([(s["id"], s["gateable"], s["why_not"]) for s in d["not_through"]],
                         [("both", False, "invalid"), ("old", False, "sse"),
                          ("signin", False, "oauth")])
        self.assertEqual([s["id"] for s in d["services"]], [])

    def test_a_hosted_service_warp_gate_signs_in_to_is_offered(self):
        servers = self.hub_data()["mcpServers"]
        servers["signin"] = {"url": "https://signin.example.com/mcp", "oauth": {"clientId": "x"}}
        self.write_hub(servers, {**self.hub_data()["gateway"],
                                 "services": {"signin": {"auth": "oauth"}}})
        self.services(svc("signin"))
        self.assertEqual([s["id"] for s in self.get()["services"]], ["signin"])

    def test_warp_gates_own_refusal_keeps_its_reason(self):
        servers = self.hub_data()["mcpServers"]
        servers["web"] = {"url": "https://mcp.example.com/mcp"}
        self.write_hub(servers, self.hub_data()["gateway"])
        self.services(svc("web", gateable=False, why_not="oauth"))
        self.assertEqual([(s["id"], s["why_not"]) for s in self.get()["not_through"]],
                         [("web", "oauth")])

    def test_no_secret_value_is_in_the_payload(self):
        self.services(svc("notion", on=True, keys=[{"name": "NOTION_TOKEN", "saved": True}]))
        for payload in (self.get(), mcp.get(self.ctx, {})):
            self.assertNotIn(NOTION_TOKEN, json.dumps(payload))

    def test_counts_that_are_not_whole_numbers_never_reach_the_page(self):
        """The page puts a count into its HTML as it is."""
        self.services(svc("notion", tools="<img src=x onerror=alert(1)>", tools_unlisted=True,
                          calls=-3, call_errors=2.5))
        row = self.get()["services"][0]
        self.assertEqual((row["tools"], row["tools_unlisted"], row["calls"], row["call_errors"]),
                         (None, None, None, None))
        self.services(svc("notion", tools=4, tools_unlisted=0, calls=7, call_errors=1))
        row = self.get()["services"][0]
        self.assertEqual((row["tools"], row["tools_unlisted"], row["calls"], row["call_errors"]), (4, 0, 7, 1))

    def test_unknown_categories_read_as_other(self):
        self.services(svc("odd", category="made-up"))
        self.assertEqual(self.get()["services"][0]["category"], "other")

    def test_the_page_never_writes_a_file(self):
        self.services(svc("notion"))
        before = self.snapshot()
        self.get()
        mcp.get(self.ctx, {})
        self.assertEqual(self.snapshot(), before)


class TestServerLogos(unittest.TestCase):
    """_mcp_gate.icon_file, ported from WarpGate.logoID: warp-gate's
    ``icon`` first, then swe's own map, the id, the id after its prefix;
    None (the first letter) when the web app ships none of them."""

    def test_the_order_logos_are_picked_in(self):
        f = _mcp_gate.icon_file
        self.assertEqual(f("pd__notion", "github"), "harness-github.svg")  # warp-gate's icon wins
        self.assertEqual(f("so__hn"), "harness-hackernews.svg")  # swe's map
        self.assertEqual(f("openaiDeveloperDocs"), "harness-openai.svg")  # map keys ignore case
        self.assertEqual(f("codex-computer-use"), "harness-codex-color.svg")  # colour first
        self.assertEqual(f("tinyfish"), "harness-tinyfish-color.svg")  # the id itself
        self.assertEqual(f("so__reddit"), "harness-reddit.svg")  # after the prefix
        self.assertEqual(f("rf__youtube", "no-such-logo"), "harness-youtube.svg")  # an icon with no file
        self.assertEqual(f("pd__fathom"), "harness-fathom-color.svg")  # a catalogue logo added later
        self.assertEqual(f("dv__playwright"), "harness-playwright-color.svg")
        for none in ("sources", "constellations", "rf__lazyweb", "pd__wispr", "rf__deepwiki", ""):
            self.assertIsNone(f(none), none)

    def test_an_icon_is_a_logo_id_never_a_path(self):
        for icon in ("../../etc/passwd", "github.svg", "harness-github", "GitHub/../x", 7, None):
            self.assertIsNone(_mcp_gate.icon_file("custom", icon), icon)

    def test_every_hub_server_in_the_brief_resolves(self):
        expected = {
            "so__hn": "hackernews", "so__reddit": "reddit", "so__rss": "rss", "so__telegram": "telegram",
            "so__whatsapp": "whatsapp", "so__x": "x", "rf__youtube": "youtube", "rf__phunt": "producthunt",
            "pd__gcalendar": "googlecalendar", "pd__gdocs": "googledocs", "pd__gdrive": "googledrive",
            "pd__gslides": "googleslides", "node_repl": "nodejs", "codex-computer-use": "codex-color",
            "openaiDeveloperDocs": "openai", "dv__github": "github", "dv__linear": "linear",
            "pd__notion": "notion", "sr__brave": "brave-color", "dv__supabase": "supabase",
            "dv__sentry": "sentry", "dv__vercel": "vercel", "sr__exa": "exa-color", "tinyfish": "tinyfish-color"}
        for sid, logo in expected.items():
            self.assertEqual(_mcp_gate.icon_file(sid), f"harness-{logo}.svg", sid)

    def test_every_logo_the_map_names_is_shipped(self):
        for sid, logo in _mcp_gate.SERVER_LOGOS.items():
            self.assertEqual(sid, sid.lower())
            self.assertIsNotNone(_mcp_gate.icon_file(sid), logo)


class TestGateLogosOnThePage(GateHome, unittest.TestCase):
    def test_services_and_catalogue_take_warp_gates_icon(self):
        self.services(svc("notion", icon="github"), svc("so__reddit"),
                      catalogue=[{"id": "rf__phunt", "title": "Product Hunt", "icon": "producthunt"},
                                 {"id": "dv__playwright", "title": "Playwright", "icon": "playwright"},
                                 {"id": "pd__wispr", "title": "Wispr Flow", "icon": "wispr"}])
        d = self.get()
        icons = {s["id"]: s["icon"] for s in d["services"] + d["catalogue"]}
        self.assertEqual(icons, {"notion": "harness-github.svg", "so__reddit": "harness-reddit.svg",
                                 "rf__phunt": "harness-producthunt.svg",
                                 "dv__playwright": "harness-playwright-color.svg",
                                 "pd__wispr": None})  # no logo shipped: the page draws a letter

    def test_per_harness_rows_carry_the_logo(self):
        rows = {s["name"]: s["icon"] for s in mcp.get(self.ctx, {})["servers"]}
        self.assertEqual((rows["notion"], rows["linear"]), ("harness-notion.svg", "harness-linear.svg"))


class TestAssumeFlags(GateHome, unittest.TestCase):
    """The preview runs swe's own dry run with the G32 --assume flags and
    writes nothing, the hub file included."""

    def test_each_change_is_one_assume_flag(self):
        flags = _mcp_gate._assume_flags
        self.assertEqual(flags({"kind": "install"}), ["--assume-gateway=on"])
        self.assertEqual(flags({"kind": "uninstall"}), ["--assume-gateway=off"])
        self.assertEqual(flags({"kind": "mode", "value": "single"}), ["--assume-mode=single"])
        self.assertEqual(flags({"kind": "service", "id": "notion", "on": True}), ["--assume-shared=notion"])
        self.assertEqual(flags({"kind": "service", "id": "notion", "on": False}), ["--assume-unshared=notion"])

    def test_a_preview_passes_them_to_a_dry_run_and_touches_no_global(self):
        seen = []
        real = mcp_cli._sync

        def spy(args, report, *a, **k):
            seen.append((list(args), mcp_cli.MCP_SOURCE_FILE))
            return real(args, report, *a, **k)
        hub = mcp_cli.MCP_SOURCE_FILE
        before = self.hub.read_bytes()
        with patch.object(mcp_cli, "_sync", side_effect=spy):
            self.post("gateway_preview", {"change": {"kind": "mode", "value": "per_server"}})
        args, path = seen[0]
        self.assertIn("--dry-run", args)
        self.assertIn("--assume-mode=per_server", args)
        self.assertEqual(path, hub)  # no module global was swapped
        self.assertEqual(self.hub.read_bytes(), before)

    def test_a_hub_file_that_will_not_parse_is_reported_not_raised(self):
        self.hub.write_text("{not json")
        d = self.get()
        self.assertEqual((d["state"], d["services"]), ("unreadable", []))
        self.assertTrue(d["error"])

    def test_a_hub_that_breaks_after_the_status_read_is_still_unreadable(self):
        from swe.configuration import CorruptConfigurationError

        real, calls = gc.current_settings, []

        def second_read_breaks():
            # gateway_status() reads the settings first; the page's own
            # read of the sign-in marks is the second.
            calls.append(1)
            if len(calls) == 2:
                raise CorruptConfigurationError("mcp.json: not JSON")
            return real()

        with patch.object(gc, "current_settings", side_effect=second_read_breaks):
            d = self.get()
        self.assertEqual(len(calls), 2)
        self.assertEqual((d["state"], d["services"]), ("unreadable", []))

    def test_a_command_that_raises_is_a_failure_with_its_message(self):
        def boom():
            raise OSError("disk gone")
        code, out, err = _mcp_gate._capture(boom)
        self.assertEqual(code, 1)
        self.assertIn("disk gone", err)

    def test_a_capture_keeps_what_another_thread_prints_out_of_the_error_text(self):
        """The redirect swaps the process's streams, so a page read on
        another thread (a parse warning) must reach the real stream, not the
        write's error text."""
        import io
        import sys
        import threading

        def command():
            def noise():
                print("a parse warning from a page read", file=sys.stderr)
                print("and some stdout", file=sys.stdout)
            t = threading.Thread(target=noise)
            t.start()
            t.join()
            print("sync stopped at cursor", file=sys.stderr)
            return 1

        real_out, real_err = io.StringIO(), io.StringIO()
        with patch.object(sys, "stdout", real_out), patch.object(sys, "stderr", real_err):
            code, out, err = _mcp_gate._capture(command)
        self.assertEqual((code, out.strip(), err.strip()), (1, "", "sync stopped at cursor"))
        self.assertIn("parse warning", real_err.getvalue())
        self.assertIn("some stdout", real_out.getvalue())

    def test_a_hub_entry_with_neither_command_nor_url_is_invalid(self):
        servers = self.hub_data()["mcpServers"]
        servers["empty"] = {"type": "dev"}
        self.write_hub(servers, self.hub_data()["gateway"])
        self.services(svc("empty"))
        self.assertEqual([(s["id"], s["why_not"]) for s in self.get()["not_through"]], [("empty", "invalid")])


class TestOffers(unittest.TestCase):
    """What the page offers, for every combination of what decides it: the
    state of the gateway, the mode, and a harness that is supported or not,
    switched off or not, connected or not."""

    def expected_row(self, state, mode, supported, off, connected):
        """The rule, written the other way round from ``offers``."""
        if not supported:
            return "unsupported"
        if state == "not_installed":
            return "blocked"
        if connected:
            return "connected"
        if off:
            return "off"
        running = state in ("on", "not_answering")
        return "connect" if running and mode == "single" else "would"

    def test_every_combination(self):
        count = 0
        for state, mode, supported, off, connected in product(
                ("not_installed", "off", "not_answering", "on"), ("per_server", "single"),
                (True, False), (True, False), (True, False)):
            got = _mcp_gate.offers(state, mode, supported, off, connected)
            self.assertEqual(got["row"], self.expected_row(state, mode, supported, off, connected),
                             (state, mode, supported, off, connected))
            self.assertEqual(got["switch"], state != "not_installed")
            self.assertEqual(got["switch_on"], state in ("not_answering", "on"))
            self.assertEqual(got["catalogue_enabled"], got["switch_on"])
            # The mode can be set whenever warp-gate is there to ask.
            self.assertEqual(got["mode_control"], state != "not_installed")
            count += 1
        self.assertEqual(count, 64)

    def test_the_four_situations(self):
        for binary, enabled, reachable in product((None, "/bin/warp-gate"), (True, False), (True, False)):
            want = ("not_installed" if not binary else "off" if not enabled
                    else "on" if reachable else "not_answering")
            self.assertEqual(_mcp_gate.derive_state(binary, enabled, reachable), want)


class TestPayloadOffersFollowTheHub(GateHome, unittest.TestCase):
    def test_connect_rows_for_each_harness_in_each_mode(self):
        self.services(svc("notion", on=True))
        rows = self.get()["offers"]["connect_rows"]
        self.assertEqual(rows, {"claude": "connect", "cursor": "connect", "codex": "connect"})
        mcp_cli._mark_disabled("cursor", "warp-gate", None)
        self.assertEqual(self.get()["offers"]["connect_rows"]["cursor"], "off")
        with patch.object(mcp_cli, "takes_remote", side_effect=lambda t: t != "codex"):
            self.assertEqual(self.get()["offers"]["connect_rows"]["codex"], "unsupported")
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        self.assertEqual(self.get()["offers"]["connect_rows"]["claude"], "would")
        self.assertTrue(self.get()["offers"]["mode_control"])


class TestChanges(GateHome, unittest.TestCase):
    """gateway_preview and gateway_apply: the sync that follows a change is
    previewed with swe's own dry run and the ``--assume-*`` flags, and
    applied only with that preview's fingerprint."""

    MODE = "per_server"
    ENABLED = False

    def change(self, **change):
        return {"change": change}

    def hold_gateway_urls(self):
        """claude and cursor hold notion as the gateway URL an earlier share
        wrote, so turning it off has a real write to make in each."""
        url = {"url": f"http://127.0.0.1:{self.port}/mcp/notion"}
        self.claude.write_text(json.dumps({"mcpServers": {"notion": url,
                                                          "linear": {"command": "node", "args": ["/srv/linear.js"]}}}))
        self.cursor.write_text(json.dumps({"mcpServers": {"notion": url}}))

    def preview(self, **change):
        return self.post("gateway_preview", self.change(**change))

    def apply(self, plan, **change):
        return self.post("gateway_apply", {"change": change, "fingerprint": plan["fingerprint"]})

    def test_a_preview_changes_no_file(self):
        before = self.snapshot()
        for change in ({"kind": "install"}, {"kind": "mode", "value": "single"},
                       {"kind": "service", "id": "linear", "on": True}):
            self.preview(**change)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])  # no warp-gate ran either

    def test_install_previews_the_whole_sync_then_runs_it(self):
        plan = self.preview(kind="install")
        self.assertTrue(plan["sync"])
        claude = next(r for r in plan["harnesses"] if r["harness"] == "claude")
        # per_server mode: notion becomes its gateway URL in the harnesses holding it.
        self.assertIn("notion", claude["updated"])
        self.assertTrue(plan["files"])
        reply = self.apply(plan, kind="install")
        self.assertEqual(reply["failed"], [])
        self.assertEqual([c[0] for c in self.calls()], ["install"])
        self.assertTrue(self.hub_data()["gateway"]["enabled"])
        self.assertEqual(self.entry_of(self.claude)["notion"],
                         {"url": f"http://127.0.0.1:{self.port}/mcp/notion"})
        self.assertEqual(reply["gate"]["settings"]["enabled"], True)

    def test_a_stale_fingerprint_refuses_and_changes_nothing(self):
        plan = self.preview(kind="install")
        before = self.snapshot()
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": {"kind": "install"}, "fingerprint": "0" * 64})
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "plan_changed"))
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": {"kind": "install"}})
        self.assertEqual(caught.exception.code, "no_fingerprint")
        # A config edited between the preview and the apply is a new plan.
        self.cursor.write_text(json.dumps({"mcpServers": {}}))
        with self.assertRaises(PageError) as caught:
            self.apply(plan, kind="install")
        self.assertEqual(caught.exception.code, "plan_changed")
        self.assertEqual(self.calls(), [])
        self.assertEqual({p: b for p, b in self.snapshot().items() if p != self.cursor},
                         {p: b for p, b in before.items() if p != self.cursor})

    def test_a_service_switch_in_per_server_mode_syncs_only_that_service_in_every_harness(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        plan = self.preview(kind="service", id="linear", on=True)
        self.assertEqual([r["harness"] for r in plan["harnesses"]], ["claude", "cursor", "codex"])
        claude = plan["harnesses"][0]
        self.assertEqual(claude["updated"], ["linear"])
        for row in plan["harnesses"]:  # nothing but linear is in any list
            self.assertLessEqual(set(row["added"] + row["updated"] + row["pruned"]), {"linear"})
        self.assertNotIn("linear", self.hub_data()["mcpServers"]["linear"].get("shared", []))
        reply = self.apply(plan, kind="service", id="linear", on=True)
        self.assertEqual(reply["failed"], [])
        self.assertTrue(self.hub_data()["mcpServers"]["linear"]["shared"])
        self.assertEqual(self.entry_of(self.claude)["linear"], {"url": f"http://127.0.0.1:{self.port}/mcp/linear"})
        self.assertEqual(self.entry_of(self.cursor)["notion"].get("command"), "npx")  # not asked
        off = self.preview(kind="service", id="linear", on=False)
        self.apply(off, kind="service", id="linear", on=False)
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["linear"])
        self.assertEqual(self.entry_of(self.claude)["linear"]["command"], "node")

    def test_turning_a_service_off_in_single_mode_gives_each_connected_harness_its_own_copy(self):
        """warp-gate stops serving it, so the one entry no longer reaches
        it: the sync after the change writes the copy, and the preview
        (``--assume-unshared``) lists it before anything is changed."""
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "single"})
        entry = {"url": f"http://127.0.0.1:{self.port}/mcp"}
        self.claude.write_text(json.dumps({"mcpServers": {"warp-gate": entry}}))
        self.cursor.write_text(json.dumps({"mcpServers": {"warp-gate": entry}}))
        plan = self.preview(kind="service", id="notion", on=False)
        self.assertTrue(plan["sync"])
        self.assertIsNone(plan["error"])
        by = {r["harness"]: r for r in plan["harnesses"]}
        self.assertEqual((by["claude"]["added"], by["cursor"]["added"]), (["notion"], ["notion"]))
        self.assertTrue(self.hub_data()["mcpServers"]["notion"]["shared"])  # nothing changed yet
        self.assertNotIn("notion", self.entry_of(self.claude))
        reply = self.apply(plan, kind="service", id="notion", on=False)
        self.assertEqual((reply["error"], reply["failed"]), (None, []))
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["notion"])
        for path in (self.claude, self.cursor):
            self.assertEqual(self.entry_of(path)["notion"]["command"], "npx")
            self.assertIn("warp-gate", self.entry_of(path))  # the entry stays
        # And back on: the copies the entry now covers are taken out.
        on = self.preview(kind="service", id="notion", on=True)
        self.assertEqual({r["harness"]: r["removed"] for r in on["harnesses"]}["claude"], ["notion"])
        self.apply(on, kind="service", id="notion", on=True)
        self.assertNotIn("notion", self.entry_of(self.claude))
        self.assertNotIn("notion", self.entry_of(self.cursor))

    def test_a_service_switch_syncs_only_that_service(self):
        """``--only`` keeps every other server's file entry as it is."""
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "single"})
        entry = {"url": f"http://127.0.0.1:{self.port}/mcp"}
        self.claude.write_text(json.dumps({"mcpServers": {
            "warp-gate": entry, "linear": {"command": "node", "args": ["/my/own/linear"]}}}))
        plan = self.preview(kind="service", id="notion", on=False)
        self.apply(plan, kind="service", id="notion", on=False)
        self.assertEqual(self.entry_of(self.claude)["linear"]["args"], ["/my/own/linear"])

    def test_a_service_switch_with_the_gateway_off_changes_only_the_hub(self):
        plan = self.preview(kind="service", id="linear", on=True)
        self.assertFalse(plan["sync"])
        self.apply(plan, kind="service", id="linear", on=True)
        self.assertTrue(self.hub_data()["mcpServers"]["linear"]["shared"])

    def test_a_failed_sync_leaves_the_hub_switch_and_names_the_harnesses(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        self.hold_gateway_urls()
        plan = self.preview(kind="service", id="notion", on=False)
        real = mcp_cli.get_tool_saver

        def saver(tool):
            if tool == "cursor":
                return lambda servers, path: (_ for _ in ()).throw(OSError("disk full"))
            return real(tool)
        with patch.object(mcp_cli, "get_tool_saver", side_effect=saver):
            reply = self.apply(plan, kind="service", id="notion", on=False)
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["notion"])  # the hub did change
        self.assertTrue(reply["error"])
        self.assertEqual([f["harness"] for f in reply["failed"]], ["cursor", "codex"])
        self.assertIn("disk full", reply["failed"][0]["error"])
        # claude's own file did change; cursor is where it stopped, codex was never reached.
        self.assertEqual(self.entry_of(self.claude)["notion"]["command"], "npx")

    def test_a_mode_change_previews_the_gateway_sync_and_a_narrowed_one_would_keep_the_entry(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        plan = self.preview(kind="mode", value="single")
        claude = next(r for r in plan["harnesses"] if r["harness"] == "claude")
        self.assertEqual(claude["entry"], "added")
        self.assertEqual(claude["services"], ["notion"])
        self.assertEqual(claude["removed"], ["notion"])
        reply = self.apply(plan, kind="mode", value="single")
        self.assertEqual(reply["failed"], [])
        self.assertEqual(self.hub_data()["gateway"]["mode"], "single")
        self.assertEqual(self.entry_of(self.claude)["warp-gate"],
                         {"url": f"http://127.0.0.1:{self.port}/mcp"})
        self.assertNotIn("notion", self.entry_of(self.claude))
        # Back: one entry per service again, and the warp-gate entry goes.
        back = self.preview(kind="mode", value="per_server")
        self.apply(back, kind="mode", value="per_server")
        self.assertNotIn("warp-gate", self.entry_of(self.claude))
        self.assertEqual(self.entry_of(self.claude)["notion"], {"url": f"http://127.0.0.1:{self.port}/mcp/notion"})

    def test_a_mode_change_syncs_the_gateway_entries_and_offers_the_catch_up_apart(self):
        """Cursor never got linear and codex holds nothing: a full sync
        would add linear to both. The mode change does not, unless asked."""
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        plan = self.preview(kind="mode", value="single")
        self.assertEqual(plan["services"], ["notion"])
        rows = {r["harness"]: r for r in plan["harnesses"]}
        self.assertEqual((rows["cursor"]["entry"], rows["cursor"]["removed"], rows["cursor"]["added"]),
                         ("added", ["notion"], []))
        self.assertFalse(rows["cursor"]["local_only"])
        catch_up = {r["harness"]: r for r in plan["catch_up"]["harnesses"]}
        self.assertIsNone(plan["catch_up"]["error"])
        self.assertEqual(catch_up["cursor"]["added"], ["linear"])
        self.assertEqual(catch_up["codex"]["added"], ["linear"])
        self.assertNotIn("claude", catch_up)
        reply = self.apply(plan, kind="mode", value="single")
        self.assertEqual(reply["failed"], [])
        self.assertEqual(set(self.entry_of(self.cursor)), {"warp-gate"})
        # Ticked: the same change back also brings the rest in.
        back = self.preview(kind="mode", value="per_server")
        self.assertEqual({r["harness"] for r in back["catch_up"]["harnesses"]}, {"cursor", "codex"})
        reply = self.post("gateway_apply", {"change": {"kind": "mode", "value": "per_server"},
                                            "fingerprint": back["fingerprint"], "catch_up": True})
        self.assertEqual(reply["failed"], [])
        self.assertEqual(set(self.entry_of(self.cursor)), {"notion", "linear"})

    def test_the_catch_up_box_takes_a_boolean_and_only_where_a_catch_up_was_offered(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        plan = self.preview(kind="mode", value="single")
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": {"kind": "mode", "value": "single"},
                                        "fingerprint": plan["fingerprint"], "catch_up": "yes"})
        self.assertEqual(caught.exception.status, 422)
        # The full sync a ticked box left owed has no catch-up of its own.
        plan = self.preview(kind="sync")
        self.assertNotIn("catch_up", plan)
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": {"kind": "sync"},
                                        "fingerprint": plan["fingerprint"], "catch_up": True})
        self.assertEqual(caught.exception.code, "no_catch_up")
        self.assertEqual(self.calls(), [])

    def test_a_catch_up_that_would_stop_cannot_be_ticked(self):
        self.write_hub({**self.hub_data()["mcpServers"],
                        "sentry": {"command": "node", "env": {"K": "${SENTRY_KEY}"}}},
                       {"enabled": True, "port": self.port, "mode": "per_server"})
        plan = self.preview(kind="mode", value="single")
        self.assertIsNone(plan["error"])
        self.assertIn("SENTRY_KEY", plan["catch_up"]["error"])
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": {"kind": "mode", "value": "single"},
                                        "fingerprint": plan["fingerprint"], "catch_up": True})
        self.assertEqual(caught.exception.code, "catch_up_failed")
        self.assertEqual(self.hub_data()["gateway"]["mode"], "per_server")

    def test_install_syncs_the_gateway_entries_and_offers_the_catch_up_apart(self):
        """Cursor never got linear and codex holds nothing: the full sync
        would add linear to both. Turning the gateway on does not, unless
        the box is ticked."""
        plan = self.preview(kind="install")
        rows = {r["harness"]: r for r in plan["harnesses"]}
        self.assertEqual(rows["cursor"]["updated"], ["notion"])
        self.assertEqual(rows["cursor"]["added"], [])
        catch_up = {r["harness"]: r for r in plan["catch_up"]["harnesses"]}
        self.assertEqual(catch_up["cursor"]["added"], ["linear"])
        self.assertEqual(sorted(catch_up["codex"]["added"]), ["linear", "notion"])
        self.apply(plan, kind="install")
        self.assertEqual(self.entry_of(self.cursor),
                         {"notion": {"url": f"http://127.0.0.1:{self.port}/mcp/notion"}})
        self.assertEqual(self.codex.read_text(), 'model = "o3"\n')
        # Off again, ticked: the full sync also brings linear in.
        off = self.preview(kind="uninstall")
        self.assertIn("cursor", {r["harness"] for r in off["catch_up"]["harnesses"]})
        reply = self.post("gateway_apply", {"change": {"kind": "uninstall"},
                                            "fingerprint": off["fingerprint"], "catch_up": True})
        self.assertEqual(reply["failed"], [])
        self.assertEqual(set(self.entry_of(self.cursor)), {"notion", "linear"})
        self.assertEqual(self.entry_of(self.cursor)["notion"]["command"], "npx")

    def test_a_service_switch_syncs_that_service_gateway_entries_alone(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        self.hold_gateway_urls()
        seen = []
        real_sync = mcp_cli._sync

        def spy(args, report, *a, **k):
            seen.append(list(args))
            return real_sync(args, report, *a, **k)
        with patch.object(mcp_cli, "_sync", side_effect=spy):
            plan = self.preview(kind="service", id="linear", on=True)
        self.assertTrue(all("--only=linear" in a for a in seen))
        self.assertTrue(any("--gateway-only" in a for a in seen))
        rows = {r["harness"]: r for r in plan["harnesses"]}
        self.assertEqual(rows["claude"]["updated"], ["linear"])
        # Cursor and codex were never given linear: that is catch-up.
        catch_up = {r["harness"]: r for r in plan["catch_up"]["harnesses"]}
        self.assertEqual((catch_up["cursor"]["added"], catch_up["codex"]["added"]), (["linear"], ["linear"]))
        self.assertEqual({n for r in catch_up.values() for k in ("added", "updated", "removed") for n in r[k]},
                         {"linear"})
        self.apply(plan, kind="service", id="linear", on=True)
        self.assertEqual(self.entry_of(self.claude)["linear"],
                         {"url": f"http://127.0.0.1:{self.port}/mcp/linear"})
        self.assertNotIn("linear", self.entry_of(self.cursor))
        # Ticked, turning it off also gives cursor and codex linear's own copy.
        off = self.preview(kind="service", id="linear", on=False)
        reply = self.post("gateway_apply", {"change": {"kind": "service", "id": "linear", "on": False},
                                            "fingerprint": off["fingerprint"], "catch_up": True})
        self.assertEqual(reply["failed"], [])
        self.assertEqual(self.entry_of(self.cursor)["linear"]["command"], "node")
        self.assertEqual(self.entry_of(self.claude)["linear"]["command"], "node")
        self.assertEqual(self.entry_of(self.cursor)["notion"],
                         {"url": f"http://127.0.0.1:{self.port}/mcp/notion"})

    def test_a_service_sync_still_owed_runs_its_gateway_entries_alone(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        seen = []
        real_sync = mcp_cli._sync

        def spy(args, report, *a, **k):
            seen.append(list(args))
            return real_sync(args, report, *a, **k)
        with patch.object(mcp_cli, "_sync", side_effect=spy):
            plan = self.preview(kind="sync", id="notion", scope="gateway")
        self.assertIn("catch_up", plan)
        self.assertTrue(all("--only=notion" in a and "--force" not in a for a in seen[:1]))
        self.assertIn("--gateway-only", seen[0])

    def test_a_mode_change_still_owed_runs_the_gateway_entries_alone(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "single"})
        plan = self.preview(kind="sync", scope="gateway")
        self.assertIn("catch_up", plan)
        self.apply(plan, kind="sync", scope="gateway")
        self.assertEqual(set(self.entry_of(self.cursor)), {"warp-gate"})

    def test_a_mode_change_with_the_gateway_off_names_no_sync(self):
        """`swe mcp gateway mode` names no sync while the gateway is off, so
        no preview is promised: the mode is set and the note says files
        change when Warp-Gate is turned on."""
        before = {p: b for p, b in self.snapshot().items() if p != self.hub}
        plan = self.preview(kind="mode", value="single")
        self.assertFalse(plan["sync"])
        self.assertIn("turned on", plan["note"])
        reply = self.apply(plan, kind="mode", value="single")
        self.assertFalse(reply["sync"])
        self.assertEqual(self.hub_data()["gateway"]["mode"], "single")
        self.assertEqual({p: b for p, b in self.snapshot().items() if p != self.hub}, before)

    def test_the_sync_a_failed_change_still_owes_can_be_run_again_by_itself(self):
        """A second uninstall of a gateway that is already off names no
        sync, so the page runs the owed one as a change of its own: the same
        sync from the hub as it is, with no warp-gate command."""
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": False, "port": self.port, "mode": "per_server"})
        self.claude.write_text(json.dumps({"mcpServers": {
            "notion": {"url": f"http://127.0.0.1:{self.port}/mcp/notion"}}}))
        plan = self.preview(kind="sync")
        claude = next(r for r in plan["harnesses"] if r["harness"] == "claude")
        self.assertIn("notion", claude["updated"])
        reply = self.apply(plan, kind="sync")
        self.assertEqual(reply["failed"], [])
        self.assertEqual(self.calls(), [])  # no install or uninstall ran
        self.assertEqual(self.entry_of(self.claude)["notion"]["command"], "npx")

    def test_uninstall_puts_each_shared_server_back(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "single"})
        self.apply(self.preview(kind="mode", value="single"), kind="mode", value="single")
        self.apply(self.preview(kind="mode", value="per_server"), kind="mode", value="per_server")
        plan = self.preview(kind="uninstall")
        self.apply(plan, kind="uninstall")
        self.assertFalse(self.hub_data()["gateway"]["enabled"])
        self.assertEqual(self.entry_of(self.claude)["notion"]["command"], "npx")

    def test_install_and_uninstall_need_warp_gate(self):
        with patch.dict(os.environ, {"PATH": SYSTEM_PATH}):
            for action, body in (("gateway_preview", {"change": {"kind": "install"}}),
                                 ("gateway_apply", {"change": {"kind": "uninstall"}, "fingerprint": "x"})):
                with self.assertRaises(PageError) as caught:
                    self.post(action, body)
                self.assertEqual((caught.exception.status, caught.exception.code), (409, "not_installed"))

    def test_bad_changes_are_refused(self):
        for body in ({}, {"change": 3}, {"change": {"kind": "explode"}}, {"change": {"kind": "mode", "value": "both"}},
                     {"change": {"kind": "service", "id": "linear"}},
                     {"change": {"kind": "service", "id": "ghost", "on": True}}):
            with self.assertRaises(PageError, msg=body):
                self.post("gateway_preview", body)

    def test_nothing_the_page_says_holds_a_secret_value(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        plan = self.preview(kind="mode", value="single")
        reply = self.apply(plan, kind="mode", value="single")
        self.assertNotIn(NOTION_TOKEN, json.dumps([plan, reply]))

    def test_nothing_the_page_says_holds_a_secret_value_for_an_install_either(self):
        plan = self.preview(kind="install")  # per_server: notion becomes its gateway URL
        reply = self.apply(plan, kind="install")
        self.assertTrue(any("notion" in r["updated"] for r in plan["harnesses"]))
        self.assertNotIn(NOTION_TOKEN, json.dumps([plan, reply, self.get()]))

    def test_a_preview_that_could_not_finish_cannot_be_applied(self):
        """A dry run that stops (a service's key is not saved) would have
        the sync after the change stop the same way, leaving a harness
        holding an entry the change took away. Its own fingerprint matches,
        so apply refuses on the error."""
        from swe.mcp.secrets import remove_secret

        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        self.apply(self.preview(kind="mode", value="single"), kind="mode", value="single")
        # Turning the gateway off hands each harness notion's own copy back,
        # which cannot be written without its key.
        remove_secret("NOTION_TOKEN")
        asked = self.calls()
        plan = self.preview(kind="uninstall")
        self.assertTrue(plan["error"])
        before = self.snapshot()
        with self.assertRaises(PageError) as caught:
            self.apply(plan, kind="uninstall")
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "plan_failed"))
        self.assertIn(plan["error"], str(caught.exception))
        self.assertEqual(self.calls(), asked)  # warp-gate was never asked
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.hub_data()["gateway"]["enabled"])
        self.assertEqual(self.hub_data()["gateway"]["mode"], "single")

    def test_a_service_sync_that_failed_can_be_run_again_for_that_service_alone(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        self.hold_gateway_urls()
        change = {"kind": "service", "id": "notion", "on": False}
        plan = self.preview(**change)
        real = mcp_cli.get_tool_saver

        def saver(tool):
            if tool == "cursor":
                return lambda servers, path: (_ for _ in ()).throw(OSError("disk full"))
            return real(tool)
        with patch.object(mcp_cli, "get_tool_saver", side_effect=saver):
            reply = self.apply(plan, **change)
        self.assertEqual([f["harness"] for f in reply["failed"]], ["cursor", "codex"])
        self.assertIn("url", self.entry_of(self.cursor)["notion"])  # it stopped there
        # What the page owes is that service's sync: the hub as it is, no assumption.
        seen = []
        real_sync = mcp_cli._sync

        def spy(args, report, *a, **k):
            seen.append(list(args))
            return real_sync(args, report, *a, **k)
        with patch.object(mcp_cli, "_sync", side_effect=spy):
            retry = self.preview(kind="sync", id="notion")
        self.assertTrue(all("--only=notion" in a and "--force" in a and "--dry-run" in a for a in seen))
        self.assertFalse(any(x.startswith("--assume-") for a in seen for x in a))
        # (a forced sync may also list a harness that took its write already)
        self.assertLessEqual({"cursor", "codex"}, {r["harness"] for r in retry["harnesses"] if r["changes"]})
        done = self.apply(retry, kind="sync", id="notion")
        self.assertEqual((done["error"], done["failed"]), (None, []))
        self.assertEqual(self.entry_of(self.cursor)["notion"]["command"], "npx")
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["notion"])  # the hub was not touched
        self.assertEqual(self.calls(), [])  # and warp-gate was not asked again
        with self.assertRaises(PageError):  # a sync of a service the hub lacks
            self.preview(kind="sync", id="ghost")

    def test_turning_a_service_off_with_a_key_not_saved_changes_the_hub_flag_alone(self):
        """Kai's rule: with the gateway on, either mode, and a key of the
        service not saved, the copy the sync would write could not be built.
        Only the hub flag changes, no sync is owed, and the note names the
        keys. On, or off with every key saved, keeps preview-and-sync."""
        from swe.mcp.secrets import remove_secret, set_secret as keep_secret

        for mode in ("single", "per_server"):
            with self.subTest(mode=mode):
                servers = self.hub_data()["mcpServers"]
                servers["notion"] = {"command": "npx", "args": ["notion-mcp"], "shared": True, "type": "productivity",
                                     "env": {"NOTION_TOKEN": "${NOTION_TOKEN}", "NOTION_PAGE": "${NOTION_PAGE}",
                                             "NOTION_ROOT": "${NOTION_ROOT}"}}
                self.write_hub(servers, {"enabled": True, "port": self.port, "mode": mode})
                keep_secret("NOTION_TOKEN", NOTION_TOKEN)
                keep_secret("NOTION_PAGE", "page-id-value")
                remove_secret("NOTION_ROOT")
                remove_secret("NOTION_TOKEN")
                files = {p: b for p, b in self.snapshot().items() if p != self.hub}
                plan = self.preview(kind="service", id="notion", on=False)
                self.assertFalse(plan["sync"])
                self.assertIsNone(plan["error"])
                self.assertEqual(plan["note"],
                                 "Off. Not added to your harnesses until you save NOTION_ROOT, NOTION_TOKEN.")
                reply = self.apply(plan, kind="service", id="notion", on=False)
                self.assertEqual((reply["sync"], reply["error"], reply["failed"]), (False, None, []))
                self.assertEqual(reply["note"], plan["note"])
                self.assertNotIn("shared", self.hub_data()["mcpServers"]["notion"])  # the hub flag changed
                self.assertEqual({p: b for p, b in self.snapshot().items() if p != self.hub}, files)
                self.assertEqual(self.calls(), [])
                self.assertNotIn("page-id-value", json.dumps([plan, reply]))
                # Turning it on keeps the preview-and-sync path. It hands no
                # harness a copy, so the missing keys do not stop it.
                on = self.preview(kind="service", id="notion", on=True)
                self.assertTrue(on["sync"])
                self.assertIsNone(on["error"])
                keep_secret("NOTION_TOKEN", NOTION_TOKEN)
                keep_secret("NOTION_ROOT", "root-value")
                again = self.preview(kind="service", id="notion", on=True)
                self.assertTrue(again["sync"])
                self.assertIsNone(again["error"])

    def test_turning_a_service_off_with_every_key_saved_keeps_the_sync(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "single"})
        plan = self.preview(kind="service", id="notion", on=False)  # NOTION_TOKEN is saved in GateHome
        self.assertTrue(plan["sync"])
        self.assertIsNone(plan["note"])

    def test_a_hub_that_is_not_what_the_preview_assumed_stops_before_the_sync(self):
        """The change is made, but the sync would write what the sheet never
        showed: it stops, names every harness it did not reach, and the
        strip can finish it from a fresh preview."""
        change = {"kind": "install"}
        plan = self.preview(**change)
        real = _mcp_gate._gateway_cli

        def other_mode(argv):
            code, data, err = real(argv)
            self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "single"})
            return code, data, err
        files = {p: b for p, b in self.snapshot().items() if p != self.hub}
        with patch.object(_mcp_gate, "_gateway_cli", side_effect=other_mode):
            reply = self.apply(plan, **change)
        self.assertIn("not what the preview assumed", reply["error"])
        self.assertIn("its mode", reply["error"])
        self.assertEqual([f["harness"] for f in reply["failed"]], ["claude", "cursor", "codex"])
        self.assertEqual({p: b for p, b in self.snapshot().items() if p != self.hub}, files)  # no harness file written

    def test_drift_is_what_the_change_does_not_explain(self):
        before = _mcp_gate._settings_now()
        self.assertIsNone(_mcp_gate._drift({"kind": "sync"}, before))
        # The gateway is off here: an install should have turned it on, an uninstall of one that was on, off.
        self.assertIn("whether the gateway is on", _mcp_gate._drift({"kind": "install"}, before) or "")
        self.assertIsNone(_mcp_gate._drift({"kind": "uninstall"}, {**before, "enabled": True}))
        self.assertIn("which services are shared",
                      _mcp_gate._drift({"kind": "service", "id": "linear", "on": True}, before) or "")


class TestConnect(GateHome, unittest.TestCase):
    def test_connect_and_disconnect_sync_the_one_harness(self):
        mcp_cli._mark_disabled("cursor", "warp-gate", None)
        reply = self.post("gateway_connect", {"harnesses": ["cursor"], "connect": True})
        self.assertEqual((reply["synced"], reply["failed"]), (["cursor"], []))
        self.assertEqual(self.entry_of(self.cursor)["warp-gate"], {"url": f"http://127.0.0.1:{self.port}/mcp"})
        self.assertNotIn("notion", self.entry_of(self.cursor))
        self.assertEqual(reply["harnesses"][0]["connected"], True)
        self.assertEqual(next(r for r in reply["gate"]["connected"] if r["harness"] == "cursor")["connected"], True)
        back = self.post("gateway_connect", {"harnesses": ["cursor"], "connect": False})
        self.assertEqual(back["synced"], ["cursor"])
        self.assertNotIn("warp-gate", self.entry_of(self.cursor))
        self.assertEqual(self.entry_of(self.cursor)["notion"]["command"], "npx")  # its own copy

    def test_a_failed_harness_is_named_with_its_reason(self):
        real = mcp_cli.get_tool_saver

        def saver(tool):
            if tool == "cursor":
                return lambda servers, path: (_ for _ in ()).throw(OSError("read-only"))
            return real(tool)
        with patch.object(mcp_cli, "get_tool_saver", side_effect=saver):
            reply = self.post("gateway_connect", {"harnesses": ["cursor"], "connect": True})
        self.assertEqual([f["harness"] for f in reply["failed"]], ["cursor"])
        self.assertIn("read-only", reply["failed"][0]["error"])
        # The switch is put back, so the list never says what the file does not.
        self.assertEqual(next(r for r in reply["gate"]["connected"] if r["harness"] == "cursor")["connected"], False)

    def test_in_per_server_mode_only_the_switch_changes(self):
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": True, "port": self.port, "mode": "per_server"})
        before = {p: b for p, b in self.snapshot().items() if p != self.hub}
        reply = self.post("gateway_connect", {"harnesses": ["cursor"], "connect": False})
        self.assertEqual((reply["synced"], reply["targets"]), ([], []))
        self.assertEqual({p: b for p, b in self.snapshot().items() if p != self.hub}, before)
        self.assertTrue(next(r for r in reply["harnesses"] if r["harness"] == "cursor")["off"])

    def test_a_harness_that_takes_local_servers_only_is_refused(self):
        with patch.object(mcp_cli, "takes_remote", side_effect=lambda t: t != "codex"):
            with self.assertRaises(PageError) as caught:
                self.post("gateway_connect", {"harnesses": ["codex"], "connect": True})
        self.assertEqual(caught.exception.code, "connect_refused")
        self.assertIn("local servers only", caught.exception.message)

    def test_a_hub_server_named_warp_gate_refuses_every_connect(self):
        servers = self.hub_data()["mcpServers"]
        servers["warp-gate"] = {"command": "my-own"}
        self.write_hub(servers, self.hub_data()["gateway"])
        with self.assertRaises(PageError) as caught:
            self.post("gateway_connect", {"harnesses": ["cursor"], "connect": True})
        self.assertIn("Rename it", caught.exception.message)

    def test_bad_requests(self):
        for body in ({}, {"harnesses": [], "connect": True}, {"harnesses": ["cursor"]},
                     {"harnesses": ["-x"], "connect": True}, {"harnesses": ["ghost"], "connect": True}):
            with self.assertRaises(PageError, msg=body):
                self.post("gateway_connect", body)


class TestServiceWrites(GateHome, unittest.TestCase):
    def test_set_runs_warp_gate_set(self):
        reply = self.post("gateway_set", {"id": "notion", "expose": "listed"})
        self.assertEqual((reply["service"], reply["expose"]), ("notion", "listed"))
        self.assertEqual(self.calls()[-1][:3], ["set", "notion", "--expose=listed"])
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.hub_data()["gateway"]["services"]["notion"]["expose"], "listed")
        for body in ({"id": "notion", "expose": "everywhere"}, {"id": "ghost", "expose": "listed"}, {"expose": "listed"}):
            with self.assertRaises(PageError, msg=body):
                self.post("gateway_set", body)

    def test_set_passes_on_the_sync_it_owes(self):
        """In ``single`` mode with the gateway on, an expose change names the
        gateway-only sync that rewrites the allow rules (G36); setting the
        value it already has names none."""
        reply = self.post("gateway_set", {"id": "notion", "expose": "listed"})
        self.assertEqual((reply["changed"], reply["sync"]),
                         (["expose"], "swe mcp sync swe --all --gateway-only"))
        again = self.post("gateway_set", {"id": "notion", "expose": "listed"})
        self.assertEqual((again["changed"], again["sync"]), ([], None))
        # The sync it names is the page's "sync" change with scope gateway;
        # the page's own marker for its words is not passed on.
        plan = self.post("gateway_preview", {"change": {"kind": "sync", "scope": "gateway", "rules": True}})
        self.assertEqual(plan["change"], {"kind": "sync", "scope": "gateway"})
        self.assertTrue(plan["sync"])

    def test_set_owes_no_sync_in_per_server_mode(self):
        gateway = {**self.hub_data()["gateway"], "mode": "per_server"}
        self.write_hub(self.hub_data()["mcpServers"], gateway)
        reply = self.post("gateway_set", {"id": "notion", "expose": "listed"})
        self.assertEqual((reply["service"], reply["expose"], reply["changed"], reply["sync"]),
                         ("notion", "listed", ["expose"], None))

    def test_set_says_so_when_warp_gate_is_too_old(self):
        self.reply("set", stderr="warp-gate: error: argument command: invalid choice: 'set'\n", code=2)
        with self.assertRaises(PageError) as caught:
            self.post("gateway_set", {"id": "notion", "expose": "listed"})
        self.assertIn("update warp-gate", caught.exception.message)

    def test_tools_passes_warp_gates_list_on_without_schemas(self):
        self.reply("tools", stdout=json.dumps({"schema": 1, "data": {
            "service": "notion", "indexed_at": "2026-12-05T15:54:17", "stale": False, "error": None,
            "tools": [{"name": "API-get-self", "description": "The bot user", "read_only": True,
                       "input_schema": {"type": "object"}},
                      {"name": "API-patch-page", "description": "Update a page", "read_only": False}]}}), code=0)
        reply = self.post("gateway_tools", {"id": "notion"})
        self.assertEqual([(t["name"], t["read_only"]) for t in reply["tools"]],
                         [("API-get-self", True), ("API-patch-page", False)])
        self.assertNotIn("input_schema", json.dumps(reply))
        self.assertNotIn("--refresh", gate_calls(self.work)[-1])
        self.post("gateway_tools", {"id": "notion", "refresh": True})
        self.assertIn("--refresh", self.calls()[-1])

    def test_tools_not_listed_yet_and_a_refresh_that_failed(self):
        self.reply("tools", stdout=json.dumps({"schema": 1, "data": {
            "service": "notion", "indexed_at": None, "stale": False, "error": "it would not start", "tools": None}}), code=1)
        reply = self.post("gateway_tools", {"id": "notion", "refresh": True})
        self.assertIsNone(reply["tools"])
        self.assertEqual((reply["failed"], reply["error"]), (True, "it would not start"))

    def test_tools_for_a_service_the_hub_lacks_is_a_404(self):
        with self.assertRaises(PageError) as caught:
            self.post("gateway_tools", {"id": "ghost"})
        self.assertEqual(caught.exception.status, 404)

    def test_add_custom_writes_the_hub_entry_and_shares_it(self):
        reply = self.post("gateway_add_custom", {"name": "notes", "command": ["node", "/srv/notes.js", "--flag"],
                                                 "keys": ["MCP_NOTES_TOKEN", "MCP_NOTES_TOKEN"], "stateful": False})
        entry = self.hub_data()["mcpServers"]["notes"]
        self.assertEqual((reply["name"], reply["shared"], reply["share_error"]), ("notes", True, None))
        self.assertEqual(entry, {"command": "node", "args": ["/srv/notes.js", "--flag"], "shared": True,
                                 "env": {"MCP_NOTES_TOKEN": "${MCP_NOTES_TOKEN}"}})
        # Only the hub: no harness got the new service.
        self.assertNotIn("notes", self.entry_of(self.claude))

    def test_add_custom_that_keeps_state_is_not_shared(self):
        reply = self.post("gateway_add_custom", {"name": "repl-ish", "command": ["python3", "-m", "x"],
                                                 "keys": [], "stateful": True})
        self.assertFalse(reply["shared"])
        self.assertNotIn("shared", self.hub_data()["mcpServers"]["repl-ish"])

    def test_add_custom_says_when_sharing_was_refused(self):
        reply = self.post("gateway_add_custom", {"name": "my-browser", "command": ["node", "b.js"]})
        self.assertFalse(reply["shared"])
        self.assertIn("keeps state per session", reply["share_error"])
        self.assertIn("my-browser", self.hub_data()["mcpServers"])  # the hub entry stands

    def test_add_custom_validation_errors(self):
        cases = [
            ({"name": "bad name", "command": ["x"]}, "bad_name"),
            ({"name": "", "command": ["x"]}, "bad_name"),
            ({"name": "ok", "command": []}, "bad_command"),
            ({"name": "ok", "command": ["x"], "keys": ["1BAD"]}, "bad_keys"),
            ({"name": "ok", "command": ["x"], "keys": "MCP_X"}, "bad_keys"),
            ({"name": "notion", "command": ["x"]}, "exists"),
            ({"name": "warp-gate", "command": ["x"]}, "add_refused"),
        ]
        before = self.snapshot()
        for body, code in cases:
            with self.assertRaises(PageError, msg=body) as caught:
                self.post("gateway_add_custom", body)
            self.assertEqual(caught.exception.code, code, body)
        self.assertEqual(self.snapshot(), before)

    def test_add_a_built_in_service_waits_for_swe_mcp_gateway_add(self):
        if not _mcp_gate.can_add_builtin():
            with self.assertRaises(PageError) as caught:
                self.post("gateway_add", {"id": "dv__supabase"})
            self.assertEqual(caught.exception.status, 404)


class TestPerRowSyncAndTheGateEntry(GateHome, unittest.TestCase):
    """The page's own per-row sync (mcp.py _plan / _write) used to know
    nothing of the gateway: in single mode it showed a connected harness as
    missing a shared server and could write that server's definition
    beside the warp-gate entry."""

    def setUp(self):
        super().setUp()
        entry = {"url": f"http://127.0.0.1:{self.port}/mcp"}
        # claude and cursor hold the one entry; codex has not been synced.
        self.claude.write_text(json.dumps({"mcpServers": {
            "notion": {"command": "npx", "args": ["notion-mcp"], "env": {"NOTION_TOKEN": NOTION_TOKEN}},
            "warp-gate": entry}}))
        self.cursor.write_text(json.dumps({"mcpServers": {"warp-gate": entry}}))
        self.codex.write_text('model = "o3"\n')

    def notion(self):
        return next(s for s in mcp.get(self.ctx, {})["servers"] if s["name"] == "notion")

    def test_connected_harnesses_reach_a_shared_server_through_the_entry(self):
        row = self.notion()
        self.assertEqual(row["via_gate"], ["claude", "cursor"])
        self.assertEqual(mcp.get(self.ctx, {})["gateway"],
                         {"enabled": True, "mode": "single", "connected": ["claude", "cursor"]})
        self.assertEqual(next(s for s in mcp.get(self.ctx, {})["servers"] if s["name"] == "linear")["via_gate"], [])

    def test_a_harness_that_does_not_hold_the_entry_is_not_reached_through_it(self):
        """Not synced yet (codex), or holding a server of its own under the
        name (cursor here): the grid does not claim a connection that is
        not in the file, and a copy may still be written there."""
        self.assertNotIn("codex", self.notion()["via_gate"])
        self.cursor.write_text(json.dumps({"mcpServers": {"warp-gate": {"command": "my-own"}}}))
        self.assertEqual(self.notion()["via_gate"], ["claude"])

    def test_per_server_mode_and_a_gateway_that_is_off_hide_nothing(self):
        for gateway in ({"enabled": True, "port": self.port, "mode": "per_server"},
                        {"enabled": False, "port": self.port, "mode": "single"}):
            self.write_hub(self.hub_data()["mcpServers"], gateway)
            self.assertEqual(self.notion()["via_gate"], [], gateway)

    def test_targets_leave_out_the_harnesses_behind_the_entry(self):
        row = self.notion()
        self.assertEqual(mcp.sync_targets(row, "swe", ["claude", "cursor", "codex"], row["via_gate"]),
                         (["codex"], []))
        self.assertEqual(mcp.sync_targets(row, "swe", ["claude", "cursor", "codex"]),
                         (["cursor", "codex"], ["claude"]))

    def test_preview_and_sync_refuse_to_write_a_copy_beside_the_entry(self):
        before = self.snapshot()
        request = {"server": "notion", "source": "swe", "targets": ["cursor"], "replace": []}
        with self.assertRaises(PageError) as caught:
            self.post("preview", request)
        self.assertEqual((caught.exception.status, caught.exception.code), (422, "via_gateway"))
        with self.assertRaises(PageError) as caught:
            self.post("sync", {**request, "fingerprint": "x"})
        self.assertEqual(caught.exception.code, "via_gateway")
        self.assertEqual(self.snapshot(), before)

    def test_write_itself_never_writes_beside_the_entry(self):
        """Belt and braces: a plan that somehow names a connected harness
        is stopped by _write, with every config as it was."""
        before = self.snapshot()
        plan = {"server": "notion", "source": "swe", "via_gate": ["cursor"],
                "entries": [{"harness": "cursor", "action": "add", "path": str(self.cursor),
                             "before": None, "after": {"command": "npx"}}]}
        report, error = mcp._write(plan)
        self.assertEqual(report["targets"], [])
        self.assertIn("warp-gate entry", error)
        self.assertEqual(self.snapshot(), before)

    def test_a_harness_that_no_longer_holds_the_entry_may_be_given_its_own_copy(self):
        mcp_cli._mark_disabled("cursor", "warp-gate", None)
        self.cursor.write_text(json.dumps({"mcpServers": {}}))  # a disconnect has synced it
        request = {"server": "notion", "source": "swe", "targets": ["cursor"], "replace": []}
        plan = self.post("preview", request)
        self.post("sync", {**request, "fingerprint": plan["fingerprint"]})
        self.assertEqual(self.entry_of(self.cursor)["notion"]["command"], "npx")

    def test_the_warp_gate_row_is_the_entry_and_has_no_sync(self):
        self.claude.write_text(json.dumps({"mcpServers": {
            "warp-gate": {"type": "http", "url": f"http://127.0.0.1:{self.port}/mcp"}}}))
        rows = {s["name"]: s for s in mcp.get(self.ctx, {})["servers"]}
        self.assertTrue(rows["warp-gate"]["gate_entry"])
        self.assertFalse(rows["warp-gate"]["in_hub"])
        self.assertFalse(rows["notion"]["gate_entry"])
        with self.assertRaises(PageError) as caught:
            self.post("preview", {"server": "warp-gate", "source": "claude", "targets": ["cursor"], "replace": []})
        self.assertEqual((caught.exception.status, caught.exception.code), (422, "reserved_name"))
        self.assertEqual(self.entry_of(self.cursor), {"warp-gate": {"url": f"http://127.0.0.1:{self.port}/mcp"}})


    def test_the_entry_in_one_harness_and_a_server_of_its_own_in_another_is_decided_per_harness(self):
        entry = {"url": f"http://127.0.0.1:{self.port}/mcp"}
        self.claude.write_text(json.dumps({"mcpServers": {"warp-gate": entry}}))
        self.cursor.write_text(json.dumps({"mcpServers": {"warp-gate": {"command": "my-own", "args": ["x"]}}}))
        row = next(s for s in mcp.get(self.ctx, {})["servers"] if s["name"] == "warp-gate")
        self.assertFalse(row["gate_entry"])  # not wholly the entry
        self.assertEqual(row["gate_in"], ["claude"])
        # cursor's own server is copied like any other.
        plan = self.post("preview", {"server": "warp-gate", "source": "cursor", "targets": ["codex"], "replace": []})
        self.assertEqual(plan["harnesses"][0]["harness"], "codex")
        # The entry is never a source, and never replaced by a copy.
        for request in ({"server": "warp-gate", "source": "claude", "targets": ["codex"], "replace": []},
                        {"server": "warp-gate", "source": "cursor", "targets": ["claude"], "replace": ["claude"]}):
            with self.assertRaises(PageError) as caught:
                self.post("preview", request)
            self.assertEqual((caught.exception.status, caught.exception.code), (422, "reserved_name"))

    def test_a_harnesss_own_server_named_warp_gate_keeps_its_row_and_its_sync(self):
        self.claude.write_text(json.dumps({"mcpServers": {"warp-gate": {"command": "my-own", "args": ["x"]}}}))
        row = next(s for s in mcp.get(self.ctx, {})["servers"] if s["name"] == "warp-gate")
        self.assertFalse(row["gate_entry"])
        plan = self.post("preview", {"server": "warp-gate", "source": "claude", "targets": ["codex"], "replace": []})
        self.assertEqual(plan["harnesses"][0]["harness"], "codex")


class TestChangesFromWhatTheFilesHold(GateHome, unittest.TestCase):
    MODE = "per_server"
    ENABLED = False

    def test_an_edit_to_a_harness_after_the_preview_is_a_different_plan(self):
        """The sync writes the hub's definition over the harness's own, so
        the fingerprint covers what each file held, not only the names the
        report lists."""
        change = {"kind": "install"}
        plan = self.post("gateway_preview", {"change": change})
        claude = json.loads(self.claude.read_text())
        claude["mcpServers"]["notion"]["args"] = ["notion-mcp", "--my-edit"]
        self.claude.write_text(json.dumps(claude))
        before = self.snapshot()
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": change, "fingerprint": plan["fingerprint"]})
        self.assertEqual(caught.exception.code, "plan_changed")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_a_new_secret_value_after_the_preview_is_a_different_plan(self):
        change = {"kind": "install"}
        plan = self.post("gateway_preview", {"change": change})
        self.set_secret("NOTION_TOKEN", "ntn_changed_value_00000000")
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": change, "fingerprint": plan["fingerprint"]})
        self.assertEqual(caught.exception.code, "plan_changed")

    def test_the_preview_does_not_send_the_hashes(self):
        plan = self.post("gateway_preview", {"change": {"kind": "install"}})
        self.assertNotIn("state", plan)

    def test_a_failure_names_the_harness_it_stopped_at_and_the_ones_it_never_reached(self):
        change = {"kind": "install"}
        plan = self.post("gateway_preview", {"change": change})
        real = mcp_cli.get_tool_saver

        def saver(tool):
            if tool == "cursor":
                return lambda servers, path: (_ for _ in ()).throw(OSError("read-only"))
            return real(tool)
        with patch.object(mcp_cli, "get_tool_saver", side_effect=saver):
            reply = self.post("gateway_apply", {"change": change, "fingerprint": plan["fingerprint"]})
        names = [f["harness"] for f in reply["failed"]]
        self.assertEqual(names[0], "cursor")
        self.assertNotIn("claude", names)  # it took its write


class TestSharingWhereACopyIsHeld(GateHome, unittest.TestCase):
    """In single mode an unshared service can already sit in a harness as
    its own entry: turning it on has to take that out, or the harness
    reaches it twice."""

    def test_turning_a_service_on_syncs_the_harnesses_that_hold_a_copy(self):
        entry = {"url": f"http://127.0.0.1:{self.port}/mcp"}
        self.claude.write_text(json.dumps({"mcpServers": {
            "warp-gate": entry, "linear": {"command": "node", "args": ["/srv/linear.js"]}}}))
        change = {"kind": "service", "id": "linear", "on": True}
        plan = self.post("gateway_preview", {"change": change})
        self.assertTrue(plan["sync"])
        claude = next(r for r in plan["harnesses"] if r["harness"] == "claude")
        self.assertIn("linear", claude["removed"])
        self.post("gateway_apply", {"change": change, "fingerprint": plan["fingerprint"]})
        self.assertTrue(self.hub_data()["mcpServers"]["linear"]["shared"])
        self.assertNotIn("linear", self.entry_of(self.claude))

    def test_a_switch_syncs_with_the_gateway_on_and_not_with_it_off(self):
        on = self.post("gateway_preview", {"change": {"kind": "service", "id": "linear", "on": True}})
        self.assertTrue(on["sync"])
        off = self.post("gateway_preview", {"change": {"kind": "service", "id": "notion", "on": False}})
        self.assertTrue(off["sync"])  # in single mode too: each connected harness gets a copy
        self.write_hub(self.hub_data()["mcpServers"], {"enabled": False, "port": self.port, "mode": "single"})
        for change in ({"kind": "service", "id": "linear", "on": True},
                       {"kind": "service", "id": "notion", "on": False}):
            plan = self.post("gateway_preview", {"change": change})
            self.assertFalse(plan["sync"], change)
            self.assertIn("no harness file changes", plan["note"])


# What sync grants on the one entry while a service allows reads (G36):
# the tools that read warp-gate's own index.
DISCOVERY_RULES = ["mcp__warp-gate__get_tool_schemas", "mcp__warp-gate__list_services",
                   "mcp__warp-gate__search_tools"]


class TestAllowRulesInThePlan(GateHome, unittest.TestCase):
    """The harness allow rules a sync writes (G36) are part of what the
    sheet shows, and a rule the sync could not take out is a harness that
    did not update: the page owes the sync until it can."""

    def setUp(self):
        super().setUp()
        # A hosted service not shared yet, whose stored reads are ask;
        # claude holds the one entry, and the call_read_tool rule an
        # earlier sync wrote while every service allowed its reads.
        hub = self.hub_data()
        hub["mcpServers"]["hosted"] = {"url": "https://mcp.example.com/mcp"}
        hub["gateway"]["services"] = {"hosted": {"reads": "ask"}}
        self.write_hub(hub["mcpServers"], hub["gateway"])
        entry = {"url": f"http://127.0.0.1:{self.port}/mcp"}
        self.claude.write_text(json.dumps({"mcpServers": {"warp-gate": entry}}))
        self.cursor.write_text(json.dumps({"mcpServers": {"warp-gate": entry}}))
        self.rules = self.home / ".claude" / "settings.json"
        self.rules.parent.mkdir()
        self.before = ["Bash(ls)", "mcp__warp-gate__call_read_tool", *DISCOVERY_RULES]
        self.rules.write_text(json.dumps({"permissions": {"allow": self.before}}))
        ledger = self.home / ".swe" / "data" / "mcp-permissions.json"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps({"schema": 1, "harnesses": {"claude": self.before[1:]}}))
        self.change = {"kind": "service", "id": "hosted", "on": True}

    def allowed(self):
        return json.loads(self.rules.read_text())["permissions"]["allow"]

    def row(self, reply, harness="claude"):
        return next(r for r in reply["harnesses"] if r["harness"] == harness)

    def test_the_preview_and_the_result_say_which_rules_change(self):
        plan = self.post("gateway_preview", {"change": self.change})
        self.assertEqual(self.row(plan)["rules"]["removed"], ["mcp__warp-gate__call_read_tool"])
        self.assertIsNone(self.row(plan)["rules"]["unwritable"])
        # Codex has a rule format and nothing to change; nothing for a
        # harness with none would be None.
        self.assertEqual(self.row(plan, "codex")["rules"],
                         {"path": "~/.codex/config.toml", "added": [], "removed": [],
                          "unwritable": None})
        self.assertEqual(self.row(plan)["rules"]["path"], "~/.claude/settings.json")
        self.assertIsNone(self.row(plan, "cursor")["rules"]["unwritable"])
        reply = self.post("gateway_apply", {"change": self.change,
                                            "fingerprint": plan["fingerprint"]})
        self.assertEqual((reply["error"], reply["failed"]), (None, []))
        self.assertEqual(self.row(reply)["rules"]["removed"], ["mcp__warp-gate__call_read_tool"])
        self.assertEqual(self.allowed(), ["Bash(ls)", *DISCOVERY_RULES])

    def test_a_rule_file_edited_after_the_preview_is_a_different_plan(self):
        plan = self.post("gateway_preview", {"change": self.change})
        self.rules.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}))
        with self.assertRaises(PageError) as caught:
            self.post("gateway_apply", {"change": self.change, "fingerprint": plan["fingerprint"]})
        self.assertEqual(caught.exception.code, "plan_changed")

    def test_a_rule_that_could_not_be_taken_out_is_a_harness_that_did_not_update(self):
        plan = self.post("gateway_preview", {"change": self.change})
        self.rules.chmod(0o400)
        self.addCleanup(self.rules.chmod, 0o600)
        reply = self.post("gateway_apply", {"change": self.change,
                                            "fingerprint": plan["fingerprint"]})
        # The hub did change, and the rule is still in force.
        self.assertTrue(self.hub_data()["mcpServers"]["hosted"]["shared"])
        self.assertEqual(self.allowed(), self.before)
        self.assertEqual([f["harness"] for f in reply["failed"]], ["claude"])
        for said in (reply["error"], reply["failed"][0]["error"]):
            self.assertTrue(said.startswith("Claude Code: could not take "), said)
            self.assertIn("mcp__warp-gate__call_read_tool", said)
            self.assertIn("~/.claude/settings.json", said)
            self.assertNotIn(str(self.home), said)
        rules = self.row(reply)["rules"]
        self.assertEqual((rules["removed"], rules["unwritable"]),
                         (["mcp__warp-gate__call_read_tool"], "~/.claude/settings.json"))
        # The harnesses after it were still synced.
        self.assertEqual([r["harness"] for r in reply["harnesses"]], ["claude", "cursor", "codex"])

        # Writable again: the sync the page owes takes the rule out.
        self.rules.chmod(0o600)
        owed = {"kind": "sync", "id": "hosted", "scope": "gateway"}
        again = self.post("gateway_preview", {"change": owed})
        self.assertEqual(self.row(again)["rules"]["removed"], ["mcp__warp-gate__call_read_tool"])
        done = self.post("gateway_apply", {"change": owed, "fingerprint": again["fingerprint"]})
        self.assertEqual((done["error"], done["failed"]), (None, []))
        self.assertEqual(self.allowed(), ["Bash(ls)", *DISCOVERY_RULES])

    def test_a_rule_that_could_not_be_added_fails_nothing(self):
        # The other way round: nothing of sync's is left in force.
        hub = self.hub_data()
        hub["gateway"]["services"] = {}
        self.write_hub(hub["mcpServers"], hub["gateway"])
        self.rules.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}))
        (self.home / ".swe" / "data" / "mcp-permissions.json").unlink()
        plan = self.post("gateway_preview", {"change": self.change})
        self.assertIn("mcp__warp-gate__call_read_tool", self.row(plan)["rules"]["added"])
        self.rules.chmod(0o400)
        self.addCleanup(self.rules.chmod, 0o600)
        reply = self.post("gateway_apply", {"change": self.change,
                                            "fingerprint": plan["fingerprint"]})
        self.assertEqual((reply["error"], reply["failed"]), (None, []))
        self.assertEqual(self.row(reply)["rules"]["unwritable"], "~/.claude/settings.json")


class TestGateRoutes(GateHome, HubBase):
    def origin(self):
        return f"http://127.0.0.1:{self.srv.port}"

    def test_the_view_needs_a_device_and_leaks_no_secret(self):
        self.services(svc("notion", on=True, keys=[{"name": "NOTION_TOKEN", "saved": True}]))
        self.assertEqual(self.srv.request("GET", "/v1/app/mcp?view=gateway")[0], 401)
        status, data = self.srv.request("GET", "/v1/app/mcp?view=gateway", headers=self.auth())
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(data)["view"], "gateway")
        self.assertNotIn(NOTION_TOKEN.encode(), data)

    def test_every_write_is_a_post_with_a_device_and_the_origin_check(self):
        before = self.snapshot()
        bodies = {"gateway_preview": {"change": {"kind": "install"}},
                  "gateway_apply": {"change": {"kind": "install"}, "fingerprint": "x"},
                  "gateway_connect": {"harnesses": ["cursor"], "connect": False},
                  "gateway_set": {"id": "notion", "expose": "listed"},
                  "gateway_tools": {"id": "notion"},
                  "gateway_add_custom": {"name": "notes", "command": ["x"]},
                  "gateway_add": {"id": "dv__supabase"}}
        auth = self.auth()
        for action, body in bodies.items():
            path = f"/v1/app/mcp/{action}"
            self.assertEqual(self.srv.request("POST", path, body=body)[0], 401, action)
            status, data = self.srv.request("POST", path, body=body,
                                            headers={**auth, "Origin": "https://evil.example"})
            self.assertEqual(status, 403, action)
            self.assertIn("bad_origin", data.decode())
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.calls(), [])

    def test_connect_over_the_route(self):
        mcp_cli._mark_disabled("cursor", "warp-gate", None)
        status, data = self.srv.request("POST", "/v1/app/mcp/gateway_connect",
                                        body={"harnesses": ["cursor"], "connect": True},
                                        headers={**self.auth(), "Origin": self.origin()})
        self.assertEqual(status, 200, data)
        self.assertEqual(json.loads(data)["synced"], ["cursor"])
        self.assertNotIn(NOTION_TOKEN.encode(), data)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestGateScript(unittest.TestCase):
    """pages/mcp-gate.js under node: the words the spec names, the view
    remembered per device, the filter's N of M."""

    PAGE = Path(__file__).resolve().parents[1] / "src/swe/webapp/static/pages/mcp-gate.js"

    def run_js(self, body):
        prelude = ("const store = {};\n"
                   "const esc = (s) => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;');\n"
                   "globalThis.localStorage = { getItem: (k) => (k in store ? store[k] : null),"
                   " setItem: (k, v) => { store[k] = String(v); } };\n"
                   "globalThis.window = globalThis;\n")
        source = prelude + self.PAGE.read_text(encoding="utf-8") + "\n" + body
        # From a file: one argument to node -e is capped at 128 KB on Linux.
        script = temp_dir(self) / "run.js"
        script.write_text(source, encoding="utf-8")
        done = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_a_writes_list_is_what_a_failed_reread_falls_back_to(self):
        got = self.run_js("""
          gateAdopt({ services: [{ id: "a", on: true }] });
          gateAdopt({ error: "unreadable", services: [] });
          process.stdout.write(JSON.stringify(gate.stale.get("a")));""")
        self.assertEqual(got, {"id": "a", "on": True})

    def test_a_service_line_says_tools_and_key_state(self):
        got = self.run_js("""
          const line = (s) => gateCardLine(s).replace(/<[^>]+>/g, "");
          process.stdout.write(JSON.stringify([
            line({ tools: 24, keys: [{ name: "K", saved: true }] }),
            line({ tools: 8, keys: [] }),
            line({ tools: 1, keys: [{ name: "A", saved: true }, { name: "B", saved: true }] }),
            line({ tools: null, keys: [{ name: "MCP_NOTION_TOKEN", saved: false }] }),
            line({ tools: 3, keys: [{ name: "A", saved: false }, { name: "B", saved: false }] }),
            line({ tools: null, keys: [] })]));""")
        self.assertEqual(got, ["24 tools · key saved", "8 tools · no key needed", "1 tool · keys saved",
                               "Needs MCP_NOTION_TOKEN", "Needs A and 1 more", "Tools not listed yet · no key needed"])

    def test_a_logo_or_the_letter_as_the_mac_draws_it(self):
        got = self.run_js("""process.stdout.write(JSON.stringify([
          ["Notion", "dv__playwright", "so__x", "lazyweb", "  _x", "", "__"].map(gateLetter),
          gateLogo({ icon: "harness-reddit.svg", title: "so__reddit" }),
          gateLogo({ icon: "harness-codex-color.svg", title: "c" }, "mcp-row-logo"),
          gateLogo({ icon: null, title: "dv__playwright" }, "mcp-row-logo")]));""")
        self.assertEqual(got[0], ["N", "P", "X", "L", "X", "?", "?"])
        self.assertIn('<img class="logo mono" src="/harness-reddit.svg"', got[1])
        self.assertIn('class="mcp-gate-logo mcp-row-logo"><img class="logo" src="/harness-codex-color.svg"', got[2])
        self.assertEqual(got[3], '<span class="mcp-gate-logo glyph mcp-row-logo" aria-hidden="true">P</span>')

    def test_the_mode_dialog_words(self):
        """G25, "Turning one entry per harness on or off": the same words as
        the Mac's WarpGateModePlan."""
        got = self.run_js("""
          globalThis.Fmt = { mark: (h) => ({ name: { codex: "Codex", cursor: "Cursor" }[h] || h }) };
          const row = (o) => gateModeRow({ entry: null, local_only: false, added: [], updated: [], removed: [], skipped: [], ...o }).text;
          const rows = [{ harness: "claude", entry: "added" }, { harness: "desktop", entry: "unsupported" },
                        { harness: "cursor", entry: "kept" }, { harness: "codex", entry: "off" }];
          const plan = { sync: true, services: ["a"], harnesses: rows, catch_up: { error: null, harnesses: [
            { harness: "cursor", added: ["d", "c", "b", "e"], updated: [], removed: [] },
            { harness: "codex", added: ["b"], updated: ["node_repl"], removed: ["api"] }] } };
          process.stdout.write(JSON.stringify([
            row({ entry: "added", removed: ["a", "b"] }), row({ entry: "added" }), row({ entry: "added", removed: ["a"] }),
            row({ entry: "kept" }), row({ entry: "updated" }), row({ entry: "removed", added: ["a", "b"] }),
            row({ entry: "removed", skipped: ["api"] }), row({ local_only: true, entry: "unsupported" }),
            row({ entry: "conflict" }), row({ entry: "off" }), row({ entry: "off", updated: ["a"] }),
            row({ entry: "off", updated: ["a", "b"] }), row({ entry: null }), row({ entry: null, updated: ["a"] }),
            gateModeTitle(plan, true), gateModeTitle(plan, false), gateModeTitle(null, true),
            gateModeTitle({ sync: true, harnesses: [{ entry: "removed" }] }, false),
            gateModeLead(plan, true).replace(/<[^>]+>/g, ""), gateModeLead({ services: ["a", "b"] }, false).replace(/<[^>]+>/g, ""),
            gateCatchUp(plan), gateCatchUp({ catch_up: { error: null, harnesses: [] } }),
            gateCatchUp({ catch_up: { error: "Not syncing: no value for K", harnesses: [] } })]));""")
        self.assertEqual(got[:14], [
            "Adds warp-gate, removes 2 per-server entries", "Adds warp-gate",
            "Adds warp-gate, removes 1 per-server entry", "Already has warp-gate",
            "Moves warp-gate to the new port", "Removes warp-gate, puts back 2 per-server entries",
            "Removes warp-gate, keeps its own api", "Skipped: takes local servers only",
            "Skipped: has its own server named warp-gate", "Skipped: disconnected",
            "Disconnected: 1 entry becomes its own copy", "Disconnected: 2 entries become their own copies",
            "No change", "Rewrites 1 per-server entry"])
        self.assertEqual(self.run_js("""process.stdout.write(JSON.stringify([
          gateModeRow({ entry: null, local_only: false, added: ["a"], updated: [], removed: [], skipped: [] }),
          gateModeRow({ entry: "kept", local_only: false, added: [], updated: [], removed: [], skipped: ["x", "y", "z"] }),
          gateModeLead({ services: [] }, true).replace(/<[^>]+>/g, ""),
          gateModeLead(null, false).replace(/<[^>]+>/g, ""),
          gateModeRow({ entry: "conflict", local_only: false, added: [], updated: ["a", "b"], removed: [], skipped: [] })]));"""), [
            {"text": "Adds 1 per-server entry", "skipped": False, "changes": True},
            {"text": "Already has warp-gate, keeps its own x, y and z", "skipped": False, "changes": False},
            "Each gets one entry, warp-gate, which reaches the shared services. Nothing else in their configs changes.",
            "Each loses its warp-gate entry and gets its own entry back for each shared service. "
            "Nothing else in their configs changes.",
            {"text": "Keeps its own server named warp-gate, rewrites 2 per-server entries",
             "skipped": False, "changes": True}])
        self.assertEqual(got[14:20], [
            "Turn on Warp-Gate for 2 harnesses", "Turn off Warp-Gate", "Turn on Warp-Gate",
            "Turn off Warp-Gate for 1 harness",
            "Each gets one entry, warp-gate, which reaches the 1 shared service. Nothing else in their configs changes.",
            "Each loses its warp-gate entry and gets its own entry back for each of the 2 shared services. "
            "Nothing else in their configs changes."])
        self.assertEqual(got[20], {"label": "Add 4 hub servers missing from 2 harnesses",
                                   "lines": ["b, c, d and 1 more", "Rewrite node_repl in Codex", "Remove api from Codex"],
                                   "error": None})
        self.assertIsNone(got[21])
        self.assertEqual(got[22]["error"], "Not syncing: no value for K")
        self.assertEqual((got[22]["label"], got[22]["lines"]),
                         ("The full sync would stop: Not syncing: no value for K", []))

    def test_a_set_that_names_a_sync_owes_the_allow_rules(self):
        """A gateway_set reply with a sync leaves it owed (the strip's
        words and its preview's); one with sync null owes nothing."""
        got = self.run_js("""
          globalThis.currentRoute = () => "mcp";
          gate.view = "gateway";
          let reply = null;
          const started = [];
          globalThis.apiPost = async () => ({ status: 200, data: reply });
          gateAdopt = () => {}; gateRepaint = () => {}; gatePaintService = () => {};
          gateStartChange = async (c) => { started.push(c); };
          (async () => {
            const out = [];
            const s = { id: "notion", expose: "on_demand" }, st = {};
            reply = { service: "notion", expose: "listed", changed: ["expose"], sync: null };
            await gateSetExpose(s, st, "listed");
            out.push(gate.owed, started.length);
            reply = { service: "notion", expose: "on_demand", changed: ["expose"],
                      sync: "swe mcp sync swe --all --gateway-only" };
            await gateSetExpose(s, st, "on_demand");
            out.push(gate.owed, started.slice(), gateOwedWords(gate.owed), gateChangeCopy(gate.owed).title,
                     gateChangeCopy(gate.owed).lead());
            // its preview cancelled, a second change keeps the allow-rules words
            await gateSetExpose(s, st, "listed");
            out.push(gateOwedWords(gate.owed));
            // a second debt the first does not cover becomes the full sync
            gate.owed = { kind: "sync", id: "linear", scope: "gateway" };
            gate.plan = {};
            await gateSetExpose(s, st, "on_demand");
            out.push(gate.owed, started.length, gateOwedWords(gate.owed));
            process.stdout.write(JSON.stringify(out));
          })();""")
        self.assertEqual(got[:2], [None, 0])
        self.assertEqual(got[2], {"kind": "sync", "scope": "gateway", "rules": True})
        self.assertEqual(got[3], [{"kind": "sync", "scope": "gateway", "rules": True}])
        self.assertEqual(got[4], "A service's setting changed, so the harness allow rules are out of date.")
        self.assertEqual(got[5], "Update the allow rules")
        self.assertIn("rewrites them", got[6])
        self.assertEqual(got[7], "A service's setting changed, so the harness allow rules are out of date.")
        # merged, and no preview over the one already open
        self.assertEqual(got[8:], [{"kind": "sync"}, 2, "Some harness files did not update."])

    def test_every_change_sheet_offers_the_catch_up_unticked(self):
        got = self.run_js("""
          globalThis.Fmt = { mark: (h) => ({ name: h === "codex" ? "Codex" : h }) };
          const plan = { sync: true, catch_up: { error: null, harnesses: [
            { harness: "cursor", added: ["sr__github"], updated: [], removed: [] },
            { harness: "codex", added: ["sr__github"], updated: [], removed: [] }] } };
          const p = (change, catchUp) => ({ change, plan, catchUp, working: null });
          process.stdout.write(JSON.stringify([
            gateCatchUpHtml(p({ kind: "service", id: "sr__github", on: false }, false)),
            gateCatchUpHtml(p({ kind: "install" }, true)),
            gateCatchUpHtml({ change: { kind: "sync" }, plan: { sync: true }, catchUp: false, working: null }),
            GATE_CHANGES.install.lead({ settings: { port: 8478 } }),
            GATE_CHANGES.uninstall.lead()]));""")
        self.assertIn("Also out of sync", got[0])
        self.assertIn("Add 1 hub server missing from 2 harnesses", got[0])
        self.assertIn("sr__github", got[0])
        self.assertNotIn("checked", got[0])
        self.assertIn(" checked", got[1])
        self.assertEqual(got[2], "")
        for lead in got[3:]:
            self.assertTrue(lead.endswith("Nothing else in their configs changes."), lead)

    def test_reasons_come_from_the_word_warp_gate_sent(self):
        got = self.run_js("""process.stdout.write(JSON.stringify(
          ["stateful", "url", "manual", "oauth", "some_new_reason", "", null].map(gateWhy)));""")
        self.assertEqual(got, ["Keeps state per session", "Reached at a URL", "Set up by hand", "Needs a sign-in",
                               "Some new reason", "", ""])

    def test_state_arrows_pair_each_state_with_its_word(self):
        got = self.run_js("""process.stdout.write(JSON.stringify(
          ["running", "idle", "error", "off"].map((s) => [GATE_ARROW[s], GATE_STATE_WORD[s]])));""")
        self.assertEqual(got, [["green", "Running"], ["grey", "Idle"], ["red", "Error"], ["grey", "Off"]])

    def test_an_added_service_owes_its_own_sync_and_opens_its_preview(self):
        got = self.run_js("""
          const started = [];
          gateStartChange = (change) => { started.push(change); };
          let route = "mcp";
          globalThis.currentRoute = () => route;
          gate.view = "gateway";
          const out = [];
          gate.owed = null;
          gateOweAdded("so__hn");
          out.push(gate.owed);
          // a second add while the first is owed: the full sync covers both
          gateOweAdded("notes");
          out.push(gate.owed);
          // another preview or a running sync stays: the debt is kept, no preview opens
          gate.plan = { working: "apply" };
          gateOweAdded("repl");
          gate.plan = null;
          // the user left the view: the debt is kept, no preview opens
          route = "sessions";
          gateOweAdded("web");
          out.push(gate.owed);
          gate.data = { services: [{ id: "so__hn", title: "Hacker News" }], catalogue: [] };
          const words = [gateOwedWords({ kind: "sync", id: "so__hn", added: true }),
                         gateOwedWords({ kind: "sync", id: "so__hn" }), gateOwedWords({ kind: "sync" })];
          process.stdout.write(JSON.stringify({ out, started, words }));""")
        self.assertEqual(got["out"], [{"kind": "sync", "id": "so__hn", "added": True}, {"kind": "sync"},
                                      {"kind": "sync"}])
        self.assertEqual(got["started"], [{"kind": "sync", "id": "so__hn", "added": True},
                                          {"kind": "sync", "id": "notes", "added": True}])
        self.assertEqual(got["words"], ["Hacker News is not in your harnesses yet.",
                                        "Some harness files did not update.", "Some harness files did not update."])

    def test_the_sync_a_failed_change_leaves_is_that_services_or_the_full_one(self):
        got = self.run_js("""
          const out = [];
          const step = (change, failed, synced = true, ticked = false) => {
            gateOwe(gateSyncRun(change, ticked), failed, synced); out.push(gate.owed); };
          gate.owed = null;
          step({ kind: "service", id: "notion", on: false }, true);        // that service's gateway entries
          step({ kind: "service", id: "notion", on: false }, false);       // a later write of it that works clears it
          step({ kind: "service", id: "notion", on: true }, true, true, true);  // ticked: its full sync
          step({ kind: "service", id: "notion", on: true }, false);        // its entries alone do not cover that
          step({ kind: "sync", id: "notion" }, false);                     // its full sync, finished
          step({ kind: "install" }, true);                                 // every server's gateway entries
          step({ kind: "mode", value: "single" }, true);                   // the same debt
          step({ kind: "service", id: "linear", on: true }, true);         // two debts: the full sync covers both
          step({ kind: "service", id: "linear", on: true }, false);        // one service's success leaves it
          step({ kind: "sync", scope: "gateway" }, false);                 // and so does the gateway's
          step({ kind: "sync" }, false);                                   // the full sync, finished
          step({ kind: "uninstall" }, true, true, true);                   // ticked: the full sync
          step({ kind: "service", id: "notion", on: false }, true);        // the full one already covers it
          step({ kind: "mode", value: "per_server" }, false, false);       // no sync ran: the debt stays
          step({ kind: "sync" }, false);
          process.stdout.write(JSON.stringify(out));""")
        own, gw, full = ({"kind": "sync", "id": "notion"}, {"kind": "sync", "scope": "gateway"},
                         {"kind": "sync"})
        self.assertEqual(got, [{**own, "scope": "gateway"}, None, own, own, None, gw, gw, full, full,
                               full, None, full, full, full, None])
        sheet = self.run_js("""
          gate.data = { services: [{ id: "notion", title: "Notion" }], catalogue: [], not_through: [] };
          const own = gateChangeCopy({ kind: "sync", id: "notion" });
          const on = gateChangeCopy({ kind: "service", id: "notion", on: true });
          const off = gateChangeCopy({ kind: "service", id: "notion", on: false });
          process.stdout.write(JSON.stringify([own.lead({}), on.lead({ settings: { enabled: true } }),
            off.lead({ settings: { enabled: true } }), off.lead({ settings: { enabled: false } })]));""")
        self.assertIn("last change to Notion", sheet[0])
        self.assertEqual(sheet[2], "Warp-Gate stops serving Notion. Nothing else in their configs changes.")
        self.assertNotIn("copy", sheet[3])

    def test_a_mode_row_says_what_happens_to_the_allow_rules(self):
        got = self.run_js("""
          const row = (o) => gateModeRow({ entry: null, local_only: false, added: [], updated: [], removed: [], skipped: [], ...o });
          const rules = (o) => ({ path: "~/.claude/settings.json", added: [], removed: [], unwritable: null, ...o });
          process.stdout.write(JSON.stringify([
            row({ entry: "added", removed: ["a"], rules: rules({ added: ["x", "y"], removed: ["z"] }) }),
            row({ entry: "kept", rules: rules({ removed: ["z"] }) }),
            row({ entry: null, rules: rules({ added: ["x"] }) }),
            row({ entry: "off", rules: rules({ removed: ["z"] }) }),
            row({ entry: "kept", rules: rules({ removed: ["mcp__api__*"], unwritable: "~/.claude/settings.json" }) }),
            row({ entry: "kept", rules: rules() }), row({ entry: "kept", rules: null })]));""")
        self.assertEqual(got, [
            {"text": "Adds warp-gate, removes 1 per-server entry, adds 2 allow rules, removes 1 allow rule",
             "skipped": False, "changes": True, "stuck": False},
            # the rules alone change: not a row that stays the same
            {"text": "Already has warp-gate, removes 1 allow rule", "skipped": False, "changes": True,
             "stuck": False},
            {"text": "Adds 1 allow rule", "skipped": False, "changes": True, "stuck": False},
            {"text": "Skipped: disconnected; removes 1 allow rule", "skipped": False, "changes": True,
             "stuck": False},
            # a rule that cannot come out: no file change, and never drawn as unchanged
            {"text": "Already has warp-gate, cannot write its allow rules in ~/.claude/settings.json "
                     "(mcp__api__* would still be allowed without a prompt)",
             "skipped": False, "changes": False, "stuck": True},
            {"text": "Already has warp-gate", "skipped": False, "changes": False},
            {"text": "Already has warp-gate", "skipped": False, "changes": False}])

    def test_a_plan_row_says_what_happens_to_the_allow_rules(self):
        got = self.run_js("""
          const row = (rules, changes = false) => ({ harness: "claude", path: "~/.claude.json", entry: "kept",
            changes, added: [], updated: [], pruned: [], skipped: [], unsupported: [], services: [],
            removed: [], via_gateway: [], rules });
          globalThis.Fmt = { mark: (h) => ({ name: h }), logo: () => "" };
          const rule = "mcp__warp-gate__call_read_tool";
          const none = row(null), same = row({ added: [], removed: [], unwritable: null });
          const moves = row({ path: "~/.claude/settings.json", added: ["mcp__api__get"], removed: [rule], unwritable: null });
          const codex = row({ path: "~/.claude.json", added: ["mcp__api__get"], removed: [], unwritable: null });
          const stuck = row({ added: [], removed: [rule], unwritable: "~/.claude/settings.json" });
          const unadded = row({ added: [rule], removed: [], unwritable: "~/.claude/settings.json" });
          process.stdout.write(JSON.stringify({
            lines: [none, same, moves, codex].map((r) => gatePlanLines(r, false)),
            shown: [none, same, moves, stuck, unadded].map((r) => gateRowShown(r)),
            changes: [none, same, moves, stuck, unadded].map((r) => gateRowChanges(r)),
            stuck: [moves, stuck, unadded].map((r) => gateRulesStuck(r)),
            before: gatePlanLines(stuck, false), after: gatePlanLines(stuck, true),
            unadded: gatePlanLines(unadded, true),
            badges: [moves, stuck, row(null, true), none].map((r) => gatePlanRowHtml(r, true).match(/class="badge[^"]*">([^<]*)</)[1]),
            file: [moves, codex, row(null, true), row(moves.rules, true)].map((r) => gatePlanRowHtml(r, false).includes(">File<")),
          }));""")
        rule = "mcp__warp-gate__call_read_tool"
        self.assertEqual(got["lines"], [[], [], [["Allow rules in", "~/.claude/settings.json"],
                                                 ["Adds allow rules", "mcp__api__get"],
                                                 ["Removes allow rules", rule]],
                                        # in the file the row already names
                                        [["Adds allow rules", "mcp__api__get"]]])
        self.assertEqual(got["shown"], [False, False, True, True, True])
        self.assertEqual(got["changes"], [False, False, True, False, False])
        self.assertEqual(got["stuck"], [False, True, False])
        self.assertEqual(got["before"], [["Cannot write its allow rules in", "~/.claude/settings.json"],
                                         ["Would still be allowed without a prompt", rule]])
        self.assertEqual(got["after"], [["Could not write its allow rules in", "~/.claude/settings.json"],
                                        ["Still allowed without a prompt", rule]])
        self.assertEqual(got["unadded"], [["Could not write its allow rules in", "~/.claude/settings.json"],
                                          ["Add by hand", rule]])
        self.assertEqual(got["badges"], ["Updated", "Not updated", "Updated", "Unchanged"])
        # The config file is named when it changes, or when it holds the rules.
        self.assertEqual(got["file"], [False, True, True, True])

    def test_the_view_opens_on_the_last_one_used_and_on_per_harness_the_first_time(self):
        got = self.run_js("""
          const first = gateView();
          store["swe.mcpView"] = "gateway"; const again = gateView();
          store["swe.mcpView"] = "nonsense"; const odd = gateView();
          process.stdout.write(JSON.stringify([first, again, odd, GATE_VIEW_KEY]));""")
        self.assertEqual(got, ["harness", "gateway", "harness", "swe.mcpView"])

    def test_a_view_chosen_stays_chosen_when_storage_refuses_the_write(self):
        got = self.run_js("""
          globalThis.mcpShared = { render() {} };
          globalThis.localStorage = { getItem() { throw new Error("blocked"); }, setItem() { throw new Error("blocked"); } };
          const before = gateView();
          gateSetView("gateway");
          const after = gateView();
          gateSetView("harness");
          process.stdout.write(JSON.stringify([before, after, gateView()]));""")
        self.assertEqual(got, ["harness", "gateway", "harness"])

    def test_an_own_copies_row_opens_the_server_here_or_on_the_harnesses_pane(self):
        """The sheet opens over this pane; with the list unread, the choice
        of pane moves (it wins over storage) and the name goes on to it."""
        got = self.run_js("""
          const seen = [];
          let ready = true;
          globalThis.mcpShared = { openServer: () => ready, render: (animate, name) => seen.push([animate, name, gateView()]) };
          gateSetView("gateway");
          gateOpenOwn("repl");
          const stayed = [gateView(), seen.length];
          ready = false;
          gateOpenOwn("repl");
          process.stdout.write(JSON.stringify([stayed, gateView(), seen.slice(1), store["swe.mcpView"]]));""")
        self.assertEqual(got, [["gateway", 1], "harness", [[True, "repl", "harness"]], "harness"])

    def test_a_late_removal_reply_paints_only_while_the_view_is_on_screen(self):
        got = self.run_js("""
          globalThis.currentRoute = () => route;
          let route = "mcp", painted = 0;
          gate.view = "gateway";
          gatePaint = () => { painted += 1; };  // the page's own function, replaced for the count
          const out = [];
          if (gateOnPage()) gatePaint(); out.push(painted);   // on the view: paints
          route = "sessions"; if (gateOnPage()) gatePaint(); out.push(painted);  // went elsewhere: does not
          route = "mcp"; gate.view = "harness"; if (gateOnPage()) gatePaint(); out.push(painted);
          process.stdout.write(JSON.stringify(out));""")
        self.assertEqual(got, [1, 1, 1])
        source = self.PAGE.read_text(encoding="utf-8")
        body = source[source.index("async function gateRemove"):source.index("catalogue Add")]
        self.assertIn("if (gateOnPage()) gatePaint();", body)

    def test_the_filter_counts_n_of_m_across_every_list(self):
        got = self.run_js("""
          const svc = (id, o = {}) => ({ id, title: id, category: "other", on: true, gateable: true, keys: [],
            remote: false, tools: 3, state: "running", ...o });
          const d = { state: "on", can_add: true, categories: [{ id: "all", label: "All" }, { id: "dev", label: "Dev" },
              { id: "search", label: "Search" }, { id: "other", label: "Other" }],
            offers: { catalogue_enabled: true },
            services: [svc("b", { title: "Beta", category: "search", description: "finds things" }),
              svc("a", { title: "Alpha", category: "dev" }), svc("c", { title: "Gamma", category: "dev", on: false }),
              svc("u", { title: "Uno", on: false, remote: true })],
            catalogue: [{ id: "x", title: "Xylo", category: "dev", addable: true, kind: "built" },
              { id: "h", title: "Hosted", category: "other", addable: true, kind: "hosted" }],
            not_through: [svc("r", { title: "Repl", gateable: false, on: false, why_not: "stateful" }),
              svc("on-anyway", { title: "Zed", gateable: false, why_not: "url" })] };

          const n = (b) => b.on.length + b.available.length + b.catalogue.length + b.perHarness.length;
          const out = [];
          for (const [cat, q] of [["all", ""], ["dev", ""], ["all", "things"], ["all", "zzz"]]) out.push(n(gateBoard(d, cat, q)));
          out.push(gateBoard(d, "all", "").total);
          process.stdout.write(JSON.stringify(out));""")
        self.assertEqual(got, [8, 3, 1, 0, 8])

    def test_local_and_remote_put_on_services_first_and_own_copies_apart(self):
        """WarpGateSections: on, then off, then the catalogue; a hosted entry
        is Remote; a service already on is listed as on whatever warp-gate
        now says about gating it."""
        got = self.run_js("""
          const svc = (id, o = {}) => ({ id, title: id, category: "other", on: true, gateable: true, keys: [],
            remote: false, tools: 3, state: "running", ...o });
          const d = { state: "on", can_add: true, categories: [{ id: "all", label: "All" }, { id: "dev", label: "Dev" },
              { id: "search", label: "Search" }, { id: "other", label: "Other" }],
            offers: { catalogue_enabled: true },
            services: [svc("b", { title: "Beta", category: "search", description: "finds things" }),
              svc("a", { title: "Alpha", category: "dev" }), svc("c", { title: "Gamma", category: "dev", on: false }),
              svc("u", { title: "Uno", on: false, remote: true })],
            catalogue: [{ id: "x", title: "Xylo", category: "dev", addable: true, kind: "built" },
              { id: "h", title: "Hosted", category: "other", addable: true, kind: "hosted" }],
            not_through: [svc("r", { title: "Repl", gateable: false, on: false, why_not: "stateful" }),
              svc("on-anyway", { title: "Zed", gateable: false, why_not: "url" })] };

          const s = gateSections(gateBoard(d, "all", ""));
          const ids = (rows) => rows.map((r) => r.service ? r.service.id : "entry:" + r.entry.id);
          process.stdout.write(JSON.stringify([ids(s.local), ids(s.remote), s.ownCopies.map((o) => o.id)]));""")
        self.assertEqual(got, [["a", "b", "on-anyway", "c", "entry:x"], ["u", "entry:h"], ["r"]])

    def test_sections_fold_after_ten_and_never_under_a_search(self):
        got = self.run_js("""
          const rows = Array.from({ length: 13 }, (_, i) => i);
          const f = (open, filtering) => { const x = gateFold(rows, open, filtering); return [x.shown.length, x.hidden]; };
          const own = Array.from({ length: 12 }, (_, i) => ({ id: "s" + i, title: "s" + i, why_not: "stateful" }));
          const html = () => gateOwnHtml(own);
          const folded = [(html().match(/data-gate-own=/g) || []).length, html().includes("Show 2 more")];
          gate.unfolded.add("own");
          const open = [(html().match(/data-gate-own=/g) || []).length, html().includes("Show fewer")];
          process.stdout.write(JSON.stringify([f(false, false), f(true, false), f(false, true), folded, open]));""")
        self.assertEqual(got, [[10, 3], [13, 0], [13, 0], [10, True], [12, True]])

    def test_a_row_names_its_switch_state_and_the_add_icon(self):
        got = self.run_js("""
          const svc = (id, o = {}) => ({ id, title: id, category: "other", on: true, gateable: true, keys: [],
            remote: false, tools: 3, state: "running", ...o });
          const d = { state: "on", can_add: true, categories: [{ id: "all", label: "All" }, { id: "dev", label: "Dev" },
              { id: "search", label: "Search" }, { id: "other", label: "Other" }],
            offers: { catalogue_enabled: true },
            services: [svc("b", { title: "Beta", category: "search", description: "finds things" }),
              svc("a", { title: "Alpha", category: "dev" }), svc("c", { title: "Gamma", category: "dev", on: false }),
              svc("u", { title: "Uno", on: false, remote: true })],
            catalogue: [{ id: "x", title: "Xylo", category: "dev", addable: true, kind: "built" },
              { id: "h", title: "Hosted", category: "other", addable: true, kind: "hosted" }],
            not_through: [svc("r", { title: "Repl", gateable: false, on: false, why_not: "stateful" }),
              svc("on-anyway", { title: "Zed", gateable: false, why_not: "url" })] };

          const row = gateServiceRow(svc("a", { title: "Alpha", runs: "per_session" }), 0);
          const local = gateCatalogueRow(d.catalogue[0], "local", 0, d);
          const remote = gateCatalogueRow(d.catalogue[1], "remote", 0, d);
          const manual = gateCatalogueRow({ id: "m", title: "Man", category: "dev", addable: false }, "local", 0, d);
          gate.adding.set("x", { working: true });
          const busy = gateCatalogueRow(d.catalogue[0], "local", 0, d);
          const waits = gateCatalogueRow(d.catalogue[1], "remote", 0, d);
          gate.adding.set("x", { working: false, error: "no clone" });
          const failed = gateCatalogueRow(d.catalogue[0], "local", 0, d);
          process.stdout.write(JSON.stringify({
            session: row.includes("One per session"), checked: row.includes('data-gate-on="a" aria-label="Alpha through Warp-Gate" checked'),
            local: local.includes('aria-label="Install Xylo"'), remote: remote.includes('aria-label="Connect Hosted"'),
            manual: manual.includes("Set up by hand"), busy: busy.includes("Adding"),
            waits: waits.includes("Another change is running"), failed: failed.includes("Xylo could not be added. No clone") }));""")
        self.assertEqual(set(got.values()), {True}, got)

    def test_the_strip_has_a_button_per_harness_and_says_who_goes_through(self):
        got = self.run_js("""
          globalThis.Fmt = { mark: (h) => ({ name: { claude: "Claude Code", cursor: "Cursor", "claude-desktop": "Claude Desktop" }[h] || h }),
            logo: (h) => "<i>" + h + "</i>" };
          const rows = [{ harness: "claude", supported: true, connected: true, off: false },
            { harness: "cursor", supported: true, connected: false, off: false },
            { harness: "claude-desktop", supported: false, connected: false, off: false, why_not: "local servers only" }];
          const tip = (row, single, write) => gateHarnessButton(row, single, write).tip;
          const single = { settings: { enabled: true, mode: "single" }, connected: rows };
          const per = { settings: { enabled: true, mode: "per_server" }, connected: rows };
          const out = {
            tips: [tip(rows[0], true, "idle"), tip(rows[1], true, "idle"), tip(rows[1], false, "idle"), tip(rows[2], true, "idle"),
              tip({ ...rows[1], off: true }, false, "idle"), tip(rows[0], true, "waiting"), tip(rows[1], true, "inFlight")],
            summary: [gateSummary(single), gateSummary(per)] };
          let html = gateHarnessesHtml(single);
          out.buttons = (html.match(/data-gate-hconn=/g) || []).length;
          out.disabled = (html.match(/ disabled/g) || []).length;
          gate.connecting = "claude";
          html = gateHarnessesHtml(single);
          out.duringWrite = (html.match(/<button[^>]* disabled/g) || []).length;
          gate.connecting = null;
          out.afterFailedRead = gateHarnessesHtml({ ...single, error: "no" }).includes("data-gate-hconn");
          out.perServer = gateHarnessesHtml(per).includes("data-gate-hconn");
          process.stdout.write(JSON.stringify(out));""")
        self.assertEqual(got["tips"], [
            "Claude Code: through Warp-Gate. Click to disconnect.",
            "Cursor: not through Warp-Gate. Click to connect.",
            "Cursor: would connect with one entry per harness.",
            "Claude Desktop: cannot connect: local servers only.",
            "Cursor: switched off for Warp-Gate.",
            "Claude Code: through Warp-Gate. Another change is running. Try again when it is done.",
            "Cursor: connecting …"])
        self.assertEqual(got["summary"], ["1 connected", "2 would connect"])
        self.assertEqual((got["buttons"], got["disabled"], got["duringWrite"]), (2, 0, 2))
        self.assertFalse(got["afterFailedRead"])
        self.assertFalse(got["perServer"])

    def test_every_icon_the_panes_draw_exists(self):
        for page, table, call in (("mcp-gate.js", "GATE_SVG", "gateSvg"), ("mcp-harness.js", "HB_SVG", "hbSvg"),
                                  ("mcp.js", "MCP_SVG", "mcpSvg")):
            source = self.PAGE.with_name(page).read_text(encoding="utf-8")
            body = source[source.index(f"const {table} = {{"):]
            names = set(re.findall(r"^  (\w+): '", body[:body.index("\n};")], re.M))
            used = set()
            for args in re.findall(rf"{call}\(([^()]*)\)", source):
                # The name is the first argument: one string, or the two sides of a ternary.
                head = args.split(",")[0]
                used.update(re.findall(r'"(\w+)"', head.split("?", 1)[-1]))
            self.assertLessEqual(used, names, f"{page} draws icons it does not define")

    def test_the_mode_control_words(self):
        got = self.run_js("""process.stdout.write(JSON.stringify(
          [["single", true], ["single", false], ["per_server", true], ["per_server", false]].map(([m, e]) => gateModeWords(m, e)[0])));""")
        self.assertEqual(got, ["One entry per harness today", "Warp-Gate is off", "One entry per shared server today",
                               "One entry per shared server is the setting"])

    def test_a_read_that_lands_after_the_switch_does_not_paint_and_writes_invalidate_the_other_view(self):
        from tests.test_webapp import app_js_function
        mcp_js = Path(__file__).resolve().parents[1] / "src/swe/webapp/static/pages/mcp.js"
        gate_src = self.PAGE.read_text(encoding="utf-8")
        prelude = (
            "const store = {};\n"
            "globalThis.localStorage = { getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); } };\n"
            "globalThis.window = { addEventListener() {} };\n"
            "globalThis.location = { hash: '#/mcp' };\n"
            "function registerPage() {}\n" + app_js_function("currentRoute") + "\n")
        body = (
            "const out = {};\n"
            "out.harness = mcpOnPage();\n"
            "store['swe.mcpView'] = 'gateway';\n"
            "out.gateway = mcpOnPage();\n"
            "mcpPage.at = 123; mcpShared.invalidate(); out.mcpAt = mcpPage.at;\n"
            "process.stdout.write(JSON.stringify(out));\n")
        # The gate script first (it defines mcpGate), then the page, as the bundle orders them.
        src = prelude + "const gateExports = (() => {\n" + gate_src + "\n})();\n" + mcp_js.read_text(encoding="utf-8") + "\n" + body
        # Two page scripts are too long for node's -e on Linux (one argument is capped at 128 KB).
        script = temp_dir(self) / "page.js"
        script.write_text(src, encoding="utf-8")
        done = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {"harness": True, "gateway": False, "mcpAt": 0})


if __name__ == "__main__":
    unittest.main()

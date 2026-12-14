"""Every combination of warp-gate's read and write permissions, against the
rules a hub sync keeps when it turns them into harness allow rules (G36,
docs/specs/G36-gateway-permission-rules.md).

One hub with two shared services, ``api`` and ``docs``. Four harnesses
with a rule format: Claude Code, Devin, Codex and the Cursor CLI. For each combination of
``api``'s reads and writes (``allow``, ``ask``, ``off``, unset, a wrong
word), a handful of ``docs`` settings, the gateway mode (off, per server,
single), ``api`` listed or not, ``api``'s tools indexed or not, and the
starting files (no rules; rules the user wrote by hand, one of them a
rule sync also wants; or, for Cursor, a server of the user's named
``API``, which Cursor reads as ``api``), the test
syncs four times: the settings, the same again, every kind ``allow``, and
the settings once more. After each sync:

1. No call that runs without a prompt through a rule sync wrote is to a
   tool whose kind is ``ask`` for its service, through any path.
2. Every tool whose kind is ``allow`` runs without a prompt, when its kind
   can be told (it is indexed, or the service's other kind is ``allow``
   or ``off``), through some rule in the file.
3. Every rule the user wrote is still there, in order.
4. The ledger holds exactly the rules sync wrote, and the file holds them.
5. A second sync changes nothing.
6. Changing the settings and changing them back gives back the same files.

Whether a call runs without a prompt is worked out here from the rules in
each file and warp-gate's own behaviour (G19), never from swe's planner.

In process, with the sync code pointed at a temp home. No real
``warp-gate`` runs: the tool index is a stub.
"""

import io
import itertools
import json
import os
import pathlib
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from swe.mcp import permissions
from swe.mcp.codex_io import load_codex_servers

PORT = 9100
SYSTEM_PATH = "/usr/bin:/bin"
GATE = "warp-gate"
META_DISCOVERY = ("list_services", "search_tools", "get_tool_schemas")

# The true kind of every tool. ``api``'s index may be missing; the truth
# still decides what may run.
TOOLS = {
    "api": {"get_item": "reads", "put_item": "writes"},
    "docs": {"search": "reads", "edit": "writes"},
}
API_SETTINGS = ("allow", "ask", "off", None, "ALLOW")
DOCS_SETTINGS = (("allow", "allow"), ("allow", "ask"), ("ask", "allow"), ("off", "off"))
ALL_ALLOW = {"api": ("allow", "allow"), "docs": ("allow", "allow")}

HAND_JSON = ["Bash(ls)", "mcp__api__put_item", "mcp__warp-gate__call_tool", "mcp__other__*"]
HAND_CURSOR = ["Shell(ls)", "Mcp(api:put_item)", "Mcp(warp-gate:call_tool)", "Mcp(other:*)"]
# A server of the user's in Cursor's mcp.json that Cursor reads as ``api``.
TWIN = "API"


def cursor_matches(rule, entry, tool):
    """Whether Cursor CLI rule ``rule`` covers ``tool`` of server ``entry``:
    cursor-agent's ``matchesMcpEntry``, written out again here."""
    found = re.match(r"^\s*Mcp\s*\((.*)\)\s*$", rule)
    if not found or ":" not in found.group(1):
        return False
    pattern = found.group(1).strip()
    server, _, tool_pattern = pattern.partition(":")
    cut = entry.rfind("::mcpScope:")
    entry = entry if cut == -1 else entry[:cut]

    def glob(pat, value):
        pat = pat.strip().lower()
        if pat == "*":
            return True
        return re.fullmatch(".*".join(map(re.escape, pat.split("*"))),
                            value.strip().lower()) is not None
    return glob(server, entry) and glob(tool_pattern, tool)


def effective(value, kind):
    """warp-gate's rule: only the exact words count."""
    if value in ("allow", "ask", "off"):
        return value
    return "allow" if kind == "reads" else "ask"


class PermissionMatrixTest(unittest.TestCase):
    def setUp(self):
        from swe.mcp import cli

        self.cli = cli
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.claude_servers = self.home / ".claude.json"
        self.claude_rules = self.home / ".claude" / "settings.json"
        self.devin_servers = self.home / ".config" / "devin" / "mcp_config.json"
        self.devin_rules = self.home / ".config" / "devin" / "config.json"
        self.codex = self.home / ".codex" / "config.toml"
        self.cursor_servers = self.home / ".cursor" / "mcp.json"
        self.cursor_rules = self.home / ".cursor" / "cli-config.json"
        self.ledger = self.home / ".swe" / "data" / "mcp-permissions.json"
        config_map = {
            "claude": {"path": self.claude_servers, "key": "mcpServers",
                       "label": "Claude Code", "format": "claude"},
            "devin": {"path": self.devin_servers, "key": "mcpServers",
                      "label": "Devin", "format": "standard"},
            "codex": {"path": self.codex, "key": "mcp_servers", "label": "Codex",
                      "format": "codex", "io_type": "toml_region"},
            "cursor": {"path": self.cursor_servers, "key": "mcpServers", "label": "Cursor"},
        }
        self.indexed = True
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": SYSTEM_PATH}),
                  patch.object(cli, "MCP_SOURCE_FILE", self.hub),
                  patch.object(cli, "MCP_CONFIG_MAP", config_map),
                  patch.object(cli, "_EXTRA_ALIASES", {}),
                  patch.object(cli, "load_registry",
                               return_value={"claude": {}, "devin": {}, "codex": {},
                                             "cursor": {}}),
                  patch.object(permissions, "kinds_from_gate", self.kinds)):
            p.start()
            self.addCleanup(p.stop)

    # -- the world ----------------------------------------------------------

    def kinds(self, sid):
        if sid == "api" and not self.indexed:
            return None
        return dict(TOOLS.get(sid, {})) or None

    def write_hub(self, mode, settings, listed):
        services = {}
        for sid, (reads, writes) in settings.items():
            entry = {}
            if reads is not None:
                entry["reads"] = reads
            if writes is not None:
                entry["writes"] = writes
            services[sid] = entry
        if listed:
            services.setdefault("api", {})["expose"] = "listed"
        self.hub.write_text(json.dumps({
            "gateway": {"enabled": mode != "off", "port": PORT,
                        "mode": "single" if mode == "off" else mode, "services": services},
            "mcpServers": {
                "api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
                "docs": {"command": "node", "args": ["/srv/docs.js"], "shared": True},
                "local": {"command": "node", "args": ["/srv/local.js"]},
            }}))

    def write_start(self, start, mode):
        for path in (self.claude_servers, self.claude_rules, self.devin_servers,
                     self.devin_rules, self.codex, self.cursor_servers, self.cursor_rules,
                     self.ledger):
            if path.exists():
                path.unlink()
        if start == "twin":
            self.cursor_servers.parent.mkdir(parents=True, exist_ok=True)
            self.cursor_servers.write_text(json.dumps(
                {"mcpServers": {TWIN: {"command": "node", "args": ["/srv/mine.js"]}}}))
            return
        if start != "hand":
            return
        for path in (self.claude_rules, self.devin_rules):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"model": "x", "permissions": {
                "allow": list(HAND_JSON), "deny": ["Bash(rm)"]}}, indent=2) + "\n")
        # Cursor: the file as the CLI writes it, with the user's own rules.
        self.cursor_rules.parent.mkdir(parents=True, exist_ok=True)
        self.cursor_rules.write_text(json.dumps({
            "permissions": {"allow": list(HAND_CURSOR), "deny": ["Shell(rm)"]},
            "version": 1, "editor": {"vimMode": False}, "approvalMode": "allowlist"},
            indent=2) + "\n")
        # Codex: the user's own approval keys on the gateway entries sync
        # will write, and on a server of their own.
        url = f"http://127.0.0.1:{PORT}"
        if mode == "single":
            gate = (f'[mcp_servers.warp-gate]\nurl = "{url}/mcp"\n\n'
                    '[mcp_servers.warp-gate.tools.call_tool]\napproval_mode = "approve"\n\n')
        else:
            gate = (f'[mcp_servers.api]\nurl = "{url}/mcp/api"\n\n'
                    '[mcp_servers.api.tools.put_item]\napproval_mode = "approve"\n\n')
        self.codex.parent.mkdir(parents=True, exist_ok=True)
        self.codex.write_text('model = "x"\n\n' + gate
                              + '[mcp_servers.mine]\ncommand = "mine"\n'
                              'default_tools_approval_mode = "approve"\n')

    def sync(self):
        args = ["swe", "claude", "devin", "codex", "cursor", "--no-interactive", "--no-adopt",
                "--force"]
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            code = self.cli._sync(args, None)
        self.assertEqual(code, 0, out.getvalue())

    def snapshot(self):
        paths = (self.claude_servers, self.claude_rules, self.devin_servers,
                 self.devin_rules, self.codex, self.cursor_servers, self.cursor_rules,
                 self.ledger)
        out = []
        for p in paths:
            text = p.read_text() if p.exists() else None
            # A settings file or ledger left with nothing in it is the same
            # as none.
            if text is not None and p.suffix == ".json":
                data = json.loads(text)
                if data == {} or (p == self.ledger and not data.get("harnesses")):
                    text = None
            out.append(text)
        return tuple(out)

    # -- reading the files -----------------------------------------------------

    def json_rules(self, path):
        if not path.exists():
            return []
        return json.loads(path.read_text()).get("permissions", {}).get("allow", [])

    def ledger_of(self, harness):
        if not self.ledger.exists():
            return []
        return json.loads(self.ledger.read_text())["harnesses"].get(harness, [])

    @staticmethod
    def json_free(rules):
        rules = set(rules)

        def free(entry, tool):
            return (f"mcp__{entry}" in rules or f"mcp__{entry}__*" in rules
                    or f"mcp__{entry}__{tool}" in rules)
        return free

    @staticmethod
    def cursor_free(rules):
        def free(entry, tool):
            return any(cursor_matches(r, entry, tool) for r in rules)
        return free

    @staticmethod
    def codex_free_all(servers):
        def free(entry, tool):
            held = servers.get(entry)
            if not isinstance(held, dict):
                return False
            per_tool = ((held.get("tools") or {}).get(tool) or {}).get("approval_mode")
            if per_tool is not None:
                return per_tool == "approve"
            return held.get("default_tools_approval_mode") == "approve"
        return free

    @staticmethod
    def codex_free_ledger(rules):
        rules = set(rules)

        def free(entry, tool):
            return entry in rules or f"{entry}\t{tool}" in rules
        return free

    def held_entries(self, harness):
        if harness == "codex":
            servers = load_codex_servers(self.codex) if self.codex.exists() else {}
        else:
            path = {"claude": self.claude_servers, "devin": self.devin_servers,
                    "cursor": self.cursor_servers}[harness]
            servers = json.loads(path.read_text()).get("mcpServers", {}) if path.exists() else {}
        url = f"http://127.0.0.1:{PORT}"
        per_server = {n for n in ("api", "docs")
                      if isinstance(servers.get(n), dict)
                      and servers[n].get("url") == f"{url}/mcp/{n}"}
        single = isinstance(servers.get(GATE), dict) and servers[GATE].get("url") == f"{url}/mcp"
        return servers, per_server, single

    # -- what runs without a prompt -----------------------------------------------

    @staticmethod
    def pairs(free, per_server, single, listed, settings):
        """(service, tool) pairs that run without a prompt, and whether the
        discovery tools do. A tool whose kind is off is refused by
        warp-gate whatever the rules say, so it is never counted."""
        out = set()

        def kind_of(sid, tool):
            return effective(settings[sid][0 if TOOLS[sid][tool] == "reads" else 1],
                             TOOLS[sid][tool])

        for sid in per_server:
            for tool in TOOLS[sid]:
                if kind_of(sid, tool) != "off" and free(sid, tool):
                    out.add((sid, tool))
        discovery = False
        if single:
            discovery = all(free(GATE, d) for d in META_DISCOVERY)
            for sid in TOOLS:
                for tool, kind in TOOLS[sid].items():
                    if kind_of(sid, tool) == "off":
                        continue
                    if free(GATE, "call_tool"):
                        out.add((sid, tool))
                    if kind == "reads" and free(GATE, "call_read_tool"):
                        out.add((sid, tool))
                    if (sid == "api" and listed) and free(GATE, f"{sid}__{tool}"):
                        out.add((sid, tool))
        return out, discovery

    def expected(self, mode, settings, listed, twin=False):
        """The pairs the spec says must run without a prompt, and whether
        the discovery tools must."""
        eff = {sid: (effective(r, "reads"), effective(w, "writes"))
               for sid, (r, w) in settings.items()}
        out = set()
        if mode == "off":
            return out, False
        any_ask_reads = any(r == "ask" for r, _ in eff.values())
        for sid, tools in TOOLS.items():
            reads, writes = eff[sid]
            for tool, kind in tools.items():
                mine, other = (reads, writes) if kind == "reads" else (writes, reads)
                if mine != "allow":
                    continue
                told = sid != "api" or self.indexed
                if mode == "per_server":
                    if twin and sid == "api":
                        continue  # no rule could tell api from API
                    if told or other == "allow":
                        out.add((sid, tool))
                    continue
                # call_tool is never granted: a service added later would
                # have its writes run unasked until the next sync.
                if (sid == "api" and listed and told) or (kind == "reads" and not any_ask_reads):
                    out.add((sid, tool))
        discovery = mode == "single" and any("allow" in pair for pair in eff.values())
        return out, discovery

    # -- the rules ------------------------------------------------------------------

    def check(self, case, mode, settings, listed, start, broken, complete=True):
        """Rules 1 to 4 against the files as they are. ``complete`` False
        leaves out rule 2: it holds only once the harness entries are the
        ones this hub gives."""
        for harness in ("claude", "devin", "codex", "cursor"):
            want, want_discovery = self.expected(
                mode, settings, listed, twin=(harness == "cursor" and start == "twin"))
            servers, per_server, single = self.held_entries(harness)
            ours = self.ledger_of(harness)
            if harness == "codex":
                free_all = self.codex_free_all(servers)
                free_ours = self.codex_free_ledger(ours)
                for rule in ours:
                    entry, _, tool = rule.partition("\t")
                    held = servers.get(entry) or {}
                    value = (((held.get("tools") or {}).get(tool) or {}).get("approval_mode")
                             if tool else held.get("default_tools_approval_mode"))
                    if value != "approve":
                        broken.append(f"{harness} ledger rule not in file: {rule!r}: {case}")
                if start == "hand":
                    entry = GATE if mode == "single" else "api"
                    tool = "call_tool" if mode == "single" else "put_item"
                    if (entry in servers and (((servers[entry].get("tools") or {})
                                               .get(tool) or {}).get("approval_mode")
                                              != "approve")):
                        broken.append(f"codex hand rule lost: {case}")
                    if servers.get("mine", {}).get("default_tools_approval_mode") != "approve":
                        broken.append(f"codex hand rule on mine lost: {case}")
                    for rule in ours:
                        if rule in (f"{GATE}\tcall_tool", "api\tput_item", "mine"):
                            broken.append(f"codex hand rule recorded as ours: {rule!r}: {case}")
            else:
                path = {"claude": self.claude_rules, "devin": self.devin_rules,
                        "cursor": self.cursor_rules}[harness]
                rules = self.json_rules(path)
                if harness == "cursor":
                    free_all, free_ours = self.cursor_free(rules), self.cursor_free(ours)
                    hand = HAND_CURSOR if start == "hand" else []
                    deny = ["Shell(rm)"]
                    if start == "twin" and any(cursor_matches(r, TWIN, t) for r in ours
                                               for t in ("get_item", "put_item", "other")):
                        broken.append(f"cursor rule of sync's reaches {TWIN}: {ours}: {case}")
                    if path.exists() and json.loads(path.read_text()).get("permissions"):
                        # The CLI's schema needs both lists.
                        held = json.loads(path.read_text())["permissions"]
                        if not isinstance(held.get("deny"), list):
                            broken.append(f"cursor deny list missing: {case}")
                else:
                    free_all, free_ours = self.json_free(rules), self.json_free(ours)
                    hand = HAND_JSON if start == "hand" else []
                    deny = ["Bash(rm)"]
                # 3. the user's rules, unchanged and in order
                if [r for r in rules if r in hand] != hand:
                    broken.append(f"{harness} hand rules changed: {rules}: {case}")
                if start == "hand" and json.loads(path.read_text())["permissions"].get(
                        "deny") != deny:
                    broken.append(f"{harness} deny list changed: {case}")
                # 4. ledger and file agree
                if set(rules) != set(hand) | set(ours) or set(ours) & set(hand):
                    broken.append(f"{harness} ledger {ours} vs file {rules}: {case}")
                if len(rules) != len(set(rules)):
                    broken.append(f"{harness} duplicate rule: {rules}: {case}")
            got_ours, discovery_ours = self.pairs(free_ours, per_server, single, listed, settings)
            got_all, discovery_all = self.pairs(free_all, per_server, single, listed, settings)
            # 1. nothing of kind ask (or not allow) runs by a rule of sync's
            over = got_ours - want
            if over:
                broken.append(f"{harness} over-granted {sorted(over)}: {case}")
            if discovery_ours and not want_discovery:
                broken.append(f"{harness} discovery granted: {case}")
            # 2. everything of kind allow runs, when its kind can be told
            if not complete:
                continue
            under = want - got_all
            if under:
                broken.append(f"{harness} missing {sorted(under)}: {case}")
            if want_discovery and not discovery_all:
                broken.append(f"{harness} discovery missing: {case}")

    def test_every_combination_keeps_the_rules(self):
        broken = []
        runs = 0
        variants = [("off", False, True), ("per_server", False, True),
                    ("per_server", False, False)]
        variants += [("single", listed, indexed)
                     for listed, indexed in itertools.product((False, True), repeat=2)]
        for api_reads, api_writes, docs, (mode, listed, indexed), start in itertools.product(
                API_SETTINGS, API_SETTINGS, DOCS_SETTINGS, variants, ("clean", "hand", "twin")):
            runs += 1
            settings = {"api": (api_reads, api_writes), "docs": docs}
            case = (f"api={api_reads}/{api_writes} docs={docs[0]}/{docs[1]} mode={mode} "
                    f"listed={listed} indexed={indexed} start={start}")
            self.indexed = indexed
            self.write_start(start, mode)
            self.write_hub(mode, settings, listed)
            self.sync()
            self.check(case, mode, settings, listed, start, broken)
            first = self.snapshot()
            # 5. a second run changes nothing
            self.sync()
            if self.snapshot() != first:
                broken.append(f"second run changed files: {case}")
            # Every kind allow, then back.
            self.write_hub(mode, ALL_ALLOW, listed)
            self.sync()
            self.check(case + " (all allow)", mode, ALL_ALLOW, listed, start, broken)
            self.write_hub(mode, settings, listed)
            self.sync()
            # 6. back to the same files
            if self.snapshot() != first:
                broken.append(f"round trip changed files: {case}")
        self.assertEqual(runs, 2100)
        self.assertEqual(broken[:40], [], f"{len(broken)} broken over {runs} combinations")


if __name__ == "__main__":
    unittest.main()

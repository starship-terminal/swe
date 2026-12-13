"""A hub sync that started before a newer change to the hub must not write
allow rules from the hub it read at its start (G36,
docs/specs/G36-gateway-permission-rules.md, "Two syncs at once").

Two runs meet: an older sync A, and a newer change to the hub (a service
shared or unshared, or its reads or writes changed) followed by its own
sync B. A reads the hub, the ledger and the harness files early and
writes late (a picker can sit open for minutes in between), so B can
land anywhere inside it. Every combination is run of:

- the gateway mode (per server, single, single with ``api`` listed);
- the change, in both directions: one that takes a grant away and one
  that gives one;
- ``docs`` as a stdio server or a hosted URL service;
- the starting files (no rules, or rules the user wrote by hand);
- the rules of the older hub already written by an earlier sync, or not;
- where B lands: after A, between A's two reads of the hub, after A has
  read everything and before it writes, and before A.

After both runs, whatever the order, the rules of
tests/test_mcp_permission_matrix.py that keep a prompt in place hold
against the hub as it reads now: no call runs without a prompt through a
rule sync wrote for a tool whose kind is ``ask``, the user's rules are
untouched, and the ledger holds exactly the rules sync wrote. One more
sync then gives the same rules as the newer hub synced alone.

In process and in one thread: B runs inside a call A makes at the chosen
point, so every order is the same on every run.
"""

import itertools
import json
import unittest
from unittest.mock import patch

from swe.mcp.codex_io import load_codex_servers

from tests import test_mcp_permission_matrix as matrix

HARNESSES = ("claude", "devin", "codex", "cursor")
DOCS = {False: {"command": "node", "args": ["/srv/docs.js"]},
        True: {"url": "https://docs.example.com/mcp"}}


def hub_state(api=("allow", "ask"), docs=("allow", "ask"), shared=True):
    return {"api": api, "docs": docs, "shared": shared}


# (what changes, the older hub, the newer hub)
CHANGES = (
    ("docs shared, its reads ask", hub_state(docs=("ask", "ask"), shared=False),
     hub_state(docs=("ask", "ask"))),
    ("docs shared, all allow", hub_state(docs=("allow", "allow"), shared=False),
     hub_state(docs=("allow", "allow"))),
    ("docs unshared", hub_state(docs=("allow", "allow")),
     hub_state(docs=("allow", "allow"), shared=False)),
    ("api reads to ask", hub_state(api=("allow", "allow")), hub_state(api=("ask", "allow"))),
    ("api writes to ask", hub_state(api=("allow", "allow")), hub_state(api=("allow", "ask"))),
    ("docs reads to ask", hub_state(), hub_state(docs=("ask", "ask"))),
    ("api reads to allow", hub_state(api=("ask", "ask")), hub_state(api=("allow", "ask"))),
)
VARIANTS = (("per_server", False), ("single", False), ("single", True))
# Where the newer change and its sync land in the older run, and the call
# of the older run they land in.
SEAMS = {"between its hub reads": "disabled_map", "before it writes": "_gate_plan"}
ORDERS = ("after it", *SEAMS, "before it")


class StaleSyncTest(matrix.PermissionMatrixTest):
    # The base class's own run belongs to its own file.
    test_every_combination_keeps_the_rules = None

    def write_state(self, mode, listed, state, hosted):
        services = {sid: dict(zip(("reads", "writes"), state[sid])) for sid in ("api", "docs")}
        if listed:
            services["api"]["expose"] = "listed"
        docs = dict(DOCS[hosted], **({"shared": True} if state["shared"] else {}))
        self.hub.write_text(json.dumps({
            "gateway": {"enabled": True, "port": matrix.PORT, "mode": mode,
                        "services": services},
            "mcpServers": {
                "api": {"command": "node", "args": ["/srv/api.js"], "shared": True},
                "docs": docs,
                "local": {"command": "node", "args": ["/srv/local.js"]},
            }}))

    @staticmethod
    def served(state):
        """The settings warp-gate goes by: a service that is not shared
        is not served, so nothing of it may run through the gateway."""
        return {"api": state["api"], "docs": state["docs"] if state["shared"] else ("off", "off")}

    def rule_view(self):
        """Every rule in place and the ledger, whatever else the files hold."""
        codex = load_codex_servers(self.codex) if self.codex.exists() else {}
        approvals = []
        for name, entry in sorted(codex.items()):
            if "default_tools_approval_mode" in entry:
                approvals.append((name, None, entry["default_tools_approval_mode"]))
            for tool, table in sorted((entry.get("tools") or {}).items()):
                approvals.append((name, tool, table.get("approval_mode")))
        return {"claude": self.json_rules(self.claude_rules),
                "devin": self.json_rules(self.devin_rules),
                "cursor": self.json_rules(self.cursor_rules),
                "codex": approvals,
                "ledger": {h: self.ledger_of(h) for h in HARNESSES}}

    def meet(self, order, newer):
        """The older sync, with ``newer`` (the change and its sync) at
        ``order``."""
        if order == "after it":
            self.sync()
            newer()
        elif order == "before it":
            newer()
            self.sync()
        else:
            real = getattr(self.cli, SEAMS[order])
            landed = []

            def call(*args, **kwargs):
                if not landed:
                    landed.append(order)
                    newer()
                return real(*args, **kwargs)
            with patch.object(self.cli, SEAMS[order], call):
                self.sync()
            self.assertEqual(landed, [order])

    def test_an_older_sync_never_brings_back_a_rule_the_newer_hub_took_away(self):
        broken = []
        runs = 0
        for (what, old, new), (mode, listed), hosted, start, synced in itertools.product(
                CHANGES, VARIANTS, (False, True), ("clean", "hand"), (False, True)):

            def begin():
                self.write_start(start, mode)
                self.write_state(mode, listed, old, hosted)
                if synced:
                    self.sync()

            def newer():
                self.write_state(mode, listed, new, hosted)
                self.sync()

            # The newer hub synced with no older run in its way.
            begin()
            newer()
            alone = self.rule_view()
            for order in ORDERS:
                runs += 1
                case = (f"{what}, mode={mode} listed={listed} hosted={hosted} start={start} "
                        f"synced={synced}, the newer sync {order}")
                begin()
                self.meet(order, newer)
                self.check(case, mode, self.served(new), listed, start, broken, complete=False)
                self.sync()
                self.check(case + " (synced again)", mode, self.served(new), listed, start,
                           broken)
                if self.rule_view() != alone:
                    broken.append(f"not the newer hub's rules after one more sync: {case}")
        self.assertEqual(runs, 672)
        self.assertEqual(broken[:40], [], f"{len(broken)} broken over {runs} combinations")

    def test_an_older_sync_works_from_the_entries_the_file_holds_now(self):
        # The older run changes no entry, so it saves no harness file and
        # the newer run's entries stay. ``api__sub``, added and shared
        # meanwhile, has no tool index: a whole-entry rule for ``api``
        # would cover its tools too (``mcp__api__sub__<tool>``), so the
        # newer sync drops it, and the older one must not put it back
        # because the entries it read at its start held no ``api__sub``.
        url = f"http://127.0.0.1:{matrix.PORT}/mcp/api__sub"
        old = hub_state(api=("allow", "allow"))

        def write(with_sub):
            self.write_state("per_server", False, old, False)
            if with_sub:
                data = json.loads(self.hub.read_text())
                data["mcpServers"]["api__sub"] = {"command": "node", "args": ["/srv/sub.js"],
                                                  "shared": True}
                self.hub.write_text(json.dumps(data))

        def newer():
            write(True)
            self.sync()

        for start, synced in itertools.product(("clean", "hand"), (False, True)):
            def begin():
                self.write_start(start, "per_server")
                write(False)
                if synced:
                    self.sync()

            begin()
            if synced:
                self.assertIn("mcp__api__*", self.json_rules(self.claude_rules))
            newer()
            alone = self.rule_view()
            self.assertNotIn("mcp__api__*", alone["claude"])
            for order in ORDERS:
                case = f"start={start} synced={synced}, the newer sync {order}"
                begin()
                self.meet(order, newer)
                for servers, rules in ((self.claude_servers, self.claude_rules),
                                       (self.devin_servers, self.devin_rules)):
                    held = json.loads(servers.read_text())["mcpServers"]
                    if held.get("api__sub", {}).get("url") == url:
                        self.assertNotIn("mcp__api__*", self.json_rules(rules), case)
                for harness in HARNESSES[:2]:
                    self.assertEqual(set(self.rule_view()[harness]) - set(matrix.HAND_JSON),
                                     set(self.ledger_of(harness)) - set(matrix.HAND_JSON), case)
                self.sync()
                self.assertEqual(self.rule_view(), alone, case)


if __name__ == "__main__":
    unittest.main()

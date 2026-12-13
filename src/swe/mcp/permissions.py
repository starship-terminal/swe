"""Harness allow rules from warp-gate's per-service read and write settings.

warp-gate (its G19) keeps two settings per service in mcp.json, beside
``expose``::

    "gateway": {"services": {"pd__wispr": {"reads": "allow", "writes": "ask"}}}

Each is ``allow``, ``ask`` or ``off``. warp-gate enforces ``off`` itself.
``allow`` versus ``ask`` is for swe: ``swe mcp sync`` writes each harness's
own allow rules for the tools a service allows, and none for the ones it
asks about. docs/specs/G36-gateway-permission-rules.md is the design.

Three parts, all logic (callers print):

- ``plan`` works out the grants ("this entry's tool runs without a
  prompt") from the settings and the gateway entries a harness holds.
- A ``RuleFormat`` per harness turns grants into its own rules and reads
  and writes them: Claude Code and Devin keep ``mcp__<entry>__<tool>``
  strings in ``permissions.allow``; the Cursor CLI keeps
  ``Mcp(<entry>:<tool>)`` strings in ``permissions.allow`` of its
  ``cli-config.json``; Codex keeps approval keys inside the server's own
  table.
- ``reconcile`` adds what is wanted and takes away only what sync wrote
  before, as the ledger (``~/.swe/data/mcp-permissions.json``) records.
  A rule the user wrote is never recorded, so it is never removed.
"""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from swe.mcp import gateway as gateway_defaults
from swe.configuration import CorruptConfigurationError
from swe.paths import atomic_write_text, data_dir_for, locked_beside

READS = "reads"
WRITES = "writes"
ALLOW = "allow"
ASK = "ask"
OFF = "off"
PERMISSIONS = (ALLOW, ASK, OFF)
DEFAULTS = {READS: ALLOW, WRITES: ASK}
SERVICES_KEY = "services"
EXPOSE_KEY = "expose"
EXPOSE_LISTED = "listed"

# warp-gate's single endpoint (its aggregate.py): the meta-tools, the
# separator of a listed tool's name, and the longest name it lists.
DISCOVERY_TOOLS = ("list_services", "search_tools", "get_tool_schemas")
CALL_READ_TOOL = "call_read_tool"
CALL_TOOL = "call_tool"
META_TOOLS = frozenset((*DISCOVERY_TOOLS, CALL_READ_TOOL, CALL_TOOL))
NAME_SEPARATOR = "__"
MAX_TOOL_NAME = 64

LEDGER_BASENAME = "mcp-permissions.json"
LEDGER_SCHEMA = 1

# A service's tools by kind: ``{tool: "reads" | "writes"}``, or None when
# warp-gate cannot say (no index, a stale one, no warp-gate).
Kinds = Callable[[str], "dict[str, str] | None"]


# -- the settings ------------------------------------------------------------


def permission_value(value, kind: str) -> str:
    """``value`` when it is exactly ``allow``, ``ask`` or ``off``, else the
    default for ``kind``: warp-gate's own rule."""
    return value if isinstance(value, str) and value in PERMISSIONS else DEFAULTS[kind]


def _service_settings(hub_data: dict | None) -> dict:
    raw = (hub_data or {}).get(gateway_defaults.GATEWAY_KEY)
    services = raw.get(SERVICES_KEY) if isinstance(raw, dict) else None
    return services if isinstance(services, dict) else {}


def permissions_of(hub_data: dict | None, sid: str) -> tuple[str, str]:
    """``(reads, writes)`` for one service, defaults filled in."""
    entry = _service_settings(hub_data).get(sid)
    entry = entry if isinstance(entry, dict) else {}
    return (permission_value(entry.get(READS), READS),
            permission_value(entry.get(WRITES), WRITES))


def is_listed(hub_data: dict | None, sid: str) -> bool:
    entry = _service_settings(hub_data).get(sid)
    return isinstance(entry, dict) and entry.get(EXPOSE_KEY) == EXPOSE_LISTED


# -- the grants --------------------------------------------------------------


@dataclass(frozen=True, order=True)
class Grant:
    """``tool`` of harness entry ``entry`` runs without a prompt; ``tool``
    None is every tool of the entry."""

    entry: str
    tool: str | None = None


@dataclass
class Plan:
    grants: set = field(default_factory=set)
    # Services that needed tool names and had none: no index, or a stale one.
    unindexed: list = field(default_factory=list)
    # Every tool name known under an entry, granted or not: a rule format
    # whose names can meet (Claude Code's ``_`` for ``.``, ``__`` inside a
    # name) uses it to drop a rule that could match one not granted.
    known: dict = field(default_factory=dict)
    # Every entry the harness holds, gateway or not.
    held: tuple = ()


def _by_kind(kinds: dict[str, str], kind: str) -> list[str]:
    return sorted(t for t, k in kinds.items() if k == kind)


def plan(hub_data: dict | None, enabled: bool, on: list[str], held: dict[str, dict],
         kinds: Kinds, withheld=frozenset(), port: int | None = None) -> Plan:
    """The grants for one harness.

    ``on`` is every service warp-gate serves (a hub entry with ``shared``),
    ``held`` the harness's entries after the run, canonical shape. Only a
    gateway entry gets a grant: ``/mcp/<id>`` for a service that is on, or
    the one ``warp-gate`` entry. ``kinds`` is asked only for a service
    whose tools have to be named. With ``port``, only an entry at the
    gateway's port as the hub reads gets a grant: one still at an older
    port (a run that kept it) is not the gateway the settings were read
    for, and gets none until a sync moves it.

    ``withheld`` is what the ``warp-gate`` entry does not serve this
    harness (its off list, when the entry names it: warp-gate's G22). The
    entry's grants are worked out from the services it reaches, so a
    service it does not reach neither takes a grant away nor gives one.
    """
    out = Plan(held=tuple(sorted(held)))
    if not enabled:
        return out

    def here(canonical) -> bool:
        return port is None or gateway_defaults.loopback_port(canonical) == port
    on = sorted(set(on))
    asked: dict[str, dict | None] = {}

    def tools_of(sid: str) -> dict | None:
        if sid not in asked:
            got = kinds(sid)
            asked[sid] = got if isinstance(got, dict) else None
            if asked[sid] is None:
                out.unindexed.append(sid)
        return asked[sid]

    for name in sorted(held):
        canonical = held[name]
        if name in on and gateway_defaults.is_gateway_entry(name, canonical) and here(canonical):
            out.grants |= _per_server(name, permissions_of(hub_data, name), tools_of)
            if asked.get(name) is not None:
                out.known[name] = set(asked[name])
    gate = gateway_defaults.GATE_NAME
    reached = [sid for sid in on if sid not in withheld]
    if gate in held and gateway_defaults.is_single_entry(held[gate]) and here(held[gate]) and reached:
        grants, names = _single(hub_data, reached, tools_of)
        out.grants |= grants
        out.known[gate] = names
    out.unindexed.sort()
    return out


def _per_server(sid: str, setting: tuple[str, str], tools_of) -> set:
    reads, writes = setting
    if ALLOW not in setting:
        return set()
    if reads == ALLOW and writes == ALLOW:
        return {Grant(sid)}
    # One kind allow, the other ask or off: name each tool of the allowed
    # kind. A whole-entry rule would hold while warp-gate refuses the off
    # kind, but Claude Code's rules are global: the same server name from
    # a project's own config, run directly, would match it too.
    kinds = tools_of(sid)
    if kinds is None:
        return set()
    kind = READS if reads == ALLOW else WRITES
    return {Grant(sid, tool) for tool in _by_kind(kinds, kind)}


def _single(hub_data: dict | None, on: list[str], tools_of) -> tuple[set, set]:
    """The ``warp-gate`` entry's grants, and every tool name known under it.

    ``call_tool`` is never granted. It runs any tool of any service, and a
    service added later (``warp-gate add``) is served at once with writes
    ``ask`` by default: a rule written for today's services would let its
    writes run unasked until the next sync. ``call_read_tool`` runs reads
    only, and a new service's reads default to ``allow``.
    """
    gate = gateway_defaults.GATE_NAME
    settings = {sid: permissions_of(hub_data, sid) for sid in on}
    grants: set = set()
    names = set(META_TOOLS)
    if any(ALLOW in pair for pair in settings.values()):
        grants |= {Grant(gate, tool) for tool in DISCOVERY_TOOLS}
    reads = [r for r, _ in settings.values()]
    if ASK not in reads and ALLOW in reads:
        grants.add(Grant(gate, CALL_READ_TOOL))
    # Tools listed by name: warp-gate lists the offered tools of each
    # listed service as ``<id>__<tool>``, leaving out a name two pairs
    # give, one too long and a meta-tool's name.
    listed = [sid for sid in on if is_listed(hub_data, sid)]
    offered: dict[str, dict[str, str]] = {}
    for sid in listed:
        kinds = tools_of(sid)
        if kinds is None:
            continue
        setting = dict(zip((READS, WRITES), settings[sid]))
        offered[sid] = {t: k for t, k in kinds.items() if setting[k] != OFF}
    owners: dict[str, int] = {}
    for sid, tools in offered.items():
        for tool in tools:
            name = sid + NAME_SEPARATOR + tool
            owners[name] = owners.get(name, 0) + 1
    for sid, tools in offered.items():
        setting = dict(zip((READS, WRITES), settings[sid]))
        for tool, kind in tools.items():
            name = sid + NAME_SEPARATOR + tool
            names.add(name)
            if (setting[kind] == ALLOW and owners[name] == 1
                    and len(name) <= MAX_TOOL_NAME and name not in META_TOOLS):
                grants.add(Grant(gate, name))
    return grants, names


def needs_index(hub_data: dict | None, on: list[str]) -> list[str]:
    """The services whose tools some harness's rules may have to name: one
    kind ``allow`` and the other not, or ``listed``. A superset of what
    ``plan`` asks for, so a sync can read them all at once."""
    out = []
    for sid in sorted(set(on)):
        reads, writes = permissions_of(hub_data, sid)
        # A listed service is read whatever it allows: its names take part
        # in the clash rule for every other listed service.
        if (ALLOW in (reads, writes) and (reads, writes) != (ALLOW, ALLOW)) or is_listed(
                hub_data, sid):
            out.append(sid)
    return out


def prefetch(sids: list[str], fetch: Kinds, workers: int = 8) -> dict:
    """``{sid: fetch(sid)}``, read side by side: each is a warp-gate run of
    about a sixth of a second, and a hub may share twenty services."""
    if not sids:
        return {}
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(workers, len(sids))) as pool:
        return dict(zip(sids, pool.map(fetch, sids)))


def kinds_from_gate(sid: str) -> dict[str, str] | None:
    """``{tool: kind}`` from ``warp-gate tools <id> --json``, or None when
    warp-gate is missing, fails, or has no current index for ``sid``."""
    from swe.mcp import gateway_commands

    try:
        data, _status = gateway_commands._gate_json(["tools", sid, "--json"])
    except gateway_commands.GateError:
        return None
    tools = data.get("tools")
    if data.get("stale") or not isinstance(tools, list):
        return None
    out: dict[str, str] = {}
    for row in tools:
        if isinstance(row, dict) and isinstance(row.get("name"), str):
            out.setdefault(row["name"], READS if row.get("read_only") is True else WRITES)
    return out


# -- the harness formats ---------------------------------------------------------


class Unwritable(Exception):
    """The rule file cannot be written: read-only (a home-manager link into
    the Nix store, say) or not a JSON object."""


_RULE_CHAR = re.compile(r"[^A-Za-z0-9_-]")


def _mcp_name(name: str) -> str:
    """A server or tool name as Claude Code and Devin write it in a tool
    name: every character outside ``A-Z a-z 0-9 _ -`` becomes ``_``."""
    return _RULE_CHAR.sub("_", name)


def writable(path: Path) -> bool:
    """Whether a rules file at ``path`` can be written (``_writable``)."""
    return _writable(path)


def _writable(path: Path) -> bool:
    """Whether an atomic write can land at ``path`` (followed through a
    link, as ``atomic_write_text`` does)."""
    target = path.resolve() if path.is_symlink() else path
    if target.exists():
        return os.access(target, os.W_OK) and os.access(target.parent, os.W_OK)
    parent = target.parent
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    return os.access(parent, os.W_OK)


class RuleFormat:
    """One harness's allow rules. Rules are strings: what a harness file
    holds for Claude Code and Devin, ``<entry>`` / ``<entry>\\t<tool>``
    keys for Codex (also what the ledger records)."""

    def rules(self, plan: "Plan") -> set[str]:
        raise NotImplementedError

    def path(self, servers_path: Path) -> Path:
        raise NotImplementedError

    def held(self, path: Path, servers: dict) -> list[str]:
        """The rules in place, in file order."""
        raise NotImplementedError

    def apply(self, path: Path, servers: dict, add: list[str], remove: set[str],
              ours: list[str]) -> bool:
        """Change the rules. Settings-file formats write their file;
        entry formats change ``servers`` for the sync's own save. ``ours``
        is every rule sync owns afterwards. True when something changed."""
        raise NotImplementedError

    def writes_servers(self) -> bool:
        return False

    def refresh(self, path: Path, servers: dict) -> None:
        """Drop from ``servers`` the rules the file no longer holds. Only
        an entry format has any: a sync reads the harness file at its
        start and saves it whole at its end, so a rule another run took
        out in between would go back in with the save."""

    def display(self, rule: str) -> str:
        """A rule as the harness file spells it, for the report."""
        return rule

    def occupied(self, servers: dict) -> set[str]:
        """Rules whose place holds a value of the user's, which sync
        leaves as it is rather than add over."""
        return set()


class SettingsAllowList(RuleFormat):
    """``permissions.allow`` in a JSON settings file: Claude Code's
    ``~/.claude/settings.json``, Devin's ``~/.config/devin/config.json``."""

    def __init__(self, relative: str, private: bool = False):
        self.relative = relative
        self.private = private

    def rules(self, plan: "Plan") -> set[str]:
        """``mcp__<entry>__<tool>``, or ``mcp__<entry>__*`` for a whole
        entry, minus any rule that could also match a call not granted.

        Names meet two ways: ``.`` and ``_`` both become ``_``, and an
        entry or tool name may hold ``__`` (entry ``pd`` with tool
        ``wispr__x`` and entry ``pd__wispr`` with tool ``x`` are both
        ``mcp__pd__wispr__x``). A rule is dropped when it matches a known
        tool that is not granted, or a name under another entry the
        harness holds whose tools sync does not know.
        """
        whole = {g.entry for g in plan.grants if g.tool is None}
        exact = {(g.entry, g.tool) for g in plan.grants if g.tool is not None}
        refused: set[str] = set()   # names a rule must not match
        unknown: dict[str, str] = {}  # entry -> prefix of names it may have
        for entry in plan.held:
            if entry in whole:
                continue
            if entry in plan.known:
                refused |= {f"mcp__{_mcp_name(entry)}__{_mcp_name(t)}"
                            for t in plan.known[entry] if (entry, t) not in exact}
            else:
                unknown[entry] = f"mcp__{_mcp_name(entry)}__"
        out = set()
        for g in sorted(plan.grants):
            prefix = f"mcp__{_mcp_name(g.entry)}__"
            if g.tool is None:
                # Either way round: ``mcp__pd__*`` covers entry
                # ``pd__wispr``'s tools, and ``mcp__pd__wispr__*`` covers
                # entry ``pd``'s tools whose names start ``wispr__``.
                clash = (any(n.startswith(prefix) for n in refused)
                         or any(p.startswith(prefix) or prefix.startswith(p)
                                for e, p in unknown.items() if e != g.entry))
                rule = prefix + "*"
            else:
                rule = prefix + _mcp_name(g.tool)
                clash = (rule in refused
                         or any(rule.startswith(p) for e, p in unknown.items()
                                if e != g.entry))
            if not clash:
                out.add(rule)
        return out

    def path(self, servers_path: Path) -> Path:
        return Path.home() / self.relative

    def _load(self, path: Path) -> dict:
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise Unwritable(f"{path} is not readable JSON") from exc
        if not isinstance(data, dict):
            raise Unwritable(f"{path} does not hold a JSON object")
        return data

    def held(self, path: Path, servers: dict) -> list[str]:
        data = self._load(path)
        perms = data.get("permissions")
        allow = perms.get("allow") if isinstance(perms, dict) else None
        return [r for r in allow if isinstance(r, str)] if isinstance(allow, list) else []

    def apply(self, path: Path, servers: dict, add: list[str], remove: set[str],
              ours: list[str]) -> bool:
        data = self._load(path)
        perms = data.get("permissions")
        if perms is None:
            perms = {}
        if not isinstance(perms, dict):
            raise Unwritable(f"{path}: permissions is not an object")
        allow = perms.get("allow")
        if allow is None:
            allow = []
        if not isinstance(allow, list):
            raise Unwritable(f"{path}: permissions.allow is not a list")
        # The user's rules where they are, then sync's, sorted: one layout
        # whatever order the settings changed in.
        mine = set(ours) | set(remove)
        new = [r for r in allow if not (isinstance(r, str) and r in mine)] + sorted(set(ours))
        if new == allow:
            return False
        if not _writable(path):
            raise Unwritable(f"{path} is read-only")
        self._place(data, perms, new)
        atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                          private=self.private)
        return True

    def _place(self, data: dict, perms: dict, allow: list[str]) -> None:
        """Put ``allow`` in ``data``. A list or object only sync's rules
        filled goes when they do."""
        if allow:
            perms["allow"] = allow
        else:
            perms.pop("allow", None)
        if perms:
            data["permissions"] = perms
        else:
            data.pop("permissions", None)


# Cursor's rule matcher (cursor-agent, permissions-service
# ``matchesMcpPattern``): ``Mcp(<server>:<tool>)``, split at the first
# ``:``, each half trimmed and lowercased, ``*`` the only wildcard. Its own
# rule builder refuses a name that is empty, longer than 256 or holds
# ``:`` or ``*``; a JS ``.`` stops at a line break, and a name with space
# at either end is trimmed into another one. Only ASCII names get a rule:
# JS ``trim`` and ``toLowerCase`` (Unicode 17 in that build) part ways
# with Python's on U+FEFF and on case pairs newer than Python's tables.
_CURSOR_REFUSED = re.compile(r"[:*\x00-\x1f\x7f]")
_CURSOR_SCOPE = "::mcpScope:"


def _cursor_key(name: str) -> str:
    """A server or tool name as Cursor compares it: its ``::mcpScope:``
    suffix cut off, trimmed, lowercased."""
    cut = name.rfind(_CURSOR_SCOPE)
    if cut != -1:
        name = name[:cut]
    return name.strip().lower()


def _cursor_name_ok(name: str) -> bool:
    return (0 < len(name) <= 256 and name.isascii() and name == name.strip()
            and not _CURSOR_REFUSED.search(name))


class CursorAllowList(SettingsAllowList):
    """``permissions.allow`` in the Cursor CLI's ``cli-config.json``:
    ``Mcp(<entry>:<tool>)``, ``Mcp(<entry>:*)`` for a whole entry.

    Always ``~/.cursor/cli-config.json``, beside the ``mcp.json`` swe
    writes. The CLI moves both with ``$CURSOR_CONFIG_DIR`` or
    ``$XDG_CONFIG_HOME``; following those here would let a run with
    another environment leave rules in a file the ledger no longer names.
    With either set, the CLI reads its rules from another folder, and its
    tools prompt.

    Its schema needs both ``allow`` and ``deny``, so a ``permissions``
    sync makes holds both and an emptied ``allow`` stays as ``[]``. The
    file also holds the CLI's sign-in, so a new one is private. The
    Cursor app does not read it.
    """

    def __init__(self):
        super().__init__(".cursor/cli-config.json", private=True)

    def rules(self, plan: "Plan") -> set[str]:
        """``Mcp(<entry>:<tool>)``, or ``Mcp(<entry>:*)`` for a whole
        entry, minus any rule that could also match a call not granted.

        Cursor compares names without case, so ``Mcp(pd:x)`` also matches
        entry ``PD``'s tool ``X``. A rule is dropped when it matches a
        known tool that is not granted, or any tool of another held entry
        whose tools sync does not know. A name Cursor cannot match exactly
        gets no rule.
        """
        whole = {g.entry for g in plan.grants if g.tool is None}
        exact = {(g.entry, g.tool) for g in plan.grants if g.tool is not None}
        refused: set[tuple[str, str]] = set()  # (server, tool) a rule must not match
        unknown: set[tuple[str, str]] = set()  # (entry, server) with tools sync does not know
        for entry in plan.held:
            if entry in whole:
                continue
            if entry in plan.known:
                refused |= {(_cursor_key(entry), _cursor_key(t))
                            for t in plan.known[entry] if (entry, t) not in exact}
            else:
                unknown.add((entry, _cursor_key(entry)))
        out = set()
        for g in sorted(plan.grants):
            if not _cursor_name_ok(g.entry) or (g.tool is not None
                                                and not _cursor_name_ok(g.tool)):
                continue
            server = _cursor_key(g.entry)
            if any(s == server for e, s in unknown if e != g.entry):
                continue
            if g.tool is None:
                if not any(s == server for s, _ in refused):
                    out.add(f"Mcp({g.entry}:*)")
            elif (server, _cursor_key(g.tool)) not in refused:
                out.add(f"Mcp({g.entry}:{g.tool})")
        return out

    def apply(self, path: Path, servers: dict, add: list[str], remove: set[str],
              ours: list[str]) -> bool:
        perms = self._load(path).get("permissions")
        deny = perms.get("deny") if isinstance(perms, dict) else None
        if deny is not None and not isinstance(deny, list):
            raise Unwritable(f"{path}: permissions.deny is not a list")
        return super().apply(path, servers, add, remove, ours)

    def _place(self, data: dict, perms: dict, allow: list[str]) -> None:
        perms["allow"] = allow
        if perms.get("deny") is None:
            perms["deny"] = []
        if not allow and not perms["deny"] and set(perms) == {"allow", "deny"} and set(
                data) <= {"permissions"}:
            # Nothing but what sync made: leave no file content behind.
            data.pop("permissions", None)
            return
        data["permissions"] = perms


class CodexApproval(RuleFormat):
    """Codex's approval keys inside ``[mcp_servers.<entry>]``:
    ``default_tools_approval_mode = "approve"`` for the whole entry,
    ``[mcp_servers.<entry>.tools.<tool>] approval_mode = "approve"`` for
    one tool. A key holding any other value is the user's."""

    APPROVE = "approve"
    DEFAULT_KEY = "default_tools_approval_mode"
    TOOLS_KEY = "tools"
    TOOL_KEY = "approval_mode"

    def writes_servers(self) -> bool:
        return True

    def refresh(self, path: Path, servers: dict) -> None:
        """Bring each entry's approval keys in line with what ``path``
        holds now, never towards more approval than the file gives.

        An approval stays only when the entry carried it at the run's
        start and the file still holds the same one. One taken out since
        (by another sync, or by hand) does not go back in with the save.
        One given since is not carried over either: it may have been given
        for another server put under the name meanwhile, which this run's
        save replaces. A value other than ``approve`` that the file holds
        now (the user's ``prompt``) is taken as it is, so the save does
        not undo it and sync writes no approval over it. An entry the
        file no longer holds keeps none. A file that does not parse is
        left to the save, which refuses it."""
        from swe.mcp.codex_io import load_codex_servers

        try:
            live = load_codex_servers(path) if path.exists() else {}
        except (CorruptConfigurationError, OSError):
            return
        for name, entry in servers.items():
            if not isinstance(entry, dict):
                continue
            now = live.get(name)
            now = now if isinstance(now, dict) else {}
            kept = copy.deepcopy(entry)
            self._settle(kept, self.DEFAULT_KEY, now)
            tools = kept.get(self.TOOLS_KEY)
            now_tools = now.get(self.TOOLS_KEY)
            now_tools = now_tools if isinstance(now_tools, dict) else {}
            if tools is None and any(self._refusal(t) for t in now_tools.values()):
                tools = kept[self.TOOLS_KEY] = {}
            if isinstance(tools, dict):
                for tool in sorted(set(tools) | {t for t, v in now_tools.items()
                                                 if self._refusal(v)}):
                    table = tools.get(tool, {})
                    if not isinstance(table, dict):
                        continue
                    was = dict(table)
                    now_table = now_tools.get(tool)
                    self._settle(table, self.TOOL_KEY,
                                 now_table if isinstance(now_table, dict) else {})
                    if table or (tool in tools and not was):
                        # A table that was empty already is the user's.
                        tools[tool] = table
                    else:
                        tools.pop(tool, None)
                if not tools and entry.get(self.TOOLS_KEY) != {}:
                    del kept[self.TOOLS_KEY]
            servers[name] = kept

    def _refusal(self, table) -> bool:
        """Whether a tool's table in the file says anything but approve."""
        return (isinstance(table, dict) and self.TOOL_KEY in table
                and table[self.TOOL_KEY] != self.APPROVE)

    def _settle(self, table: dict, key: str, now: dict) -> None:
        """One approval key of ``table`` against the file's ``now``: the
        file's value when it is not ``approve``, the key as it is when
        both hold the same, else no key."""
        if key in now and now[key] != self.APPROVE:
            table[key] = copy.deepcopy(now[key])
        elif key in table and table[key] != now.get(key):
            del table[key]

    def rules(self, plan: "Plan") -> set[str]:
        # Inside the server's own table: no name can meet another's.
        return {g.entry if g.tool is None else f"{g.entry}\t{g.tool}" for g in plan.grants}

    def display(self, rule: str) -> str:
        from swe.mcp.codex_io import _toml_key

        name, _, tool = rule.partition("\t")
        if not tool:
            return f'mcp_servers.{_toml_key(name)}.{self.DEFAULT_KEY} = "{self.APPROVE}"'
        return (f'mcp_servers.{_toml_key(name)}.{self.TOOLS_KEY}.{_toml_key(tool)}.'
                f'{self.TOOL_KEY} = "{self.APPROVE}"')

    def occupied(self, servers: dict) -> set[str]:
        out = set()
        for name, entry in servers.items():
            if not isinstance(entry, dict):
                continue
            if entry.get(self.DEFAULT_KEY, self.APPROVE) != self.APPROVE:
                out.add(name)
            tools = entry.get(self.TOOLS_KEY)
            if isinstance(tools, dict):
                for tool, table in tools.items():
                    if not isinstance(table, dict) or table.get(
                            self.TOOL_KEY, self.APPROVE) != self.APPROVE:
                        out.add(f"{name}\t{tool}")
            elif tools is not None:
                out.add(f"{name}\t*")
        return out

    def path(self, servers_path: Path) -> Path:
        return servers_path

    def held(self, path: Path, servers: dict) -> list[str]:
        out = []
        for name in sorted(servers):
            entry = servers[name]
            if not isinstance(entry, dict):
                continue
            if entry.get(self.DEFAULT_KEY) == self.APPROVE:
                out.append(name)
            tools = entry.get(self.TOOLS_KEY)
            if isinstance(tools, dict):
                for tool in sorted(tools):
                    table = tools[tool]
                    if isinstance(table, dict) and table.get(self.TOOL_KEY) == self.APPROVE:
                        out.append(f"{name}\t{tool}")
        return out

    def apply(self, path: Path, servers: dict, add: list[str], remove: set[str],
              ours: list[str]) -> bool:
        # Checked before ``servers`` changes: the sync saves it only when
        # something changed, and a read-only file must stay unsaved.
        if path.exists() and not _writable(path):
            raise Unwritable(f"{path} is read-only")
        changed = False
        for rule in sorted(remove):
            name, _, tool = rule.partition("\t")
            entry = servers.get(name)
            if not isinstance(entry, dict):
                continue
            if not tool:
                if entry.get(self.DEFAULT_KEY) == self.APPROVE:
                    servers[name] = {k: v for k, v in entry.items() if k != self.DEFAULT_KEY}
                    changed = True
                continue
            tools = entry.get(self.TOOLS_KEY)
            table = tools.get(tool) if isinstance(tools, dict) else None
            if isinstance(table, dict) and table.get(self.TOOL_KEY) == self.APPROVE:
                table = {k: v for k, v in table.items() if k != self.TOOL_KEY}
                tools = dict(tools)
                if table:
                    tools[tool] = table
                else:
                    del tools[tool]
                entry = dict(entry)
                if tools:
                    entry[self.TOOLS_KEY] = tools
                else:
                    entry.pop(self.TOOLS_KEY, None)
                servers[name] = entry
                changed = True
        for rule in add:
            name, _, tool = rule.partition("\t")
            entry = servers.get(name)
            if not isinstance(entry, dict):
                continue
            entry = dict(entry)
            if not tool:
                if self.DEFAULT_KEY in entry:
                    continue  # the user's value: never overwritten
                entry[self.DEFAULT_KEY] = self.APPROVE
            else:
                tools = entry.get(self.TOOLS_KEY)
                if tools is not None and not isinstance(tools, dict):
                    continue
                tools = dict(tools or {})
                table = tools.get(tool)
                if table is not None and not isinstance(table, dict):
                    continue
                table = dict(table or {})
                if self.TOOL_KEY in table:
                    continue
                table[self.TOOL_KEY] = self.APPROVE
                tools[tool] = table
                # Sorted, so one layout whatever order rules came in.
                entry[self.TOOLS_KEY] = dict(sorted(tools.items()))
            servers[name] = entry
            changed = True
        return changed


FORMATS: dict[str, RuleFormat] = {
    "claude": SettingsAllowList(".claude/settings.json"),
    "devin": SettingsAllowList(".config/devin/config.json", private=True),
    "codex": CodexApproval(),
    "cursor": CursorAllowList(),
}


def format_for(harness: str) -> RuleFormat | None:
    return FORMATS.get(harness)


# -- ownership -------------------------------------------------------------------


def ledger_path(home: Path | None = None) -> Path:
    return data_dir_for(home) / LEDGER_BASENAME


def locked_ledger(path: Path | None = None):
    """Hold the ledger's lock for a ``with`` block: one sync at a time
    reads the hub, settles a harness's rules and records them."""
    path = path or ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    return locked_beside(path)


def read_ledger(path: Path | None = None) -> dict[str, list[str]]:
    """``{harness: [rules sync wrote]}``, read strictly: empty when there
    is no ledger yet, and ``CorruptConfigurationError`` for one that
    exists and cannot be read or parsed, or holds no ``harnesses`` map.

    For the run that is about to change rules. A ledger it cannot read is
    not an empty one: every rule sync wrote would read as the user's and
    stay, and the next record would replace the file and drop the other
    harnesses' records for good."""
    path = path or ledger_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:
        # RecursionError: JSON nested deeper than the decoder goes.
        raise CorruptConfigurationError(
            f"Cannot read {path} ({exc}): it records the allow rules swe wrote. "
            "Fix the file, or remove it to treat every rule in place as your own.") from exc
    harnesses = data.get("harnesses") if isinstance(data, dict) else None
    if not isinstance(harnesses, dict):
        raise CorruptConfigurationError(
            f"{path} holds no harnesses map: it records the allow rules swe wrote. "
            "Fix the file, or remove it to treat every rule in place as your own.")
    for harness, rules in harnesses.items():
        if not isinstance(rules, list) or not all(isinstance(r, str) for r in rules):
            raise CorruptConfigurationError(
                f"{path} holds no rule list for {harness}: it records the allow rules swe "
                "wrote. Fix the file, or remove it to treat every rule in place as your own.")
    return {harness: list(rules) for harness, rules in harnesses.items()}


def load_ledger(path: Path | None = None) -> dict[str, list[str]]:
    """``{harness: [rules sync wrote]}``; empty when missing or unreadable.
    For a preview, which writes nothing."""
    try:
        return read_ledger(path)
    except CorruptConfigurationError:
        return {}


def save_ledger(ledger: dict[str, list[str]], path: Path | None = None) -> None:
    path = path or ledger_path()
    body = {"schema": LEDGER_SCHEMA,
            "harnesses": {h: sorted(set(r)) for h, r in sorted(ledger.items()) if r}}
    text = json.dumps(body, indent=2) + "\n"
    try:
        if path.read_text(encoding="utf-8") == text:
            return
    except OSError:
        pass
    atomic_write_text(path, text)


@dataclass
class Change:
    """What reconciling one harness did, or would do."""

    added: list = field(default_factory=list)
    removed: list = field(default_factory=list)
    ours: list = field(default_factory=list)
    unwritable: str | None = None
    note: str | None = None
    changed: bool = False
    # The rule file could not be read, so whether it still holds the
    # rules in ``removed`` is not known.
    unverified: bool = False

    @property
    def stuck(self) -> list:
        """Rules sync wrote that are wanted no longer and could not be
        taken out: they still let their tools run without a prompt."""
        return list(self.removed) if self.unwritable else []

    def shown(self, fmt: RuleFormat) -> "Change":
        """This change with each rule as the harness file spells it."""
        return Change([fmt.display(r) for r in self.added],
                      [fmt.display(r) for r in self.removed], list(self.ours),
                      self.unwritable, self.note, self.changed, self.unverified)

    def to_json(self, unindexed: list[str]) -> dict:
        return {"added": list(self.added), "removed": list(self.removed),
                "unwritable": self.unwritable, "unindexed": list(unindexed)}


def reconcile(fmt: RuleFormat, path: Path, servers: dict, want: set[str],
              ours_before: list[str], dry_run: bool,
              record: Callable[[list], None] | None = None) -> Change:
    """Bring one harness's rules to ``want``, touching only sync's own.

    ``servers`` is the harness's entries after the run (raw, in its own
    format); an entry format changes it in place. Returns the change and
    the rules sync owns afterwards (``ours``)."""
    out = Change()
    try:
        held = fmt.held(path, servers)
    except Unwritable as exc:
        # Unreadable now (a half-edited file, say): what sync wrote before
        # is still sync's to take out once it reads again.
        out.unwritable, out.note = str(path), str(exc)
        out.unverified = True
        out.ours = sorted(set(ours_before))
        out.added = sorted(want)
        out.removed = sorted(set(ours_before) - want)
        return out
    held_set = set(held)
    ours = set(ours_before) & held_set  # a rule the user took out is not ours
    blocked = fmt.occupied(servers)
    # ``<entry>\t*``: the entry's ``tools`` is not a table, so no tool
    # rule can go in it.
    add = sorted(r for r in want - held_set if r not in blocked
                 and not ("\t" in r and r.partition("\t")[0] + "\t*" in blocked))
    remove = ours - want
    out.added, out.removed = add, sorted(remove)
    out.ours = sorted((ours - remove) | set(add))
    if dry_run or not (add or remove):
        return out
    if record is not None and add:
        # Recorded before the write: a crash after it leaves a rule in the
        # ledger the file lacks, which the next run drops, never a rule in
        # the file the ledger lacks, which would then read as the user's.
        # So nothing is retired here either: a rule recorded before stays
        # recorded until the write that takes it out has gone through.
        record(sorted(set(ours_before) | set(add)))
    try:
        out.changed = fmt.apply(path, servers, add, remove, out.ours)
    except (Unwritable, OSError) as exc:
        # OSError: the write itself failed (a full disk) after the file
        # looked writable. Nothing changed either way.
        out.unwritable, out.note = str(path), str(exc)
        out.ours = sorted(ours)
        return out
    return out

#!/usr/bin/env python3
"""swe mcp — MCP server manager for AI coding tools.

Usage: swe mcp <command> [args] [--help]

Commands:
  discover [--apply] [--json]     Find MCP servers across tool configs
  list [tool]                    Matrix view of MCP servers across tools
  status [tool]                  List with health checks
  sync <source> <target...>      Copy servers source → target(s) (any pair)
  diff <tool1> <tool2>           Compare two tools' configs
  edit <tool> <name>             Edit one server config in one tool
  validate [tool...]             Validate MCP config shape for one/all tools
  add <name> ...                 Add a server to the hub (and harnesses)
  remove <name> [--from=...]     Remove a server everywhere, or from given places
  enable/disable <name>          Switch a server on/off per harness
  set <name> ...                 Change a hub server's URL, command or keys
  rename <old> <new>             Rename a server everywhere
  set-type <name> TYPE           Label a hub server
  info <name>                    One server's full detail
  tools <name>                   List a server's tools by handshake
  doctor                         Deep diagnostics
  gateway                        Shared servers, services and warp-gate's settings
  secret set NAME                Store a ${NAME} value in the secrets file

Run 'swe mcp <command> help' for detailed help on each command.
"""

import fnmatch
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from contextlib import ExitStack, nullcontext, redirect_stdout
from datetime import datetime
from pathlib import Path

from swe.configuration import (
    ConfigurationError,
    CorruptConfigurationError,
    parse_json_object,
)
from swe.console import c, cpad, sanitize, strip_ansi, terminal_width, truncate, visible_len
from swe.json_output import emit, take_json_flag, error_stream
from swe.table import Table
from swe.harness.registry import load_registry as _load_registry
from swe.harness.registry import alias_map as _harness_alias_map
from swe.mcp.inventory import server_inventory
from swe.mcp import gateway as gateway_defaults
from swe.mcp import permissions as mcp_permissions
from swe.flags import expand_value_flags
from swe.mcp.models import ToggleReply
from swe.mcp.models import InfoReply, PlaceRow, SetTypeReply, ToolsReply
from swe.mcp.secrets import _SECRET_FLAG_RE
from swe.mcp.secrets import load_secrets
from swe.mcp.secrets import redact as redact_secrets
from swe.mcp.secrets import shield_credentials
from swe.mcp.secrets import resolve as resolve_secrets
from swe.mcp.secrets import scrub_args, scrub_url
from swe.mcp.secrets import remove_secret, set_secret
from swe.mcp.secrets import unresolved_names
from swe.paths import (atomic_write_text, CONFIG_DIR, MCP_SOURCE_FILE, make_private,
                       private_mode_change)
from swe.mcp.formats import (
    McpFormatHandler,
    convert_server_between_formats,
    get_conversion_issues,
    get_format_handler,
    normalize_server as normalize_server_any,
)
from swe.mcp.codex_io import load_codex_servers, save_codex_servers
from swe.multiselect import Choice, multiselect


# Maps canonical tool name → MCP config location.
# Tools not listed here are skipped by mcp commands.
MCP_CONFIG_MAP = {
    "claude": {
        "path": Path.home() / ".claude.json",
        "key": "mcpServers",
        "label": "Claude Code",
        "format": "claude",
    },
    "claude-desktop": {
        "path": Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json",
        "key": "mcpServers",
        "label": "Claude Desktop",
        # Its config file launches local servers only; a remote one is added
        # in Claude Desktop itself (Settings > Connectors).
        "local_only": True,
    },
    "cursor": {
        "path": Path.home() / ".cursor" / "mcp.json",
        "key": "mcpServers",
        "label": "Cursor",
    },
    "copilot": {
        "path": Path.home() / ".copilot" / "mcp-config.json",
        "key": "mcpServers",
        "label": "Copilot",
        "format": "copilot",
    },
    "cline": {
        "path": Path.home() / ".cline" / "data" / "settings" / "cline_mcp_settings.json",
        "key": "mcpServers",
        "label": "Cline",
    },
    "lmstudio": {
        "path": Path.home() / ".lmstudio" / "mcp.json",
        "key": "mcpServers",
        "label": "LM Studio",
    },
    "gemini": {
        # Antigravity (the app and its `agy` CLI) reads ~/.gemini/config/
        # since it moved its data there in October 2026 (a `.migrated`
        # marker sits beside the file). Docs: antigravity.google/docs/mcp.
        # It takes ``serverUrl`` or ``url`` for a remote server; swe writes
        # ``url``, which every reader of a raw entry here understands.
        "path": Path.home() / ".gemini" / "config" / "mcp_config.json",
        "key": "mcpServers",
        "label": "Gemini",
        # Where swe wrote before the move. Antigravity no longer reads it:
        # sync names any servers still there and leaves the file alone,
        # and `swe mcp discover` skips it, so a stale copy never overwrites
        # the hub or brings back a server removed from it.
        "legacy_paths": (Path.home() / ".gemini" / "antigravity" / "mcp_config.json",),
        # Antigravity creates this file empty; read that as no servers.
        "empty_ok": True,
    },
    "opencode": {
        "path": Path.home() / ".config" / "opencode" / "opencode.json",
        "key": "mcp",
        "label": "opencode",
        "format": "opencode",
    },
    "kilo": {
        # Kilo is an opencode fork: same mcp schema in its own config.
        "path": Path.home() / ".config" / "kilo" / "kilo.jsonc",
        "key": "mcp",
        "label": "Kilo",
        "format": "opencode",
    },
    "codex": {
        "path": Path.home() / ".codex" / "config.toml",
        "key": "mcp_servers",
        "label": "Codex",
        "format": "codex",
        "io_type": "toml_region",
    },
    "droid": {
        "path": Path.home() / ".factory" / "mcp.json",
        "key": "mcpServers",
        "label": "Factory Droid",
        "format": "droid",
    },
    # Devin Local 3.6+ (CLI v3000.3): dedicated mcp_config.json.
    # Docs: https://docs.devin.ai/cli/extensibility/mcp/configuration
    # Not ~/.devin/mcp.json (the unverified ~/.<tool>/mcp.json guess).
    "devin": {
        "path": Path.home() / ".config" / "devin" / "mcp_config.json",
        "key": "mcpServers",
        "label": "Devin",
        "format": "standard",
    },
}

# Aliases for tools that aren't in the harness.json registry (always-available peers).
_EXTRA_ALIASES = {
    "claude-desktop": "claude-desktop",
    "cd": "claude-desktop",
    "codex": "codex",
    "cx-toml": "codex",
}


def _unverified_mcp_config(tool_name: str) -> dict:
    """Optimistic default MCP descriptor for a harness without an explicit
    ``MCP_CONFIG_MAP`` entry.

    Assumes the de-facto convention ``~/.<tool>/mcp.json`` with the
    standard ``mcpServers`` key. Flagged ``unverified`` so the UI can
    distinguish "we know this path is correct" from "we're guessing".
    Callers should gate input via :func:`resolve_tool_arg` so typo'd
    names don't silently get a default.
    """
    return {
        "path": Path.home() / f".{tool_name}" / "mcp.json",
        "key": "mcpServers",
        "label": "unverified",
        "format": "standard",
        "unverified": True,
    }


# Registry names become ``~/.<name>/mcp.json``. A hand-edited or malformed
# registry entry containing ``/``, ``\`` or ``..`` would turn `mcp sync`
# into a write outside the home directory — only plain names are safe.
_SAFE_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def get_tool_config(tool_name: str) -> dict | None:
    """Return the MCP config descriptor for any tool name, or None.

    Verified tools use ``MCP_CONFIG_MAP``. Any other non-empty name gets
    an optimistic unverified default (see :func:`_unverified_mcp_config`),
    unless the name could not form a safe ``~/.<name>/`` path.
    """
    if not tool_name:
        return None
    if is_hub(tool_name):
        return {"path": MCP_SOURCE_FILE, "key": MCP_SOURCE_KEY,
                "label": "hub", "format": "standard"}
    cfg = MCP_CONFIG_MAP.get(tool_name)
    if cfg:
        return cfg
    if not _SAFE_TOOL_NAME_RE.match(tool_name):
        return None
    return _unverified_mcp_config(tool_name)


# ── Registry & alias resolution ─────────────────────────────────────


def load_registry() -> dict:
    return _load_registry()


def alias_map(registry: dict) -> dict:
    """Return {alias_or_name: canonical_name} for every tool (+ MCP extras)."""
    amap = _harness_alias_map(registry)
    amap.update(_EXTRA_ALIASES)
    return amap


def resolve(registry: dict, key: str) -> str | None:
    return alias_map(registry).get(key)


def _unsafe_registry_name(name: str | None) -> bool:
    """True when an arg resolved to a name ``get_tool_config`` refuses.

    resolve_tool_arg accepts every registry name, but a name that cannot
    form a safe ``~/.<name>/`` path gets no config and is skipped by
    get_mcp_tools — indexing its output with such a name would raise
    KeyError. The hub resolves to its own label and is always usable.
    """
    return bool(name) and not is_hub(name) and get_tool_config(name) is None


def get_mcp_tools(registry: dict) -> dict:
    """Return {canonical_name: mcp_config} for tools that have MCP support.

    Verified tools (with an explicit ``MCP_CONFIG_MAP`` entry) come first.
    Every other harness in the registry gets an optimistic unverified
    default at ``~/.<tool>/mcp.json`` so ``swe mcp sync`` works between
    any two registry harnesses without per-tool code changes.
    """
    amap = alias_map(registry)
    result = {}
    for name, mcp_cfg in MCP_CONFIG_MAP.items():
        # Check if this tool is in the registry (or is an extra like claude-desktop)
        if name in registry or name in _EXTRA_ALIASES:
            result[name] = mcp_cfg
        else:
            # Check if it's an alias that resolves to something in registry
            resolved = amap.get(name)
            if resolved and resolved in MCP_CONFIG_MAP:
                result[resolved] = MCP_CONFIG_MAP[resolved]
    # Optimistic defaults: any registry harness without an explicit entry
    # is still sync-capable via the ~/.<tool>/mcp.json convention. Unsafe
    # names get no config from get_tool_config and are skipped here too.
    for name in registry:
        if name not in result:
            cfg = get_tool_config(name)
            if cfg:
                result[name] = cfg
    return result


# ── JSON helpers ──────────────────────────────────────────────────────


def _strip_jsonc(text: str) -> str:
    """Drop ``//`` and ``/* */`` comments and trailing commas.

    A ``.jsonc`` file that fails to parse reads as ``{}`` and a later
    write would emit only the synced slice, dropping every other key.
    Comments and trailing commas are the whole of the JSONC extension;
    stripping both keeps the rest of the file intact. String contents
    (``https://``, ``,}``) are preserved in both passes.
    """
    out: list[str] = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and text[i : i + 2] != "*/":
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1

    text = "".join(out)
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_str = False
            i += 1
        elif ch == '"':
            in_str = True
            out.append(ch)
            i += 1
        elif ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "}]":
                i += 1  # trailing comma: drop it
            else:
                out.append(ch)
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def load_json(path: Path, *, empty_ok: bool = False) -> dict:
    """Parse a harness MCP config file, strictly.

    These files hold far more than the MCP slice — ``~/.claude.json``
    carries the account's OAuth tokens and project state — so a file that
    fails to parse must never look like ``{}``: any caller that then saves
    would destroy everything else in it. Raises
    :class:`CorruptConfigurationError`; missing files still return ``{}``.
    Read paths (``get_tool_loader``, ``get_hub_servers``) catch it and warn;
    write paths let it propagate so a malformed file is never overwritten.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError) as exc:
        raise CorruptConfigurationError(f"Cannot read {path}: {exc}") from exc
    if empty_ok and not text.strip():
        # Antigravity creates its mcp_config.json empty, and refusing it
        # as corrupt left the harness with no way to receive a server.
        # Opt-in per config: an empty ~/.claude.json can be a harness's
        # truncate-then-write caught halfway, and saving over it would
        # drop everything the harness was about to write.
        return {}
    if path.suffix == ".jsonc":
        text = _strip_jsonc(text)
    return parse_json_object(text, path)


def save_json(path: Path, data: dict):
    """Write a harness MCP config, private: 0600 when new, and an existing
    file's mode minus any group or other bit (``paths.private_mode``).

    These files carry resolved API tokens. The previous tmp+rename left a
    0600 config world-readable, because the temp file was created fresh
    under the umask rather than inheriting the target's mode.
    """
    atomic_write_text(path, json.dumps(data, indent=2) + "\n", private=True)


def _skip_jsonc_ws_comments(text: str, i: int) -> int:
    """Advance past whitespace and ``//`` / ``/* */`` comments."""
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
        elif ch == "/" and text[i + 1 : i + 2] == "/":
            end = text.find("\n", i)
            i = n if end == -1 else end
        elif ch == "/" and text[i + 1 : i + 2] == "*":
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
        else:
            break
    return i


def _skip_jsonc_string(text: str, i: int) -> int:
    """Advance past the string starting at ``text[i] == '"'``."""
    i += 1
    n = len(text)
    while i < n and text[i] != '"':
        i += 2 if text[i] == "\\" else 1
    return min(i + 1, n)


def _jsonc_key_span(text: str, key: str) -> tuple[int, int] | None:
    """``(start, end)`` of the value bound to top-level ``key``, or None.

    Only the value span is returned — the ``"key":`` prefix is left in
    place, so a rewrite touches nothing else in the file.
    """
    i = _skip_jsonc_ws_comments(text, 0)
    if i >= len(text) or text[i] != "{":
        return None
    i += 1
    n = len(text)
    while True:
        i = _skip_jsonc_ws_comments(text, i)
        if i >= n or text[i] == "}":
            return None
        if text[i] == ",":
            i += 1
            continue
        if text[i] != '"':
            return None
        content = text[i + 1 : _skip_jsonc_string(text, i) - 1]
        i = _skip_jsonc_ws_comments(text, _skip_jsonc_string(text, i))
        if i >= n or text[i] != ":":
            return None
        vstart = _skip_jsonc_ws_comments(text, i + 1)
        # Walk the value; it ends at the next depth-0 comma or bracket.
        depth = 0
        i = vstart
        while i < n:
            ch = text[i]
            if ch == '"':
                i = _skip_jsonc_string(text, i)
                continue
            if ch == "/" and text[i + 1 : i + 2] in ("/", "*"):
                i = _skip_jsonc_ws_comments(text, i)
                continue
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                if depth == 0:
                    return (vstart, i) if content == key else None
                depth -= 1
            elif ch == "," and depth == 0:
                if content == key:
                    return (vstart, i)
                break
            i += 1
        else:
            return None


def _jsonc_last_value_end(text: str) -> int | None:
    """Offset just past the last top-level member's value, or None.

    Unlike ``text.rfind("}")``, comments and whitespace trailing the last
    member are left out of the result. Inserting ``", member"`` here keeps
    them attached to the closing brace — a plain ``rstrip`` head would
    drop the comma onto a comment line and break the file.
    """
    i = _skip_jsonc_ws_comments(text, 0)
    if i >= len(text) or text[i] != "{":
        return None
    i += 1
    n = len(text)
    last_end: int | None = None
    while True:
        i = _skip_jsonc_ws_comments(text, i)
        if i >= n or text[i] == "}":
            return last_end
        if text[i] == ",":
            i += 1
            continue
        if text[i] != '"':
            return last_end
        i = _skip_jsonc_ws_comments(text, _skip_jsonc_string(text, i))
        if i >= n or text[i] != ":":
            return last_end
        i = _skip_jsonc_ws_comments(text, i + 1)
        depth = 0
        vend: int | None = None
        while i < n:
            ch = text[i]
            if ch == '"':
                i = _skip_jsonc_string(text, i)
                vend = i
                continue
            if ch == "/" and text[i + 1 : i + 2] in ("/", "*"):
                i = _skip_jsonc_ws_comments(text, i)
                continue
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                if depth == 0:
                    return vend
                depth -= 1
            elif ch == "," and depth == 0:
                break
            i += 1
            if ch not in " \t\r\n":
                vend = i
        else:
            return last_end
        last_end = vend


def _jsonc_member_indent(text: str, vstart: int) -> str:
    """Leading whitespace of the line holding the member that owns vstart."""
    line_start = text.rfind("\n", 0, vstart) + 1
    line = text[line_start:vstart]
    return line[: len(line) - len(line.lstrip())]


def splice_json_member(raw: str, key: str, value) -> str | None:
    """``raw`` with only top-level ``key``'s value replaced by ``value``.

    Every other byte of the text stays as it was; an absent member is
    appended inside the root object. Returns None when the member cannot
    be found or inserted cleanly.
    """
    rendered = json.dumps(value, indent=2, ensure_ascii=False)
    span = _jsonc_key_span(raw, key)
    if span is not None:
        vstart, vend = span
        # The span of the last member runs up to the root's closing brace;
        # keep the whitespace before that brace where it was.
        while vend > vstart and raw[vend - 1] in " \t\r\n":
            vend -= 1
        indent = _jsonc_member_indent(raw, vstart)
        return raw[:vstart] + rendered.replace("\n", "\n" + indent) + raw[vend:]
    # Member absent: append inside the root object, matching the two-
    # space indent these files use.
    close = raw.rfind("}")
    if close == -1:
        return None
    head = raw[:close].rstrip()
    member = f'"{key}": {rendered.replace(chr(10), chr(10) + "  ")}'
    if head.endswith("{") or head.endswith(","):
        return head + "\n  " + member + "\n" + raw[close:]
    # The comma must land on live JSON: when a // comment trails
    # the last member, splicing at head would park it inside the
    # comment and break the file. Insert after the value instead.
    vend = _jsonc_last_value_end(raw)
    if vend is None:
        return None
    return raw[:vend] + ",\n  " + member + "\n" + raw[vend:]


def _save_jsonc_slice(path: Path, key: str, value) -> bool:
    """Rewrite only ``key``'s value in a .jsonc file, keeping its comments.

    Returns False when the member cannot be found or inserted cleanly —
    the caller then falls back to a full reserialize (and warns).
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return False
    new_text = splice_json_member(raw, key, value)
    if new_text is None:
        return False
    atomic_write_text(path, new_text, private=True)
    return True


# ── Server helpers ────────────────────────────────────────────────────


def get_tool_loader(tool_name: str):
    """Return ``(path) -> {server_name: cfg}`` slice loader for the given tool.

    JSON tools return the slice of the file under their declared ``key``.
    codex (TOML-region) returns the slice directly because its loader
    already understands the file format and only emits MCP entries.
    Unverified tools fall back to the standard JSON loader at their
    optimistic ``~/.<tool>/mcp.json`` path.
    """
    cfg = get_tool_config(tool_name)
    if not cfg:
        return None
    if cfg.get("io_type") == "toml_region":
        def _load_toml(p):
            if not p.exists():
                return {}
            try:
                return load_codex_servers(p)
            except CorruptConfigurationError as exc:
                # Read paths degrade; writes refuse via save_codex_servers.
                print(c("yellow", f"  {exc}"), file=sys.stderr)
                return {}
        return _load_toml
    key = cfg["key"]
    def _load(p):
        if not p.exists():
            return {}
        try:
            data = load_json(p, empty_ok=cfg.get("empty_ok", False))
        except CorruptConfigurationError as exc:
            # Diagnostics go to stderr so `mcp ... --json` output stays
            # machine-readable.
            print(c("yellow", f"  {exc}"), file=sys.stderr)
            return {}
        servers = data.get(key, {})
        if not isinstance(servers, dict):
            print(
                c("yellow", f"  {p}: '{key}' is not an object — skipping {tool_name}"),
                file=sys.stderr,
            )
            return {}
        return servers
    return _load


def get_tool_saver(tool_name: str):
    """Return ``(servers, path) -> None`` writer for the given tool.

    JSON tools reconstruct the full file from existing content + the new
    slice. codex (TOML-region) only touches the contiguous ``[mcp_servers*]``
    block, preserving every other byte of ``config.toml``. Unverified
    tools use the standard JSON writer, creating the file if absent.
    """
    cfg = get_tool_config(tool_name)
    if not cfg:
        return None
    if cfg.get("io_type") == "toml_region":
        return lambda servers, p: save_codex_servers(servers, p)
    key = cfg["key"]
    def _save(servers, p):
        if p.suffix == ".jsonc" and p.exists():
            # A full reserialize would strip every comment the file
            # carries; rewrite just the managed member instead.
            if _save_jsonc_slice(p, key, servers):
                return
            try:
                raw = p.read_text(encoding="utf-8")
            except OSError:
                raw = ""
            if "//" in raw or "/*" in raw:
                print(c("yellow", f"  {p}: layout not recognised — "
                                "comments could not be preserved"),
                      file=sys.stderr)
        existing = load_json(p, empty_ok=cfg.get("empty_ok", False)) if p.exists() else {}
        existing[key] = servers
        save_json(p, existing)
    return _save


def _filter_by_patterns(servers: dict, patterns: list[str]) -> tuple[dict, list[str]]:
    """Select servers whose name matches any pattern.

    Patterns are fnmatch globs, so ``dv__*`` takes a whole category and
    ``*__*`` takes every prefixed server. A bare name still works because a
    string with no wildcard only matches itself.

    Also returns the patterns that matched nothing, so a typo is reported
    rather than looking identical to an empty result.
    """
    selected: dict = {}
    unmatched: list[str] = []
    for pattern in patterns:
        hits = [k for k in servers if fnmatch.fnmatchcase(k, pattern)]
        if not hits:
            unmatched.append(pattern)
        for k in hits:
            selected[k] = servers[k]
    return selected, unmatched


# ── The hub ──────────────────────────────────────────────────────────
#
# ~/.swe/mcp.json is the middleman: `swe mcp discover --apply` pulls from
# every harness into it, `swe mcp sync swe <targets>` pushes back out. It
# is not a harness, so it has no config file of its own to read; it stores
# canonical shape directly, which is why its format is "standard".

MCP_SOURCE_KEY = "mcpServers"  # mirrors swe.mcp.discover

HUB_LABEL = "swe"
HUB_ALIASES = ("swe", "quiver", "hub", "mcp.json", ".")


def is_hub(name: str | None) -> bool:
    return bool(name) and name.lower() in HUB_ALIASES


def get_hub_servers() -> dict:
    """Canonical servers recorded in mcp.json, keyed by name."""
    try:
        data = load_json(MCP_SOURCE_FILE) or {}
    except CorruptConfigurationError as exc:
        print(c("yellow", f"  {exc}"), file=sys.stderr)
        return {}
    servers = data.get(MCP_SOURCE_KEY, {})
    return servers if isinstance(servers, dict) else {}


def save_hub_servers(servers: dict) -> None:
    data = load_json(MCP_SOURCE_FILE) or {}
    data[MCP_SOURCE_KEY] = servers
    data["updated"] = datetime.now().isoformat()
    save_json(MCP_SOURCE_FILE, data)


def _swe_state() -> dict:
    """The hub file's own ``swe`` block: state swe keeps in mcp.json."""
    try:
        data = load_json(MCP_SOURCE_FILE) or {}
    except CorruptConfigurationError:
        return {}
    state = data.get("swe")
    return state if isinstance(state, dict) else {}


def _save_swe_state(state: dict) -> None:
    data = load_json(MCP_SOURCE_FILE) or {}
    data["swe"] = state
    save_json(MCP_SOURCE_FILE, data)


def disabled_map() -> dict[str, list[str]]:
    """``{harness: [server names]}`` — the per-harness switches.

    Disabling is swe's own state, not a config flag: every harness format
    honours it the same way — the entry leaves the file and the hub keeps
    a copy to restore. ``swe mcp sync`` also honours it, so a later sync
    cannot silently turn a server back on.
    """
    disabled = _swe_state().get("disabled")
    if not isinstance(disabled, dict):
        return {}
    return {str(k): [str(n) for n in v]
            for k, v in disabled.items() if isinstance(v, list)}


def disabled_defs() -> dict[str, dict]:
    """``{harness: {name: raw entry}}`` — the copies kept at disable time.

    Enable restores a harness's own raw entry, so per-format keys the
    canonical shape drops (``startup_timeout_sec`` and friends) and
    per-harness variants survive a toggle. Credentials inside are already
    shielded to ``${NAME}`` references; the raw never reaches this file
    with a plaintext value.
    """
    defs_ = _swe_state().get("disabled_defs")
    if not isinstance(defs_, dict):
        return {}
    return {str(h): dict(n) for h, n in defs_.items() if isinstance(n, dict)}


def _mark_disabled(harness: str, name: str, raw_entry: dict | None) -> None:
    """One state write for a switch-off: the mark plus the harness's own
    (already shielded) raw copy ``swe mcp enable`` restores."""
    state = _swe_state()
    names = state.setdefault("disabled", {}).setdefault(harness, [])
    if name not in names:
        names.append(name)
    if raw_entry is not None:
        state.setdefault("disabled_defs", {}).setdefault(harness, {})[name] = raw_entry
    _save_swe_state(state)


def _mark_many(names: dict[str, list[str]], off: bool) -> dict[str, list[str]]:
    """Put ``{harness: [server names]}`` on the off lists (``off``) or take
    them off, in one write of the hub. No copy is kept: what sync turns off
    to keep a harness's reach was never in its file. Returns ``{harness:
    names changed}``."""
    if not any(names.values()):
        return {}
    state = _swe_state()
    changed = _apply_marks(state, names, off)
    if any(changed.values()):
        _save_swe_state(state)
    return changed


def save_hub_with_marks(servers: dict, names: dict[str, list[str]]) -> None:
    """The hub's servers and new off marks in one write, so a reader sees
    both or neither (``gateway share``: the flag and what it turns off)."""
    data = load_json(MCP_SOURCE_FILE) or {}
    data[MCP_SOURCE_KEY] = servers
    data["updated"] = datetime.now().isoformat()
    state = data.get("swe") if isinstance(data.get("swe"), dict) else {}
    _apply_marks(state, names, True)
    if state:
        data["swe"] = state
    save_json(MCP_SOURCE_FILE, data)


def _apply_marks(state: dict, names: dict[str, list[str]], off: bool) -> dict[str, list[str]]:
    """``_mark_many`` on a ``swe`` state dict, in memory."""
    if not any(names.values()):
        return {}
    disabled = state.setdefault("disabled", {})
    changed: dict[str, list[str]] = {}
    for harness, servers in names.items():
        held = disabled.setdefault(harness, [])
        if off:
            added = []
            for n in servers:
                if n not in held:
                    held.append(n)
                    added.append(n)
            if added:
                changed[harness] = added
        else:
            drop = set(servers) & set(held)
            if drop:
                changed[harness] = [n for n in held if n in drop]
                disabled[harness] = [n for n in held if n not in drop]
        if not disabled[harness]:
            del disabled[harness]
    if not disabled:
        state.pop("disabled", None)
    return changed


def _mark_enabled(harness: str, name: str) -> None:
    """One state write for a switch-on: the mark and the kept raw copy go."""
    state = _swe_state()
    disabled = state.get("disabled") or {}
    names = disabled.get(harness) or []
    if name in names:
        names.remove(name)
    if not names:
        disabled.pop(harness, None)
    defs_ = state.get("disabled_defs") or {}
    harness_defs = defs_.get(harness) or {}
    harness_defs.pop(name, None)
    if not harness_defs:
        defs_.pop(harness, None)
    _save_swe_state(state)


def _mark_of(harness: str, name: str) -> tuple[bool, dict | None]:
    """Whether ``name`` is off for ``harness``, and the raw copy kept for
    it: what ``_put_mark`` puts back."""
    state = _swe_state()
    off = name in ((state.get("disabled") or {}).get(harness) or [])
    kept = ((state.get("disabled_defs") or {}).get(harness) or {}).get(name)
    return off, (dict(kept) if isinstance(kept, dict) else None)


def _put_mark(harness: str, name: str, off: bool, raw_entry: dict | None) -> None:
    """Set the mark and the kept copy to exactly what ``_mark_of`` read, in
    one state write: a toggle that fails puts back what was there, a mark
    it did not make included."""
    state = _swe_state()
    disabled = state.get("disabled") or {}
    names = list(disabled.get(harness) or [])
    if off and name not in names:
        names.append(name)
    elif not off and name in names:
        names.remove(name)
    if names:
        state["disabled"] = {**disabled, harness: names}
    elif harness in disabled:
        disabled.pop(harness)
    defs_ = state.get("disabled_defs") or {}
    harness_defs = dict(defs_.get(harness) or {})
    if raw_entry is None:
        harness_defs.pop(name, None)
    else:
        harness_defs[name] = raw_entry
    if harness_defs:
        state["disabled_defs"] = {**defs_, harness: harness_defs}
    elif harness in defs_:
        defs_.pop(harness)
    _save_swe_state(state)


def master_off_map() -> dict[str, list[str]]:
    """``{server: [harnesses]}`` — what a master ``swe mcp disable`` took away.

    A bare ``disable`` records the harnesses it switched off so a bare
    ``enable`` restores exactly that set: a harness turned off by hand
    (``--for``) before the master-off is not resurrected.
    """
    raw = _swe_state().get("master_off")
    if not isinstance(raw, dict):
        return {}
    return {str(k): [str(h) for h in v]
            for k, v in raw.items() if isinstance(v, list)}


def _record_master_off(name: str, harnesses: list[str]) -> None:
    """A master-off's restore set: the harnesses master-offs switched off.

    Added to a set still standing, so a bare disable retried after a
    harness failed (its rules file unwritable, say) keeps the harnesses the
    first try switched off. A bare enable spends the set."""
    state = _swe_state()
    master = state.setdefault("master_off", {})
    recorded = master.get(name) if isinstance(master.get(name), list) else []
    master[name] = [*recorded, *(h for h in harnesses if h not in recorded)]
    _save_swe_state(state)


def _drop_master_off(name: str, harnesses: list[str] | None = None) -> None:
    """Drop ``harnesses`` — the whole entry when None — from a restore set.

    Emptied lists and an emptied ``master_off`` map go with them: a stray
    ``[]`` would read as a recorded restore set of nothing.
    """
    state = _swe_state()
    master = state.get("master_off") or {}
    if name not in master:
        return
    recorded = master.get(name)
    if harnesses is None or not isinstance(recorded, list):
        master.pop(name, None)
    else:
        drop = set(harnesses)
        left = [h for h in recorded if h not in drop]
        if left:
            master[name] = left
        else:
            master.pop(name, None)
    if not master:
        state.pop("master_off", None)
    _save_swe_state(state)


def adopted_map() -> dict[str, str]:
    """``{server: harness}`` — where each hub entry was adopted from.

    Sync (and ``discover --apply``, and a ``disable`` that has to stash a
    hub copy) records the harness a pulled definition came from, so the
    provenance survives the canonicalisation the hub applies.
    """
    raw = _swe_state().get("adopted_from")
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items()}


def _record_adopted(state: dict, name: str, donor: str,
                    holders: set, mcp_tools: dict) -> None:
    """One adoption's bookkeeping inside mcp.json's ``swe`` block.

    ``adopted_from`` remembers the harness the definition came from, and a
    disabled mark for every registry harness outside ``holders`` keeps a
    later sync from pushing the server anywhere it never was — the hub
    holds it, but it stays scoped to where it already lived. The caller
    saves ``state``.
    """
    state.setdefault("adopted_from", {})[name] = donor
    disabled = state.setdefault("disabled", {})
    for tool in mcp_tools:
        if is_hub(tool) or tool in holders:
            continue
        names = disabled.setdefault(tool, [])
        if name not in names:
            names.append(name)


def _purge_server_state(name: str) -> None:
    """Drop every trace of ``name`` from mcp.json's ``swe`` block.

    ``mcp remove`` takes the hub entry away, and the disabled marks, kept
    raw copies, master-off restore set and adoption provenance all refer
    to a hub entry that no longer exists — left behind, ``mcp enable``
    could resurrect a removed server from a kept copy. Purging also means
    nothing stale steers the adoption the next sync would run should the
    server still sit in a harness file.
    """
    state = _swe_state()
    changed = False
    disabled = state.get("disabled")
    if isinstance(disabled, dict):
        for harness in [h for h, names in disabled.items()
                        if isinstance(names, list) and name in names]:
            left = [n for n in disabled[harness] if n != name]
            if left:
                disabled[harness] = left
            else:
                del disabled[harness]
            changed = True
        if not disabled:
            state.pop("disabled", None)
    defs_ = state.get("disabled_defs")
    if isinstance(defs_, dict):
        for harness in [h for h, entries in defs_.items()
                        if isinstance(entries, dict) and name in entries]:
            del defs_[harness][name]
            if not defs_[harness]:
                del defs_[harness]
            changed = True
        if not defs_:
            state.pop("disabled_defs", None)
    master = state.get("master_off")
    if isinstance(master, dict) and master.pop(name, None) is not None:
        changed = True
        if not master:
            state.pop("master_off", None)
    provenance = state.get("adopted_from")
    if isinstance(provenance, dict) and provenance.pop(name, None) is not None:
        changed = True
        if not provenance:
            state.pop("adopted_from", None)
    if changed:
        _save_swe_state(state)


def adopt_harness_servers(mcp_tools: dict, *, dry_run: bool = False,
                          post_state: dict | None = None) -> list[str]:
    """Pull harness-only servers into the hub, scoped to where they live.

    The hub is the source of truth, so a server a harness config holds but
    ``mcp.json`` does not is adopted at the end of a sync — after the
    writes, so a server the run just copied counts as held in its new
    home. The first holder's definition in sorted harness order goes in
    canonicalised and shielded like ``discover --apply`` (deterministic
    when harnesses disagree — the inventory's conflict/variants still
    reports the split), provenance lands in ``swe.adopted_from``, and the
    server is marked disabled for every registry harness not already
    holding it. Sync therefore never spreads an adopted server anywhere
    new; ``mcp enable`` is how one deliberately leaves its scope.

    ``dry_run`` writes nothing — secrets included — but still says what
    it would adopt, computed from ``post_state`` (``{tool: servers}`` the
    run plans to leave behind) so a preview agrees with the real run — a
    server the same run would prune never counts as held. Returns the
    adopted names, sorted.
    """
    found_in: dict[str, dict] = {}
    for tool in sorted(mcp_tools):
        if is_hub(tool):
            continue
        if post_state is not None and tool in post_state:
            found_in[tool] = post_state[tool]
        else:
            found_in[tool] = get_tool_servers(tool)

    try:
        data = load_json(MCP_SOURCE_FILE) or {}
    except CorruptConfigurationError as exc:
        # Never overwrite the malformed hub for housekeeping's sake.
        print(c("yellow", f"  adoption skipped: {exc}"), file=sys.stderr)
        return []
    hub = data.get(MCP_SOURCE_KEY)
    if isinstance(hub, dict):
        hub = dict(hub)
    else:
        hub = {}
        if MCP_SOURCE_KEY not in data:
            # A legacy flat hub keeps its servers at the top level. Once a
            # real ``mcpServers`` map exists every reader prefers it, so
            # writing one without folding the flat entries in would make
            # them disappear: keep them by moving them into the map.
            skip = {"swe", "updated", gateway_defaults.GATEWAY_KEY}
            for key, value in data.items():
                if key not in skip and isinstance(value, dict):
                    hub[key] = value

    donors: dict[str, str] = {}
    for tool, servers in found_in.items():
        for name in servers:
            if name == gateway_defaults.GATE_NAME:
                # The gateway's one entry: sync writes it from the gateway
                # settings, and the name is never a hub server.
                continue
            if name not in hub and name not in donors:
                raw_entry = servers[name]
                if isinstance(raw_entry, dict) and gateway_defaults.is_gateway_entry(
                        name, get_mcp_handler(tool).parse(raw_entry)):
                    # A /mcp/<name> URL left behind: it may carry the
                    # gateway's token. Another harness's own copy of the
                    # server can still be the donor.
                    continue
                donors[name] = tool
    if not donors:
        return []

    adopted: list[str] = []
    state = data.get("swe")
    if not isinstance(state, dict):
        state = {}
        data["swe"] = state
    secrets = None if dry_run else load_secrets()
    wrote = False
    for name in sorted(donors):
        donor = donors[name]
        canonical = get_mcp_handler(donor).parse(found_in[donor][name])
        if not canonical:
            # An entry the donor's own parser cannot read stays the
            # harness's private business.
            continue
        if dry_run:
            adopted.append(name)
            continue
        try:
            shielded = _shielded_copy(redact_secrets(canonical, secrets))
        except (OSError, ValueError) as exc:
            # Housekeeping never fails the sync it rode on: a secrets
            # store that cannot take the credential just leaves this
            # server out, rather than crash after the requested writes.
            print(c("yellow", f"  {name}: could not shield its credentials "
                            f"({exc.__class__.__name__}: {exc}) — left out "
                            "of the hub"), file=sys.stderr)
            continue
        if shielded is None:
            # A credential the secrets file cannot hold stays out of the
            # versioned hub entirely rather than land in plaintext.
            continue
        hub[name] = shielded
        holders = {t for t, servers in found_in.items() if name in servers}
        _record_adopted(state, name, donor, holders, mcp_tools)
        adopted.append(name)
        wrote = True
    if wrote:
        data[MCP_SOURCE_KEY] = hub
        data["swe"] = state
        data["updated"] = datetime.now().isoformat()
        try:
            save_json(MCP_SOURCE_FILE, data)
        except OSError as exc:
            # Housekeeping never fails the sync it rode on: say so and
            # report nothing adopted, since none of it persisted.
            print(c("yellow", f"  adoption could not write "
                            f"{MCP_SOURCE_FILE}: {exc}"), file=sys.stderr)
            return []
    return adopted


def servers_for_source(name: str) -> dict:
    """Servers to sync FROM, in that source's own on-disk shape.

    Harnesses return raw config, not canonical: callers convert with
    ``convert_server_for_target``, and ``--strict`` relies on seeing the
    unparsed original to detect a lossy conversion. Parsing here would
    normalise the very thing strict mode is meant to catch.

    The hub is already canonical, and its format is declared "standard", so
    the same conversion path handles it without a special case.
    """
    if not is_hub(name):
        return get_tool_servers(name)
    # The hub stores ${NAME} references; a harness needs the real value to
    # start the server, and most never expand variables themselves. A name
    # the store cannot satisfy is refused by sync before this is reached.
    return resolve_secrets(get_hub_servers())


def get_tool_servers(tool_name: str) -> dict:
    cfg = get_tool_config(tool_name)
    if not cfg:
        return {}
    loader = get_tool_loader(tool_name)
    if loader is None:
        return {}
    return loader(cfg["path"])


def _entries_now(tool_name: str) -> dict | None:
    """The servers ``tool_name``'s config holds, read strictly: ``{}`` for
    a missing file, None for one that cannot be read (it does not parse
    or decode). ``get_tool_servers`` gives ``{}`` for both, which a caller
    about to act on "no entries" cannot use.

    None is exactly the files the saver refuses to write over. A file
    that parses with a servers value that is no object holds no entries,
    and the saver replaces that value: ``{}``."""
    cfg = get_tool_config(tool_name)
    if not cfg:
        return None
    path = cfg["path"]
    try:
        # Absent only when there is nothing at the path: ``exists()`` is
        # also False for a file it cannot stat (a link loop), which is a
        # file that cannot be read, not an empty one.
        os.stat(path)
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        if cfg.get("io_type") == "toml_region":
            return load_codex_servers(path)
        # As the loader and the saver read it, an empty file included.
        servers = load_json(path, empty_ok=cfg.get("empty_ok", False)).get(cfg["key"], {})
    except (CorruptConfigurationError, OSError):
        return None
    return servers if isinstance(servers, dict) else {}


def get_tool_format(tool_name: str) -> str:
    if is_hub(tool_name):
        return "standard"
    return get_tool_config(tool_name).get("format", "standard")


def get_mcp_handler(tool_name: str) -> McpFormatHandler:
    return get_format_handler(get_tool_format(tool_name))


def get_tool_servers_canonical(tool_name: str) -> dict:
    """Return {server_name: canonical_server_dict} for a tool."""
    handler = get_mcp_handler(tool_name)
    out = {}
    for name, raw_cfg in get_tool_servers(tool_name).items():
        if isinstance(raw_cfg, dict):
            out[name] = handler.parse(raw_cfg)
    return out


def normalize_server(cfg: dict) -> dict:
    """Normalize mixed tool formats to canonical standard MCP shape."""
    return normalize_server_any(cfg)


def convert_server_for_target(cfg: dict, source_tool: str, target_tool: str) -> dict:
    """Convert server config between tool-specific MCP formats via handlers."""
    return convert_server_between_formats(
        cfg,
        source_format=get_tool_format(source_tool),
        target_format=get_tool_format(target_tool),
    )


# Canonical data fields — everything else in a target entry is
# format-specific metadata (opencode's ``enabled``, droid's ``type``,
# claude's ``disabled``/``autoApprove``, timeouts) that must survive an
# overwrite, because emit stamps its own defaults for some of them.
_CANONICAL_SERVER_KEYS = frozenset(
    # ``serverUrl`` is read as ``url`` (Antigravity's spelling), so an
    # overwrite drops it rather than leave a stale URL beside the new one.
    {"command", "args", "env", "environment", "url", "serverUrl", "headers", "http_headers"}
)


def _sent_token(target: str, raw) -> str | None:
    """The bearer token ``target``'s entry really sends, never printed."""
    if not isinstance(raw, dict):
        return None
    return gateway_defaults.token_of({"headers": get_mcp_handler(target).sent_headers(raw)})


# A harness's own keys for signing in to a server reached at a URL.
_VENDOR_AUTH_KEYS = frozenset({"oauth", "bearer_token_env_var", "env_http_headers"})


def _merge_format_keys(existing: dict, converted: dict) -> dict:
    """Overwrite the data fields but keep the target's own extension keys.

    Without this, syncing over an opencode server marked ``enabled: false``
    silently re-enables it, a droid ``type: sse`` server becomes ``http``,
    and claude's ``autoApprove`` list vanishes.
    """
    if not isinstance(existing, dict):
        return converted
    out = dict(converted)
    # A vendor URL swapped for the gateway's: the harness's own way of
    # signing in to the vendor (Codex's bearer_token_env_var and
    # env_http_headers, Claude's and opencode's oauth) must not follow,
    # or the harness sends the vendor's credential to the gateway, or
    # sends it in place of the gateway's token.
    to_gateway = (isinstance(converted.get("url"), str)
                  and converted["url"].startswith(f"http://{gateway_defaults.HOST}:")
                  and existing.get("url") != converted["url"])
    for k, v in existing.items():
        if k in _CANONICAL_SERVER_KEYS:
            continue
        if to_gateway and k in _VENDOR_AUTH_KEYS:
            continue
        held_url = "url" in existing or "serverUrl" in existing
        if k == "type" and ("url" in converted or held_url != ("url" in converted)):
            # "type" describes the transport (droid's sse/http, opencode's
            # local/remote). The converted definition's transport is the
            # source of truth: keeping a stale "sse" beside http — or a
            # stale "http" beside sse — would lie about the connection.
            continue
        out[k] = v
    return out


LOCAL_ONLY_NOTE = ("takes local servers only in its config file; add a remote one "
                   "in the app itself (Settings > Connectors)")


def takes_remote(tool: str) -> bool:
    """Whether ``tool``'s config can hold a server reached at a URL."""
    return not get_tool_config(tool).get("local_only")


def server_type(cfg: dict) -> str:
    cfg = normalize_server(cfg)
    if cfg.get("url"):
        return "http"
    if cfg.get("command"):
        if "mcp-remote" in cfg.get("args", []):
            return "wrapped"
        return "stdio"
    return "unknown"


def server_summary(cfg: dict) -> str:
    cfg = normalize_server(cfg)
    st = server_type(cfg)
    if st == "http":
        # Harness configs hold resolved values — a `?key=TOKEN` URL would
        # otherwise print its credential to the terminal. scrub_url hides
        # every credential shape, not only values already in the store.
        url = cfg.get("url", "?")
        url = scrub_url(url) if isinstance(url, str) else url
        return f"http → {sanitize(url)}"
    if st == "stdio":
        cmd = cfg.get("command", "?")
        args = scrub_args(cfg.get("args", []))
        parts = [cmd]
        for a in args:
            if not a.startswith("-"):
                parts.append(a)
                break
        return " ".join(sanitize(str(p)) for p in parts)
    if st == "wrapped":
        # Hand-edited args can hold numbers (`"--port", 3334`): skip them
        # rather than crash `swe mcp doctor` and discover on one entry.
        url = next((a for a in cfg.get("args", [])
                    if isinstance(a, str) and a.startswith("http")), "?")
        return f"wrapped → {sanitize(scrub_url(url))}"
    return "unknown"


def _head_ok(url: str) -> bool:
    """True when a HEAD request to ``url`` is answered within five seconds."""
    import urllib.request

    try:
        urllib.request.urlopen(
            urllib.request.Request(url, method="HEAD"), timeout=5)
    except Exception:
        return False
    return True


def probe_server_health(name: str, cfg: dict) -> tuple[str, str | None]:
    """Run the health check for one server: ``(state, detail)``.

    ``state`` is ``ok``, ``error`` or ``unknown``. ``detail`` says what is
    wrong, and is None when nothing is. Details name env vars, never their
    values. Both ``swe mcp status`` renderings come from here, so the table
    and ``--json`` cannot disagree.
    """
    cfg = normalize_server(cfg)
    st = server_type(cfg)

    if st == "http":
        url = cfg.get("url", "")
        if not (isinstance(url, str)
                and url.lower().startswith(("http://", "https://"))):
            return "error", "invalid URL scheme"
        if _head_ok(url):
            return "ok", None
        return "error", "url unreachable"

    if st == "stdio":
        cmd = cfg.get("command", "")
        if cmd.startswith("/") or cmd.startswith("~"):
            resolved = os.path.expanduser(cmd)
            if not (os.path.isfile(resolved) and os.access(resolved, os.X_OK)):
                return "error", "binary not found"
        else:
            if not shutil.which(cmd):
                # ``cmd`` is config text: a name carrying escapes would
                # otherwise print them straight to the terminal.
                return "error", f"'{sanitize(cmd)}' not in PATH"
        env = cfg.get("env", {})
        missing = [k for k, v in env.items()
                   if not v or (isinstance(v, str) and v.startswith("YOUR_"))]
        if missing:
            shown = ", ".join(sanitize(k) for k in missing)
            return "error", f"missing env: {shown}"
        return "ok", None

    if st == "wrapped":
        args = cfg.get("args", [])
        url = next((a for a in args if isinstance(a, str)
                    and a.lower().startswith(("http://", "https://"))), None)
        if url:
            if _head_ok(url):
                return "ok", None
            return "error", "url unreachable"
        return "error", "no url found"

    return "unknown", "no command or url"


# Health checks run side by side: an HTTP server's HEAD probe can take its
# whole five-second timeout, and `swe mcp status` waited on each in turn.
_HEALTH_PROBE_WORKERS = 8


def _probe_all(probe, servers: list[tuple[str, dict]]) -> list:
    """``probe(name, cfg)`` for each server, on a small thread pool, the
    results in the order given (#1537)."""
    if len(servers) < 2:
        return [probe(name, cfg) for name, cfg in servers]
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=min(_HEALTH_PROBE_WORKERS,
                                            len(servers))) as pool:
        return list(pool.map(lambda pair: probe(*pair), servers))


def check_server_health(name: str, cfg: dict) -> str:
    state, detail = probe_server_health(name, cfg)
    if state == "ok":
        return c("green", "✓")
    if state == "error":
        return c("red", f"✗ {detail}")
    return c("yellow", "? unknown")


def resolve_tool_arg(registry: dict, arg: str) -> str | None:
    """Resolve a CLI arg to a canonical tool name that has MCP support.

    Any harness in the registry is accepted — verified tools use their
    explicit ``MCP_CONFIG_MAP`` entry, unverified tools get the
    optimistic ``~/.<tool>/mcp.json`` default. Extras like
    ``claude-desktop`` (not in the registry) are accepted directly.
    """
    if is_hub(arg):
        return HUB_LABEL
    resolved = resolve(registry, arg)
    if resolved:
        return resolved
    # Extras not in the registry (e.g. claude-desktop, codex via cx-toml).
    if arg in MCP_CONFIG_MAP:
        return arg
    return None


# ── Subcommands ──────────────────────────────────────────────────────


def _display_tools(mcp_tools: dict) -> dict:
    """Filter ``get_mcp_tools`` output for matrix-style display.

    Unverified harnesses whose optimistic config path does not exist are
    hidden from `swe mcp list` / `status` / `validate` to keep the matrix
    readable. They remain fully sync-capable — name one explicitly to
    inspect it, or let `swe mcp sync` create the file.
    """
    return {
        name: cfg for name, cfg in mcp_tools.items()
        if not cfg.get("unverified") or cfg["path"].exists()
    }


def _tool_header(name: str, width: int) -> str:
    """A tool name centred in its column, trimmed to fit.

    An ellipsis costs three of the few characters a narrow column has, so
    below eight it is dropped: "claud" identifies the harness where
    "c..." does not.
    """
    label = name if len(name) <= width else (
        name[:width] if width < 8 else truncate(name, width))
    return label.center(width)


def cmd_list(args):
    args, json_view = take_json_flag(list(args))
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["list"])
        return 0
    registry = load_registry()
    mcp_tools = get_mcp_tools(registry)
    # Under --json stdout is one document, so refusals go to stderr.
    refusal = error_stream(json_view)

    target = None
    if args:
        target = resolve_tool_arg(registry, args[0])
        if _unsafe_registry_name(target):
            print(c("red", f"Unsafe harness name in registry: {args[0]}"),
                  file=refusal)
            return 1
        if not target:
            print(f"Unknown tool: {args[0]}", file=refusal)
            print(f"Available: {', '.join(mcp_tools.keys())}", file=refusal)
            return 1

    # The value is never read — only the name loops into get_tool_servers,
    # which resolves the hub and unverified names on its own.
    tools = {target: mcp_tools.get(target, {})} if target else _display_tools(mcp_tools)

    all_servers = set()
    tool_data = {}
    for name in tools:
        servers = get_tool_servers(name)
        tool_data[name] = servers
        all_servers.update(servers.keys())

    if json_view:
        # Every harness that was read, server or not, so a caller can draw
        # the whole matrix and see which harnesses lack a server.
        return emit({"harnesses": list(tool_data),
                     "servers": [row for row, _ in server_inventory(tool_data, include_hub=target is None)]})

    if not all_servers:
        print("No MCP servers found.")
        return 0

    sorted_servers = sorted(all_servers)
    tool_names = list(tools.keys())
    # Pre-measure widths. SERVER column = max(header_label, longest
    # server name); tool column width = max(header_label, longest
    # tool name). The same value flows to both Table.add_column and
    # cpad so column and cpad agree by construction.
    server_width = max(
        len("SERVER"),
        max((len(s) for s in sorted_servers), default=0),
    )
    # One column per tool, so the grid grows with the harness count rather
    # than with any text in it. A tick needs one character; the width only
    # exists to fit the header, so shorten headers before the row wraps.
    col_width = max(
        len("SERVER"),
        max((len(t) for t in tool_names), default=0),
    )
    if tool_names:
        # The gap between columns is part of the budget, and SERVER can give
        # ground too: it is a name, and elide keeps both ends readable.
        gap = 2
        server_width = min(server_width, max(8, terminal_width() // 4))
        room = terminal_width() - server_width - gap * len(tool_names) - 2
        col_width = max(3, min(col_width, room // len(tool_names)))

    table = Table()
    # SERVER column: kind="text" left-aligns + pads plain server
    # names to server_width.
    table.add_column(
        "server", "SERVER", width=server_width,
        kind="text",
    )
    # Tool columns: kind="preformatted" + trust_cell_width=True so
    # the cpad-padded ✓/— cells arrive at exactly col_width visible
    # chars. Header labels are pre-centered (``name.center(col_w)``)
    # so the rendered line matches the original f-string ``^{col_w}``
    # alignment without needing a custom kind.
    for t in tool_names:
        table.add_column(
            f"tool_{t}", _tool_header(sanitize(t), col_width),
            width=col_width,
            kind="preformatted", trust_cell_width=True,
        )

    for server in sorted_servers:
        row = {"server": server}
        for t in tool_names:
            if server in tool_data[t]:
                row[f"tool_{t}"] = cpad("green", "✓", col_width)
            else:
                row[f"tool_{t}"] = cpad("dim", "—", col_width)
        table.add_row(row)

    for line in table.render():
        print(line)
    print(f"\n{len(sorted_servers)} servers across {len(tool_names)} tools")
    return 0


def cmd_status(args):
    args, json_view = take_json_flag(list(args))
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["status"])
        return 0
    registry = load_registry()
    mcp_tools = get_mcp_tools(registry)
    # Under --json stdout is one document, so refusals go to stderr.
    refusal = error_stream(json_view)

    target = None
    if args:
        target = resolve_tool_arg(registry, args[0])
        if _unsafe_registry_name(target):
            print(c("red", f"Unsafe harness name in registry: {args[0]}"),
                  file=refusal)
            return 1
        if not target:
            print(f"Unknown tool: {args[0]}", file=refusal)
            return 1

    tools = {target: mcp_tools.get(target, {})} if target else _display_tools(mcp_tools)

    all_servers = set()
    tool_data = {}
    for name in tools:
        servers = get_tool_servers(name)
        tool_data[name] = servers
        all_servers.update(servers.keys())

    if json_view:
        inventory = list(server_inventory(tool_data, include_hub=target is None))
        probes = _probe_all(probe_server_health,
                            [(row["name"], cfg) for row, cfg in inventory])
        rows = []
        for (row, _cfg), (state, detail) in zip(inventory, probes):
            row["health"], row["detail"] = state, detail
            rows.append(row)
        return emit({"harnesses": list(tool_data), "servers": rows})

    if not all_servers:
        print("No MCP servers found.")
        return 0

    sorted_servers = sorted(all_servers)
    tool_names = list(tools.keys())
    # Pre-measure widths. SERVER column + tool columns are the same
    # pre-measure pattern as cmd_list. HEALTH column is the longest
    # health-string visible_len across the row set.
    server_width = max(
        len("SERVER"),
        max((len(s) for s in sorted_servers), default=0),
    )
    # One column per tool, so the grid grows with the harness count rather
    # than with any text in it. A tick needs one character; the width only
    # exists to fit the header, so shorten headers before the row wraps.
    col_width = max(
        len("SERVER"),
        max((len(t) for t in tool_names), default=0),
    )
    if tool_names:
        # The gap between columns is part of the budget, and SERVER can give
        # ground too: it is a name, and elide keeps both ends readable.
        gap = 2
        server_width = min(server_width, max(8, terminal_width() // 4))
        room = terminal_width() - server_width - gap * len(tool_names) - 2
        col_width = max(3, min(col_width, room // len(tool_names)))

    # Pre-compute health strings first (they drive HEALTH width) so
    # we can include HEALTH in column-widths math. Since the union
    # ``all_servers`` guarantees every server exists in at least one
    # tool's servers dict, ``first_cfg`` is always present.
    health_strings = _probe_all(check_server_health, [
        (server, next(tool_data[t][server] for t in tool_names
                      if server in tool_data[t]))
        for server in sorted_servers
    ])
    health_width = max(
        len("HEALTH"),
        max((visible_len(h) for h in health_strings), default=0),
    )

    table = Table()
    table.add_column(
        "server", "SERVER", width=server_width,
        kind="text",
    )
    for t in tool_names:
        table.add_column(
            f"tool_{t}", _tool_header(sanitize(t), col_width),
            width=col_width,
            kind="preformatted", trust_cell_width=True,
        )
    # HEALTH column. Header label is left-aligned (preserves the
    # original f-string ``<{health_w}`` alignment). The column uses
    # ``kind="preformatted"`` + ``trust_cell_width=True`` + ``fit="content"``
    # so the rightmost column grows to fit the longest health string
    # (which may exceed 20 chars for ``✗ missing env: FOO,BAR`` etc.).
    table.add_column(
        "health", "HEALTH", width=health_width,
        kind="preformatted", trust_cell_width=True, fit="content",
    )

    for server, health in zip(sorted_servers, health_strings):
        row = {"server": server, "health": health}
        for t in tool_names:
            if server in tool_data[t]:
                row[f"tool_{t}"] = cpad("green", "✓", col_width)
            else:
                row[f"tool_{t}"] = cpad("dim", "—", col_width)
        # HEALTH cells already carry ANSI from check_server_health();
        # ``cpad`` would re-wrap their colour escapes in a generic
        # colour, so we manually pad to ``health_width`` (mirroring
        # the cmd_session alignment fix). Trailing spaces come AFTER
        # the ANSI reset so they're plain — visible_len matches the
        # column width and the row aligns with the dim HEALTH header.
        row["health"] = health + " " * (
            health_width - visible_len(health)
        )
        table.add_row(row)

    for line in table.render():
        print(line)
    print(f"\n{len(sorted_servers)} servers across {len(tool_names)} tools")
    return 0


_ASSUME_PREFIXES = ("--assume-gateway=", "--assume-mode=",
                    "--assume-shared=", "--assume-unshared=")


def _assumptions(args) -> tuple[dict | None, str | None]:
    """The ``--assume-*`` flags of a dry run, as ``(assumed, problem)``.

    They let a client show what a sync would do after a change to the
    gateway that has not been made yet: turning it on or off (what
    ``swe mcp gateway install`` and ``uninstall`` leave), another mode, or
    a server shared or unshared. Nothing is written, so they are refused
    without ``--dry-run``. ``assumed`` is None when no flag was given,
    else ``{"gateway": bool | None, "mode": str | None, "shared": [NAME],
    "unshared": [NAME]}``.
    """
    given = [a for a in args if a.startswith(_ASSUME_PREFIXES)]
    if not given:
        return None, None
    if "--dry-run" not in args:
        return None, ("--assume-* only previews a change: add --dry-run. To make the "
                      "change, use swe mcp gateway install, uninstall, mode, share "
                      "or unshare, then sync.")
    assumed: dict = {"gateway": None, "mode": None, "shared": [], "unshared": []}
    for flag in given:
        key, value = flag[len("--assume-"):].split("=", 1)
        if key == "gateway":
            if value not in ("on", "off"):
                return None, f"--assume-gateway takes on or off, not {value!r}."
            assumed["gateway"] = value == "on"
        elif key == "mode":
            if value not in gateway_defaults.MODES:
                return None, (f"--assume-mode takes {' or '.join(gateway_defaults.MODES)}, "
                              f"not {value!r}.")
            assumed["mode"] = value
        else:
            names = [n for n in value.split(",") if n]
            if not names:
                return None, f"--assume-{key} needs a server name."
            assumed[key].extend(n for n in names if n not in assumed[key])
    both = sorted(set(assumed["shared"]) & set(assumed["unshared"]))
    if both:
        return None, f"Both shared and unshared: {', '.join(both)}"
    return assumed, None


def _gate_plan(target: str, target_servers: dict, gateway: dict,
               disabled: dict[str, list[str]], selected: bool) -> dict:
    """What a hub sync does with the one ``warp-gate`` entry in ``target``.

    The entry is not a hub server: sync adds it from the gateway settings
    while the gateway is on and its mode is ``single``, into every harness
    that can hold a URL and is not on the off list under that name.

    ``action`` is None when the run leaves the entry alone (it was not
    selected, or there is nothing to say), else one of:

    - ``added`` / ``updated`` / ``kept``: the harness is connected;
    - ``removed``: it holds the entry and should not (another mode, the
      gateway off, the harness switched off or local-only);
    - ``conflict``: it holds its own server by that name, which stays;
    - ``unsupported``: its config takes local servers only;
    - ``off``: it is on the off list.

    ``in_place`` is whether the harness holds the entry once the run is
    done. A shared server is reached through it then, so it gets no
    entry of its own. ``wanted`` is whether the settings ask for it.
    ``named`` is whether that entry names the harness
    (``/mcp?for=<harness>``, warp-gate's G22), so warp-gate serves it
    only what is not on its off list. It does when the gateway says it
    filters by harness (``gateway["filters"]`` True); when the gateway
    did not answer (None), an entry the harness holds keeps its form and
    a new one is plain, the form every gateway reads.
    """
    name = gateway_defaults.GATE_NAME
    held = target_servers.get(name)
    canonical = get_mcp_handler(target).parse(held) if isinstance(held, dict) else None
    ours = gateway_defaults.is_single_entry(canonical)
    single = gateway.get("enabled") is True and gateway.get("mode") == "single"
    off = name in disabled.get(target, [])
    remote_ok = takes_remote(target)
    wanted = single and remote_ok and not off
    held_named = ours and gateway_defaults.entry_harness(canonical) == target
    plan = {"action": None, "in_place": ours, "wanted": wanted, "entry": None,
            "named": held_named, "held_named": held_named}
    if not selected:
        return plan
    if wanted:
        # ``bearer`` is the access token when the gateway asks for one
        # (``gateway.token``), read by the caller; never printed.
        bearer = gateway.get("bearer")
        filters = gateway.get("filters")
        # Named for this harness when the gateway filters. When it did
        # not answer, an entry the harness holds keeps its form, the
        # harness it names included: rewriting the name would change
        # whose off list it is served by.
        if filters is True:
            harness = target
        elif filters is None and ours:
            harness = gateway_defaults.entry_harness(canonical)
        else:
            harness = None
        want = gateway_defaults.single_entry(gateway["port"], bearer, harness)
        plan["named"] = gateway_defaults.entry_harness(want) == target
        if held is None:
            plan.update(action="added", in_place=True,
                        entry=convert_server_for_target(want, HUB_LABEL, target))
        elif not ours:
            plan.update(action="conflict", in_place=False, named=False)
        elif (canonical.get("url") != want["url"]
              or (bearer and _sent_token(target, held) != bearer)):
            # A port change, or the token turned on or rotated. The entry
            # is swe's own, so no --force is asked. It is written as sync
            # writes it (an http transport at the gateway's URL); the
            # headers on it stay, and only Authorization follows the token.
            # With the token off the headers are left as the harness has them.
            desired = dict(gateway_defaults.single_entry(gateway["port"], harness=harness))
            if canonical.get("headers"):
                desired["headers"] = dict(canonical["headers"])
            desired = gateway_defaults.with_token(desired, bearer)
            moved = _merge_format_keys(
                held, convert_server_for_target(desired, HUB_LABEL, target))
            plan.update(action="updated", in_place=True, entry=moved)
        else:
            plan.update(action="kept", in_place=True)
    elif ours:
        plan.update(action="removed", in_place=False, named=False)
    elif single and not remote_ok:
        plan.update(action="unsupported")
    elif single and off:
        plan.update(action="off")
    return plan


def share_kept_off(names, hub: dict, settings: dict, held: dict[str, dict],
                   off: dict) -> dict[str, list[str]]:
    """What sharing ``names`` turns off, ``{harness: [names]}``: sharing
    changes how a server runs, never who is given it (G38, G39).

    With the gateway on in ``single`` mode, a harness that holds the
    ``warp-gate`` entry would reach a newly shared server through it. So
    each such harness that holds no entry for the server, and does not
    have it off already, gets it on its off list. ``hub`` is the hub as
    stored before the share, ``settings`` the gateway's, ``held`` each
    harness's raw servers. A server already shared changes nothing."""
    if not (settings.get("enabled") is True and settings.get("mode") == "single"):
        return {}
    fresh = [n for n in names if isinstance(hub.get(n), dict)
             and not gateway_defaults.is_shared(hub[n])
             and gateway_defaults.served({**hub[n], gateway_defaults.SHARED_KEY: True},
                                         settings, n)]
    out: dict[str, list[str]] = {}
    for harness, servers in held.items():
        if is_hub(harness) or not takes_remote(harness):
            continue
        gate = servers.get(gateway_defaults.GATE_NAME)
        if not (isinstance(gate, dict) and gateway_defaults.is_single_entry(
                get_mcp_handler(harness).parse(gate))):
            continue
        new = sorted(n for n in fresh if n not in servers and n not in off.get(harness, []))
        if new:
            out[harness] = new
    return out


def gate_confirms(gate_canonical, port: int, filters, wait) -> bool:
    """Whether a grant that relies on warp-gate withholding services from
    ``gate_canonical`` may be written now (G39). It may only when that
    entry goes to the gateway on ``port`` (not one left on an old port),
    the gateway said it filters by harness (``filters`` True) and
    ``wait()`` (``wait_for_reload``, once per run) confirms it has read the
    off lists since they were written. A grant that is right whatever
    warp-gate serves needs none of this."""
    return (filters is True
            and gateway_defaults.entry_port(gate_canonical) == port
            and wait())


def safe_rules(fmt, hub_data: dict, enabled: bool, on: list, held: dict, kinds,
               port: int | None = None) -> set[str]:
    """The rules ``fmt`` grants when the ``warp-gate`` entry in ``held`` is
    taken to reach every service it may serve: right even if warp-gate
    withholds nothing, so writing one never needs ``gate_confirms``."""
    return fmt.rules(mcp_permissions.plan(hub_data, enabled, on, held, kinds, port=port))


def _off_lists(hub_data) -> dict[str, list[str]]:
    """``disabled_map`` as ``hub_data`` (the hub, read again) says."""
    state = hub_data.get("swe") if isinstance(hub_data, dict) else None
    disabled = state.get("disabled") if isinstance(state, dict) else None
    if not isinstance(disabled, dict):
        return {}
    return {str(k): [str(n) for n in v]
            for k, v in disabled.items() if isinstance(v, list)}


def gate_withheld(gate_canonical, off: dict) -> frozenset:
    """The services a ``warp-gate`` entry is not served: the off list
    (``off``, ``{harness: [names]}``) of the harness its URL names, which
    is the list warp-gate applies (its G22), whoever holds the entry.
    Nothing for a plain entry, which every service reaches."""
    named = gateway_defaults.entry_harness(gate_canonical)
    return frozenset(off.get(named) or ()) if named else frozenset()


def gate_reach(servers: dict, hub: dict, settings: dict, off: dict) -> set[str]:
    """The hub servers the ``warp-gate`` entry in ``servers`` (canonical
    entries) reaches: every one warp-gate serves while it is on, less
    what ``gate_withheld`` leaves out."""
    gate = servers.get(gateway_defaults.GATE_NAME)
    if not gateway_defaults.is_single_entry(gate):
        return set()
    withheld = gate_withheld(gate, off)
    return {n for n, cfg in hub.items()
            if n != gateway_defaults.GATE_NAME and n not in withheld
            and gateway_defaults.runs_on_gateway(cfg, settings, n)}


def _gateway_only_result(target: str, original: dict, planned: dict, hub: dict,
                         source: str, entry_before: bool, reached: set[str],
                         handed_back: set[str] = frozenset()) -> tuple:
    """Cut a full forced plan for ``target`` back to the gateway's entries.

    ``original`` is what the harness file holds, ``planned`` what the full
    ``--force`` sync of the gateway's servers (``hub``, already narrowed
    to them) would leave. The result takes from the plan only:

    - the ``warp-gate`` entry, as the plan has it;
    - for a server in ``hub``, a change away from swe's own entry for it:
      a ``/mcp/<name>`` URL (taken out, rewritten, or replaced by the
      server's own definition), or an unchanged copy of the hub's
      definition (taken out, or replaced by its URL);
    - for a shared server (``reached``: what the ``warp-gate`` entry can
      stand for) where the harness holds none, an entry only when the run
      takes the ``warp-gate`` entry out of it: what it reached is handed
      back;
    - for a server in ``handed_back`` where the harness holds none, the
      plan's entry: a run narrowed with ``--only`` hands back a server the
      ``warp-gate`` entry the harness keeps no longer reaches.

    Everything else stays as ``original`` holds it: a definition the
    harness changed (reported as skipped), a server never synced there,
    a copy the hub has changed since. A full sync is what brings those in.

    Returns ``(servers, added, updated, skipped, gateway_removed,
    via_gateway, unsupported)``, the lists in the report's words.
    """
    gate_name = gateway_defaults.GATE_NAME
    handler = get_mcp_handler(target)
    final = dict(original)
    if gate_name in planned:
        final[gate_name] = planned[gate_name]
    else:
        final.pop(gate_name, None)
    held_gate = final.get(gate_name)
    entry_went = entry_before and not (isinstance(held_gate, dict) and gateway_defaults.is_single_entry(
        handler.parse(held_gate)))

    def kind(name: str, entry) -> str:
        canonical = handler.parse(entry)
        if gateway_defaults.is_gateway_entry(name, canonical):
            return "gateway"
        if canonical == handler.parse(convert_server_for_target(hub[name], source, target)):
            return "copy"
        return "other"

    added: list[str] = []
    updated: list[str] = []
    skipped: list[str] = []
    removed: list[str] = []
    for name in sorted(hub):
        held, plan = original.get(name), planned.get(name)
        if held == plan:
            continue
        if not isinstance(held, dict):
            if plan is not None and ((entry_went and name in reached) or name in handed_back):
                final[name] = plan
                added.append(name)
            continue
        was = kind(name, held)
        if was == "other":
            if name in reached:
                skipped.append(name)  # a second road the harness keeps
        elif plan is None:
            del final[name]
            removed.append(name)
        elif was == "gateway" or kind(name, plan) == "gateway":
            # From or to its /mcp/<name> URL. A copy rewritten as a copy
            # (the hub's definition changed) is not the gateway's.
            final[name] = plan
            updated.append(name)
    via = [n for n in (*added, *updated)
           if gateway_defaults.is_gateway_entry(n, handler.parse(final[n]))]
    return final, added, updated, skipped, removed, sorted(via), []


def cmd_sync(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["sync"])
        return 0
    args, json_view = take_json_flag(list(args))
    # A --gateway-only preview also says what it leaves for a full sync.
    catch_up = "--gateway-only" in args and "--dry-run" in args
    report = {"source": None, "dry_run": "--dry-run" in args,
              "selected": [], "targets": []}
    if not json_view:
        code = _sync(args, report)
        if not code and catch_up:
            _print_catch_up(_catch_up(args, report))
        return code or _rules_stuck_status(report)
    # --json: stdout holds one document, so everything the sync says on the
    # way goes to stderr, and nobody is at a terminal to pick or confirm.
    with redirect_stdout(sys.stderr):
        code = _sync([*args, "--no-interactive"], report)
        stuck = 0 if code else _rules_stuck_status(report)
    if code:
        return code
    if catch_up:
        report["catch_up"] = _catch_up(args, report)
    # The document goes out either way: it names the file and the rules.
    emit(report)
    return stuck


def _catch_up(args: list[str], gate_report: dict) -> dict:
    """What the full sync (``--force``, no adoption) would change on top of
    a ``--gateway-only`` dry run: hub servers a harness was never given, a
    definition it changed, a copy the hub has changed since. Planned the
    same way, ``--assume-*`` included, and written nowhere.

    ``{"targets": [{name, added, updated, removed}], "error": None}``, one
    row per harness with something left; ``error`` is why the full sync
    would stop (a key with no value, say), and ``targets`` is then empty.
    """
    full_args = [a for a in args if a not in ("--gateway-only", "--no-adopt", "--no-interactive")]
    full = {"source": None, "dry_run": True, "selected": [], "targets": []}
    said = io.StringIO()
    with redirect_stdout(said):
        code = _sync([*full_args, "--force", "--no-adopt", "--no-interactive"], full)
    if code:
        lines = [line.strip() for line in strip_ansi(said.getvalue()).splitlines() if line.strip()]
        return {"targets": [], "error": lines[-1] if lines else "The full sync would stop."}
    gate = {row["name"]: row for row in gate_report.get("targets", [])}
    rows = []
    for row in full["targets"]:
        mine = gate.get(row["name"], {})
        done = set(mine.get("added", [])) | set(mine.get("updated", []))
        gone = set(mine.get("gateway_removed", []))
        left = {"name": row["name"],
                "added": [n for n in row["added"] if n not in done],
                "updated": [n for n in row["updated"] if n not in done],
                "removed": [n for n in [*row["gateway_removed"], *row["pruned"]] if n not in gone]}
        if left["added"] or left["updated"] or left["removed"]:
            rows.append(left)
    return {"targets": rows, "error": None}


def _print_catch_up(catch_up: dict) -> None:
    if catch_up["error"]:
        print(c("dim", f"\n  A full sync would stop: {catch_up['error']}"))
        return
    if not catch_up["targets"]:
        return
    print(f"\n  Also out of sync, left as it is ({c('cyan', 'swe mcp sync swe --all --force')} "
          "brings these in too):")
    for row in catch_up["targets"]:
        parts = [f"{verb} {', '.join(row[key])}" for key, verb in
                 (("added", "would add"), ("updated", "would rewrite"), ("removed", "would remove"))
                 if row[key]]
        print(f"    {row['name']}: {'; '.join(parts)}")


def _home_rel(path: str) -> str:
    home = str(Path.home())
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def retired_configs() -> list[dict]:
    """Every config file a harness has stopped reading (``legacy_paths``),
    for every known harness, registered here or not:
    ``[{tool, path, key, live, empty_ok}]`` with ``path`` (the retired
    file) and ``live`` (the file the harness reads now) expanded.

    A retired path that is the live file under another name (a link
    either way, or the same file) is not retired: the harness reads it.
    """
    out = []
    for tool, cfg in MCP_CONFIG_MAP.items():
        for path in cfg.get("legacy_paths", ()):
            try:
                retired = Path(str(path)).expanduser()
                live = Path(str(cfg["path"])).expanduser()
                if retired.resolve() == live.resolve():
                    continue
            except (OSError, RuntimeError):
                continue  # ``~missing-user`` has no home to expand into
            out.append({"tool": tool, "path": retired, "key": cfg.get("key", "mcpServers"),
                        "live": live, "empty_ok": cfg.get("empty_ok", False)})
    return out


def legacy_configs(targets) -> list[dict]:
    """Old config files a target's harness has stopped reading that still
    hold servers: ``[{name, label, path, moved_to, servers}]``.

    A harness that moved its MCP config (Antigravity, to ~/.gemini/config/)
    leaves swe's earlier writes behind. Sync writes only the new file and
    never deletes the old one, so it says what is left there instead.
    """
    out: list[dict] = []
    wanted = set(targets)
    for row in retired_configs():
        if row["tool"] not in wanted:
            continue
        try:
            servers = load_json(row["path"], empty_ok=True).get(row["key"])
        except CorruptConfigurationError:
            continue
        if isinstance(servers, dict) and servers:
            cfg = get_tool_config(row["tool"]) or {}
            out.append({"name": row["tool"], "label": cfg.get("label", row["tool"]),
                        "path": str(row["path"]), "moved_to": str(row["live"]),
                        "servers": sorted(servers)})
    return out


def _sync(args, report: dict | None, skip_missing: bool = False):
    """The body of ``swe mcp sync``; fills ``report`` when one is given.

    ``report`` takes names, never configs: the server definitions carry
    resolved secrets.

    A hub server whose ``${NAME}`` has no value stops the whole run, so
    nothing is half synced behind the user's back. ``skip_missing`` (what
    ``swe setup --hub`` runs, never a flag) leaves just those servers out
    instead and names them in ``report["missing"]`` as ``{server:
    [NAME, ...]}``.

    A successful run ends by adopting harness-only servers into the hub
    (see ``adopt_harness_servers``); ``report["adopted"]`` lists them and
    ``--no-adopt`` skips the pass.
    """
    allowed_flags = {"--force", "--skip-conflicts", "--all", "--no-interactive", "--dry-run",
                     "--strict", "--prune", "--no-adopt", "--gateway-only"}
    unknown_flags = [
        a for a in args
        if a.startswith("--")
        and not a.startswith("--only=")
        and not a.startswith("--except=")
        and not a.startswith(_ASSUME_PREFIXES)
        and a not in allowed_flags
    ]
    if unknown_flags:
        print(f"Unknown flag(s): {', '.join(unknown_flags)}")
        return 1
    assumed, problem = _assumptions(args)
    if problem:
        print(problem)
        return 1
    # --gateway-only: the gateway's own entries alone (the warp-gate entry
    # and each shared server's /mcp/<name> entry), what a gateway change
    # has to rewrite; everything else in a harness file stays as it is.
    gateway_only = "--gateway-only" in args
    if gateway_only:
        # --only narrows it to some servers (a service's On switch); a
        # narrowed run keeps the warp-gate entry, as any narrowed run does.
        clash = [a.split("=", 1)[0] for a in args
                 if a in ("--force", "--skip-conflicts", "--prune")
                 or a.startswith("--except=")]
        if clash:
            print(f"--gateway-only changes the gateway's entries alone and never a definition "
                  f"the harness changed, so it takes no {', '.join(dict.fromkeys(clash))}. "
                  "For everything else, sync without --gateway-only.")
            return 1

    registry = load_registry()
    mcp_tools = get_mcp_tools(registry)

    force = "--force" in args
    skip_conflicts = "--skip-conflicts" in args
    all_targets = "--all" in args
    no_interactive = "--no-interactive" in args
    dry_run = "--dry-run" in args
    strict = "--strict" in args
    prune = "--prune" in args
    adopt = "--no-adopt" not in args
    if gateway_only:
        # Planned as the full forced sync, then cut back to the gateway's
        # entries per harness (``_gateway_only_result``): a definition the
        # harness changed is kept there, not overwritten. Nothing to pick
        # and nothing to adopt.
        force = True
        no_interactive = True
        adopt = False
    # A dry run's planned post-sync contents per target, so adoption's
    # preview counts holders the way the real run's rescan would — a
    # server the same pass would prune never counts as held.
    planned_servers: dict[str, dict] = {}

    def _finish(code: int) -> int:
        """Adoption is a sync's last act; every successful exit funnels here."""
        adopted: list[str] = []
        if code == 0 and adopt:
            adopted = adopt_harness_servers(
                mcp_tools, dry_run=dry_run,
                post_state=planned_servers if dry_run else None)
            if adopted:
                verb = "Would adopt" if dry_run else "Adopted"
                print(f"\n  {verb} {len(adopted)} server(s) into the hub: "
                      f"{', '.join(adopted)}")
                print(f"    {c('dim', 'marked off for every harness not already holding them')}")
        if report is not None:
            report["adopted"] = adopted
        legacy = legacy_configs(targets) if code == 0 else []
        for row in legacy:
            print(c("dim", f"\n  {row['label']} no longer reads {_home_rel(row['path'])}; "
                           f"it reads {_home_rel(row['moved_to'])}. The old file still holds "
                           f"{len(row['servers'])} server(s), left as they are: "
                           f"{', '.join(sanitize(name) for name in row['servers'])}. Add any you still want with "
                           "swe mcp add."))
        if report is not None:
            report["legacy_configs"] = legacy
        return code

    only_flag = None
    except_flag = None
    for a in args:
        if a.startswith("--only="):
            only_flag = [s for s in a.split("=", 1)[1].split(",") if s]
        elif a.startswith("--except="):
            except_flag = [s for s in a.split("=", 1)[1].split(",") if s]

    positional = [a for a in args if not a.startswith("--")]

    if not positional or (len(positional) < 2 and not all_targets):
        print(f"Usage: {c('cyan', 'swe mcp sync <source> <target...> [--only=a,b] [--force|--skip-conflicts] [--dry-run] [--strict]')}")
        print(f"       {c('cyan', 'swe mcp sync <source> --all [--only=a,b] [--force|--skip-conflicts] [--dry-run] [--strict]')}")
        print(f"\nRun {c('cyan', 'swe mcp sync help')} for details.")
        return 1

    source = resolve_tool_arg(registry, positional[0])
    if _unsafe_registry_name(source):
        print(c("red", f"Unsafe harness name in registry: {positional[0]}"))
        return 1
    if not source:
        print(f"Unknown source tool: {positional[0]}")
        return 1
    if assumed and not is_hub(source):
        # Before any early return: a source with no servers must not pass
        # an ignored assumption off as a preview.
        print(f"--assume-* previews a change to the hub: sync from {HUB_LABEL}.")
        return 1
    if gateway_only and not is_hub(source):
        print(f"--gateway-only settles the gateway's entries, which only {HUB_LABEL} "
              f"writes: sync from {HUB_LABEL}.")
        return 1
    if report is not None:
        # Set before any early return, so a no-op run still names its source
        # and the adopted list reads as empty rather than missing.
        report["source"] = source
        report["adopted"] = []

    targets: list[str] = []
    seen: set[str] = set()
    seen.add(source)

    if all_targets:
        # Broadcast only to verified peers + unverified tools that already
        # have a config file. Naming an unverified target explicitly still
        # works (and creates the file); --all avoids surprising users with
        # 19 new ~/.<tool>/mcp.json files in one shot.
        candidates = [
            t for t in _display_tools(mcp_tools) if t != source and not is_hub(t)
        ]
    else:
        candidates = []
        for a in positional[1:]:
            resolved = resolve_tool_arg(registry, a)
            if _unsafe_registry_name(resolved):
                # Resolves, but its name cannot form a safe ~/.<name>/
                # config path — a malformed registry entry, not a tool.
                print(c("red", f"Unsafe harness name in registry: {a}"))
                return 1
            if not resolved:
                print(f"Unknown target tool: {a}")
                return 1
            if is_hub(resolved):
                # Data flows harness -> hub by sync's adoption pass (or
                # `discover --apply` for a scanned config), hub -> harness
                # via sync. Writing tool-shaped configs into the canonical
                # file would corrupt the one thing everything else reads.
                print(
                    f"{HUB_LABEL} is the hub, not a sync target — a sync "
                    "adopts harness-only servers into it on its own."
                )
                return 1
            candidates.append(resolved)

    for t in candidates:
        if t not in seen:
            seen.add(t)
            targets.append(t)

    if not targets:
        print("No valid target tools provided.")
        return 1

    source_servers = servers_for_source(source)
    if not source_servers and not is_hub(source):
        print(f"{source} has no MCP servers.")
        return _finish(0)
    # A hub with no server can still have the gateway's entry to settle
    # (a disconnect after the last server went), so it reads on.
    hub_empty = not source_servers

    disabled = disabled_map()

    # Shared hub servers go out through the gateway while it is on: one
    # /mcp/<name> URL each, or in ``single`` mode the one warp-gate entry.
    hub_source = is_hub(source)
    gate_name = gateway_defaults.GATE_NAME
    hub_data = load_json(MCP_SOURCE_FILE) if hub_source else None
    gateway = (gateway_defaults.settings_of(hub_data)
               if hub_source else {"enabled": False, "port": 0, "mode": "per_server"})
    reached: set[str] = set()  # --gateway-only: what the warp-gate entry stands for
    # The hub as stored, before any --assume-* change: a preview of a
    # share names what ``gateway share`` will turn off.
    stored_servers = dict(source_servers)
    if assumed:
        # A preview of a change not made yet (--assume-*, dry runs only):
        # the settings and shared flags are changed here, in memory, and
        # everything below plans from them as if the hub file held them.
        unknown = sorted(n for n in (*assumed["shared"], *assumed["unshared"])
                         if n not in source_servers)
        if unknown:
            print(f"Not in the hub: {', '.join(unknown)}")
            return 1
        if assumed["gateway"] is not None:
            gateway["enabled"] = assumed["gateway"]
        if assumed["mode"] is not None:
            gateway["mode"] = assumed["mode"]
        for name in assumed["shared"]:
            source_servers[name] = {**source_servers[name],
                                    gateway_defaults.SHARED_KEY: True}
        for name in assumed["unshared"]:
            source_servers[name] = {k: v for k, v in source_servers[name].items()
                                    if k != gateway_defaults.SHARED_KEY}
    single_mode = gateway["enabled"] and gateway["mode"] == "single"
    # A share previewed (--assume-shared): what ``gateway share`` turns off
    # for a harness its entry would otherwise hand the server to (G39). The
    # share writes those marks itself; the preview names them, and plans
    # from the off list as the run after the share will find it.
    share_kept: dict[str, list[str]] = {}
    if assumed and assumed["shared"]:
        share_kept = share_kept_off(assumed["shared"], stored_servers, gateway,
                                    {t: get_tool_servers(t) for t in targets}, disabled)
        for target, names in share_kept.items():
            disabled[target] = [*disabled.get(target, []),
                                *(n for n in names if n not in disabled.get(target, []))]
    # The access token (warp-gate's G10): with ``gateway.token`` on, every
    # gateway entry sync writes carries ``Authorization: Bearer <token>``,
    # read from warp-gate's token file. Without a usable file no entry
    # could reach the gateway, so the run stops before writing anything.
    # The value never leaves this dict: not printed, not in the report.
    gateway["bearer"] = None
    if hub_source and gateway["enabled"] and gateway_defaults.token_on(hub_data):
        gateway["bearer"] = gateway_defaults.read_token()
        if gateway["bearer"] is None:
            print(f"Not syncing: gateway.token is on, but {gateway_defaults.token_path()} "
                  "holds no usable token. Run: warp-gate token on")
            return 1
    # Whether warp-gate serves each harness only what it is given (its
    # G22, ``features`` on ``/health``): only then does the warp-gate entry
    # name the harness. None when nothing answers. Asked once a run.
    gateway["filters"] = (gateway_defaults.filters_by_harness(
        gateway_defaults.health_features(gateway["port"]))
        if hub_source and single_mode else None)
    # The warp-gate entry is not a hub server, but a hub sync can be asked
    # for it or told to skip it like one: ``--only`` and ``--except`` match
    # its name too. A hub that holds its own server by that name keeps it:
    # the run then syncs that server as any other and writes no entry.
    gate_selected = hub_source
    hub_gate_conflict = False
    if hub_source and gate_name in source_servers:
        if gateway_defaults.is_single_entry(normalize_server(source_servers[gate_name])):
            del source_servers[gate_name]
        else:
            gate_selected = False
            hub_gate_conflict = True
            if single_mode:
                print(c("yellow", f"  The hub has its own server named {gate_name}, so the "
                                  "gateway's one entry cannot be written and shared servers "
                                  f"keep an entry each. Rename it: swe mcp rename {gate_name} <new>"))
    # Every server the gateway serves, whatever this run selects: what a
    # harness reaches through the one entry.
    gate_services = sorted(n for n, cfg in source_servers.items()
                           if gateway_defaults.runs_on_gateway(cfg, gateway, n))
    # Their definitions, kept from before --only/--except narrow the run.
    gate_definitions = {n: source_servers[n] for n in gate_services}
    # Every hub server a harness may be reaching through an entry it still
    # holds, whether or not the gateway is on now: a stdio server or a
    # hosted service reached at a URL.
    shared_names = sorted(n for n, cfg in source_servers.items()
                          if gateway_defaults.served(cfg, gateway, n))
    # Allow rules from the services' reads and writes (G36): every service
    # warp-gate serves, whatever this run selects, and the rules sync
    # wrote before. Each tool index is read at most once per run.
    perm_on = sorted(n for n, cfg in source_servers.items() if gateway_defaults.is_shared(cfg))
    perm_ledger = mcp_permissions.load_ledger() if hub_source else {}
    perm_kinds: dict[str, dict | None] = {}
    # Read here for a dry run only. A real run reads them when it settles
    # each harness's rules, under the lock: warp-gate owns a tool's kind
    # and can change it (a read made a write) with the hub left as it is,
    # and the kind read here would then put back a rule a newer sync took
    # out for that tool.
    if hub_source and dry_run and gateway["enabled"] and any(
            mcp_permissions.format_for(t) for t in targets):
        perm_kinds.update(mcp_permissions.prefetch(
            mcp_permissions.needs_index(hub_data, perm_on), mcp_permissions.kinds_from_gate))

    def _perm_kinds(sid: str):
        if sid not in perm_kinds:
            perm_kinds[sid] = mcp_permissions.kinds_from_gate(sid)
        return perm_kinds[sid]

    if gateway_only:
        if hub_gate_conflict:
            print(f"The hub has its own server named {gate_name}, so there is no gateway entry "
                  f"to settle. Rename it first: swe mcp rename {gate_name} <new>")
            return 1
        # Every hub server a /mcp/<name> entry can stand for (one run by a
        # command, or one reached at a URL): a server unshared since a sync
        # still has its URL to take back, and a preview must choose exactly
        # what the run after the change chooses, whatever it assumes.
        # ``reached``: the ones the warp-gate entry can stand for, as the
        # hub reads after the change: only that is the same in a preview
        # and the run after it.
        gate_set = sorted(n for n, cfg in source_servers.items()
                          if gateway_defaults.gate_shaped(cfg))
        reached = set(shared_names) | set(gate_services)
        source_servers = {n: source_servers[n] for n in gate_set}
        if report is not None:
            report["gateway_only"] = True
            report["gateway_services"] = list(gate_services)

    # Every name the source could have offered, before --only/--except
    # narrow it: --prune may only delete inside this pool, so a filtered
    # run never removes servers it was never asked to look at.
    pool_names = set(source_servers)
    gate_pool = {gate_name: {}} if gate_selected else {}

    if only_flag:
        picked, unmatched = _filter_by_patterns({**source_servers, **gate_pool}, only_flag)
        if unmatched:
            print(c("yellow", f"  --only matched nothing: {', '.join(unmatched)}"))
        gate_selected = gate_selected and gate_name in picked
        source_servers = {k: v for k, v in picked.items() if k in source_servers}
        if not source_servers and not gate_selected:
            print(f"No matching servers found in {source}.")
            return _finish(0)

    if except_flag:
        excluded, unmatched = _filter_by_patterns(
            {**source_servers, **({gate_name: {}} if gate_selected else {})}, except_flag)
        if unmatched:
            print(c("yellow", f"  --except matched nothing: {', '.join(unmatched)}"))
        gate_selected = gate_selected and gate_name not in excluded
        source_servers = {k: v for k, v in source_servers.items() if k not in excluded}
        if not source_servers and not gate_selected:
            print(f"--except removed every server from {source}.")
            return 1

    server_names = sorted(source_servers.keys())
    # Read once: the gateway's plan for each target below has to agree with
    # what the write loop then changes.
    held_servers = {target: get_tool_servers(target) for target in targets}
    target_server_names = set()
    for target in targets:
        target_server_names.update(held_servers[target].keys())
    gate_plans = {target: _gate_plan(target, held_servers[target], gateway, disabled,
                                     gate_selected) for target in targets}
    if hub_gate_conflict:
        # The name is the hub server's in this run: no entry is written or
        # asked for. One swe wrote earlier is kept for now (``in_place``),
        # and goes below only for a target the hub's server is written to.
        gate_plans = {target: {"action": None, "in_place": plan["in_place"],
                               "wanted": False, "entry": None,
                               "named": plan["held_named"], "held_named": plan["held_named"]}
                      for target, plan in gate_plans.items()}
    if hub_empty and not any(plan["action"] in ("added", "updated", "removed")
                             for plan in gate_plans.values()):
        print(f"{MCP_SOURCE_FILE} has no servers. Run `swe mcp discover --apply` first.")
        return _finish(0)

    def _through_gate(target: str, name: str) -> bool:
        """Whether ``target`` reaches hub server ``name`` through the one
        warp-gate entry it will hold, and so gets no entry for it."""
        return (gate_plans[target]["in_place"] and takes_remote(target)
                and gateway_defaults.runs_on_gateway(source_servers[name], gateway, name))

    # Whether each target holds swe's warp-gate entry before the run: a
    # --gateway-only run that takes it out hands the harness what the
    # entry reached, so no shared server goes out of reach.
    entry_before = {}
    # And what that entry did not reach: the off list of the harness it
    # names (G39). Taking the entry out hands back only what it reached.
    withheld_before: dict[str, frozenset] = {}
    for target in targets:
        held = held_servers[target].get(gate_name)
        held = get_mcp_handler(target).parse(held) if isinstance(held, dict) else None
        entry_before[target] = gateway_defaults.is_single_entry(held)
        withheld_before[target] = gate_withheld(held, disabled)

    def _gate_copy(target: str, name: str) -> bool:
        """Whether a --gateway-only run hands ``target`` the definition of
        ``name`` (so needs its keys): in place of a /mcp/<name> URL it
        holds, or of the warp-gate entry the run takes out."""
        if (not takes_remote(target) or name in disabled.get(target, [])
                or _through_gate(target, name)):
            return False
        gate_off = single_mode and gate_name in disabled.get(target, [])
        if gateway_defaults.runs_on_gateway(source_servers[name], gateway, name) and not gate_off:
            return False  # its /mcp/<name> URL: no key in it
        held = held_servers[target].get(name)
        if isinstance(held, dict):
            return gateway_defaults.is_gateway_entry(name, get_mcp_handler(target).parse(held))
        return ((name in reached and name not in withheld_before[target]
                 and entry_before[target] and not gate_plans[target]["in_place"])
                or _handed_back(target, name))

    def _handed_back(target: str, name: str) -> bool:
        """Whether a --gateway-only run narrowed with --only hands ``target``
        the definition of ``name``, a server it holds no entry for: the
        harness keeps its warp-gate entry and the entry does not reach
        ``name`` (turned off for the gateway, say), so its own definition
        is the road to it. A run that is not narrowed cannot tell a server
        the entry reached until now from one never given to the harness,
        and leaves both to the full sync."""
        return (bool(only_flag) and entry_before[target] and gate_plans[target]["in_place"]
                and takes_remote(target) and name not in disabled.get(target, [])
                and not _through_gate(target, name))

    interactive = (not no_interactive) and sys.stdin.isatty() and sys.stdout.isatty()

    if interactive and server_names:
        picked = multiselect(
            [Choice(key=n, label=n) for n in server_names],
            selected=target_server_names,
            title=f"Copy from {source} → {', '.join(targets)}",
        )
        selected = picked or []
    else:
        selected = server_names
        print(f"{c('dim', 'Non-interactive mode: selecting all eligible servers.')}")

    if not selected and not (gate_selected and not server_names):
        # Nothing picked. A run narrowed to the warp-gate entry alone
        # offers no server to pick and still has that entry to settle.
        print("Nothing selected.")
        return _finish(0)
    if report is not None:
        report["selected"] = list(selected)
    # What the run was asked for, before a missing key leaves a server out.
    asked = set(selected)

    # Each target's plan for the gateway's entry is settled here, before
    # the checks below ask which servers a harness is handed a definition
    # of: they must see the entry the run will leave, not the one it found.
    for target, plan in gate_plans.items():
        # The entry may be the harness's only road to the shared servers,
        # so it leaves a file only in a run that also settles every one of
        # them there. A run narrowed away from any (--only, --except, a
        # picker) keeps the entry and the servers behind it as they are.
        uncovered = [n for n in shared_names
                     if n not in asked and n not in disabled.get(target, [])]
        plan["uncovered"] = uncovered
        plan["stays"] = False
        if plan["action"] == "removed" and uncovered:
            plan.update(action=None, in_place=True, stays=True, named=plan["held_named"])
        elif hub_gate_conflict and plan["in_place"] and gate_name in asked:
            if uncovered:
                plan["stays"] = True
            else:
                # The name is the hub's own server's now, and this run was
                # asked about it, so the entry swe wrote under it goes: the
                # hub's server takes the name (unless it is switched off
                # here), and the shared servers fall back to an entry each
                # in this same run.
                plan.update(action="removed", in_place=False, named=False)

    # Turning ``single`` mode on keeps what each harness reaches (G39): in
    # the run that puts the entry in place, each shared server the harness
    # held no entry for, and that is not off for it already, goes on its
    # off list. Without that the entry would hand it every service. That
    # holds whatever the run's flags (--gateway-only, a full or forced
    # sync, --only, connect): behind the one entry a kept-off server is
    # turned off, and turning a server off is what keeps it away. A full
    # sync still hands out what it always did: servers that are not
    # shared, and shared ones in per_server mode. None of this depends on
    # what warp-gate said on /health: only the entry's ``?for=`` does. A plain entry (no answer, or a warp-gate before its G22)
    # reaches everything until a later sync names the harness, and from
    # then on the list keeps the reach the harness had. The run that takes
    # the entry out needs nothing: it writes an entry for each shared
    # server not on the list.
    kept_off = {target: (sorted(n for n in gate_services
                                if n not in held_servers[target]
                                and n not in disabled.get(target, []))
                         if plan["action"] == "added" else [])
                for target, plan in gate_plans.items()}
    for target, names in share_kept.items():
        kept_off[target] = sorted({*kept_off[target], *names})

    if is_hub(source):
        # A ${NAME} the store can't satisfy would reach the server as a
        # literal "${NAME}" string — refuse rather than write it. Works on
        # the unresolved hub configs, not the already-resolved copies above.
        secrets = load_secrets()
        hub_servers = get_hub_servers()
        missing: dict[str, list[str]] = {}
        any_remote_ok = any(takes_remote(t) for t in targets)
        # A server every target holds off is never written, so its missing
        # secrets and lossy conversions cannot block the sync either.
        # So is one every target reaches through the warp-gate entry: no
        # harness is handed its definition, and a service with a key
        # missing is a state the gateway reports, not a reason to stop.
        writeable = [
            n for n in selected
            if any(_gate_copy(t, n) if gateway_only
                   else n not in set(disabled.get(t, [])) and not _through_gate(t, n)
                   for t in targets)
        ]
        for server_name in writeable:
            if not any_remote_ok and server_type(source_servers[server_name]) == "http":
                # No target can take this one: it is left out below, so
                # its secrets don't matter to this run.
                continue
            for var in unresolved_names(hub_servers.get(server_name, {}), secrets):
                missing.setdefault(var, []).append(server_name)
        if missing and skip_missing:
            left_out: dict[str, list[str]] = {}
            for var in sorted(missing):
                for server_name in missing[var]:
                    left_out.setdefault(server_name, []).append(var)
            if report is not None:
                report["missing"] = left_out
            selected = [name for name in selected if name not in left_out]
            if report is not None:
                report["selected"] = list(selected)
            if not selected and not gate_selected:
                return _finish(0)
        elif missing:
            for var in sorted(missing):
                used_by = ", ".join(missing[var])
                print(f"Not syncing: no value for {var} (used by {used_by}). "
                      f"Set it with: swe mcp secret set {var}")
            return 1

    print(f"\n{c('green', f'Selected {len(selected)} server(s)')} from {c('cyan', source)}")
    if dry_run:
        print(f"{c('yellow', 'Dry-run mode: no files will be modified.')}\n")

    if strict:
        source_format = get_tool_format(source)
        strict_errors = []
        for target in targets:
            target_format = get_tool_format(target)
            for name in selected:
                if name in disabled.get(target, []) or _through_gate(target, name):
                    continue  # this pair is held off, or reached through
                    # the warp-gate entry: nothing is written
                issues = get_conversion_issues(source_servers[name], source_format, target_format)
                if issues:
                    strict_errors.append((target, name, issues))

        if strict_errors:
            print(c("red", "Strict mode blocked sync due to lossy conversion:"))
            for target, name, issues in strict_errors[:20]:
                print(f"  {c('cyan', sanitize(target))}:{sanitize(name)} -> "
                      + "; ".join(issues))
            if len(strict_errors) > 20:
                print(f"  ... and {len(strict_errors) - 20} more")
            print(c("dim", "Tip: rerun without --strict to proceed."))
            return 1

    # The marks that keep each harness's reach go in before any harness
    # file, in one write of the hub, and warp-gate is given time to read
    # them: an entry going in never reaches, or is allowed, a service the
    # harness did not reach before. A harness whose file is then not
    # written gets its marks taken back below.
    # Whether warp-gate has read the off lists: asked once per run, after
    # this run's marks, and only by a run that has a rule to write that
    # relies on them (``gate_confirms``). A rule an earlier run held back
    # is asked about again here, never taken as read.
    reloaded: list[bool] = []
    # What /health says, for a rule that needs ``gate_confirms``: asked
    # above in ``single`` mode, and here, once, in a run that has such a
    # rule to write for an entry an earlier run named (per_server mode
    # keeps one a narrowed run leaves in place).
    filters_now: list = [gateway["filters"]] if single_mode else []

    def _filters_now():
        if not filters_now:
            filters_now.append(gateway_defaults.filters_by_harness(
                gateway_defaults.health_features(gateway["port"])))
        return filters_now[0]

    def _reloaded() -> bool:
        if not reloaded:
            reloaded.append(gateway_defaults.wait_for_reload(gateway["port"], gateway["bearer"]))
        return reloaded[0]


    # A target's marks stand exactly when its harness file is written with
    # the entry they keep reach for: a run that fails part way takes back
    # the marks of every target not written, so none reads "turned off"
    # with no entry to keep its reach, and none written loses the marks
    # its entry is served by.
    written: set[str] = set()

    def _unmark_unused(to_drop: dict[str, list[str]], *, locked: bool = False) -> None:
        """Drop only marks still unused on disk under ``locked_ledger()``."""
        if not any(to_drop.values()):
            return
        guard = nullcontext() if locked else mcp_permissions.locked_ledger()
        with guard:
            named_on_disk: set[str] = set()
            for tool in mcp_tools:
                if is_hub(tool):
                    continue
                raw_gate = get_tool_servers(tool).get(gate_name)
                if isinstance(raw_gate, dict):
                    named = gateway_defaults.entry_harness(get_mcp_handler(tool).parse(raw_gate))
                    if named is not None:
                        named_on_disk.add(named)
            filtered = {t: names for t, names in to_drop.items()
                        if names and t not in named_on_disk}
            if filtered:
                _mark_many(filtered, off=False)

    def _settle(target: str) -> None:
        """One target's part of the run: plan, write, report."""
        # Read again under the lock for each harness (below), and kept for
        # the next: the ledger as the last harness wrote it.
        nonlocal perm_ledger
        target_cfg = get_tool_config(target)
        target_servers = held_servers[target]
        # What the file holds now, before this run plans over it.
        before_settle = json.loads(json.dumps(target_servers))
        original = json.loads(json.dumps(target_servers)) if gateway_only else None
        target_handler = get_mcp_handler(target)
        gate = gate_plans[target]
        held_off = sorted(set(selected) & set(disabled.get(target, [])))
        target_selected = [n for n in selected if n not in set(held_off)]
        uncovered = gate["uncovered"]
        entry_stays = gate["stays"]
        kept = kept_off[target]
        # The warp-gate entry as the file held it: put back when a grant
        # the new one does not justify cannot be taken out (below).
        gate_before = json.loads(json.dumps(target_servers.get(gate_name)))
        gate_left = None
        if gate["action"] == "removed":
            # Out before the conflicts are counted: under a hub name
            # conflict the hub's own server is about to take the name.
            target_servers.pop(gate_name, None)
        # What sync itself wrote for a server this harness now reaches
        # through the warp-gate entry: its /mcp/<name> URL, or the hub's
        # own definition unchanged (from before the gateway was on, or
        # while this harness was disconnected). Both are swe's, so they
        # go without a --force and are no conflict to ask about; a
        # definition the harness changed is. A run that settles the entry
        # clears every one of them, selected or not: left beside the
        # entry, each would show its tools twice.
        def _own(n: str) -> bool:
            held = target_servers.get(n)
            if not isinstance(held, dict):
                return False
            canonical = target_handler.parse(held)
            return (gateway_defaults.is_gateway_entry(n, canonical)
                    or canonical == target_handler.parse(
                        convert_server_for_target(gate_definitions[n], source, target)))

        own_urls = {
            n for n in (gate_services if gate_selected
                        else [s for s in target_selected if s in gate_services])
            if gate["in_place"] and gate["wanted"] and _own(n)
        }
        # A harness switched off the gateway runs its own copy of each
        # shared server. A /mcp/<name> URL still sitting there is swe's
        # too, so the copy replaces it without a --force; left, the
        # harness would still use the gateway it was taken off.
        gate_off = single_mode and gate_name in disabled.get(target, [])
        stale_urls = {
            n for n in target_selected
            if gate_off and n in gate_services and isinstance(target_servers.get(n), dict)
            and gateway_defaults.is_gateway_entry(n, target_handler.parse(target_servers[n]))
        }
        # A /mcp/<name> URL this run writes again, whose Authorization
        # header is not the one the gateway asks for now (the token turned
        # on or rotated): swe's own entry, so it is rewritten without a
        # --force. Left, the harness would be refused by the gateway.
        if (gateway["bearer"] and not gate_off and not gate["in_place"]
                and takes_remote(target)):
            # Only at the gateway's own URL: an entry at another loopback
            # port is not known to be swe's, so it stays a conflict.
            stale_urls |= {
                n for n in target_selected
                if n in gate_services and isinstance(target_servers.get(n), dict)
                and target_handler.parse(target_servers[n]).get("url")
                == gateway_defaults.url_for(n, gateway["port"])
                and _sent_token(target, target_servers[n]) != gateway["bearer"]
            }
        if target_cfg.get("unverified") and not target_cfg["path"].exists():
            print(
                f"\n  {c('yellow', 'Note')}: {c('cyan', target)} has no verified MCP "
                f"config path; writing to the optimistic default "
                f"{c('dim', str(target_cfg['path']))}."
            )

        conflicts = [s for s in target_selected
                     if s in target_servers and s not in own_urls and s not in stale_urls
                     and not (entry_stays and s == gate_name)]
        overwrite = set()

        if conflicts:
            if force:
                overwrite = set(conflicts)
            elif skip_conflicts:
                overwrite = set()
            elif interactive:
                print(f"\n  {c('yellow', f'{len(conflicts)} conflict(s)')} with {c('cyan', target)}:\n")
                for name in conflicts:
                    src_summary = server_summary(source_servers[name])
                    tgt_summary = server_summary(target_servers[name])
                    print(f"    {c('bold', sanitize(name))}")
                    print(f"      {source}: {c('dim', src_summary)}")
                    print(f"      {target}: {c('dim', tgt_summary)}")

                picked = multiselect(
                    [Choice(key=n, label=n) for n in conflicts],
                    selected=conflicts,
                    title=f"Overwrite conflicting servers in {target}? ({source} → {target})",
                )
                overwrite = set(picked or [])
            else:
                print(f"{c('yellow', f'{target}: {len(conflicts)} conflict(s) skipped in non-interactive mode (use --force to overwrite).')}")

        added: list[str] = []
        updated: list[str] = []
        skipped: list[str] = []
        # Remote servers a local-only config can't hold: left out, said so.
        unsupported: list[str] = []
        remote_ok = takes_remote(target)

        via_gateway: list[str] = []
        # Entries taken out because the warp-gate entry now serves them.
        gateway_removed: list[str] = []

        if gate["action"] in ("added", "updated"):
            target_servers[gate_name] = gate["entry"]
        elif gate["action"] == "removed":
            target_servers.pop(gate_name, None)

        # What the entry this harness holds after the run is not served:
        # the off list of the harness it names (G39). A server it does not
        # reach keeps the harness's own entry, the only road to it.
        held_gate_after = target_servers.get(gate_name)
        entry_withholds = (gate_withheld(target_handler.parse(held_gate_after), disabled)
                           if isinstance(held_gate_after, dict) else frozenset())
        for name in target_selected:
            server = source_servers[name]
            if entry_stays and name == gate_name:
                # The hub's own server of that name, and the entry stays:
                # not written over it, even with --force.
                skipped.append(name)
                continue
            on_gateway = remote_ok and gateway_defaults.runs_on_gateway(server, gateway, name)
            if on_gateway and gate["in_place"] and name not in entry_withholds:
                # Reached through the one entry, so it must hold no entry
                # of its own here: a session would see each tool twice.
                if not gate["wanted"] or name not in target_servers:
                    # Nothing to take out, or the entry is one this run was
                    # not asked to settle: the server stays as it is.
                    continue
                if name in own_urls or force or name in overwrite:
                    del target_servers[name]
                    gateway_removed.append(name)
                else:
                    skipped.append(name)
                continue
            if on_gateway and gate_off:
                # A harness switched off the gateway runs its own copy.
                on_gateway = False
            if on_gateway:
                server = gateway_defaults.entry_for(name, gateway["port"])
                held_entry = target_servers.get(name)
                held_entry = (target_handler.parse(held_entry)
                              if isinstance(held_entry, dict) else None)
                if (held_entry and held_entry.get("headers")
                        and held_entry.get("url") == server["url"]):
                    # Headers on swe's own entry belong to the harness: they
                    # stay. Only the Authorization header follows the token.
                    server["headers"] = dict(held_entry["headers"])
                server = gateway_defaults.with_token(server, gateway["bearer"])
            if not remote_ok and server_type(server) == "http":
                unsupported.append(name)
                continue
            converted = convert_server_for_target(server, source, target)
            if name in target_servers:
                if force or name in overwrite or name in stale_urls:
                    merged = _merge_format_keys(target_servers[name], converted)
                    # A forced write of the definition the harness holds
                    # already changes nothing, so it is not an update:
                    # a preview has to tell a rewrite from a no-op.
                    if merged != target_servers[name]:
                        updated.append(name)
                    target_servers[name] = merged
                else:
                    skipped.append(name)
                    continue
            else:
                target_servers[name] = converted
                added.append(name)
            if on_gateway:
                # Only what this run wrote: a skipped entry keeps whatever
                # the target already had.
                via_gateway.append(name)

        for name in sorted(own_urls - set(target_selected) - entry_withholds):
            del target_servers[name]
            gateway_removed.append(name)

        # --only/--except or a picker deselection narrowed the run.
        narrowed = (
            bool(only_flag or except_flag)
            or set(selected) != set(server_names)
        )
        pruned: list[str] = []
        if prune:
            # Narrowed runs prune only inside the source's pool — names it
            # offered but this selection dropped — never entries the source
            # doesn't know, which are the user's own. Unfiltered runs keep
            # the mirror semantics: anything off the selection goes.
            if narrowed:
                target_only = sorted(
                    set(target_servers) & (pool_names - set(selected))
                )
            else:
                target_only = sorted(set(target_servers.keys()) - set(selected))
            held_gate = target_servers.get(gate_name)
            if hub_source and (not hub_gate_conflict or gateway_defaults.is_single_entry(
                    target_handler.parse(held_gate) if isinstance(held_gate, dict) else None)):
                # The gateway's entry is settled above, never pruned: no
                # hub server has its name, and a harness's own server by
                # that name is a conflict the run leaves alone. Under a
                # hub name conflict the name is one the hub offers, but an
                # entry swe wrote under it is still not prune's to take.
                target_only = [n for n in target_only if n != gate_name]
            for name in target_only:
                del target_servers[name]
                pruned.append(name)

        if gateway_only:
            (target_servers, added, updated, skipped, gateway_removed, via_gateway,
             unsupported) = _gateway_only_result(
                target, original, target_servers, source_servers, source, entry_before[target],
                reached - withheld_before[target],
                {n for n in target_selected if _handed_back(target, n)})
        connected = gate["in_place"] and gate["wanted"]
        # With the token on, what the gateway entries this harness holds
        # after the run send: "written" (every one sends the token),
        # "stale" (one this run did not rewrite still sends another or
        # none: a narrowed run, or a definition kept without --force), or
        # "unsupported" (the harness's config has no place for a header,
        # so the gateway refuses it). None with the token off or no entry.
        gateway_header = None
        if gateway["bearer"]:
            # Only the entries sync settles: the warp-gate entry, and the
            # /mcp/<name> entries of shared servers this harness takes. An
            # orphan URL or a switched-off server's is not swe's to fix.
            settled = {gate_name} | (set(gate_services) - set(disabled.get(target, [])))
            held_gate_entries = [
                entry for n, entry in target_servers.items()
                if n in settled and isinstance(entry, dict)
                and (gateway_defaults.is_gateway_entry(n, target_handler.parse(entry))
                     or (n == gate_name
                         and gateway_defaults.is_single_entry(target_handler.parse(entry))))
            ]
            if held_gate_entries:
                probe = convert_server_for_target(
                    gateway_defaults.single_entry(gateway["port"], gateway["bearer"]),
                    HUB_LABEL, target)
                if _sent_token(target, probe) != gateway["bearer"]:
                    gateway_header = "unsupported"
                elif all(_sent_token(target, e) == gateway["bearer"]
                         for e in held_gate_entries):
                    gateway_header = "written"
                else:
                    gateway_header = "stale"
        # The file holds resolved tokens, so it must end private whether
        # or not this run writes it: an older swe carried a 0644 file's
        # mode through every write. A save below writes it private; one
        # the run leaves as it is has its mode tightened after it.
        cfg_path = target_cfg["path"]
        loose = private_mode_change(cfg_path)
        gate_changed = gate["action"] in ("added", "updated", "removed")
        # The allow rules (G36), from the entries the file holds after the
        # run: an entry format (Codex) changes target_servers for the save
        # below, a settings file is written here.
        perm_change = None
        perm_unindexed: list[str] = []
        perm_format = mcp_permissions.format_for(target) if hub_source else None
        perm_want: set[str] = set()
        perm_first: set[str] = set()
        perm_held_back = 0
        # The off lists the rules and the report read (G39): the hub's as
        # this run read it, and this run's marks for the harness.
        perm_off = {**disabled, target: sorted({*disabled.get(target, []), *kept})}
        with ExitStack() as perm_guard:
            if perm_format is not None:
                perm_path = perm_format.path(target_cfg["path"])
                # Why this harness's rules cannot be settled now, if so.
                perm_blocked = None
                perm_hub, perm_enabled, perm_shared = hub_data, gateway["enabled"], perm_on
                if not dry_run:
                    # This run read the hub, the ledger and the harness
                    # files at its start, and a picker may have sat open
                    # since: a change made meanwhile (a service shared with
                    # reads ask, say) and its own sync have already taken
                    # rules out, which the hub as read then would put back.
                    # So the rules follow the hub, the ledger and the rules
                    # in place as they read now, under the ledger's lock
                    # until this harness's rules and the ledger are written:
                    # two runs settle a harness one after the other, and
                    # the later one has read whatever hub the earlier wrote
                    # its rules from, or a newer one.
                    perm_guard.enter_context(mcp_permissions.locked_ledger())
                    perm_hub = load_json(MCP_SOURCE_FILE)
                    perm_enabled, perm_shared = _rule_inputs(perm_hub)
                    # The off lists too, as the hub reads now: what the
                    # entry is served follows them (warp-gate's G22).
                    now_off = _off_lists(perm_hub)
                    perm_off = {**now_off,
                                target: sorted({*now_off.get(target, []), *kept})}
                    # A service whose index could not be read for an
                    # earlier harness of this run is not asked again: no
                    # index means no rule by name, which only prompts, and
                    # a warp-gate that is slow to answer would otherwise
                    # be waited on once per harness.
                    perm_unread = {sid for sid, kinds in perm_kinds.items() if kinds is None}
                    perm_kinds.clear()
                    perm_kinds.update(dict.fromkeys(perm_unread))
                    if perm_enabled:
                        perm_kinds.update(mcp_permissions.prefetch(
                            [sid for sid in mcp_permissions.needs_index(perm_hub, perm_shared)
                             if sid not in perm_unread],
                            mcp_permissions.kinds_from_gate))
                    # Strictly: a ledger that cannot be read stops the run
                    # here, before this harness is written, as any file
                    # sync would have to write over unread does.
                    perm_ledger = mcp_permissions.read_ledger()
                    # The entries the file holds now, read strictly. A file
                    # that does not read (a half-made edit) is not an
                    # empty one, and the entries this run holds for it
                    # may be older than what it holds, or all "new" where
                    # the first read gave nothing. Its rules and their
                    # ledger records are left as they are, and the run
                    # says so: nothing is recorded for a save that cannot
                    # go through, and no record is dropped for a rule
                    # still in the file.
                    entries_now = _entries_now(target)
                    if entries_now is None:
                        perm_blocked = f"{target_cfg['path']} cannot be read"
                    elif not (added or updated or pruned or gateway_removed or gate_changed):
                        # This run changes no entry here, so the file keeps
                        # the entries it holds now, another run's included
                        # (a service added and shared meanwhile): the rules
                        # are worked out for those, not for the entries read
                        # at the start. An entry format saves them back
                        # with its rules.
                        target_servers = entries_now
                    perm_format.refresh(perm_path, target_servers)
                held_canonical = {n: target_handler.parse(e) for n, e in target_servers.items()
                                  if isinstance(e, dict)}
                perm_port = gateway_defaults.settings_of(perm_hub)["port"]
                # Worked out from what the harness reaches: an entry naming
                # it is served nothing on its off list.
                perm_withheld = gate_withheld(held_canonical.get(gate_name), perm_off)
                perm_plan = mcp_permissions.plan(
                    perm_hub, perm_enabled, perm_shared, held_canonical, _perm_kinds,
                    withheld=perm_withheld, port=perm_port)
                perm_unindexed = perm_plan.unindexed

                def _record(rules: list, target: str = target) -> None:
                    perm_ledger[target] = rules
                    mcp_permissions.save_ledger(perm_ledger)

                # What sync owned before this harness's record, for a save
                # that fails after the record: nothing it planned is sync's.
                perm_owned = sorted(set(perm_ledger.get(target, [])))
                perm_want = perm_format.rules(perm_plan)
                perm_first = perm_want
                if not dry_run and perm_blocked is None:
                    try:
                        perm_held = set(perm_format.held(perm_path, target_servers))
                    except mcp_permissions.Unwritable:
                        perm_held = None  # reconcile says so
                    if perm_withheld:
                        # A rule that is right only because warp-gate
                        # withholds a service (G39) is held only while
                        # warp-gate says it filters, at the port the entry
                        # goes to, and is added only in a run that has also
                        # seen it read the off lists. Without that the
                        # harness gets only the rules right whatever
                        # warp-gate serves; a later sync adds the rest. A
                        # rules file that did not read is no proof of what
                        # it holds: nothing of the kind is added to it.
                        safe = safe_rules(perm_format, perm_hub, perm_enabled, perm_shared,
                                          held_canonical, _perm_kinds, port=perm_port)
                        depends = perm_want - safe
                        held_now = perm_held if perm_held is not None else set()
                        entry_now = held_canonical.get(gate_name)
                        if depends and not (
                                perm_held is not None and _filters_now() is True
                                and gateway_defaults.entry_port(entry_now) == gateway["port"]):
                            keep = safe
                        elif depends - held_now and not gate_confirms(
                                entry_now, gateway["port"], _filters_now(), _reloaded):
                            keep = safe | held_now
                        else:
                            keep = perm_want
                        perm_held_back = len(perm_want - keep)
                        perm_want = perm_want & keep
                    perm_first = perm_want
                    if perm_held is not None and not perm_format.writes_servers():
                        # A rules file apart from the harness file: rules
                        # that go are taken out now, rules that come are
                        # written once the harness file holds the entries
                        # they are for (below), so a save that fails never
                        # leaves a grant its entry does not justify.
                        perm_first = perm_want & perm_held
                perm_change = mcp_permissions.reconcile(
                    perm_format, perm_path, target_servers,
                    perm_first, perm_ledger.get(target, []),
                    dry_run or perm_blocked is not None, record=_record)
                if perm_blocked is not None:
                    # As for a rule file that cannot be read: nothing was
                    # written, what sync owned is still sync's, and
                    # ``added`` and ``removed`` say what was not done, as
                    # far as the entries read at the start can tell.
                    perm_change.unwritable = str(perm_path)
                    perm_change.note = perm_blocked
                    perm_change.unverified = (perm_change.unverified
                                              or perm_format.writes_servers())
                    perm_change.ours = sorted(set(perm_ledger.get(target, [])))
                    if perm_format.writes_servers():
                        # The rules are in the file that cannot be read, so
                        # which of them it still holds is unknown: every one
                        # the ledger holds that is wanted no longer counts
                        # as not removed. A rule file of its own was read,
                        # and a rule it no longer holds is not reported.
                        perm_change.removed = sorted(
                            set(perm_change.ours) - perm_format.rules(perm_plan))
                if (not dry_run and perm_change.unwritable and perm_first != perm_want
                        and perm_blocked is None):
                    # The rules that would have come after the save could
                    # not either: the report names them too, to add by hand.
                    whole = mcp_permissions.reconcile(
                        perm_format, perm_path, target_servers, perm_want,
                        perm_ledger.get(target, []), True)
                    perm_change.added = sorted({*perm_change.added, *whole.added})
                if (not dry_run and perm_change.unwritable and perm_change.removed
                        and gate["action"] in ("added", "updated")):
                    # A grant the new entry does not justify could not be
                    # taken out (the rules file is read-only, say): the
                    # entry (and every change planned assuming it) stays as
                    # it was, so the grant still meets the reach it was
                    # written for, and only marks added by this run come back
                    # out (G39).
                    target_servers.clear()
                    target_servers.update(before_settle)
                    added = []
                    updated = []
                    pruned = []
                    gateway_removed = []
                    via_gateway = []
                    kept_here = inserted_off.pop(target, [])
                    if kept_here:
                        _unmark_unused({target: kept_here}, locked=True)
                    gate_left = gate["action"]
                    gate = {**gate, "action": None}
                    gate_changed = False
                    kept = []
                    perm_off = {**perm_off, target: [n for n in perm_off.get(target, [])
                                                     if n not in kept_here]}
            perm_servers_changed = bool(perm_change and perm_change.changed
                                        and perm_format.writes_servers())
            # What the entry the harness holds after the run reaches: every
            # service the gateway serves, less its off list when the entry
            # names it (warp-gate's G22).
            held_gate = target_servers.get(gate_name)
            held_gate = (target_handler.parse(held_gate)
                         if isinstance(held_gate, dict) else None)
            reached_through = [n for n in gate_services
                               if n not in gate_withheld(held_gate, perm_off)] if (
                connected and gateway_defaults.is_single_entry(held_gate)) else []
            row = None
            if report is not None:
                row = {"name": target, "added": added,
                       "updated": updated, "skipped": skipped,
                       "pruned": pruned, "unsupported": unsupported,
                       "via_gateway": via_gateway,
                       "gateway_entry": gate["action"],
                       "gateway_services": reached_through,
                       "gateway_removed": gateway_removed,
                       "gateway_kept_off": kept,
                       "gateway_header": gateway_header,
                       "disabled": held_off,
                       "local_only": not remote_ok,
                       "permissions": (perm_change.shown(perm_format)
                                       .to_json(perm_unindexed)
                                       if perm_change else None),
                       "mode_tightened": None}
                report["targets"].append(row)

            if dry_run:
                # The in-memory map already holds adds, skips and prunes —
                # adoption's preview reads it instead of the untouched file.
                planned_servers[target] = dict(target_servers)
            elif (added or updated or pruned or gateway_removed or gate_changed
                  or perm_servers_changed):
                saver = get_tool_saver(target)
                if saver is not None:
                    try:
                        # A save that raises: the run's handler takes this
                        # target's marks back with every other one not
                        # written.
                        saver(target_servers, target_cfg["path"])
                    except OSError as exc:
                        if added or updated or pruned or gateway_removed or gate_changed:
                            raise
                        # Only the rules changed (an entry format) and the
                        # write failed: a rule file that could not be
                        # written, as for any other format. What sync owns
                        # stays recorded; a removal it owed fails the run.
                        perm_change.unwritable = str(perm_path)
                        perm_change.note = str(exc)
                        perm_change.changed = False
                        perm_change.ours = perm_owned
                        if row is not None:
                            row["permissions"] = (perm_change.shown(perm_format)
                                                  .to_json(perm_unindexed))
                    else:
                        # Written: its marks stand from here, whatever
                        # fails after (its allow rules, the ledger, the
                        # report).
                        written.add(target)
                else:
                    # No way to write its entry: only marks added by this run come back out.
                    kept_here = inserted_off.pop(target, [])
                    if kept_here:
                        _unmark_unused(
                            {target: kept_here},
                            locked=(perm_format is not None and not dry_run),
                        )
            if (perm_change is not None and not dry_run and perm_first != perm_want
                    and perm_change.unwritable is None):
                # The rules that come, now that the harness file is written.
                more = mcp_permissions.reconcile(
                    perm_format, perm_path, target_servers,
                    perm_want, perm_change.ours, False, record=_record)
                perm_change = mcp_permissions.Change(
                    more.added, sorted({*perm_change.removed, *more.removed}), more.ours,
                    more.unwritable, more.note, perm_change.changed or more.changed)
                if row is not None:
                    row["permissions"] = perm_change.shown(perm_format).to_json(perm_unindexed)
            if perm_change is not None and not dry_run:
                # After the harness file: a crash between the two leaves a rule
                # sync wrote unrecorded, which then reads as the user's.
                if perm_ledger.get(target, []) != perm_change.ours:
                    if perm_change.ours:
                        perm_ledger[target] = perm_change.ours
                    else:
                        perm_ledger.pop(target, None)
                    mcp_permissions.save_ledger(perm_ledger)

        mode_note = None
        if loose is not None:
            before, after = loose
            if dry_run:
                mode_note = f"file mode {before:04o} would be tightened to {after:04o}"
            else:
                try:
                    make_private(cfg_path)
                except OSError as exc:
                    mode_note = (f"file mode {before:04o} left as it is "
                                 f"({exc.strerror or exc}): it holds resolved tokens, "
                                 f"so set it to {after:04o} by hand")
                    loose = None
                else:
                    mode_note = f"file mode {before:04o} tightened to {after:04o}"
            if row is not None and loose is not None:
                row["mode_tightened"] = {"from": f"{before:04o}", "to": f"{after:04o}"}

        parts = []
        if added:
            parts.append(f"{len(added)} {'would add' if dry_run else 'added'}")
        if updated:
            parts.append(f"{len(updated)} {'would update' if dry_run else 'updated'}")
        if skipped:
            parts.append(f"{len(skipped)} {'would skip' if dry_run else 'skipped'}")
        if pruned:
            # A narrowed run names what it removed — a delete that can no
            # longer be inferred from the selection must not be silent.
            names = f" ({', '.join(pruned)})" if narrowed else ""
            parts.append(
                f"{len(pruned)} {'would prune' if dry_run else 'pruned'}{names}"
            )
        if via_gateway:
            parts.append(f"{len(via_gateway)} through the gateway")
        if connected:
            # The one entry counts once, however many services sit behind it.
            count = len(reached_through)
            parts.append(f"1 through the gateway ({gate_name}, {count} "
                         f"service{'' if count == 1 else 's'})")
        label = get_tool_config(target).get("label", target)
        gate_note = {
            "added": f"{gate_name} entry {'would be added' if dry_run else 'added'}",
            "updated": f"{gate_name} entry {'would be updated' if dry_run else 'updated'}",
            "removed": f"{gate_name} entry {'would be removed' if dry_run else 'removed'}",
            "conflict": (f"{gate_name} entry left out: {target} has its own server by "
                         "that name, which stays; shared servers keep an entry each"),
            "unsupported": f"no {gate_name} entry: {label} takes local servers only",
            "off": f"no {gate_name} entry: switched off for {target}",
        }.get(gate["action"])
        if gate_note:
            parts.append(gate_note)
        if kept:
            total = len(gate_services)
            given = total - len(set(gate_services) & {*disabled.get(target, []), *kept})
            # A plain entry (warp-gate not filtering, or not answering)
            # reaches every service until a sync names the harness: the
            # marks keep its reach from then on.
            when = "" if gate["named"] else " once the entry names it"
            parts.append(f"{'would turn' if dry_run else 'turned'} off {', '.join(kept)} to keep "
                         f"what it reaches ({given} of {total}{when})")
        if entry_stays:
            parts.append(f"{gate_name} entry left in place: this run leaves out "
                         f"{', '.join(uncovered)}, reached through it; sync without "
                         "--only or --except to settle it")
        if gateway_removed:
            count = len(gateway_removed)
            parts.append(f"{count} per-server entr{'y' if count == 1 else 'ies'} "
                         f"{'would be removed' if dry_run else 'removed'} "
                         f"({', '.join(gateway_removed)}): reached through {gate_name}")
        if gateway_header == "unsupported":
            parts.append(f"{label} cannot hold the access token's header: the gateway will "
                         "refuse it while gateway.token is on")
        elif gateway_header == "stale":
            parts.append("a gateway entry this run left as it was does not send the current "
                         "access token: run swe mcp sync swe --all")
        if perm_change is not None:
            parts.extend(_permission_parts(perm_change.shown(perm_format), perm_unindexed,
                                           dry_run))
        if gate_left:
            parts.append(f"warp-gate entry left as it was ({gate_left} not written): a rule it "
                         f"would no longer justify could not be taken out of "
                         f"{sanitize(str(perm_change.unwritable))}")
        if perm_held_back:
            parts.append(f"{perm_held_back} allow rule(s) held back until warp-gate confirms "
                         f"it serves from the off lists: run the sync again")
        if held_off:
            parts.append(f"{len(held_off)} left off (disabled: {', '.join(held_off)})")
        if unsupported:
            parts.append(f"{len(unsupported)} remote left out ({', '.join(unsupported)}): "
                         f"{get_tool_config(target).get('label', target)} {LOCAL_ONLY_NOTE}")
        if mode_note:
            parts.append(mode_note)

        if parts:
            status = c('cyan', '•') if dry_run else c('green', '✓')
            if perm_change is not None and perm_change.stuck and not dry_run:
                status = c('yellow', '!')
            print(f"\n  {status} {target}: {', '.join(parts)}")
        else:
            print(f"\n  {target}: nothing changed")

    inserted_off: dict[str, list[str]] = {}
    try:
        # Inside the handler: a run stopped while warp-gate reads the
        # marks (an interrupt during the wait) takes them back too.
        if not dry_run and any(kept_off.values()):
            with mcp_permissions.locked_ledger():
                inserted_off = _mark_many(kept_off, off=True)
            if gateway["filters"] is True:
                # Asked after the marks, always: no answer from before them
                # stands for them.
                reloaded.clear()
                _reloaded()
        for target in targets:
            _settle(target)
    except BaseException:
        if not dry_run:
            _unmark_unused(
                {t: names for t, names in inserted_off.items() if t not in written},
                locked=False,
            )
        raise
    return _finish(0)


def rules_stuck(report: dict | None) -> list[dict]:
    """The harnesses a finished sync left holding an allow rule it should
    have taken out (G36): ``[{"harness", "path", "rules"}]``, from the
    report's ``permissions`` rows. The rule file could not be written or
    read, so a tool the hub now asks about still runs without a prompt.
    A rule that could not be added is not one: that tool only asks. A dry
    run tried nothing, so it has none."""
    if not report or report.get("dry_run"):
        return []
    out = []
    for row in report.get("targets") or []:
        rules = row.get("permissions") or {}
        if rules.get("unwritable") and rules.get("removed"):
            out.append({"harness": row["name"], "path": rules["unwritable"],
                        "rules": list(rules["removed"])})
    return out


def rules_stuck_words(stuck: list[dict]) -> str:
    """One sentence per harness in ``rules_stuck``'s list."""
    return " ".join(
        f"{row['harness']}: could not take {', '.join(row['rules'])} out of {row['path']}, "
        "so tools it allows may still run without a prompt." for row in stuck
    ) + " Make the file writable and sync again, or take the rule out by hand."


def _rules_stuck_status(report: dict) -> int:
    """``swe mcp sync``'s exit status for a run that finished: 1, with the
    reason said, when it left a rule ``rules_stuck`` names."""
    stuck = rules_stuck(report)
    if not stuck:
        return 0
    print(c("red", f"\n  Not done. {rules_stuck_words(stuck)}"))
    return 1


def _rule_inputs(hub_data: dict) -> tuple[bool, list[str]]:
    """Whether the gateway is on, and every service warp-gate serves, as
    ``hub_data`` reads: what the allow rules (G36) follow. The gateway's
    own entry, kept in the hub by an older swe, is no service."""
    servers = hub_data.get(MCP_SOURCE_KEY)
    servers = servers if isinstance(servers, dict) else {}
    gate_name = gateway_defaults.GATE_NAME
    shared = sorted(
        n for n, cfg in servers.items() if gateway_defaults.is_shared(cfg)
        and not (n == gate_name and gateway_defaults.is_single_entry(normalize_server(cfg))))
    return gateway_defaults.settings_of(hub_data)["enabled"], shared


def _permission_parts(change, unindexed: list[str], dry_run: bool) -> list[str]:
    """What a sync says about one harness's allow rules (G36)."""
    parts = []
    if change.unwritable:
        # A rule sync wrote that is wanted no longer and is still there
        # is said apart: it is why the run is not done.
        stuck = [] if dry_run else change.stuck
        todo = [f"add {r}" for r in change.added]
        todo += [] if stuck else [f"remove {r}" for r in change.removed]
        what = f"; by hand: {', '.join(todo)}" if todo else ""
        parts.append(f"allow rules left as they are: {change.note}{what}")
        if stuck and change.unverified:
            # The file could not be read: it may no longer hold the rule.
            parts.append(f"may still be allowed without a prompt (not checked): "
                         f"{', '.join(stuck)}")
        elif stuck:
            parts.append(f"still allowed without a prompt: {', '.join(stuck)}")
    elif change.added or change.removed:
        said = []
        if change.added:
            said.append(f"{len(change.added)} {'would be added' if dry_run else 'added'}")
        if change.removed:
            said.append(f"{len(change.removed)} {'would be removed' if dry_run else 'removed'}")
        parts.append(f"allow rules: {', '.join(said)}")
    if unindexed:
        parts.append(f"no tool index for {', '.join(unindexed)}, so its tools are asked "
                     f"about: warp-gate tools <id> --refresh")
    return parts


def sync_hub_to(target: str) -> dict:
    """``swe mcp sync swe <target> --no-interactive --skip-conflicts`` in
    process, for ``swe setup --hub``: says nothing, and a server whose
    ``${NAME}`` has no value is left out (``missing``) rather than
    stopping the rest.

    Returns ``swe mcp sync --json``'s report for that one target plus
    ``missing`` (``{server: [NAME]}``), ``code`` (the exit status) and
    ``said`` (what the sync would have printed, for a failure's reason).
    A server already in the target is left as it is (``skipped``).
    Raises what the sync raises, a corrupt target config among them.
    """
    report = {"source": None, "dry_run": False, "selected": [], "targets": [],
              "missing": {}}
    said = io.StringIO()
    with redirect_stdout(said):
        code = _sync([HUB_LABEL, target, "--no-interactive", "--skip-conflicts"],
                     report, skip_missing=True)
    report["code"] = code
    report["said"] = strip_ansi(said.getvalue()).strip()
    return report


_SERVER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]*$")
# Why add, rename, enable and disable turn the gateway's name away.
RESERVED_GATE_NAME = (
    f"{gateway_defaults.GATE_NAME} is the name of the gateway's own entry, which a hub "
    "sync writes from the gateway settings. Turn it on or off for a harness with "
    "swe mcp gateway connect|disconnect <harness>.")


def cmd_add(args):
    # Split at the first `--` before any flag handling, so a command arg
    # like `--json` or `--to=y` stays part of the command, verbatim.
    command_tail = None
    if "--" in args:
        cut = args.index("--")
        command_tail, args = args[cut + 1:], args[:cut]
    args, json_view = take_json_flag(list(args))
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["add"])
        return 0
    refusal = error_stream(json_view)

    try:
        args = expand_value_flags(
            args, {"--to", "--env", "--header", "--url", "--transport"})
    except ValueError as exc:
        print(c("red", str(exc)), file=refusal)
        return 1

    positional: list[str] = []
    to_names: list[str] = []
    env_pairs: list[str] = []
    header_pairs: list[str] = []
    url = transport = None
    force = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--to", "--env", "--header", "--url", "--transport"):
            value = args[i + 1]
            i += 2
            if arg == "--to":
                to_names += [s for s in value.split(",") if s]
            elif arg == "--env":
                env_pairs.append(value)
            elif arg == "--header":
                header_pairs.append(value)
            elif arg == "--url":
                url = value
            else:
                transport = value
        elif arg == "--force":
            force = True
            i += 1
        elif arg.startswith("--"):
            print(f"Unknown flag: {arg}", file=refusal)
            return 1
        else:
            positional.append(arg)
            i += 1

    if len(positional) != 1 or not _SERVER_NAME_RE.match(positional[0]):
        print(f"Usage: {c('cyan', 'swe mcp add <name> (--url=<url> | -- <command> [args…])')}",
              file=refusal)
        print("A name is letters, digits, . _ @ - and can't start with _ . @ -.",
              file=refusal)
        return 1
    name = positional[0]
    if name == gateway_defaults.GATE_NAME:
        print(RESERVED_GATE_NAME, file=refusal)
        return 1

    try:
        env = _add_pairs(env_pairs, "--env")
        headers = _add_pairs(header_pairs, "--header")
        canonical, targets = add_plan(load_registry(), url=url, transport=transport,
                                      command=command_tail, env=env, headers=headers,
                                      to_names=to_names)
    except AddRefused as exc:
        print(c("red", str(exc)) if exc.alarming else str(exc), file=refusal)
        return 1

    # A literal credential in mcp.json is versioned; nudge toward ${NAME}.
    for key, value in {**env, **headers}.items():
        if "${" not in value and _SECRET_FLAG_RE.search(key):
            print(c("yellow",
                    f"  {key} looks like a credential and goes into mcp.json, "
                    f"which is versioned. Use ${{{key}}} and swe mcp secret set {key}."),
                  file=sys.stderr)

    try:
        report = add_server(name, canonical, targets, force=force)
    except AddRefused as exc:
        print(c("red", str(exc)) if exc.alarming else str(exc), file=refusal)
        return 1

    if json_view:
        return emit(report)
    print(f"{report['hub'].capitalize()} {name} in the SWE hub (~/.swe/mcp.json)")
    for r in report["targets"]:
        print(f"  {r['status']} in {r['name']}")
    return 0


class AddRefused(ValueError):
    """An ``swe mcp add`` swe won't do; ``alarming`` prints in red."""

    def __init__(self, message: str, alarming: bool = False):
        super().__init__(message)
        self.alarming = alarming


def _add_pairs(raw: list[str], flag: str) -> dict[str, str]:
    out = {}
    for pair in raw:
        key, sep, value = pair.partition("=")
        if not sep:
            raise AddRefused(f"{flag} takes KEY=VALUE pairs: {pair!r} has no =")
        out[key] = value
    return out


def add_plan(registry: dict, *, url: str | None, transport: str | None,
             command: list[str] | None, env: dict[str, str], headers: dict[str, str],
             to_names: list[str]) -> tuple[dict, list[str]]:
    """The first half of ``swe mcp add``: the server's canonical definition
    and the harnesses it goes to, checked. Exactly one of ``url`` and
    ``command`` (the command and its arguments). Raises AddRefused."""
    if (url is None) == (not command):
        raise AddRefused("Give exactly one of --url=<url> or `-- <command> [args…]`.")
    if url is not None:
        if env:
            raise AddRefused("--env only applies to a command server; use --header with --url.")
        if transport not in (None, "http", "sse"):
            raise AddRefused("--transport must be http or sse.")
    else:
        if headers:
            raise AddRefused("--header only applies to a --url server.")
        if transport is not None:
            raise AddRefused("--transport only applies to a --url server.")

    targets: list[str] = []
    for place in to_names:
        if is_hub(place):
            continue  # the hub is always written
        resolved = resolve_tool_arg(registry, place)
        if _unsafe_registry_name(resolved):
            raise AddRefused(f"Unsafe harness name in registry: {place}", alarming=True)
        if not resolved:
            raise AddRefused(f"Unknown target tool: {place}")
        if get_tool_saver(resolved) is None:
            raise AddRefused(f"No MCP backend registered for {resolved}", alarming=True)
        if resolved not in targets:
            targets.append(resolved)

    if url is not None:
        canonical: dict = {"url": url}
        if transport == "sse":
            canonical["type"] = "sse"
        if headers:
            canonical["headers"] = headers
    else:
        canonical = {"command": command[0]}
        if len(command) > 1:
            canonical["args"] = command[1:]
        if env:
            canonical["env"] = env

    # A config that only launches local servers can't hold a URL one.
    if url is not None:
        local_only = [t for t in targets if not takes_remote(t)]
        if local_only:
            raise AddRefused(f"{', '.join(local_only)} {LOCAL_ONLY_NOTE}.", alarming=True)

    # A format with no SSE marker can't be given one: refuse the target
    # rather than silently downgrade the transport to http.
    if canonical.get("type") == "sse":
        incapable = [t for t in targets
                     if get_tool_format(t) in ("opencode",)
                     or get_tool_config(t).get("io_type") == "toml_region"]
        if incapable:
            raise AddRefused(f"{', '.join(incapable)} can't use an SSE server.", alarming=True)
    return canonical, targets


def add_conflicts(name: str, targets: list[str]) -> list[str]:
    """Where a server called ``name`` already is, among the hub ("swe")
    and ``targets``: what ``--force`` would replace."""
    conflicts = [HUB_LABEL] if name in get_hub_servers() else []
    return conflicts + [t for t in targets if name in get_tool_servers(t)]


def add_server(name: str, canonical: dict, targets: list[str], *, force: bool = False) -> dict:
    """The second half of ``swe mcp add``: write ``canonical`` to the hub
    and each target. Every conflict and missing secret is found before
    anything is written. Returns ``{"name", "hub", "targets"}``, the
    ``--json`` report. Raises AddRefused."""
    if name == gateway_defaults.GATE_NAME:
        raise AddRefused(RESERVED_GATE_NAME)
    # What the hub stores; values already in the secrets file become ${NAME}.
    hub_entry = redact_secrets(canonical)

    hub = get_hub_servers()
    conflicts = [HUB_LABEL] if name in hub else []
    target_servers = {t: get_tool_servers(t) for t in targets}
    conflicts += [t for t in targets if name in target_servers[t]]
    if conflicts and not force:
        raise AddRefused(f"{name} already exists in: {', '.join(conflicts)}. "
                         "Re-run with --force to replace.", alarming=True)

    # A ${NAME} a harness can't satisfy must not be written as the literal.
    if targets:
        missing = unresolved_names(canonical, load_secrets())
        if missing:
            raise AddRefused("\n".join(
                f"Not adding: no value for {var} (used by {name}). "
                f"Set it with: swe mcp secret set {var}" for var in missing))

    hub_status = "replaced" if name in hub else "added"
    hub[name] = hub_entry
    save_hub_servers(hub)

    results = []
    resolved_entry = resolve_secrets(canonical)
    for target in targets:
        converted = convert_server_for_target(resolved_entry, HUB_LABEL, target)
        servers = target_servers[target]
        status = "replaced" if name in servers else "added"
        servers[name] = (_merge_format_keys(servers[name], converted)
                         if status == "replaced" else converted)
        get_tool_saver(target)(servers, get_tool_config(target)["path"])
        results.append({"name": target, "status": status})
    return {"name": name, "hub": hub_status, "targets": results}


class RemoveRefused(ValueError):
    """A --from place swe can't remove from; ``alarming`` prints in red."""

    def __init__(self, message: str, alarming: bool = False):
        super().__init__(message)
        self.alarming = alarming


def remove_places(registry: dict, name: str, from_names: list[str]) -> list[str]:
    """Where ``swe mcp remove <name> --from=…`` removes from: "swe" for
    the hub, else harness names, in order and once each. ``all`` is the hub
    plus every harness whose config names the server. Raises RemoveRefused
    for a place it can't touch."""
    places: list[str] = []
    if any(p.lower() == "all" for p in from_names):
        # The hub plus every harness whose config names the server.
        places.append(HUB_LABEL)
        for tool in get_mcp_tools(registry):
            if name in get_tool_servers(tool):
                places.append(tool)
        return places
    for place in from_names:
        if is_hub(place):
            resolved = HUB_LABEL
        else:
            resolved = resolve_tool_arg(registry, place)
            if _unsafe_registry_name(resolved):
                raise RemoveRefused(f"Unsafe harness name in registry: {place}", alarming=True)
            if not resolved:
                raise RemoveRefused(f"Unknown place: {place}")
            if resolved != HUB_LABEL and get_tool_saver(resolved) is None:
                raise RemoveRefused(f"No MCP backend registered for {resolved}", alarming=True)
        if resolved not in places:
            places.append(resolved)
    return places


def remove_server(name: str, places: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Delete ``name`` from each place's config; the body of ``swe mcp
    remove``. Returns (removed, absent, failed): where it was taken out,
    where it wasn't to begin with, and where the delete could not be
    written — a config swe cannot save stops nothing else, it is warned
    about and the rest still go.

    Taking the hub entry away also drops the server's ``swe``-block state:
    disabled marks, kept copies and provenance refer to a hub entry that
    is gone, and a kept copy could resurrect it on ``mcp enable``.
    """
    removed: list[str] = []
    absent: list[str] = []
    failed: list[str] = []
    # The gateway's own entry is not a server to remove: a hub sync writes
    # it, and the off list under its name is its switch per harness, not a
    # removed server's leftovers. Only a server that merely has the name
    # (a conflict) goes.
    reserved = name == gateway_defaults.GATE_NAME
    for place in places:
        try:
            if place == HUB_LABEL:
                hub = get_hub_servers()
                if name in hub:
                    del hub[name]
                    save_hub_servers(hub)
                    removed.append(HUB_LABEL)
                else:
                    absent.append(HUB_LABEL)
                if reserved:
                    continue
                # The hub was asked either way: state left from an older
                # removal or a hand edit — a kept disabled copy, an
                # adoption record — still names this server, and mcp
                # enable could resurrect it from the kept copy. A purge
                # failure is only warned about: the entry itself is gone
                # or was never there, so the remove still stands.
                try:
                    _purge_server_state(name)
                except (OSError, ConfigurationError) as exc:
                    print(c("yellow", f"  {place}: {name} is out but its "
                                    f"state could not be cleaned ({exc})"),
                          file=sys.stderr)
                continue
            servers = get_tool_servers(place)
            if name not in servers or (reserved and gateway_defaults.is_single_entry(
                    get_mcp_handler(place).parse(servers[name])
                    if isinstance(servers[name], dict) else None)):
                absent.append(place)
                continue
            del servers[name]
            get_tool_saver(place)(servers, get_tool_config(place)["path"])
            removed.append(place)
        except Exception as exc:
            failed.append(place)
            print(c("yellow", f"  {place}: could not remove {name} "
                            f"({exc.__class__.__name__}: {exc})"),
                  file=sys.stderr)
    return removed, absent, failed


def cmd_remove(args):
    args, json_view = take_json_flag(list(args))
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["remove"])
        return 0
    refusal = error_stream(json_view)
    try:
        args = expand_value_flags(args, {"--from"})
    except ValueError as exc:
        print(c("red", str(exc)), file=refusal)
        return 1

    positional: list[str] = []
    from_names: list[str] = []
    from_seen = False
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--from":
            from_seen = True
            from_names += [s for s in args[i + 1].split(",") if s]
            i += 2
        elif arg.startswith("--"):
            print(f"Unknown flag: {arg}", file=refusal)
            return 1
        else:
            positional.append(arg)
            i += 1

    # Remove accepts any existing key: names like "my server" or "_local"
    # are legal in a config even though `add` wouldn't mint them.
    if len(positional) != 1 or not positional[0]:
        print(f"Usage: {c('cyan', 'swe mcp remove <name> [--from=<place>[,<place>…]]')}",
              file=refusal)
        return 1
    name = positional[0]
    if from_seen and not from_names:
        # An empty --from asked for nowhere, not everywhere — a script
        # expanding an empty list must not delete every copy.
        print(c("red", "--from needs at least one place; "
                        "drop it to remove everywhere"), file=refusal)
        return 1
    if not from_seen:
        # Gone everywhere is the default: a copy left in a harness file is
        # adopted straight back into the hub by the next sync.
        from_names = ["all"]

    registry = load_registry()
    try:
        places = remove_places(registry, name, from_names)
    except RemoveRefused as exc:
        print(c("red", str(exc)) if exc.alarming else str(exc), file=refusal)
        return 1
    removed, absent, failed = remove_server(name, places)
    if name == gateway_defaults.GATE_NAME and not removed and not failed:
        print(RESERVED_GATE_NAME, file=refusal)
        return 1

    if HUB_LABEL in removed:
        # The hub entry is gone; anything still sitting in a harness file
        # comes back at the next sync's adoption pass, so say so.
        still = [t for t in get_mcp_tools(registry)
                 if name in get_tool_servers(t)]
        if still and name != gateway_defaults.GATE_NAME:
            print(c("yellow", f"  {name} is still in {', '.join(still)} — "
                              "the next sync will adopt it back into the hub"),
                  file=refusal)

    if json_view:
        code = emit({"name": name, "removed": removed, "absent": absent,
                     "failed": failed})
    else:
        if removed:
            print(f"Removed {name} from: {', '.join(removed)}")
        if absent:
            print(f"{name} not in: {', '.join(absent)}")
        code = 0
    return code if removed else 1


def cmd_secret(args):
    args, json_view = take_json_flag(list(args))
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["secret"])
        return 0
    # Under --json stdout is one document, so refusals go to stderr.
    refusal = error_stream(json_view)
    if args and args[0] == "remove":
        return _secret_remove(args[1:], json_view, refusal)
    if not args or args[0] != "set":
        if args:
            print(f"Unknown secret command: {args[0]}", file=refusal)
        print(f"Usage: {c('cyan', 'swe mcp secret set NAME')} | "
              f"{c('cyan', 'swe mcp secret remove NAME')}", file=refusal)
        return 1
    rest = args[1:]
    if len(rest) != 1 or rest[0].startswith("-"):
        print(f"Usage: {c('cyan', 'swe mcp secret set NAME')}", file=refusal)
        print("The value is read from stdin, never from a flag: "
              "argv shows up in `ps`.", file=refusal)
        return 1
    name = rest[0]
    if sys.stdin.isatty():
        print(f"Paste the value for {name}, then press Enter.", file=sys.stderr)
        value = sys.stdin.readline()
    else:
        value = sys.stdin.read()
    if value.endswith("\n"):
        value = value[:-1]
    # Whether the name already held a value, so a caller that stored it
    # for a step that then failed (the app's Add server) knows whether
    # removing it again restores the store.
    replaced = name in load_secrets()
    try:
        path, created = set_secret(name, value)
    except ValueError as exc:
        print(c("red", str(exc)), file=refusal)
        return 1
    if json_view:
        return emit({"name": name, "path": str(path), "created": created,
                     "replaced": replaced})
    print(f"Saved {name} to {path}")
    return 0


def _secret_remove(rest, json_view, refusal):
    """``swe mcp secret remove NAME``: drop a stored value."""
    if len(rest) != 1 or rest[0].startswith("-"):
        print(f"Usage: {c('cyan', 'swe mcp secret remove NAME')}", file=refusal)
        return 1
    name = rest[0]
    try:
        removed = remove_secret(name)
    except ValueError as exc:
        print(c("red", str(exc)), file=refusal)
        return 1
    if json_view:
        return emit({"name": name, "removed": removed})
    print(f"Removed {name}" if removed else f"No value stored for {name}")
    return 0


def cmd_diff(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["diff"])
        return 0
    registry = load_registry()

    if len(args) < 2:
        print("Usage: swe mcp diff <tool1> <tool2>")
        return 1

    t1 = resolve_tool_arg(registry, args[0])
    t2 = resolve_tool_arg(registry, args[1])
    for t, a in [(t1, args[0]), (t2, args[1])]:
        if _unsafe_registry_name(t):
            print(c("red", f"Unsafe harness name in registry: {a}"))
            return 1
        if not t:
            print(f"Unknown tool: {a}")
            return 1

    s1 = get_tool_servers(t1)
    s2 = get_tool_servers(t2)
    all_names = sorted(set(s1.keys()) | set(s2.keys()))

    if not all_names:
        print("No servers in either tool.")
        return 0

    width = max(len(n) for n in all_names)
    print(f"{'SERVER':<{width}}  {t1:^12}  {t2:^12}  DIFF")
    print("─" * (width + 40))

    only1, only2, both, different = [], [], [], []
    for name in all_names:
        in1, in2 = name in s1, name in s2
        shown = sanitize(name)
        if in1 and not in2:
            only1.append(name)
            print(f"{shown:<{width}}  {cpad('green', '✓', 12)}  {cpad('dim', '—', 12)}  only in {t1}")
        elif in2 and not in1:
            only2.append(name)
            print(f"{shown:<{width}}  {cpad('dim', '—', 12)}  {cpad('green', '✓', 12)}  only in {t2}")
        else:
            both.append(name)
            if s1[name] == s2[name]:
                print(f"{shown:<{width}}  {cpad('green', '✓', 12)}  {cpad('green', '✓', 12)}  identical")
            else:
                different.append(name)
                print(f"{shown:<{width}}  {cpad('green', '✓', 12)}  {cpad('green', '✓', 12)}  {c('yellow', 'DIFFERENT')}")

    print(f"\nOnly in {t1}: {c('cyan', str(len(only1)))}")
    print(f"Only in {t2}: {c('cyan', str(len(only2)))}")
    print(f"In both: {c('cyan', str(len(both)))} ({c('yellow', str(len(different)))} differ)")
    return 0


def cmd_edit(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["edit"])
        return 0
    if len(args) < 2:
        print("Usage: swe mcp edit <tool> <name>")
        return 1

    registry = load_registry()
    tool = resolve_tool_arg(registry, args[0])
    if _unsafe_registry_name(tool):
        print(c("red", f"Unsafe harness name in registry: {args[0]}"))
        return 1
    if not tool:
        print(f"Unknown tool: {args[0]}")
        return 1

    name = args[1]
    tool_cfg = get_tool_config(tool)
    if not tool_cfg:
        print(f"No MCP backend registered for {tool}.")
        return 1
    loader = get_tool_loader(tool)
    saver = get_tool_saver(tool)
    if loader is None or saver is None:
        print(f"No MCP backend registered for {tool}.")
        return 1

    tool_servers = loader(tool_cfg["path"])
    if name not in tool_servers:
        print(f"'{sanitize(name)}' not found in {sanitize(tool)}.")
        return 1

    editor = os.environ.get("EDITOR", "vim")
    # mkstemp: unpredictable name, mode 0600, O_EXCL. The old fixed name in
    # CONFIG_DIR followed a planted symlink, inherited a world-readable
    # umask, survived a crashed editor, and sat inside the versioned
    # ~/.swe tree — a resolved-secret file one `git add -A` from a
    # commit.
    fd, tmp_name = tempfile.mkstemp(prefix="swe-mcp-edit-", suffix=".json")
    tmp_file = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({name: tool_servers[name]}, indent=2) + "\n")

        try:
            subprocess.run(shlex.split(editor) + [str(tmp_file)], check=False)
        except OSError as exc:
            print(c("red", f"Editor failed ({editor}): {exc}"))
            return 1

        try:
            edited = json.loads(tmp_file.read_text())
        except (json.JSONDecodeError, UnicodeError, RecursionError):
            print("Invalid JSON — no changes saved.")
            return 0
        if not isinstance(edited, dict):
            # A JSON array answers ``name in edited`` by element membership,
            # so edited[name] then indexes a list with a string.
            print("The edit must be a JSON object — no changes saved.")
            return 0
        if name in edited and isinstance(edited[name], dict):
            # The temp file holds the server's raw tool-native dict, so it is
            # written back verbatim. Routing it through emit() treated raw
            # fields as canonical and corrupted entries on every save:
            # opencode's command list was nested one level deeper and lost
            # `environment`/`enabled`, claude's `disabled`/`autoApprove`
            # were stripped (a disabled server was re-enabled by an edit),
            # droid's transport type could be rewritten. Format conversion
            # is sync's job; a no-change save must be a no-op.
            tool_servers[name] = edited[name]
            saver(tool_servers, tool_cfg["path"])
            print(f"Updated '{sanitize(name)}' in {sanitize(tool)}")
        else:
            print("Server name removed from edit — no changes.")
        return 0
    finally:
        tmp_file.unlink(missing_ok=True)


def cmd_validate(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["validate"])
        return 0

    registry = load_registry()
    mcp_tools = get_mcp_tools(registry)

    targets = []
    if args:
        for a in args:
            t = resolve_tool_arg(registry, a)
            if _unsafe_registry_name(t):
                print(c("red", f"Unsafe harness name in registry: {a}"))
                return 1
            if not t:
                print(f"Unknown tool: {a}")
                return 1
            if t not in targets:
                targets.append(t)
    else:
        targets = list(_display_tools(mcp_tools).keys())

    if not targets:
        print("No MCP-capable tools found.")
        return 1

    total_servers = 0
    total_errors = 0

    for tool in targets:
        fmt = get_tool_format(tool)
        handler = get_mcp_handler(tool)
        servers = get_tool_servers(tool)

        print(f"{tool} ({fmt})")
        if not servers:
            print(f"  {c('dim', '— no servers configured')}")
            print()
            continue

        for name, raw_cfg in sorted(servers.items()):
            total_servers += 1
            issues = []

            if not isinstance(raw_cfg, dict):
                issues.append("server config is not an object")
            else:
                canonical = handler.parse(raw_cfg)
                if raw_cfg and not canonical:
                    issues.append("could not parse tool format")
                issues.extend(get_conversion_issues(raw_cfg, fmt, fmt))

            # de-duplicate while preserving order
            seen = set()
            deduped = []
            for i in issues:
                if i not in seen:
                    seen.add(i)
                    deduped.append(i)

            if deduped:
                total_errors += 1
                print(f"  {c('red', '✗')} {sanitize(name)}: {c('yellow', '; '.join(deduped))}")
            else:
                print(f"  {c('green', '✓')} {sanitize(name)}")
        print()

    if total_errors:
        print(c("red", f"Validation failed: {total_errors}/{total_servers} server entries have issues."))
        return 1

    print(c("green", f"Validation passed: {total_servers} server entries checked."))
    return 0


def cmd_doctor(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["doctor"])
        return 0

    unknown = [a for a in args if a != "--strict"]
    if unknown:
        print(f"Unknown arg(s): {', '.join(unknown)}")
        return 1

    strict = "--strict" in args

    registry = load_registry()
    mcp_tools = get_mcp_tools(registry)

    print("MCP Doctor — diagnosing all configured servers\n")

    failures = []
    seen: dict[str, str] = {}

    for tool_name, tool_cfg in mcp_tools.items():
        if not tool_cfg["path"].exists():
            continue
        servers = get_tool_servers(tool_name)
        if not servers:
            continue
        print(f"{sanitize(tool_name)} ({sanitize(tool_cfg['label'])})")
        for name, server_cfg in servers.items():
            health = check_server_health(name, server_cfg)
            st = server_type(server_cfg)
            summary = server_summary(server_cfg)
            print(f"  {health} {sanitize(name)} ({st}): {summary}")
            seen.setdefault(name, tool_name)

            plain_health = strip_ansi(health).strip()
            if plain_health != "✓":
                failures.append((tool_name, name, plain_health))
        print()

    # Harness-only servers the next sync adopts into the hub — said here
    # because the mark that scopes them lands silently otherwise.
    pending = sorted(n for n in seen if n not in get_hub_servers())
    if pending:
        print(c("dim", f"{len(pending)} server(s) not in the hub — the next "
                      f"`swe mcp sync` adopts them, held off where they are "
                      f"absent: {', '.join(pending[:8])}"
                      f"{'…' if len(pending) > 8 else ''}"))

    if strict and failures:
        print(c("red", f"Doctor strict failed: {len(failures)} unhealthy server(s)."))
        for tool_name, name, reason in failures[:20]:
            print(f"  {c('cyan', sanitize(tool_name))}:{sanitize(name)} -> {c('yellow', reason)}")
        if len(failures) > 20:
            print(f"  ... and {len(failures) - 20} more")
        return 1

    return 0


MCP_HELP = {
    "discover": f"""\
  {c('cyan', 'swe mcp discover')}              List MCP servers in tools not in mcp.json (dry-run)
  {c('cyan', 'swe mcp discover --apply')}      Add discoveries to ~/.swe/mcp.json
  {c('cyan', 'swe mcp discover --json')}       Machine-readable output
  {c('cyan', 'swe mcp discover --all')}        Include servers already in source-of-truth
  {c('cyan', 'swe mcp discover --prune')}      Also remove hub servers no harness configures

  A new pull is adopted scoped: swe.adopted_from records where it came
  from, and it is marked off for every harness not already holding it,
  so a later hub sync does not spread it. A sync's adoption pass keeps
  mcp.json current the same way, without --apply.

{c('bold', 'Examples')}
  swe mcp discover
  swe mcp discover --apply""",

    "list": f"""\
  {c('cyan', 'swe mcp list')}                 Matrix of all MCP servers across all tools
  {c('cyan', 'swe mcp list <tool>')}          Show servers for one tool only
  {c('cyan', 'swe mcp list --json')}          One JSON document, one entry per server name

{c('bold', 'Args')}
  <tool>              Tool name or alias (e.g. cc, cs, oc)

{c('bold', 'JSON')}
  Each server carries name, transport (stdio, http, sse, wrapped, unknown),
  command, args, url, env_keys, header_keys, the harnesses it appears in,
  and conflict (true when those harnesses define it differently). Env and
  header values are never printed, only their names; credentials in a URL
  or argument are hidden.

{c('bold', 'Examples')}
  swe mcp list
  swe mcp list cc
  swe mcp list --json""",

    "status": f"""\
  {c('cyan', 'swe mcp status')}               Matrix with health checks for every server
  {c('cyan', 'swe mcp status <tool>')}        Health check for one tool only
  {c('cyan', 'swe mcp status --json')}        Same fields as list --json, plus health and detail

  --json health is ok, error or unknown; detail says what failed (binary
  not found, missing env: NAME, url unreachable) and is null when healthy.

{c('bold', 'Health indicators')}
  {c('green', '✓')}   Server binary found / URL reachable
  {c('red', '✗')}   Issue detected (binary missing, URL down, env var empty)

{c('bold', 'Args')}
  <tool>              Tool name or alias (e.g. cc, cs, oc)

{c('bold', 'Examples')}
  swe mcp status
  swe mcp status oc""",

    "sync": f"""\
  {c('cyan', 'swe mcp sync <source> <target...>')}   Copy MCP servers source → target(s)
  {c('cyan', 'swe mcp sync <source> --all')}          Copy MCP servers source → all other MCP tools
  {c('cyan', 'swe mcp sync swe <target...>')}         Copy from the hub (~/.swe/mcp.json)
  {c('cyan', 'swe mcp sync swe --all')}               Push the hub out to every MCP tool

{c('bold', 'The hub')}
  ~/.swe/mcp.json is the middleman. Everything flows through it:

    harness configs  --( sync's adoption / discover --apply )-->  mcp.json
    mcp.json         --( swe mcp sync swe ... )                -->  harness configs

  It stores canonical shape, so it converts cleanly to any tool format.
  Names: {c('cyan', 'swe')}, {c('cyan', 'hub')}, {c('cyan', 'mcp.json')}, {c('cyan', '.')}
  ({c('cyan', 'quiver')} still works from before the rename.)
  Source only — a sync already pulls harness-only servers into it,
  so naming it as a target is refused.

{c('bold', 'Adoption')}
  At the end of a run, any server a harness config holds but the hub does
  not is adopted into mcp.json — first holder in sorted harness order is
  the donor when definitions disagree, provenance lands in swe.adopted_from,
  and the server is marked off for every harness not already holding it,
  so a later hub sync never pushes it anywhere it never lived. Enable it
  for a harness deliberately with: swe mcp enable NAME --for=<harness>

{c('bold', 'The gateway')}
  While the gateway is on (swe mcp gateway install), a hub sync writes a
  shared server as the gateway's URL in place of its command. What it
  writes follows the mode (swe mcp gateway mode):

    per_server   one http://127.0.0.1:<port>/mcp/<server> entry per shared server
    single       one entry named warp-gate at http://127.0.0.1:<port>/mcp, in
                 every harness that can hold a URL and is not disconnected
                 (swe mcp gateway disconnect), and no entry per shared server.
                 When warp-gate says it serves each harness its own services
                 (features on /health lists harness), the entry names the
                 harness, /mcp?for=<harness>, and the harness reaches every
                 shared server that is not switched off for it

  In single mode what an earlier sync wrote for a shared server (its
  per-server URL, or the hub's definition unchanged) is removed without
  --force: it is swe's own. A definition the harness changed is a
  conflict like any other: kept, or removed with
  --force. A disconnected harness gets its own copy of each shared
  server. A harness whose config takes local servers only gets no
  warp-gate entry and is told so. --only and --except match the name
  warp-gate too: a run that leaves it out leaves the entry as it is,
  and so does one that leaves out a shared server reached through it.

  Turning single mode on keeps what each harness reaches: in the run
  that puts the entry in place, each shared server the harness held no
  entry for is switched off for it, and the report lists them
  (gateway_kept_off), whatever the run's flags; a full sync still hands
  out servers that are not shared. Back in per_server mode, a harness gets a per-server entry for each
  shared server it is not switched off for. With warp-gate not
  answering, an entry keeps the form it has and a new one is plain, which
  reaches every shared server until a later sync names the harness; the
  off list is the same either way.

  A hub sync also turns each service's reads and writes (warp-gate set
  <id> --reads=allow|ask|off --writes=...) into allow rules for the
  gateway entries a harness holds: Claude Code, Devin and the Cursor
  CLI get permissions.allow rules, Codex approval_mode keys. ask writes
  none.
  swe removes only rules it wrote (~/.swe/data/mcp-permissions.json).
  When it cannot take one of them out (a read-only rule file), the run
  says which rule still lets tools run without a prompt and exits 1.

{c('bold', 'Flags')}
  --only=a,b,...      Copy only servers matching these names or globs
  --except=a,b,...    Skip servers matching these names or globs
  --force             Overwrite existing servers without prompting
  --skip-conflicts    Keep existing target servers on conflict
  --no-interactive    Disable interactive picker (select all)
  --no-adopt          Skip the harness-only-server adoption pass
  --dry-run           Preview changes without writing files
  --assume-gateway=on|off, --assume-mode=single|per_server,
  --assume-shared=a,b, --assume-unshared=a,b
                      With --dry-run, from the hub: preview the sync as if
                      the gateway were on or off, in that mode, or with
                      those servers shared or not. Nothing is written,
                      the hub included. For the change itself:
                      swe mcp gateway install, uninstall, mode, share, unshare
  --gateway-only      From the hub: change only the gateway's own entries,
                      the warp-gate entry and each shared server's
                      /mcp/<name> entry (or swe's unchanged copy of it).
                      Where the warp-gate entry goes, the harness gets back
                      what it reached. Nothing else in a harness file
                      changes: servers it was never given, definitions it
                      changed, and harnesses that take local servers only
                      wait for a full sync. What swe mcp gateway mode,
                      install and uninstall run. With --only=NAME it
                      settles that server's entries alone (what gateway
                      share and unshare run): it keeps the warp-gate
                      entry, and gives a harness that keeps it NAME's own
                      definition where the entry does not reach NAME.
                      With --dry-run it also lists that catch-up apart
                      (catch_up in --json). Takes no --force, --prune,
                      --except or --skip-conflicts.
  --strict            Fail if conversion would be lossy
  --prune             Also delete target servers outside the selection.
                      With --only/--except or a picker deselection the
                      delete stays inside the source's own names: servers
                      it never offered are the target's own and survive.
  --json              Print what moved as one JSON document (implies
                      --no-interactive); names only, never configs

{c('bold', 'Conflict resolution')}
  Interactive mode:
    - server picker starts unchecked
    - servers already present in target(s) start checked
    - pick conflicting servers to overwrite

  Non-interactive mode:
    - all eligible servers are selected
    - conflicts are skipped unless --force is used

  Strict mode:
    - aborts before writing if any selected server loses/changes canonical fields

{c('bold', 'Examples')}
  swe mcp sync oc cursor
  swe mcp sync opencode --all
  swe mcp sync opencode droid
  swe mcp sync opencode myagent     # unverified target → ~/.myagent/mcp.json
  swe mcp sync swe --all --only='*__*'              # hub → everything
  swe mcp sync swe cursor --only=dv__*              # hub → one tool
  swe mcp sync opencode cursor --only=dv__github,dv__linear
  swe mcp sync opencode cursor --only=dv__*            # one category
  swe mcp sync opencode --all --only='*__*'            # every prefixed server
  swe mcp sync opencode --all --except=computer-use,node_repl
  swe mcp sync opencode cursor --force
  swe mcp sync opencode cursor --no-interactive --skip-conflicts
  swe mcp sync opencode cursor --dry-run
  swe mcp sync opencode cursor --strict""",

    "diff": f"""\
  {c('cyan', 'swe mcp diff <tool1> <tool2>')}  Compare MCP configs between two tools

{c('bold', 'Args')}
  <tool1> <tool2>     Tool names or aliases to compare

{c('bold', 'Examples')}
  swe mcp diff claude cursor
  swe mcp diff cc cs""",

    "edit": f"""\
  {c('cyan', 'swe mcp edit <tool> <name>')}    Edit one server config in one tool

  Opens the server config JSON in your editor. Save and exit to apply.
  If you remove the server key from the file, no changes are saved.
  The edited JSON REPLACES the full server config, so copy any unusual
  keys (e.g. codex-specific `startup_timeout_sec = 120`, `cwd`, etc.)
  verbatim or they'll be lost on save.

{c('bold', 'Args')}
  <tool>              Tool name or alias (e.g. oc, cc, cursor, codex)
  <name>              Server name in that tool's config

{c('bold', 'Editor')}
  Uses $EDITOR env var, falls back to vim.
  $EDITOR can be a multi-word command (e.g. `code --wait`) — it is shlex-split.

{c('bold', 'Examples')}
  swe mcp edit opencode dv__github
  EDITOR=code swe mcp edit cursor GitKraken
  swe mcp edit codex node_repl     # preserve startup_timeout_sec verbatim""",

    "validate": f"""\
  {c('cyan', 'swe mcp validate')}             Validate all MCP-capable tools
  {c('cyan', 'swe mcp validate <tool...>')}    Validate one or more tools

  Validation checks:
    - server entry is a JSON object
    - tool-specific parser can parse it
    - same-format roundtrip does not lose canonical fields

{c('bold', 'Examples')}
  swe mcp validate
  swe mcp validate opencode
  swe mcp validate oc cc""",

    "add": f"""\
  {c('cyan', 'swe mcp add <name> -- <command> [args…]')}     Add a stdio server
  {c('cyan', 'swe mcp add <name> --url=<url>')}              Add an http server

  The hub (~/.swe/mcp.json) is always written; --to also writes the
  given harnesses in their own format. --env goes with a command,
  --header with a URL. A ${'{'}NAME{'}'} value stays a reference in the
  hub and resolves when a harness is written — a name with no value in
  the secrets file refuses before anything is written.

{c('bold', 'Flags')}
  --to=a,b            Also write these harnesses
  --env=K=V           Env pair for a command server (repeatable)
  --header=K=V        Header pair for a URL server (repeatable)
  --transport=sse     Legacy SSE instead of streamable http
  --force             Replace an existing server of the same name
  --json              Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp add github -- npx -y @modelcontextprotocol/server-github
  swe mcp add notion --env=NOTION_TOKEN='${'{'}NOTION_TOKEN{'}'}' -- npx -y @notionhq/notion-mcp-server
  swe mcp add remote --url=https://mcp.example.com/sse --transport=sse \\
      --header='Authorization=Bearer ${'{'}MCP_TOKEN{'}'}' --to=claude,codex""",

    "remove": f"""\
  {c('cyan', 'swe mcp remove <name>')}                          Remove a server everywhere
  {c('cyan', 'swe mcp remove <name> --from=<place>[,<place>…]')}   Remove from given places

  With no --from, the server goes from the hub and every harness file
  holding it — the only shape that stays gone, since a copy left in a
  file is adopted straight back into the hub by the next sync. Its
  disabled marks and kept copies go with the hub entry.

  Places are harness names, the hub (~/.swe/mcp.json), or
  {c('cyan', 'all')} (the hub plus every harness whose config names the server).
  Places that don't have the server are reported absent; a file swe
  cannot write is warned about and skipped. Removing nothing exits 1.

{c('bold', 'Flags')}
  --from=a,b          Where to remove from (default: all)
  --json              Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp remove github                 # gone from the hub and every file
  swe mcp remove github --from=swe      # hub only — warns what stays
  swe mcp remove github --from=claude,codex""",

    "disable": f"""\
  {c('cyan', 'swe mcp disable <name> [--for=h1,h2]')}   Switch a server off per harness

  The entry leaves the harness config and the hub keeps a copy, so it
  toggles back on without losing anything. No ``--for`` means every
  harness that defines it. This is swe's own state in mcp.json, not a
  format flag, so it works the same for every harness — and ``sync``
  honours it: a sync cannot silently turn a disabled server back on.

  A bare disable is the master switch: the harnesses it turns off are
  recorded in mcp.json's ``swe.master_off`` so a bare ``enable`` restores
  exactly them — never a harness you had already switched off by hand.
  A ``--for`` disable leaves that restore set.

  A shared server a harness reaches through a warp-gate entry that names
  it (single mode) is switched off on the harness's off list alone,
  which warp-gate reads: the entry stays. The harness's allow rules
  follow what it still reaches, taken out before the list changes and
  added after. If they cannot be written, the server stays on and the
  command names the file.

{c('bold', 'Flags')}
  --for=a,b         Only these harnesses (default: all that define it)
  --json            Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp disable github
  swe mcp disable github --for=cursor""",

    "enable": f"""\
  {c('cyan', 'swe mcp enable <name> [--for=h1,h2]')}    Switch a server back on

  Restores what ``disable`` kept: the harness's own entry when one was
  stored (per-format keys and this harness's variant survive the toggle),
  else the hub's canonical copy. No ``--for`` means every harness the
  server is marked off for.

  When a bare ``disable`` recorded ``swe.master_off`` for the server, a
  bare enable restores exactly that set — a harness you switched off by
  hand before the master-off stays off. ``--for`` enables just the named
  harnesses and takes them out of any recorded restore set.

  A shared server a harness reaches through its warp-gate entry comes
  back by leaving the harness's off list: no entry of its own is
  written. With an entry that names the harness, its allow rules follow,
  in the order that never leaves the server reachable under a grant it
  should not have; if they cannot be written it stays off.

{c('bold', 'Flags')}
  --for=a,b         Only these harnesses
  --json            Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp enable github
  swe mcp enable github --for=cursor,codex""",

    "set": f"""\
  {c('cyan', 'swe mcp set <name> --url=<url>')}            Point a server at a new URL
  {c('cyan', 'swe mcp set <name> -- <command> [args…]')}   Give it a new command
  {c('cyan', 'swe mcp set <name> --env=K=V')}              Add or replace one env pair

  Changes the hub entry (~/.swe/mcp.json) in place, then writes the new
  definition to every harness that already holds the server. A harness
  where the server is off, or was never synced, is left alone. Only the
  fields you name change: other env and header pairs, the shared flag
  and the type label stay. A new URL replaces a command and the other
  way round. A ${{NAME}} with no value in the secrets file refuses before
  anything is written.

{c('bold', 'Flags')}
  --url=<url>         The server's new URL
  --env=K=V           Add or replace an env pair (repeatable)
  --unset-env=K       Drop an env pair (repeatable)
  --header=K=V        Add or replace a header pair (repeatable)
  --unset-header=K    Drop a header pair (repeatable)
  --json              Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp set docs --url=https://mcp.example.com:8108/api/mcp
  swe mcp set github --env=GITHUB_TOKEN='${{GITHUB_TOKEN}}'
  swe mcp set github -- npx -y @modelcontextprotocol/server-github""",
    "rename": f"""\
  {c('cyan', 'swe mcp rename <old> <new>')}           Rename a server everywhere

  Moves the hub entry, the off switches and kept copies recorded for it,
  and the entry in every harness config that holds it. Each harness keeps
  its own definition; only the name changes. A shared server's gateway
  URL follows the new name. Refuses when <new> is already taken in the
  hub or in any harness.

{c('bold', 'Flags')}
  --json              Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp rename design-systems constellations""",
    "set-type": f"""\
  {c('cyan', 'swe mcp set-type <name> <type>')}       Label a hub server
  {c('cyan', 'swe mcp set-type <name> --clear')}      Remove the label

  The label lives on the server's entry in ~/.swe/mcp.json — swe-side
  metadata like ``shared``, never written into a harness config, and
  carried as ``type`` on ``mcp list`` / ``mcp info --json`` rows.
  Expected values: {', '.join(gateway_defaults.EXPECTED_TYPES)} — but any
  word works. The value is trimmed, and an empty one clears too.

  Reserved: the transport words ({', '.join(sorted(gateway_defaults.TRANSPORT_TYPES))})
  are the wire marker ``type`` also carries — a URL server's ``sse`` —
  so they can never be labels, and set-type refuses to overwrite a live
  marker (relabel an SSE server by editing mcp.json).

{c('bold', 'Flags')}
  --clear           Remove the label
  --json            Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp set-type github dev
  swe mcp set-type github --clear""",

    "info": f"""\
  {c('cyan', 'swe mcp info <name>')}           One server's full detail
  {c('cyan', 'swe mcp info <name> --json')}    Machine-readable detail

  Everything swe knows about one server: its scrubbed definition
  (command, args, url, env and header key names — never values), which
  harnesses hold it, where it is switched off, the files that define it
  with each file's last-modified time, missing ${'{'}NAME{'}'} secrets,
  the health check ``mcp status`` runs, and the live gateway's row when
  the server is shared.

{c('bold', 'JSON')}
  Adds to the ``mcp list`` row: ``shared``, ``places`` (place, path,
  state on/off/hub, updated), ``health``, ``health_detail``, ``updated``
  (the newest file mtime) and ``gateway`` (state, pid, uptime_s, starts,
  error, calls, calls_by_tool, call_errors, last_call — null when the
  gateway is not running).

{c('bold', 'Examples')}
  swe mcp info github
  swe mcp info github --json""",

    "tools": f"""\
  {c('cyan', 'swe mcp tools <name>')}          List a server's tools by live handshake
  {c('cyan', 'swe mcp tools <name> --json')}   Machine-readable tool list

  Runs the MCP initialize + tools/list exchange and prints what the
  server offers. A command server is spawned for it and killed after; a
  server at a URL is asked over streamable http with its configured
  headers. The definition the probe runs is the hub's when the hub holds
  one — a shared server's harness entry points at the gateway, not the
  server itself — with ${'{'}NAME{'}'} secrets resolved into the child
  environment or the request headers.

{c('bold', 'Flags')}
  --timeout=N         Seconds to wait for initialize and for tools/list
  --json              Print the result as one JSON document

  A redirect is refused, so the headers never reach another host. A
  server that wants a browser sign-in answers 401 and is reported as
  such, and the older sse transport is not probed.

{c('bold', 'Examples')}
  swe mcp tools github
  swe mcp tools github --json""",

    "secret": f"""\
  {c('cyan', 'swe mcp secret set NAME')}       Store a ${'{'}NAME{'}'} value in ~/.swe/secrets/mcp/.api_keys
  {c('cyan', 'swe mcp secret remove NAME')}    Drop a stored value

  mcp.json keeps ${'{'}NAME{'}'} references; the values live in the secrets
  file, mode 600 and gitignored. Sync refuses to write a harness config
  while a reference has no value.

{c('bold', 'Reading the value')}
  The value comes from stdin — never a flag, which `ps` would show:

    printf %s "$MY_TOKEN" | swe mcp secret set MY_TOKEN

  Piped input is read whole (one trailing newline is dropped); on a
  terminal it asks for one line.

{c('bold', 'Flags')}
  --json              Print the result as one JSON document

{c('bold', 'Examples')}
  swe mcp secret set EXA_API_KEY < ~/.tokens/exa
  printf %s "$TOKEN" | swe mcp secret set EXA_API_KEY
  printf %s "$TOKEN" | swe mcp secret set EXA_API_KEY --json""",

    "doctor": f"""\
  {c('cyan', 'swe mcp doctor')}               Deep diagnostics for all configured servers

  Checks every server across all tools:
    - Binary exists in PATH
    - URL is reachable
    - Required env vars are set

{c('bold', 'Flags')}
  --strict            Return non-zero if any server is unhealthy

{c('bold', 'Examples')}
  swe mcp doctor
  swe mcp doctor --strict""",

    "gateway": f"""\
  {c('cyan', 'swe mcp gateway')}                     Show the gateway and its shared servers
  {c('cyan', 'swe mcp gateway share <server...>')}    Run these hub servers once for every session
  {c('cyan', 'swe mcp gateway unshare <server...>')}  Give each session its own copy again
  {c('cyan', 'swe mcp gateway services')}             Every service behind warp-gate, and which harnesses are connected
  {c('cyan', 'swe mcp gateway tools <id>')}           One service's tools
  {c('cyan', 'swe mcp gateway set <id> [--expose=on_demand|listed] [--reads=allow|ask|off] [--writes=allow|ask|off]')}
                                      How a service's tools are reached, and whether its reads and writes run unasked
  {c('cyan', 'swe mcp gateway add <catalogue id>')}   Add a built-in service: pull its code, build it, turn it on
  {c('cyan', 'swe mcp gateway update <id>')}          Pull a built-in service's code again, rebuild, restart it
  {c('cyan', 'swe mcp gateway login <id> [--no-browser]')}
                                      Sign in to a hosted service in the browser
  {c('cyan', 'swe mcp gateway logout <id>')}          Sign out of it
  {c('cyan', 'swe mcp gateway mode [per_server|single]')}
                                      Print or set what sync writes into a harness
  {c('cyan', 'swe mcp gateway install')}              Run warp-gate under launchd and turn the gateway on
  {c('cyan', 'swe mcp gateway uninstall')}            Stop it and turn the gateway off
  {c('cyan', 'swe mcp gateway connect <harness...>')}
                                      Give these harnesses the one warp-gate entry, and sync them
  {c('cyan', 'swe mcp gateway disconnect <harness...>')}
                                      Take it away from them, and sync them

  Every harness session starts its own copy of each stdio server it is
  configured with. The gateway daemon starts each shared server once and
  serves it at http://127.0.0.1:{gateway_defaults.DEFAULT_PORT}/mcp/<server>; once it is
  running, `swe mcp sync swe ...` writes that URL for shared servers
  instead of the command. Claude Desktop takes local servers only, so it
  keeps the command.

  share takes a stdio server or a hosted service reached at a URL, which
  warp-gate then reaches for every session. It refuses a URL entry marked
  type: sse (warp-gate serves only streamable HTTP), and one with its own
  oauth key until warp-gate runs its sign-in (warp-gate login <server>).

  The daemon is the standalone warp-gate package
  (github.com/starship-terminal/warp-gate), found on PATH; swe does not
  bundle it. swe keeps the manifest side: share/unshare edit "shared",
  and status reads the daemon's /status endpoint. services, tools, set,
  add, update, login, logout, mode, install and uninstall run that
  warp-gate against the hub file and pass on what it prints. With no
  warp-gate on PATH each of them says so and exits 1.

  add takes an id from the catalogue (services lists the ones not added
  yet). warp-gate clones the service's repository into
  ~/.swe/mcp/servers, runs its build, writes the hub entry and turns it
  on; it can take minutes. A clone or build that fails leaves the hub as
  it was and names the log file. update pulls that checkout again,
  rebuilds and restarts the service. Neither changes a harness file: run
  the sync add prints. A server of your own goes in with swe mcp add,
  then swe mcp gateway share.

  login and logout run warp-gate's sign-in and sign-out for a hosted
  service that needs one (auth oauth in services). warp-gate prints each
  step with how it ended, then one state: signed in, not signed in,
  stopped, no sign-in needed, signed out or sign-out incomplete. The
  exit status follows the state: 0, 1, or 130 for stopped. Ctrl-C (or
  SIGTERM to swe) is passed to warp-gate, which stops the run and still
  says how it ended. warp-gate keeps the sign-in in ~/.warp-gate/oauth
  and never prints a token; swe reads none of it. --json prints
  warp-gate's one document at the end (the steps on stderr as they
  happen); --events prints one JSON line per change as it happens
  (start, step, url, state). add signs in too, unless --no-sign-in.

  services adds one row per harness: connected (its config holds the one
  warp-gate entry), supported (false for a config that takes local
  servers only, with the reason in why_not) and off (switched off for
  that harness).

  mode is what sync writes while the gateway is on: per_server, the
  default, is one /mcp/<server> entry per shared server; single is one
  entry named warp-gate at http://127.0.0.1:{gateway_defaults.DEFAULT_PORT}/mcp. Setting it, like
  install and uninstall, changes no harness file: run the sync it prints.

  In single mode a hub sync writes the warp-gate entry into every
  harness that can hold a URL and is not switched off, and takes out the
  /mcp/<server> entries it wrote before, so no tool shows up twice. With
  a warp-gate that serves each harness its own services, the entry names
  the harness (/mcp?for=<harness>) and the harness reaches the shared
  servers not switched off for it (swe mcp enable|disable NAME
  --for=<harness>); the run that puts it in place switches off what the
  harness did not reach before. An older warp-gate gets the plain entry,
  which reaches every service. swe keeps the name
  warp-gate for that entry: a harness's or the hub's own server by that
  name is reported as a conflict and left alone. Back in per_server
  mode the next sync puts the per-server entries back and removes it.

  connect and disconnect are that entry's switch for one harness. In
  single mode they sync the harness too, the entry and the shared
  servers only, without --force: a disconnected harness gets its own
  copy of each shared server in place of the entry, and a definition
  the harness changed stays either way. Both refuse while the hub has
  its own server named warp-gate. In per_server mode, or with the gateway
  off, they change only what the next single-mode sync will do. Claude
  Desktop takes local servers only, so it cannot connect.

  set changes one service's settings through warp-gate set. expose:
  on_demand reaches its tools through search, listed also lists them by
  name on the one warp-gate entry. reads (its read-only tools) and
  writes (its other tools): allow, ask or off. allow lets a harness run
  them without asking once a hub sync writes its allow rules; ask
  prompts; off hides them and refuses the call. Reads default to allow,
  writes to ask. While the gateway is on, a change to reads or writes
  (or to expose, in single mode) leaves the allow rules the last sync
  wrote behind: run the sync set prints, swe mcp sync swe --all
  --gateway-only. The hint covers what this call changed: after a
  warp-gate set of your own, or a sync you skipped, run it yourself.

  share changes how a server runs, never who is given it: in single mode
  a harness connected through the warp-gate entry that holds no entry
  for the server gets it switched off first (kept_off in --json).

  Share only servers that keep no state per session (API clients such as
  GitHub, Linear, Notion or search). A browser or REPL server would hand
  every session the same page; share refuses those without --force.

{c('bold', 'Flags')}
  --force             share, add: go on for a server that looks stateful
  --no-sign-in        add: add a service that needs a sign-in, unsigned
  --no-browser        add, login: print the sign-in address, open no browser
  --events            login, logout: one JSON line per step as it happens
  --expose=<how>      set: on_demand (found through search) or listed
  --reads=<how>       set: allow, ask or off for the service's read-only tools
  --writes=<how>      set: allow, ask or off for its other tools
  --schemas           tools: include each tool's input schema
  --refresh           tools: list the service's tools again first
  --json              print one JSON document

{c('bold', 'Examples')}
  swe mcp gateway share dv__github dv__linear sr__brave
  swe mcp gateway install
  swe mcp sync swe --all --force
  swe mcp gateway status --json
  swe mcp gateway services --json
  swe mcp gateway tools pd__notion
  swe mcp gateway set pd__notion --expose=listed
  swe mcp gateway set dv__github --reads=allow --writes=ask
  swe mcp gateway add so__hn
  swe mcp gateway update so__hn
  swe mcp gateway login pd__wispr
  swe mcp gateway logout pd__wispr --json
  swe mcp gateway mode single
  swe mcp sync swe --all --force --dry-run
  swe mcp gateway disconnect cursor""",
}

def cmd_help(args=None):
    if args:
        cmd_name = {"ls": "list"}.get(args[0], args[0])
        if cmd_name in MCP_HELP:
            print(MCP_HELP[cmd_name])
            return 0
        print(f"Unknown command: {cmd_name}")
        return 1
    print(f"""
  {c('bold', 'swe mcp')} — MCP server manager for AI coding tools

  {c('cyan', 'swe mcp discover')}     Find MCP servers across tool configs
  {c('cyan', 'swe mcp list')}         Matrix view of MCP servers across tools
  {c('cyan', 'swe mcp status')}       List with health checks
  {c('cyan', 'swe mcp sync')}         Copy servers source → target(s)
  {c('cyan', 'swe mcp diff')}         Compare two tools' configs
  {c('cyan', 'swe mcp edit')}         Edit one server config in one tool
  {c('cyan', 'swe mcp validate')}     Validate MCP config shape for one/all tools
  {c('cyan', 'swe mcp add')}          Add a server to the hub (and harnesses)
  {c('cyan', 'swe mcp remove')}       Remove a server from the hub or harnesses
  {c('cyan', 'swe mcp set')}          Change a hub server's URL, command or keys
  {c('cyan', 'swe mcp rename')}       Rename a server everywhere
  {c('cyan', 'swe mcp set-type')}     Label a hub server
  {c('cyan', 'swe mcp secret set')}   Store a ${{NAME}} value in the secrets file
  {c('cyan', 'swe mcp doctor')}       Deep diagnostics
  {c('cyan', 'swe mcp gateway')}      Shared servers, services, warp-gate settings

{c('bold', 'Examples')}
  swe mcp list
  swe mcp sync opencode cursor
  swe mcp status oc

  {c('dim', 'swe mcp <command> help   detailed help for one command')}
""")
    return 0


def _enable_disable_targets(registry, mcp_tools, for_flag, fallback,
                            err=None) -> list[str] | None:
    """Resolve ``--for=a,b`` into harness names, or use ``fallback``.

    Prints and returns None on a bad name or the hub being named — the
    hub cannot be toggled, it is the restore source.
    """
    if for_flag is None:
        return fallback
    targets = []
    for arg in for_flag:
        resolved = resolve_tool_arg(registry, arg)
        if not resolved or is_hub(resolved):
            print(f"Unknown harness: {arg}", file=err or sys.stdout)
            return None
        targets.append(resolved)
    return targets


def _for_flag(args, json_view):
    """Shared ``--for=a,b`` parse for enable/disable: (names, positionals)
    or (None, None) with the refusal already printed."""
    refusal = error_stream(json_view)
    try:
        args = expand_value_flags(args, {"--for"})
    except ValueError as exc:
        print(c("red", str(exc)), file=refusal)
        return None, None
    for_flag: list[str] | None = None
    positional: list[str] = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--for":
            for_flag = [s for s in args[i + 1].split(",") if s]
            i += 2
        elif arg.startswith("--"):
            print(f"Unknown flag: {arg}", file=refusal)
            return None, None
        else:
            positional.append(arg)
            i += 1
    return for_flag, positional


def _shielded_copy(server: dict) -> dict | None:
    """``shield_credentials`` with its notes sent to stderr, keeping
    ``--json``'s stdout a clean document."""
    shielded, notes = shield_credentials(server)
    for note in notes:
        print(c("yellow", f"  {note}"), file=sys.stderr)
    return shielded


def _named_through_gate(target: str, name: str, hub: dict, settings: dict) -> bool:
    """Whether ``target`` reaches hub server ``name`` through a
    ``warp-gate`` entry that names it (warp-gate's G22), so its off list
    alone decides whether it is given ``name``."""
    if not gateway_defaults.runs_on_gateway(hub.get(name), settings, name):
        return False
    held = get_tool_servers(target).get(gateway_defaults.GATE_NAME)
    if not isinstance(held, dict):
        return False
    return gateway_defaults.entry_harness(get_mcp_handler(target).parse(held)) == target


def _switch_through_gate(target: str, name: str, turn_off: bool, change, undo) -> str | None:
    """Turn shared server ``name`` on or off for ``target``, which reaches
    it through a ``warp-gate`` entry naming it (G39). ``change`` writes
    the off list (and takes out an entry of the harness's own for it, on
    the way off); ``undo`` puts it back. The entry is not touched.

    The harness's allow rules (G36) then follow what it reaches, in the
    order that never leaves ``name`` reachable under a grant it should
    not have: rules that go are taken out before ``change``, rules that
    come are written after it. warp-gate does not hold a call back for
    ``ask``; the harness's own prompt, driven by these rules, does.

    A grant that comes because ``name`` is withheld (``call_read_tool``,
    once the one service whose reads are ``ask`` is off) is written only
    after warp-gate has read the new off list (``wait_for_reload``).

    Returns None, or why nothing changed: the rules file cannot be read
    or written, named, and the off list is left as it was (``undo``, when
    the last write fails after it changed).
    """
    fmt = mcp_permissions.format_for(target)
    if fmt is None:
        # No allow rules to follow: the change alone, put back if it fails
        # or is interrupted.
        try:
            change()
        except (OSError, ValueError) as exc:
            try:
                undo()
            except (OSError, ValueError):
                pass  # the reason names what was not done
            return f"the change could not be written: {exc}"
        except BaseException:
            try:
                undo()
            except (OSError, ValueError):
                pass
            raise
        return None
    cfg = get_tool_config(target)
    handler = get_mcp_handler(target)
    path = fmt.path(cfg["path"])
    kinds: dict[str, dict | None] = {}

    def _kinds(sid: str):
        if sid not in kinds:
            kinds[sid] = mcp_permissions.kinds_from_gate(sid)
        return kinds[sid]

    def canon(servers: dict) -> dict:
        held = {n: handler.parse(e) for n, e in servers.items() if isinstance(e, dict)}
        if turn_off:
            held.pop(name, None)
        return held

    failed = (mcp_permissions.Unwritable, OSError, CorruptConfigurationError)
    # One harness's rules and the ledger change under the ledger's lock, as
    # a sync settles them (G36): the two never write over each other. The
    # hub snapshot and off list are read inside the lock so no concurrent
    # toggle lands between reading and settling.
    with mcp_permissions.locked_ledger():
        try:
            ledger = mcp_permissions.read_ledger()
        except CorruptConfigurationError as exc:
            return f"its allow rules cannot be settled: {exc}"
        hub_data = load_json(MCP_SOURCE_FILE) or {}
        settings = gateway_defaults.settings_of(hub_data)
        hub = hub_data.get(MCP_SOURCE_KEY)
        hub = hub if isinstance(hub, dict) else {}
        perm_on = sorted(n for n, cfg in hub.items() if gateway_defaults.is_shared(cfg))
        off_now = set(_off_lists(hub_data).get(target, []))
        off_after = off_now | {name} if turn_off else off_now - {name}

        def wanted(servers: dict, off: set[str]) -> set[str]:
            held = canon(servers)
            plan = mcp_permissions.plan(
                hub_data, settings["enabled"], perm_on, held, _kinds,
                withheld=gate_withheld(held.get(gateway_defaults.GATE_NAME), {target: off}),
                port=settings["port"])
            return fmt.rules(plan)

        def _record(rules: list) -> None:
            ledger[target] = rules
            mcp_permissions.save_ledger(ledger)

        def settle(want: set[str], dry_run: bool):
            servers = get_tool_servers(target)
            change_ = mcp_permissions.reconcile(fmt, path, servers, want,
                                                ledger.get(target, []), dry_run,
                                                record=_record)
            if not dry_run and change_.unwritable is None:
                if change_.changed and fmt.writes_servers():
                    get_tool_saver(target)(servers, cfg["path"])
                if ledger.get(target, []) != change_.ours:
                    if change_.ours:
                        ledger[target] = change_.ours
                    else:
                        ledger.pop(target, None)
                    mcp_permissions.save_ledger(ledger)
            return change_

        def why(change_) -> str:
            # The file, always: a write that failed says only its errno.
            where, note = str(change_.unwritable or path), change_.note
            said = note if note and where in note else (f"{where}: {note}" if note else where)
            return f"its allow rules cannot be written: {said}"

        servers = get_tool_servers(target)
        want_after = wanted(servers, off_after)
        preview = settle(want_after, dry_run=True)
        if preview.unwritable:
            return why(preview)
        if ((preview.added or preview.removed) and not fmt.writes_servers()
                and not mcp_permissions.writable(path)):
            return f"its allow rules cannot be written: {path} is read-only"
        # What a failure puts back, byte for byte: the rules file, the
        # harness file (Codex keeps its approvals there) and the ledger.
        # Worked out again instead, the rules could gain a grant this
        # toggle was never confirmed for.
        before = {f: (f.read_bytes() if f.exists() else None)
                  for f in {Path(path), Path(cfg["path"])}}
        ledger_before = {h: list(r) for h, r in ledger.items()}
        problem = None
        changing = False
        touched = False

        def _rollback() -> None:
            if changing:
                try:
                    undo()
                except (OSError, ValueError):
                    pass  # the files below are put back all the same
            # Best effort, each on its own: what cannot be put back is what
            # the problem names.
            for f, data in before.items():
                try:
                    if data is None:
                        f.unlink(missing_ok=True)
                    elif not f.exists() or f.read_bytes() != data:
                        atomic_write_text(f, data.decode("utf-8"))
                except (OSError, UnicodeDecodeError):
                    pass
            try:
                mcp_permissions.save_ledger(ledger_before)
            except OSError:
                pass

        try:
            touched = True
            try:
                # 1. The grants that go, while the service is still as it was.
                first = settle(want_after & set(fmt.held(path, servers)), dry_run=False)
                if first.unwritable:
                    problem = why(first)
            except failed as exc:
                problem = f"its allow rules cannot be written: {path}: {exc}"
            if problem is None:
                # 2. The off list, and on the way off, whatever entry of its own
                # the harness held for the server.
                changing = True
                try:
                    change()
                except (OSError, ValueError) as exc:
                    problem = f"the change could not be written: {exc}"
            if problem is None:
                # 3. The grants that come, now that the service is as it will be.
                try:
                    servers_now = get_tool_servers(target)
                    want_last = wanted(servers_now, off_after)
                    held_now = set(fmt.held(path, servers_now))
                    if settings["enabled"] and want_last - held_now:
                        # Withholding a service can widen what the others
                        # allow. Such a rule waits until warp-gate is known to
                        # withhold it (``gate_confirms``): only one that
                        # filters by harness does (one rolled back to before
                        # its G22 ignores the name and the list), at the port
                        # the entry goes to, once it serves from the new list.
                        # A rule right whatever it serves needs none of that.
                        held_c = canon(servers_now)
                        safe = safe_rules(fmt, hub_data, settings["enabled"], perm_on, held_c,
                                          _kinds, port=settings["port"])
                        if want_last - held_now - safe:
                            port = settings["port"]
                            token = (gateway_defaults.read_token()
                                     if gateway_defaults.token_on(hub_data) else None)
                            if not gate_confirms(
                                    held_c.get(gateway_defaults.GATE_NAME), port,
                                    gateway_defaults.filters_by_harness(
                                        gateway_defaults.health_features(port)),
                                    lambda: gateway_defaults.wait_for_reload(port, token)):
                                # Nothing wider until a sync confirms it.
                                want_last = want_last & (held_now | safe)
                    last = settle(want_last, dry_run=False)
                    if last.unwritable:
                        problem = why(last)
                except failed as exc:
                    problem = f"its allow rules cannot be written: {path}: {exc}"
        except BaseException:
            if touched:
                _rollback()
            raise
        if problem is None:
            return None
        _rollback()
        return problem


def cmd_disable(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["disable"])
        return 0
    args, json_view = take_json_flag(list(args))
    refusal = error_stream(json_view)
    for_flag, positional = _for_flag(args, json_view)
    if positional is None:
        return 1
    if not positional:
        print(f"Usage: {c('cyan', 'swe mcp disable NAME [--for=h1,h2]')}", file=refusal)
        return 1
    name = positional[0]
    if name == gateway_defaults.GATE_NAME:
        # Its switch is connect and disconnect, which also put a harness's
        # shared servers back. A plain toggle would stash the entry in
        # the hub as a server.
        print(RESERVED_GATE_NAME, file=refusal)
        return 1

    registry = load_registry()
    mcp_tools = get_mcp_tools(registry)
    hub_now = get_hub_servers()
    gate_settings = gateway_defaults.settings_of(load_json(MCP_SOURCE_FILE))
    off_now = disabled_map()
    # A harness whose warp-gate entry names it is given a shared server
    # unless it is on its off list (G39): the master switch reaches it too.
    holding_names = [t for t in _display_tools(mcp_tools)
                     if not is_hub(t) and (name in get_tool_servers(t) or (
                         name not in off_now.get(t, [])
                         and _named_through_gate(t, name, hub_now, gate_settings)))]
    targets = _enable_disable_targets(registry, mcp_tools, for_flag,
                                      holding_names, err=refusal)
    if targets is None:
        return 1
    if not targets:
        print(f"{name} is not defined in any harness.", file=refusal)
        return 1

    if for_flag is not None:
        # An explicit --for off leaves the restore set up front: the user
        # asked for these harnesses off, so a later master-on must not
        # resurrect them — even where nothing was left to remove.
        _drop_master_off(name, targets)

    # First the backups, then any deletion: a disabled server must always
    # be recoverable, so nothing leaves a file until the hub and the
    # per-harness raw copies are proven storable.
    holding: dict[str, dict] = {}
    shielded_raws: dict[str, dict | None] = {}
    gateway_port = gate_settings["port"]
    # Reached through a warp-gate entry naming the harness: its off list
    # is the switch, and its allow rules follow (G39).
    gate_targets: list[str] = []
    # Harnesses whose own entry for the server cannot be taken out (no
    # copy can be kept, no way to write the file): reached through their
    # warp-gate entry too, they are not switched off at all, since the
    # off list alone would leave the entry of their own working.
    refused: list[str] = []

    def refuse(target: str) -> None:
        if target in gate_targets:
            gate_targets.remove(target)
            refused.append(target)

    for target in targets:
        servers = get_tool_servers(target)
        if _named_through_gate(target, name, hub_now, gate_settings):
            if name in off_now.get(target, []) and name not in servers:
                if not json_view:
                    print(f"  {target}: {name} is off already — skipped")
                continue
            gate_targets.append(target)
        if name not in servers:
            if target not in gate_targets and not json_view:
                print(f"  {target}: {name} is not defined — skipped")
            continue
        saver = get_tool_saver(target)
        if saver is None:
            if not json_view:
                print(f"  {target}: cannot write {target}'s config — skipped")
            refuse(target)
            continue
        raw = dict(servers[name])
        held_url = get_mcp_handler(target).parse(raw).get("url")
        if name not in get_hub_servers() and gateway_defaults.is_gateway_entry(
                name, get_mcp_handler(target).parse(raw)):
            # A /mcp/<name> URL left behind: no hub server to keep it as,
            # and its copy may carry the gateway's access token.
            print(f"  {target}: {name} is a gateway entry with no hub server behind it "
                  f"— remove it with: swe mcp remove {name} --from={target}", file=refusal)
            refuse(target)
            continue
        if name in get_hub_servers() and held_url == gateway_defaults.url_for(
                name, gateway_port):
            # swe's own /mcp/<name> entry at the gateway's URL: no copy is
            # kept (it may carry the gateway's access token, which stays
            # in harness files). Enable syncs it from the hub again, with
            # the token current then. An entry at another port is not
            # known to be swe's, so it keeps its copy like any other.
            holding[target] = servers
            shielded_raws[target] = None
            continue
        shielded_raw = _shielded_copy(raw)
        if shielded_raw is None:
            print(f"  {target}: {name} holds a credential the secrets file "
                  f"cannot store — left alone", file=refusal)
            refuse(target)
            continue
        holding[target] = servers
        shielded_raws[target] = shielded_raw

    if not holding and not gate_targets:
        print(f"{name} cannot be switched off anywhere.", file=refusal)
        if json_view and refused:
            emit(ToggleReply(name, disabled_in=[], failed_in=refused).to_json())
        return 1

    if name not in get_hub_servers():
        # A canonical hub copy keeps the server listed and is the restore
        # for harnesses toggled off before raw copies existed. Saved before
        # the first deletion: a write that fails loses nothing yet.
        first = next(iter(holding))
        canonical = get_mcp_handler(first).parse(holding[first][name])
        shielded = _shielded_copy(canonical)
        if shielded is None:
            print(f"The hub cannot keep a copy of {name} — left alone.",
                  file=refusal)
            return 1
        hub = get_hub_servers()
        hub[name] = shielded
        save_hub_servers(hub)
        # The stash is an adoption too: scoped to the harnesses the server
        # was found in, or a later hub sync would spread it to ones it
        # never lived in.
        state = _swe_state()
        _record_adopted(state, name, first, set(holding_names), mcp_tools)
        _save_swe_state(state)

    taken: dict[str, dict] = {}
    # Each target's mark and kept copy as they were: a switch that fails
    # puts back exactly these, never less (a mark it did not make stays).
    marks_before = {t: _mark_of(t, name) for t in targets}

    def switch_off(target: str) -> None:
        # The mark and the kept copy first: if the harness file cannot be
        # written after, the copy is safe and the mark goes back.
        _mark_disabled(target, name, shielded_raws.get(target))
        if target in holding:
            # Read again: the allow rules step before this one may have
            # rewritten the file (Codex keeps its approvals in it).
            servers = get_tool_servers(target)
            entry = servers.pop(name)
            get_tool_saver(target)(servers, get_tool_config(target)["path"])
            taken[target] = entry  # only once the file no longer holds it

    def switch_back(target: str) -> None:
        _put_mark(target, name, *marks_before[target])
        if target in taken:
            servers = get_tool_servers(target)
            servers[name] = taken.pop(target)
            get_tool_saver(target)(servers, get_tool_config(target)["path"])

    turned_off: list[str] = []
    failed: list[str] = list(refused)
    for target in targets:
        if target in gate_targets:
            why = _switch_through_gate(target, name, True, lambda t=target: switch_off(t),
                                       lambda t=target: switch_back(t))
            if why is not None:
                failed.append(target)
                print(f"  {target}: {name} stays on: {why}", file=refusal)
                continue
        elif target in holding:
            try:
                switch_off(target)
            except (OSError, ValueError) as exc:
                try:
                    switch_back(target)
                except (OSError, ValueError):
                    pass  # the line below names what was not done
                failed.append(target)
                print(f"  {target}: {name} stays on: the change could not be written: {exc}",
                      file=refusal)
                continue
        else:
            continue
        turned_off.append(target)
    if turned_off and for_flag is None:
        # A bare disable is the master switch: record the harnesses it
        # switched off so a bare enable restores exactly them — never
        # a harness the user had already turned off by hand.
        _record_master_off(name, turned_off)
    if not json_view:
        for target in turned_off:
            print(f"{c('green', '✓')} {name} off for {c('cyan', target)}")
    if json_view:
        emit(ToggleReply(name, disabled_in=turned_off, failed_in=failed).to_json())
    return 0 if turned_off else 1


def cmd_enable(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["enable"])
        return 0
    args, json_view = take_json_flag(list(args))
    refusal = error_stream(json_view)
    for_flag, positional = _for_flag(args, json_view)
    if positional is None:
        return 1
    if not positional:
        print(f"Usage: {c('cyan', 'swe mcp enable NAME [--for=h1,h2]')}", file=refusal)
        return 1
    name = positional[0]
    if name == gateway_defaults.GATE_NAME:
        # Its switch is connect and disconnect, which also put a harness's
        # shared servers back. A plain toggle would stash the entry in
        # the hub as a server.
        print(RESERVED_GATE_NAME, file=refusal)
        return 1

    registry = load_registry()
    mcp_tools = get_mcp_tools(registry)
    recorded = master_off_map().get(name)
    fallback = [t for t, names in disabled_map().items() if name in names]
    if for_flag is None and recorded:
        # A master-on restores exactly what the master-off disabled; a
        # harness turned off by hand before it is not resurrected.
        fallback = recorded
    targets = _enable_disable_targets(registry, mcp_tools, for_flag,
                                      fallback, err=refusal)
    if targets is None:
        return 1
    if not targets:
        print(f"{name} is not disabled anywhere.", file=refusal)
        return 1

    hub = get_hub_servers()
    defs_ = disabled_defs()
    secrets = load_secrets()
    gate_settings = gateway_defaults.settings_of(load_json(MCP_SOURCE_FILE))
    if name not in hub and not any(name in (defs_.get(t) or {}) for t in targets):
        for target in targets:
            _mark_enabled(target, name)
        # The marks went with nothing left to restore: the restore set is
        # spent too, or a later bare enable would chase a ghost.
        if for_flag is None:
            _drop_master_off(name)
        else:
            _drop_master_off(name, targets)
        print(f"The hub has no copy of {name} to restore — "
              f"cleared the disabled mark. Re-add it with `swe mcp add`.",
              file=refusal)
        return 1

    def restore(target: str, was_off: bool, kept_copy: dict | None) -> str | None:
        """Put the server back for one harness; None, or why it did not.

        Each path manages its own mark: a restore that cannot land leaves
        the mark (and the kept copy) in place for a later enable.
        """
        servers = get_tool_servers(target)
        if name in servers:
            # Re-added while marked off; the mark just clears. Through an
            # entry that names the harness the server is reached again
            # too, so its allow rules follow, in order.
            if _named_through_gate(target, name, hub, gate_settings):
                return _switch_through_gate(target, name, False,
                                            lambda: _mark_enabled(target, name),
                                            lambda: _put_mark(target, name, was_off, kept_copy))
            _mark_enabled(target, name)
            return None
        held_gate = servers.get(gateway_defaults.GATE_NAME)
        held_gate = get_mcp_handler(target).parse(held_gate) if isinstance(held_gate, dict) else None
        if (gateway_defaults.runs_on_gateway(hub.get(name), gate_settings, name)
                and gateway_defaults.is_single_entry(held_gate)
                and (gateway_defaults.entry_harness(held_gate) == target
                     or name not in gate_withheld(held_gate, disabled_map()))):
            # Reached through the warp-gate entry this harness holds: an
            # entry of its own beside it would show its tools twice, so
            # the mark and any kept copy just go. An entry that names the
            # harness serves it nothing on its off list (warp-gate's G22),
            # so its allow rules follow, in order; a plain one (or one
            # naming another harness that does not withhold it) reaches
            # the server already.
            if gateway_defaults.entry_harness(held_gate) == target:
                # A copy kept from before the harness connected goes with
                # the mark, and comes back with it if the rules fail.
                return _switch_through_gate(target, name, False,
                                            lambda: _mark_enabled(target, name),
                                            lambda: _put_mark(target, name, was_off, kept_copy))
            _mark_enabled(target, name)
            return None
        raw = (defs_.get(target) or {}).get(name)
        if (raw is not None and isinstance(raw, dict) and gate_settings["enabled"]
                and gateway_defaults.runs_on_gateway(hub.get(name), gate_settings, name)
                and get_mcp_handler(target).parse(raw).get("url")
                == gateway_defaults.url_for(name, gate_settings["port"])):
            # A copy of swe's own /mcp/<name> entry kept before G33, with
            # no Authorization header. The sync below writes it as the
            # gateway asks for it now. One at another port is restored as
            # kept: it is not known to be swe's.
            raw = None
        if raw is not None:
            # The harness's own copy, kept verbatim: per-format keys and
            # this harness's variant survive the toggle.
            restored = resolve_secrets(raw, secrets)
            missing = unresolved_names(restored, secrets)
            if missing:
                return (f"no value for {', '.join(missing)} — set it with: "
                        f"swe mcp secret set {missing[0]}")
            saver = get_tool_saver(target)
            if saver is None:
                return f"cannot write {target}'s config"
            cfg_path = get_tool_config(target)["path"]

            def write_restored() -> None:
                _mark_enabled(target, name)
                current = get_tool_servers(target)
                current[name] = restored
                saver(current, cfg_path)
                if name not in get_tool_servers(target):
                    raise OSError("the entry did not reach the config")

            def undo_restored() -> None:
                try:
                    current = get_tool_servers(target)
                    if name in current:
                        current.pop(name, None)
                        saver(current, cfg_path)
                finally:
                    _put_mark(target, name, was_off, kept_copy)

            return _switch_through_gate(target, name, False, write_restored, undo_restored)
        if name not in hub:
            return "no copy to restore it from"
        # Sync skips disabled names, so the mark lifts first and goes back
        # on any failure.
        _mark_enabled(target, name)
        # --json's stdout is one document: the inner sync reports to stderr.
        with redirect_stdout(sys.stderr if json_view else sys.stdout):
            code = _sync([HUB_LABEL, target, f"--only={name}",
                          "--no-interactive", "--force"], None)
        if code != 0 or name not in get_tool_servers(target):
            _put_mark(target, name, was_off, kept_copy)
            return "restore sync failed"
        return None

    turned_on: list[str] = []
    failed: list[str] = []
    for target in targets:
        was_off, kept_copy = _mark_of(target, name)
        try:
            why = restore(target, was_off, kept_copy)
        except Exception as exc:
            # The mark (and any kept copy) may have changed mid-restore; put
            # both back.
            _put_mark(target, name, was_off, kept_copy)
            why = str(exc)
        if why is None:
            turned_on.append(target)
        else:
            failed.append(target)
            # On stderr under --json: failed_in names the harness, this
            # names the file to repair.
            print(f"  {target}: {name} stays off — {why}", file=refusal)
    # Restored harnesses leave the restore set: a bare enable spends its
    # recorded set, a --for enable takes the named harnesses out of any
    # set still standing. A failed restore keeps its entry, so a retry
    # still targets exactly it rather than every marked harness.
    _drop_master_off(name, turned_on)
    if json_view:
        emit(ToggleReply(name, enabled_in=turned_on, failed_in=failed).to_json())
    return 0 if turned_on else 1


def cmd_set_type(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["set-type"])
        return 0
    args, json_view = take_json_flag(list(args))
    refusal = error_stream(json_view)
    clear = "--clear" in args
    positional: list[str] = []
    for arg in args:
        if arg == "--clear":
            continue
        if arg.startswith("--"):
            print(f"Unknown flag: {arg}", file=refusal)
            return 1
        positional.append(arg)
    if len(positional) != (1 if clear else 2):
        print(f"Usage: {c('cyan', 'swe mcp set-type NAME TYPE')}  |  "
              f"{c('cyan', 'swe mcp set-type NAME --clear')}", file=refusal)
        return 1
    name = positional[0]
    # An empty or all-space value cannot label anything: it clears.
    label = None if clear else (positional[1].strip() or None)

    servers = get_hub_servers()
    entry = servers.get(name)
    if not isinstance(entry, dict):
        print(f"{name} is not in the hub — the label lives on its entry in "
              f"{MCP_SOURCE_FILE} (`swe mcp discover --apply` pulls one in).",
              file=refusal)
        return 1

    marked = gateway_defaults.is_transport_marked(entry)

    if label is not None:
        if label.lower() in gateway_defaults.TRANSPORT_TYPES:
            print(f"'{label}' is a transport marker, not a label — it "
                  f"would change how harnesses connect. Reserved: "
                  f"{', '.join(sorted(gateway_defaults.TRANSPORT_TYPES))}.",
                  file=refusal)
            return 1
        if marked:
            print(f"{name}'s type is the sse transport marker — "
                  "overwriting it would change how the server connects. "
                  f"Edit {MCP_SOURCE_FILE} by hand to relabel it anyway.",
                  file=refusal)
            return 1
        entry[gateway_defaults.TYPE_KEY] = label
        save_hub_servers(servers)
        if json_view:
            return emit(SetTypeReply(name, label).to_json())
        print(f"{name}: type {label}")
        return 0

    if marked:
        # The marker is not a label, and dropping it would downgrade the
        # server to plain http on the next sync — left alone either way.
        if json_view:
            return emit(SetTypeReply(name).to_json())
        print(f"{name}: type is the sse transport marker, not a label — "
              "left alone.")
        return 0
    changed = gateway_defaults.TYPE_KEY in entry
    entry.pop(gateway_defaults.TYPE_KEY, None)
    if changed:
        save_hub_servers(servers)
    if json_view:
        return emit(SetTypeReply(name).to_json())
    print(f"{name}: type cleared" if changed else f"{name}: no type label set")
    return 0


def cmd_set(args):
    from swe.mcp.edit_commands import cmd_set as run
    return run(args)


def cmd_rename(args):
    from swe.mcp.edit_commands import cmd_rename as run
    return run(args)


def cmd_gateway(args):
    from swe.mcp.gateway_commands import cmd_gateway as run

    return run(args)


def cmd_mcp_discover(args):
    from swe.mcp.discover_commands import cmd_discover

    return cmd_discover(args)


# -- info / tools -----------------------------------------------------


def _server_lookup(name: str) -> tuple[dict, dict] | None:
    """``(row, raw)`` for one server across every harness and the hub.

    The hub is always read so a server switched off everywhere still
    resolves — disabling leaves its copy there.
    """
    registry = load_registry()
    tool_data = {t: get_tool_servers(t)
                 for t in _display_tools(get_mcp_tools(registry))}
    for row, raw in server_inventory(tool_data, include_hub=True):
        if row["name"] == name:
            return row, raw
    return None


def _places_for(name: str) -> list[PlaceRow]:
    """Every file that does or did define ``name``, with its mtime.

    Harnesses that never held the server stay out — "missing from" is the
    matrix's job, not a file relationship. ``off`` is swe's disable mark.
    """
    disabled = disabled_map()
    hub = get_hub_servers()
    registry = load_registry()
    places = []
    for tool in sorted(_display_tools(get_mcp_tools(registry))):
        servers = get_tool_servers(tool)
        if name in servers:
            state = "on"
        elif name in (disabled.get(tool) or []):
            state = "off"
        else:
            continue
        cfg = get_tool_config(tool) or {}
        path = cfg.get("path")
        places.append(PlaceRow(tool, str(path) if path else "", state,
                               _mtime_iso(path)))
    if name in hub:
        places.append(PlaceRow(HUB_LABEL, str(MCP_SOURCE_FILE), "hub",
                               _mtime_iso(MCP_SOURCE_FILE)))
    return places


def _mtime_iso(path) -> str | None:
    try:
        mtime = Path(os.path.expanduser(str(path))).stat().st_mtime
    except (OSError, TypeError, ValueError):
        return None
    return datetime.fromtimestamp(mtime).isoformat(timespec="seconds")


def _gateway_row(name: str) -> dict | None:
    """The live gateway's ``/status`` row for ``name``, when reachable."""
    try:
        from swe.mcp.gateway_commands import gateway_status
        status = gateway_status()
    except Exception:
        return None
    if not status.get("reachable"):
        return None
    for row in status.get("servers") or []:
        if isinstance(row, dict) and row.get("name") == name:
            return row
    return None


def _canonical_for_probe(name: str, raw: dict,
                         row: dict) -> tuple[str, dict] | None:
    """The definition a probe should run: hub first, first harness else.

    A shared server's harness entry points at the gateway URL, so probing
    it would test the gateway, not the server — the hub keeps the real
    command. Secrets resolve into the copy the child process sees.
    """
    hub = get_hub_servers()
    secrets = load_secrets()
    if name in hub:
        canonical = normalize_server(resolve_secrets(hub[name], secrets))
        return "swe", canonical
    for tool in row.get("harnesses") or []:
        handler = get_mcp_handler(tool)
        raw_entry = (get_tool_servers(tool) or {}).get(name)
        if isinstance(raw_entry, dict):
            canonical = normalize_server(
                resolve_secrets(handler.parse(raw_entry), secrets))
            return tool, canonical
    handler = get_mcp_handler("swe")
    return None, normalize_server(resolve_secrets(handler.parse(raw), secrets))


def cmd_info(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["info"])
        return 0
    args, json_view = take_json_flag(list(args))
    refusal = error_stream(json_view)
    positional = [a for a in args if not a.startswith("-")]
    if not positional:
        print(f"Usage: {c('cyan', 'swe mcp info NAME')}", file=refusal)
        return 1
    name = positional[0]
    found = _server_lookup(name)
    if found is None:
        print(f"Unknown server: {name}", file=refusal)
        print("Run `swe mcp list` for the names swe knows.", file=refusal)
        return 1
    row, raw = found

    hub = get_hub_servers()
    places = _places_for(name)
    health, health_detail = probe_server_health(name, raw)
    shared = gateway_defaults.is_shared(hub.get(name))
    updated = max((p.updated for p in places if p.updated), default=None)
    reply = InfoReply(
        name=name,
        transport=row["transport"],
        command=row["command"],
        args=row["args"],
        url=row["url"],
        env_keys=row["env_keys"],
        header_keys=row["header_keys"],
        secrets_missing=row["secrets_missing"],
        in_hub=row["in_hub"],
        shared=shared,
        harnesses=row["harnesses"],
        conflict=row["conflict"],
        variants=row["variants"],
        disabled_in=row["disabled_in"],
        places=places,
        health=health,
        health_detail=health_detail,
        updated=updated,
        type=gateway_defaults.label_of(hub.get(name)),
        adopted_from=adopted_map().get(name),
        gateway=_gateway_row(name),
    )
    if json_view:
        return emit(reply.to_json())

    print(f"{c('bold', name)}  {row['transport']}  {_health_badge(health)}")
    if row["command"]:
        args_str = " ".join(row["args"])
        print(f"  command   {row['command']}" + (f" {args_str}" if args_str else ""))
    if row["url"]:
        print(f"  url       {row['url']}")
    if row["env_keys"]:
        print(f"  env       {', '.join(row['env_keys'])}")
    if row["header_keys"]:
        print(f"  headers   {', '.join(row['header_keys'])}")
    if row["harnesses"]:
        print(f"In          {', '.join(row['harnesses'])}")
    if row["disabled_in"]:
        print(f"Off in      {', '.join(row['disabled_in'])}")
    hub_line = "yes" if row["in_hub"] else "no"
    if shared:
        hub_line += " · shared through the gateway"
    print(f"Hub         {hub_line}")
    if reply.adopted_from:
        print(f"Adopted     from {reply.adopted_from}")
    if reply.type:
        print(f"Type        {reply.type}")
    if row["conflict"]:
        print("Variants    " + " | ".join("+".join(v) for v in row["variants"]))
    if row["secrets_missing"]:
        print(f"Missing     {', '.join(row['secrets_missing'])} in secrets")
    if health_detail:
        print(f"Health      {health_detail}")
    for place in places:
        stamp = f"  {place.updated}" if place.updated else ""
        print(f"  {place.place:<10}  {place.state:<4} {place.path}{stamp}")
    gw = reply.gateway
    if gw:
        bits = [gw.get("state") or "?"]
        if gw.get("pid"):
            bits.append(f"pid {gw['pid']}")
        if gw.get("uptime_s") is not None:
            bits.append(f"up {gw['uptime_s']}s")
        if gw.get("starts") is not None:
            bits.append(f"starts {gw['starts']}")
        if gw.get("calls"):
            bits.append(f"{gw['calls']} calls" +
                        (f" ({gw['call_errors']} errors)" if gw.get("call_errors") else ""))
        if gw.get("last_call"):
            bits.append(f"last {gw['last_call']}")
        if gw.get("error"):
            bits.append(f"error: {gw['error']}")
        print(f"Gateway     {' · '.join(bits)}")
    return 0


def _health_badge(health: str) -> str:
    if health == "ok":
        return c("green", "✓")
    if health == "error":
        return c("red", "✗")
    return c("yellow", "?")


def cmd_tools(args):
    if args and args[0] in ("-h", "--help", "help"):
        print(MCP_HELP["tools"])
        return 0
    args, json_view = take_json_flag(list(args))
    refusal = error_stream(json_view)
    timeout = None
    positional = []
    for a in args:
        if a.startswith("--timeout="):
            try:
                timeout = float(a.split("=", 1)[1])
            except ValueError:
                print(f"Bad --timeout: {a}", file=refusal)
                return 1
        elif not a.startswith("-"):
            positional.append(a)
    if not positional:
        print(f"Usage: {c('cyan', 'swe mcp tools NAME')}", file=refusal)
        return 1
    name = positional[0]
    found = _server_lookup(name)
    if found is None:
        print(f"Unknown server: {name}", file=refusal)
        return 1
    row, raw = found
    _source, canonical = _canonical_for_probe(name, raw, row)
    st = server_type(canonical)

    def fail(msg: str) -> int:
        if json_view:
            emit(ToolsReply(name, st, error=msg).to_json())
        else:
            print(f"{name}: {msg}", file=refusal)
        return 1

    if st == "http" and str(canonical.get("type") or "").lower() == "sse":
        return fail("the tools probe speaks stdio and streamable http; "
                    "this server uses the older sse transport")
    if st not in ("stdio", "http"):
        return fail(f"the tools probe speaks stdio and http; this server is {st}")
    from swe.mcp.probe import ProbeError, inspect_http, inspect_stdio
    try:
        if st == "http":
            result = inspect_http(str(canonical.get("url") or ""),
                                  canonical.get("headers") or {},
                                  timeout_s=timeout)
        else:
            result = inspect_stdio(str(canonical.get("command") or ""),
                                   canonical.get("args") or [],
                                   canonical.get("env") or {},
                                   timeout_s=timeout)
    except ProbeError as exc:
        # Server stderr lands in the message; a child that logs a token
        # must not hand it back through our output.
        return fail(redact_secrets(sanitize(str(exc)), load_secrets()))
    reply = ToolsReply(name, st,
                       tools=result["tools"],
                       server=result["server"],
                       protocol_version=result["protocol_version"])
    if json_view:
        return emit(reply.to_json())

    server = result["server"] or {}
    via = f" ({server.get('name', '')} {server.get('version', '')})".rstrip()
    print(f"{c('bold', name)}{via} — {len(result['tools'])} tool(s)")
    for tool in result["tools"]:
        desc = f"  {tool['description']}" if tool["description"] else ""
        print(f"  {c('cyan', tool['name'])}{desc}")
    return 0


COMMANDS = {
    "discover": cmd_mcp_discover,
    "list": cmd_list,
    "ls": cmd_list,
    "status": cmd_status,
    "sync": cmd_sync,
    "diff": cmd_diff,
    "edit": cmd_edit,
    "validate": cmd_validate,
    "add": cmd_add,
    "remove": cmd_remove,
    "enable": cmd_enable,
    "disable": cmd_disable,
    "set": cmd_set,
    "rename": cmd_rename,
    "set-type": cmd_set_type,
    "info": cmd_info,
    "tools": cmd_tools,
    "secret": cmd_secret,
    "doctor": cmd_doctor,
    "gateway": cmd_gateway,
    "help": cmd_help,
}


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        return cmd_help()
    cmd = args[0]
    if cmd == "help":
        return cmd_help(args[1:])
    if cmd not in COMMANDS:
        print(f"Unknown command: {cmd}")
        print(f"Available: {', '.join(COMMANDS.keys())}")
        return 1
    try:
        return COMMANDS[cmd](args[1:])
    except ConfigurationError as exc:
        # Under --json stdout is one document, so the error goes to stderr.
        print(c("red", str(exc)), file=error_stream("--json" in args))
        return 1


if __name__ == "__main__":
    sys.exit(main())

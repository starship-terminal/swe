"""``swe mcp gateway``: the shared-server flags, the daemon's status and
the commands that drive the ``warp-gate`` binary.

The daemon itself is the standalone ``warp-gate`` package
(``starship-terminal/warp-gate``): it runs each ``"shared": true`` stdio
server once, or holds the one session to a shared hosted service reached
at a URL, and serves it as streamable HTTP on 127.0.0.1, at
``/mcp/<name>`` and through one endpoint at ``/mcp``, installed as a
LaunchAgent by ``warp-gate install``. swe keeps the manifest side:
``share``/``unshare`` edit ``"shared"`` in mcp.json, ``swe mcp sync``
writes the gateway URLs, and ``status`` reads the daemon's ``/status``
endpoint.

``services``, ``tools``, ``set``, ``add``, ``update``, ``login``,
``logout``, ``mode``, ``install`` and ``uninstall`` run the ``warp-gate``
found on PATH against swe's hub file and pass on what it prints. swe ports none of warp-gate's logic and does not bundle
it: with no binary on PATH each of them says so and exits 1. ``services
--json`` adds one verdict of swe's own (``judge_service``): an entry
``share`` refuses is not gateable.
"""

from __future__ import annotations

import collections
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

from swe.configuration import CorruptConfigurationError
from swe.console import c, cpad
from swe.flags import expand_value_flags
from swe.json_output import SCHEMA, emit, error_stream, take_json_flag
from swe.mcp import gateway as gw
from swe.remote import launchd

# warp-gate's LaunchAgent (``warp-gate install``); ``installed``/``pid``
# in status describe it.
WARP_GATE_LABEL = "com.starship-terminal.warp-gate"
# The labels swe's retired gateway and Quiver.app installed under. A
# machine can still carry one, so status counts it as installed rather
# than calling its still-answering daemon absent.
LEGACY_LABELS = ("com.cwenlong.swe.mcp-gateway", "com.cwenlong.quiver.mcp-gateway")


def _hub_data() -> dict:
    from swe.mcp.cli import MCP_SOURCE_FILE, load_json

    return load_json(MCP_SOURCE_FILE) or {}


def _save_hub_data(data: dict) -> None:
    from datetime import datetime

    from swe.mcp.cli import MCP_SOURCE_FILE, save_json

    data["updated"] = datetime.now().isoformat()
    save_json(MCP_SOURCE_FILE, data)


def current_settings() -> dict:
    return gw.settings_of(_hub_data())


def _save_settings(**changes) -> dict:
    """Set ``changes`` under mcp.json's ``gateway`` key and keep every
    other key there, the ones swe does not read included: warp-gate owns
    ``idle_minutes``, ``token`` and ``services``, and a save that rebuilt
    the object from ``enabled`` and ``port`` would drop them and ``mode``.
    Returns the settings as swe reads them after the save."""
    data = _hub_data()
    stored = data.get(gw.GATEWAY_KEY)
    data[gw.GATEWAY_KEY] = {**(stored if isinstance(stored, dict) else {}), **changes}
    _save_hub_data(data)
    return gw.settings_of(data)


def _fetch(port: int, path: str, timeout: float = 2.0):
    """GET a gateway endpoint as JSON, or None when nothing answers."""
    try:
        with urllib.request.urlopen(f"http://{gw.HOST}:{port}{path}", timeout=timeout) as resp:
            return json.loads(resp.read() or b"null")
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _only_pattern(name: str) -> str:
    """``name`` as an fnmatch pattern that matches only itself."""
    return "".join("[[]" if ch == "[" else f"[{ch}]" if ch in "*?" else ch for ch in name)


def sync_command(names: list[str] | None = None, gateway_only: bool = False) -> str:
    """The hub sync that brings harness files in line for ``names``: the
    full one (``--force``), or with ``gateway_only`` the gateway's own
    entries for them and nothing else (``--gateway-only``), what a share
    or unshare has to follow with.

    ``--only`` takes comma-separated fnmatch patterns, so each name is
    escaped to match only itself. A comma cannot be escaped there: with a
    name that holds one, or an empty one, the sync is not narrowed, and it
    is the full one even for ``gateway_only``: a gateway-only run hands a
    server back to a harness that keeps the ``warp-gate`` entry only when
    narrowed to it, so the unnarrowed one would leave an unshared server
    out of reach.
    """
    if names and all(n and "," not in n for n in names):
        only = f" --only={','.join(_only_pattern(n) for n in names)}"
    else:
        only, gateway_only = "", False
    return f"swe mcp sync swe --all{only} {'--gateway-only' if gateway_only else '--force'}"


def _sync_hint(names: list[str] | None = None, gateway_only: bool = False) -> None:
    print(c("dim", f"  point harnesses at it: {sync_command(names, gateway_only)}"))


# -- share / unshare ------------------------------------------------------


def _share(args: list[str], shared: bool) -> int:
    from swe.mcp.cli import get_hub_servers, save_hub_servers

    args, json_view = take_json_flag(list(args))
    force = "--force" in args
    names = [a for a in args if not a.startswith("-")]
    verb = "share" if shared else "unshare"
    if not names:
        return _usage(f"swe mcp gateway {verb} <server...> [--json]", json_view)
    servers = get_hub_servers()
    unknown = [n for n in names if n not in servers]
    if unknown:
        print(c("red", f"not in the hub: {', '.join(unknown)}"), file=sys.stderr)
        return 1
    if shared:
        # A stdio server or a hosted service reached at a URL, whichever
        # warp-gate would serve once shared (``gw.unservable``).
        settings = current_settings()
        refused = [f"{n} {gw.unservable_words(why, n, servers[n])}"
                   for n, why in ((n, gw.unservable(servers[n], settings, n)) for n in names)
                   if why]
        if refused:
            print(c("red", "cannot share: " + "; ".join(refused)), file=sys.stderr)
            return 1
        risky = [n for n in names if gw.looks_stateful(n, servers[n])]
        if risky and not force:
            print(c("red", f"{', '.join(risky)} looks like it keeps state per session (a "
                           "browser or REPL), and one shared copy would mix sessions up. "
                           "Pass --force to share it anyway."), file=sys.stderr)
            return 1
    # Sharing changes how a server runs, never who is given it (G39): in
    # single mode, a harness whose warp-gate entry would hand it a server
    # it holds no entry for gets that server on its off list first.
    from swe.mcp import cli as mcp_cli

    kept_off: dict[str, list[str]] = {}
    if shared:
        tools = mcp_cli._display_tools(mcp_cli.get_mcp_tools(mcp_cli.load_registry()))
        kept_off = mcp_cli.share_kept_off(
            names, servers, current_settings(),
            {t: mcp_cli.get_tool_servers(t) for t in tools if not mcp_cli.is_hub(t)},
            mcp_cli.disabled_map())
        mcp_cli._mark_many(kept_off, off=True)
    changed = []
    for name in names:
        entry = dict(servers[name])
        if gw.is_shared(entry) == shared:
            continue
        if shared:
            entry[gw.SHARED_KEY] = True
        else:
            entry.pop(gw.SHARED_KEY, None)
        servers[name] = entry
        changed.append(name)
    if changed:
        save_hub_servers(servers)
    settings = current_settings()
    if json_view:
        # The call changes only the hub flag. While the gateway is on, the
        # harnesses that hold the server still have the other kind of
        # entry: ``sync`` is the command that brings them in line.
        emit({"action": verb, "changed": changed, "kept_off": kept_off,
              "sync": (sync_command(changed, gateway_only=True)
                       if changed and settings["enabled"] else None)})
        return 0
    print(f"{'shared' if shared else 'unshared'}: {', '.join(changed)}" if changed
          else c("dim", f"nothing to change: already {'shared' if shared else 'unshared'}"))
    for harness, kept in sorted(kept_off.items()):
        print(c("dim", f"  turned off for {harness}, which was not given it: {', '.join(kept)}"))
    if changed and settings["enabled"]:
        _sync_hint(changed, gateway_only=True)
    elif changed and shared:
        print(c("dim", "  the gateway daemon is a separate package now: "
                      "install it with `warp-gate install`"))
    return 0


# -- status ---------------------------------------------------------------


def gateway_status() -> dict:
    """The ``swe mcp gateway status --json`` payload."""
    from swe.mcp.cli import get_hub_servers

    settings = current_settings()
    installed = False
    agent = None
    pid = None
    if sys.platform == "darwin":
        # Any of the labels counts: a retired swe/quiver agent still runs
        # a gateway that answers /status. A loaded job wins over a
        # stopped plist: a failed install leaves the plist behind while
        # the old job keeps answering.
        for name in (WARP_GATE_LABEL, *LEGACY_LABELS):
            if launchd.plist_path(label=name).exists():
                installed = True
                agent = name
                loaded, pid = launchd.loaded_pid(label=name)
                if loaded:
                    break
    live = _fetch(settings["port"], "/status")
    running = {row["name"]: row for row in (live or {}).get("servers", [])
               if isinstance(row, dict) and "name" in row}
    rows = []
    for name, server in sorted(get_hub_servers().items()):
        if not gw.is_shared(server):
            continue
        # An older daemon has no counters: its rows read as zeros.
        row = {"calls": 0, "calls_by_tool": {}, "call_errors": 0, "last_call": None,
               **(running.get(name) or {"state": "idle" if live else "down", "pid": None,
                                        "uptime_s": None, "starts": 0, "error": None})}
        rows.append({"name": name, "url": gw.url_for(name, settings["port"]),
                     **{k: row.get(k) for k in ("state", "pid", "uptime_s", "starts", "error",
                                                "calls", "calls_by_tool", "call_errors",
                                                "last_call")}})
    return {"enabled": settings["enabled"], "port": settings["port"],
            "mode": settings["mode"], "endpoint": gw.single_url(settings["port"]),
            "binary": warp_gate_path(),
            "installed": installed, "agent": agent, "pid": pid,
            "reachable": live is not None,
            "error": (live or {}).get("error"), "servers": rows}


def _status(args: list[str]) -> int:
    args, json_view = take_json_flag(list(args))
    status = gateway_status()
    if json_view:
        return emit(status)
    port = status["port"]
    if status["reachable"]:
        head = c("green", f"running on http://{gw.HOST}:{port}")
    elif status["installed"]:
        head = c("yellow", f"installed but not answering on port {port}")
    else:
        head = c("dim", "not installed")
    print(f"\n  {c('bold', 'MCP gateway')}  {head}")
    if status["error"]:
        print(c("yellow", f"  {status['error']}"))
    if status.get("agent") and status["agent"] != WARP_GATE_LABEL:
        print(c("yellow", f"  the installed agent ({status['agent']}) is swe's retired "
                          "gateway; the daemon now runs as warp-gate: `warp-gate install`, "
                          "then bootout and delete the old plist"))
    if status["enabled"] != status["installed"] and sys.platform == "darwin":
        note = ("sync points harnesses here, but no LaunchAgent runs it: warp-gate install"
                if status["enabled"] else "installed, but sync still writes commands; "
                "run warp-gate install again")
        print(c("yellow", f"  {note}"))
    if not status["servers"]:
        print(c("dim", "  no shared servers yet: swe mcp gateway share <server...>\n"))
        return 0
    print()
    for row in status["servers"]:
        state = row["state"]
        colour = {"running": "green", "error": "red", "down": "yellow"}.get(state, "dim")
        detail = (f"pid {row['pid']}, up {row['uptime_s']}s" if state == "running"
                  else row.get("error") or "")
        if row.get("calls"):
            detail = f"{detail}, {row['calls']} calls" if detail else f"{row['calls']} calls"
        print(f"  {row['name']:<24} {cpad(colour, state, 9)} {c('dim', detail)}")
    print()
    return 0


# -- the warp-gate binary -------------------------------------------------

WARP_GATE_BIN = "warp-gate"
NOT_ON_PATH = ("warp-gate is not on PATH. It is its own package "
               "(github.com/starship-terminal/warp-gate): install it, then run this again.")
# What has to run after an install, an uninstall or a mode change: the
# gateway's own entries and nothing else, so a harness's unrelated
# catch-up waits for a full sync.
GATEWAY_SYNC_COMMAND = "swe mcp sync swe --all --gateway-only"
LOCAL_ONLY = "local servers only"
# Seconds. ``tools --refresh`` may start the service and list its tools
# (warp-gate allows 120 s for the listing); ``install`` waits for the
# daemon to answer.
_TIMEOUT_S = 60
_SLOW_TIMEOUT_S = 180


class GateError(Exception):
    """warp-gate is missing, would not run, or did not print what was asked."""


def warp_gate_path() -> str | None:
    """The ``warp-gate`` binary on PATH, or None."""
    return shutil.which(WARP_GATE_BIN)


def _run_gate(argv: list[str], timeout: float = _TIMEOUT_S) -> subprocess.CompletedProcess:
    """Run ``warp-gate <argv>`` against swe's hub file and capture it.

    The manifest is always named: swe's hub is the file sync reads, so
    warp-gate must not pick another one from its own environment.
    """
    from swe.mcp.cli import MCP_SOURCE_FILE

    binary = warp_gate_path()
    if binary is None:
        raise GateError(NOT_ON_PATH)
    try:
        return subprocess.run([binary, *argv, f"--manifest={MCP_SOURCE_FILE}"],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", stdin=subprocess.DEVNULL, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GateError(f"warp-gate {argv[0]} did not finish in {timeout:.0f}s") from exc
    except OSError as exc:
        raise GateError(f"could not run {binary}: {exc}") from exc


def _too_old(proc: subprocess.CompletedProcess) -> bool:
    """argparse's refusal of a subcommand this copy was built before."""
    return proc.returncode == 2 and "invalid choice" in (proc.stderr or "")


def _failure(sub: str, proc: subprocess.CompletedProcess) -> str:
    """Why a warp-gate run failed, from what it printed."""
    if _too_old(proc):
        return (f"the warp-gate on PATH has no `{sub}` command: update warp-gate, "
                "then run this again")
    if proc.returncode == 2 and "unrecognized arguments:" in (proc.stderr or ""):
        # argparse's refusal of a flag this copy was built before.
        flags = proc.stderr.split("unrecognized arguments:", 1)[1].strip().partition("\n")[0]
        return (f"the warp-gate on PATH does not take {flags or 'that flag'} for `{sub}`: "
                "update warp-gate, then run this again")
    said = (proc.stderr or "").strip() or (proc.stdout or "").strip()
    return said or f"warp-gate {sub} exited with status {proc.returncode}"


def _gate_json(argv: list[str], timeout: float = _TIMEOUT_S) -> tuple[dict, int]:
    """``(data, exit status)`` of a warp-gate ``--json`` command.

    The status can be non-zero beside a document: ``tools --refresh``
    prints its JSON and exits 1 when the rebuild fails.
    """
    proc = _run_gate(argv, timeout)
    try:
        document = json.loads(proc.stdout)
    except ValueError:
        document = None
    data = document.get("data") if isinstance(document, dict) else None
    if not isinstance(data, dict):
        raise GateError(_failure(argv[0], proc))
    if document.get("schema") != SCHEMA:
        raise GateError(f"warp-gate {argv[0]} printed schema {document.get('schema')!r}; "
                        f"this swe reads schema {SCHEMA}: update swe")
    return data, proc.returncode


def _pass_on(sub: str, proc: subprocess.CompletedProcess, out=None) -> int:
    """Print what a warp-gate run said. ``out`` takes its stdout: stderr
    under ``--json``, where stdout holds one document."""
    out = out or sys.stdout
    if _too_old(proc) or (proc.returncode and not (proc.stdout or proc.stderr)):
        print(c("red", _failure(sub, proc)), file=sys.stderr)
        return 1
    if proc.stdout:
        out.write(proc.stdout)
    if proc.stderr:
        sys.stderr.write(proc.stderr)
    return 1 if proc.returncode else 0


def _refuse(message: str, json_view: bool) -> int:
    print(c("red", message), file=error_stream(json_view))
    return 1


def _usage(line: str, json_view: bool) -> int:
    print(f"Usage: {c('cyan', line)}", file=error_stream(json_view))
    return 1


def _stored_mode() -> str | None:
    """``gateway.mode`` as the hub file holds it, unread by ``settings_of``."""
    try:
        raw = _hub_data().get(gw.GATEWAY_KEY)
    except CorruptConfigurationError:
        return None
    value = raw.get(gw.MODE_KEY) if isinstance(raw, dict) else None
    return value if isinstance(value, str) else None


def connection_rows(registry: dict | None = None) -> list[dict]:
    """One row per harness sync writes to: whether its config holds the
    one ``warp-gate`` entry. ``registry`` is for a caller that must not
    write (the web page reads the registry without its legacy migration);
    the commands leave it out.

    ``connected`` is what the file says now. ``off`` is what the user
    asked for: the harness is on the per-harness off list under the name
    ``warp-gate``, so a sync in ``single`` mode writes it no entry. A
    harness whose config takes local servers only cannot hold a URL
    entry: ``supported`` is false and ``why_not`` says why.
    """
    from swe.mcp import cli as mcp_cli

    if registry is None:
        registry = mcp_cli.load_registry()
    harnesses = mcp_cli._display_tools(mcp_cli.get_mcp_tools(registry))
    off = mcp_cli.disabled_map()
    rows = []
    for harness in harnesses:
        if mcp_cli.is_hub(harness):
            continue
        supported = mcp_cli.takes_remote(harness)
        held = mcp_cli.get_tool_servers_canonical(harness).get(gw.GATE_NAME) if supported else None
        rows.append({"harness": harness,
                     "connected": gw.is_single_entry(held),
                     "supported": supported,
                     "why_not": None if supported else LOCAL_ONLY,
                     "off": gw.GATE_NAME in off.get(harness, [])})
    return rows


def judge_service(row: dict, hub: dict, settings: dict) -> dict:
    """warp-gate's ``services --json`` row with swe's own verdict on top:
    a hub entry warp-gate would not serve once shared
    (``gw.unservable``) is ``gateable: false`` with that word, so a view
    never offers a switch ``swe mcp gateway share`` refuses. swe only
    takes gating away: what warp-gate refuses stays refused, with its
    own reason."""
    entry = hub.get(row.get("id")) if isinstance(row.get("id"), str) else None
    if entry is None or row.get("gateable") is False:
        return row
    why = gw.unservable(entry, settings, row["id"])
    return {**row, "gateable": False, "why_not": why} if why else row


def reached_at(server) -> str | None:
    """The host a hub entry reached at a URL calls, or None: the host
    alone, never the path or the query, which can carry a key."""
    from urllib.parse import urlsplit

    url = server.get("url") if isinstance(server, dict) else None
    if not isinstance(url, str) or not url:
        return None
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    # A ``${NAME}`` reference resolves only when warp-gate starts it.
    return host if host and "$" not in host and "{" not in host else None


def _with_hosts(data: dict) -> dict:
    """warp-gate's services data with ``host`` on each service row whose
    hub entry is reached at a URL: what the app's "Reached at" shows."""
    from swe.mcp.cli import get_hub_servers

    try:
        hub = get_hub_servers()
    except CorruptConfigurationError:
        return data
    rows = data.get("services")
    if not isinstance(rows, list):
        return data
    data = dict(data)
    def host(row) -> str | None:
        sid = row.get("id") if isinstance(row, dict) else None
        return reached_at(hub.get(sid)) if isinstance(sid, str) else None

    data["services"] = [{**row, "host": host(row)} if host(row) else row for row in rows]
    return data


def _services(args: list[str]) -> int:
    args, json_view = take_json_flag(list(args))
    if args:
        return _usage("swe mcp gateway services [--json]", json_view)
    try:
        if json_view:
            data, status = _gate_json(["services", "--json"])
        else:
            proc = _run_gate(["services"])
    except GateError as exc:
        return _refuse(str(exc), json_view)
    rows = connection_rows()
    if json_view:
        from swe.mcp.cli import get_hub_servers

        hub, settings = get_hub_servers(), current_settings()
        if isinstance(data.get("services"), list):
            data["services"] = [judge_service(r, hub, settings) if isinstance(r, dict) else r
                                for r in data["services"]]
        emit({**_with_hosts(data), "connected": rows})
        return 1 if status else 0
    code = _pass_on("services", proc)
    if code:
        return code
    print(f"  {c('bold', 'Harnesses')}")
    width = max((len(row["harness"]) for row in rows), default=0)
    for row in rows:
        if not row["supported"]:
            state = c("dim", f"cannot connect: {row['why_not']}")
        elif row["connected"]:
            state = c("green", "connected")
        else:
            state = c("dim", "not connected" + (", switched off" if row["off"] else ""))
        print(f"  {row['harness']:<{width}}  {state}")
    print()
    return 0


def _tools(args: list[str]) -> int:
    args, json_view = take_json_flag(list(args))
    passed = ("--schemas", "--refresh")
    flags = [a for a in args if a in passed]
    ids = [a for a in args if not a.startswith("-")]
    if len(ids) != 1 or len(flags) + len(ids) != len(args):
        return _usage("swe mcp gateway tools <id> [--schemas] [--refresh] [--json]", json_view)
    timeout = _SLOW_TIMEOUT_S if "--refresh" in flags else _TIMEOUT_S
    try:
        if json_view:
            data, status = _gate_json(["tools", ids[0], "--json", *flags], timeout)
            emit(data)
            return 1 if status else 0
        return _pass_on("tools", _run_gate(["tools", ids[0], *flags], timeout))
    except GateError as exc:
        return _refuse(str(exc), json_view)


# Each setting ``warp-gate set`` takes: the words it accepts and the one a
# service with nothing stored (or a word warp-gate does not know) reads as.
EXPOSE_VALUES = ("on_demand", "listed")
PERMISSION_VALUES = ("allow", "ask", "off")
SET_SETTINGS = {"expose": (EXPOSE_VALUES, "on_demand"),
                "reads": (PERMISSION_VALUES, "allow"),
                "writes": (PERMISSION_VALUES, "ask")}
SET_USAGE = ("swe mcp gateway set <id> [--expose=on_demand|listed] [--reads=allow|ask|off] "
             "[--writes=allow|ask|off] [--json]")


def _service_settings(sid: str) -> dict | None:
    """One service's ``expose``, ``reads`` and ``writes`` as warp-gate
    reads them from the hub file, or None when the file cannot be read."""
    try:
        raw = _hub_data().get(gw.GATEWAY_KEY)
    except CorruptConfigurationError:
        return None
    services = raw.get("services") if isinstance(raw, dict) else None
    stored = services.get(sid) if isinstance(services, dict) else None
    stored = stored if isinstance(stored, dict) else {}
    return {key: stored.get(key) if stored.get(key) in words else default
            for key, (words, default) in SET_SETTINGS.items()}


def _set_sync(changed: list[str], settings: dict) -> str | None:
    """The sync that has to follow a ``set``, or None. ``swe mcp sync``
    writes harness allow rules from each service's ``reads`` and
    ``writes`` (G36), and in ``single`` mode allows a listed service's
    tools by name, so a change to either, or to ``expose`` in ``single``
    mode, leaves the rules a sync wrote before behind until the next one.
    The run is the unnarrowed gateway-only one: in ``single`` mode the
    ``warp-gate`` entry's rules depend on every service. With the gateway
    off, sync writes no allow rules."""
    if not settings["enabled"]:
        return None
    if {"reads", "writes"} & set(changed) or ("expose" in changed
                                              and settings["mode"] == "single"):
        return GATEWAY_SYNC_COMMAND
    return None


def _set(args: list[str]) -> int:
    args, json_view = take_json_flag(list(args))
    flags = {f"--{key}": key for key in SET_SETTINGS}
    try:
        args = expand_value_flags(args, set(flags))
    except ValueError as exc:
        return _refuse(str(exc), json_view)
    asked: dict[str, str] = {}
    ids = []
    rest = iter(args)
    for arg in rest:
        if arg in flags:
            asked[flags[arg]] = next(rest)
        elif arg.startswith("-"):
            return _usage(SET_USAGE, json_view)
        else:
            ids.append(arg)
    if len(ids) != 1 or not asked:
        return _usage(SET_USAGE, json_view)
    for key, value in asked.items():
        words = SET_SETTINGS[key][0]
        if value not in words:
            return _refuse(f"--{key} takes {', '.join(words[:-1])} or {words[-1]}, "
                           f"not {value!r}", json_view)
    sid = ids[0]
    argv = ["set", sid, *(f"--{key}={value}" for key, value in asked.items())]
    before = _service_settings(sid)
    try:
        if json_view:
            data, status = _gate_json([*argv, "--json"])
            if status:
                return _refuse(f"warp-gate set exited with status {status}", json_view)
        else:
            proc = _run_gate(argv)
    except GateError as exc:
        return _refuse(str(exc), json_view)
    if not json_view and proc.returncode:
        return _refuse(_failure("set", proc), json_view)
    after = _service_settings(sid)
    changed = ([key for key in SET_SETTINGS if before[key] != after[key]]
               if before is not None and after is not None else list(asked))
    settings = current_settings()
    sync = _set_sync(changed, settings)
    if json_view:
        # A warp-gate from before reads and writes reports expose alone:
        # the hub file says what the others are.
        emit({"service": data.get("id", sid),
              **{key: data[key] if key in data or after is None else after[key]
                 for key in SET_SETTINGS},
              "changed": changed, "sync": sync})
        return 0
    _pass_on("set", proc)
    if not proc.stdout:
        print(f"{sid}: " + ", ".join(value.replace("_", " ") if key == "expose"
                                     else f"{key} {value}" for key, value in asked.items()))
    if sync:
        print(c("dim", f"  bring the harness allow rules in line: {sync}"))
    elif {"reads", "writes"} & set(changed) and not settings["enabled"]:
        print(c("dim", "  the gateway is off, so sync writes no allow rules for it yet"))
    return 0


def _mode(args: list[str]) -> int:
    args, json_view = take_json_flag(list(args))
    if len(args) > 1 or (args and args[0] not in gw.MODES):
        return _usage(f"swe mcp gateway mode [{'|'.join(gw.MODES)}] [--json]", json_view)
    before = _stored_mode()
    try:
        data, status = _gate_json(["mode", *args, "--json"])
    except GateError as exc:
        return _refuse(str(exc), json_view)
    if status:
        return _refuse(f"warp-gate mode exited with status {status}", json_view)
    mode = data.get("mode")
    # A sync has to follow a write only while the gateway is on: off, the
    # mode changes nothing sync writes.
    sync = GATEWAY_SYNC_COMMAND if args and current_settings()["enabled"] else None
    if json_view:
        emit({**data, "changed": bool(args) and _stored_mode() != before, "sync": sync})
        return 0
    if not args:
        print(mode)
        return 0
    note = {"single": "one warp-gate entry per harness",
            "per_server": "one entry per shared server"}.get(mode, "")
    print(f"mode: {mode}" + (f"  ({note})" if note else ""))
    print(c("dim", f"  bring the harness files in line: {sync} (add --dry-run to see it first, "
                   "and what a full sync would also change)" if sync else
            "  the gateway is off, so sync writes the same as before"))
    return 0


def _install(args: list[str], verb: str) -> int:
    args, json_view = take_json_flag(list(args))
    if args:
        return _usage(f"swe mcp gateway {verb} [--json]", json_view)
    was_enabled = current_settings()["enabled"]
    try:
        proc = _run_gate([verb], _SLOW_TIMEOUT_S)
    except GateError as exc:
        return _refuse(str(exc), json_view)
    if _pass_on(verb, proc, error_stream(json_view)):
        return 1
    if json_view:
        settings = current_settings()
        # Harness files hold the other kind of entry until they are synced:
        # after an uninstall only when the gateway had been on.
        emit({**{k: settings[k] for k in ("enabled", "port", "mode")},
              "sync": GATEWAY_SYNC_COMMAND if settings["enabled"] or was_enabled else None})
    return 0


# -- add / update ---------------------------------------------------------

# Seconds. ``add`` clones a built-in service's repository and runs its
# build, and ``update`` fetches and builds again. warp-gate gives the
# clone, the fetch and each build command 10 minutes of their own.
_BUILD_TIMEOUT_S = 1800


def _run_gate_live(argv: list[str], timeout: float) -> int:
    """Run ``warp-gate <argv>`` with its output going straight to the
    terminal, for a command that takes minutes and prints its progress."""
    from swe.mcp.cli import MCP_SOURCE_FILE

    binary = warp_gate_path()
    if binary is None:
        raise GateError(NOT_ON_PATH)
    try:
        return subprocess.run([binary, *argv, f"--manifest={MCP_SOURCE_FILE}"],
                              stdin=subprocess.DEVNULL, timeout=timeout).returncode
    except subprocess.TimeoutExpired as exc:
        raise GateError(f"warp-gate {argv[0]} did not finish in {timeout:.0f}s") from exc
    except OSError as exc:
        raise GateError(f"could not run {binary}: {exc}") from exc


# What ``add`` passes on besides the id: ``--force`` for a service that
# looks stateful, and for a service warp-gate signs in to, ``--no-sign-in``
# (add it marked, sign in later with ``login``) or ``--no-browser`` (print
# the sign-in address only).
ADD_FLAGS = ("--force", "--no-sign-in", "--no-browser")


def _add(args: list[str]) -> int:
    """``swe mcp gateway add <catalogue id>``: warp-gate pulls and builds
    a built-in service's code, writes its hub entry and turns it on. For
    a hosted service that needs a browser sign-in, warp-gate runs it
    too, unless ``--no-sign-in``.

    Only the catalogue form is passed on. A server of your own goes in
    with ``swe mcp add``, which owns the hub's checks and its secrets,
    and is shared with ``swe mcp gateway share``.
    """
    args, json_view = take_json_flag(list(args))
    flags = [a for a in args if a in ADD_FLAGS]
    ids = [a for a in args if not a.startswith("-")]
    if len(ids) != 1 or len(flags) + len(ids) != len(args):
        return _usage("swe mcp gateway add <catalogue id> [--force] [--no-sign-in] "
                      "[--no-browser] [--json]", json_view)
    try:
        if not json_view:
            status = _run_gate_live(["add", ids[0], *flags], _BUILD_TIMEOUT_S)
            if status == 2 and set(flags) & {"--no-sign-in", "--no-browser"}:
                # argparse's status: a warp-gate from before these flags
                # said so above, in its own words.
                print(c("red", "if warp-gate did not know --no-sign-in or --no-browser above: "
                               "update warp-gate, then run this again"), file=sys.stderr)
            if status:
                return 1
            # A new server is in the hub and no harness file knows it yet.
            _sync_hint([ids[0]])
            return 0
        # Relayed: the progress lines and, for a service that signs in,
        # the sign-in address reach stderr as warp-gate prints them, and a
        # stop goes on to warp-gate. The build keeps its time limit, the
        # browser sign-in inside it included.
        status, out, err = _run_gate_relayed("add", ["add", ids[0], *flags, "--json"], "capture",
                                             timeout=_BUILD_TIMEOUT_S)
        # The reason names the step that failed and the log file.
        data = _built_json("add", subprocess.CompletedProcess(
            ["add"], status, out.decode("utf-8", errors="replace"), err))
        # A new server is in the hub and no harness file knows it yet.
        emit({**data, "sync": sync_command([ids[0]])})
    except GateError as exc:
        return _refuse(str(exc), json_view)
    except BrokenPipeError:
        _silence(sys.stdout)
        _silence(sys.stderr)
        return 1
    return 0


def _built_json(sub: str, proc: subprocess.CompletedProcess) -> dict:
    """The ``data`` of an ``add`` or ``update`` run, or GateError with
    warp-gate's reason. A document in a schema this swe does not read is
    refused rather than passed on as swe's own."""
    try:
        document = json.loads(proc.stdout)
    except ValueError:
        document = None
    data = document.get("data") if isinstance(document, dict) else None
    if proc.returncode or not isinstance(data, dict):
        raise GateError(_failure(sub, proc))
    if document.get("schema") != SCHEMA:
        raise GateError(f"warp-gate {sub} printed schema {document.get('schema')!r}; "
                        f"this swe reads schema {SCHEMA}: update swe")
    return data


def _update(args: list[str]) -> int:
    """``swe mcp gateway update <id>``: warp-gate pulls a built-in
    service's checkout again, rebuilds it and restarts the service."""
    args, json_view = take_json_flag(list(args))
    ids = [a for a in args if not a.startswith("-")]
    if len(ids) != 1 or len(ids) != len(args):
        return _usage("swe mcp gateway update <id> [--json]", json_view)
    try:
        if not json_view:
            return 1 if _run_gate_live(["update", ids[0]], _BUILD_TIMEOUT_S) else 0
        proc = _run_gate(["update", ids[0], "--json"], _BUILD_TIMEOUT_S)
        data = _built_json("update", proc)
    except GateError as exc:
        return _refuse(str(exc), json_view)
    sys.stderr.write(proc.stderr or "")
    emit(data)
    return 0


# -- login / logout -------------------------------------------------------

# The flags each sign-in command passes on besides ``--json`` and
# ``--events``: ``--no-browser`` prints the sign-in address and opens no
# browser.
SIGN_IN_FLAGS = {"login": ("--no-browser",), "logout": ()}
# The two output forms, one at a time: ``--json`` is warp-gate's one
# document on stdout (the steps on stderr as they happen), ``--events``
# its JSON Lines as they happen.
SIGN_IN_FORMS = ("--json", "--events")


def _exit_status(returncode: int) -> int:
    """A child's status as a shell reports it: 128 + N for signal N."""
    return 128 - returncode if returncode < 0 else returncode


# Seconds the relay keeps reading after warp-gate exits, for a process
# it started that still holds its output open; and that warp-gate gets to
# end on its own when swe itself has to stop.
_DRAIN_S = 2.0
_DRAIN_MAX_S = 60.0
_STOP_GRACE_S = 5.0
# The stderr lines a captured run keeps for its failure's reason.
_KEPT_ERR_LINES = 60
# warp-gate's exit status for a run that was stopped.
_STOPPED = 130
# The signals passed on to warp-gate: Ctrl-C, a stop request, and a
# closed terminal (as a stop request).
_FORWARDED = tuple(getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP")
                   if hasattr(signal, name))


def _run_gate_relayed(sub: str, argv: list[str], stdout_mode: str,
                      timeout: float | None = None) -> tuple[int, bytes, str]:
    """Run ``warp-gate <argv>`` and relay it while it runs, for a command
    that waits on the user (a browser sign-in): no time limit, and SIGINT,
    SIGTERM or SIGHUP sent to swe goes on to warp-gate, which ends the run
    as ``stopped`` and still prints how it ended.

    warp-gate runs in a process group of its own, so a Ctrl-C at the
    terminal reaches it once, through swe, rather than twice. The handlers
    are in place before it starts: a signal that comes first means it
    never starts, and the run ends with the stopped status and no output.
    A signal that comes while it is being started is passed on to it as
    soon as it exists, and warp-gate ends the run as ``stopped``. If swe
    has to stop anyway (its output closed, an error, ``timeout`` seconds
    gone), warp-gate is stopped too, never left waiting on the browser.
    stdin is closed: the sign-in reads nothing from the terminal.

    ``stdout_mode``: ``inherit`` (the text form, straight to the
    terminal), ``lines`` (each line written on as it arrives, flushed:
    ``--events``) or ``capture`` (returned whole: ``--json``). stderr is
    relayed as it arrives, except argparse's refusal of a command or flag
    this warp-gate was built before, which is replaced by a plain line.
    After warp-gate exits, reading goes on while lines keep coming, and
    stops once nothing came, and nothing was being written, for 2 s
    since the later of its exit and the last line (a process it started holds its output open), or 60 s after
    its exit in all.

    A swe killed with SIGKILL cannot stop warp-gate: it runs in its own
    process group and goes on until its own browser timeout. Every other
    way swe ends (a signal, a closed output, an error) stops warp-gate's
    whole group first.

    Returns ``(exit status, captured stdout, stderr)``; stderr is kept
    (its last lines) only in ``capture`` mode, for the failure's reason.
    """
    from swe.mcp.cli import MCP_SOURCE_FILE

    # warp-gate is a Python program: unbuffered, its lines reach a pipe
    # as it prints them.
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    child: list[subprocess.Popen] = []
    early: list[int] = []
    # The stops passed on to warp-gate: what it started goes too, even
    # once warp-gate itself has ended cleanly.
    forwarded: list[int] = []

    def forward(signum, _frame) -> None:
        if not child:
            early.append(signum)
            return
        forwarded.append(signum)
        try:
            # warp-gate stops cleanly on SIGINT and SIGTERM; a closed
            # terminal asks it to stop the same way.
            child[0].send_signal(signal.SIGTERM if signum == getattr(signal, "SIGHUP", None)
                                 else signum)
        except (ProcessLookupError, OSError):
            pass

    previous = {}
    if threading.current_thread() is threading.main_thread():
        for signum in _FORWARDED:
            previous[signum] = signal.signal(signum, forward)
        # A stop that came while swe was still starting (`swe.early_stop`
        # holds it for a sign-in command). Read after
        # `forward` is in, so a signal in between lands in one or the
        # other, never in neither.
        held = {id(h): h for h in previous.values()}
        for handler in held.values():
            early.extend(getattr(handler, "seen", ()))
    try:
        # Stopped before warp-gate started: nothing ran, nothing to say
        # (not even that warp-gate is missing).
        if early:
            return _STOPPED, b"", ""
        binary = warp_gate_path()
        if early:
            return _STOPPED, b"", ""
        if binary is None:
            raise GateError(NOT_ON_PATH)
        command = [binary, *argv, f"--manifest={MCP_SOURCE_FILE}"]
        try:
            proc = subprocess.Popen(command, stdin=subprocess.DEVNULL,
                                    stdout=None if stdout_mode == "inherit" else subprocess.PIPE,
                                    stderr=subprocess.PIPE, env=env, process_group=0)
        except OSError as exc:
            raise GateError(f"could not run {binary}: {exc}") from exc
        child.append(proc)
        for signum in early:
            forward(signum, None)
        return _relay(sub, command, proc, stdout_mode, timeout, forwarded)
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def _signal_group(proc: subprocess.Popen, signum: int) -> None:
    """``signum`` to warp-gate's process group (its own, from
    ``process_group=0``), else to warp-gate alone."""
    try:
        os.killpg(proc.pid, signum)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.send_signal(signum)
        except (ProcessLookupError, OSError):
            pass


def _end_group(pgid: int, deadline: float) -> None:
    """Waits until process group ``pgid`` is empty or ``deadline`` passes,
    then kills what is left of it."""
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except (ProcessLookupError, PermissionError, OSError):
            return
        time.sleep(0.05)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _relay(sub: str, command: list[str], proc: subprocess.Popen, stdout_mode: str,
           timeout: float | None = None, forwarded: list[int] | None = None) -> tuple[int, bytes, str]:
    """``_run_gate_relayed``'s reading and waiting, once warp-gate runs.

    The pipes are read as bytes, so the machine forms go on exactly as
    warp-gate wrote them (line endings included). Each reader writes to
    the streams swe had when the run began, and nothing after the relay
    returns, even if a process warp-gate left behind still holds a pipe.
    """
    # argparse's refusal starts with its usage line and comes before
    # anything else: held until the exit status says what it was.
    held: list[bytes] = []
    captured: list[bytes] = []
    # capture mode: stderr's last lines, for the failure's reason.
    kept_err: collections.deque[bytes] = collections.deque(maxlen=_KEPT_ERR_LINES)
    closed = threading.Event()
    done = threading.Event()
    # Held while a line is being written on: a write that has begun is
    # finished (or fails) before the relay returns its status.
    writing = threading.Lock()
    out_stream, err_stream = sys.stdout, sys.stderr

    # When a line last came off a pipe or was written on.
    activity = [time.monotonic()]

    def write(stream, data: bytes) -> bool:
        """Writes ``data`` on; False once nobody reads it any more."""
        with writing:
            written = _write_line(stream, data)
            activity[0] = time.monotonic()
            return written

    def _write_line(stream, data: bytes) -> bool:
        if done.is_set():
            return True
        try:
            buffer = getattr(stream, "buffer", None)
            if buffer is not None:
                stream.flush()
                buffer.write(data)
                buffer.flush()
            else:
                stream.write(data.decode("utf-8", errors="replace"))
                stream.flush()
        except (BrokenPipeError, OSError, ValueError):
            # Nobody reads any more: swe stops, and warp-gate with it.
            closed.set()
            return False
        return True

    def relay_stderr() -> None:
        holding = None
        for line in iter(proc.stderr.readline, b""):
            if done.is_set():
                # The relay has returned: nothing is kept or written on.
                return
            if holding is None:
                holding = line.startswith(b"usage:")
            if holding:
                held.append(line)
                activity[0] = time.monotonic()
                continue
            if stdout_mode == "capture":
                kept_err.append(line)
            if not write(err_stream, line):
                return

    def relay_stdout() -> None:
        for line in iter(proc.stdout.readline, b""):
            if done.is_set():
                return
            if stdout_mode == "capture":
                captured.append(line)
                activity[0] = time.monotonic()
            elif not write(out_stream, line):
                return

    readers = [threading.Thread(target=relay_stderr, daemon=True)]
    if stdout_mode != "inherit":
        readers.append(threading.Thread(target=relay_stdout, daemon=True))
    finished = False
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        for reader in readers:
            reader.start()
        while proc.poll() is None:
            if closed.wait(0.1):
                raise BrokenPipeError("swe's output was closed")
            if deadline is not None and time.monotonic() >= deadline:
                raise GateError(f"warp-gate {sub} did not finish in {timeout:.0f}s")
        # The idle window starts no earlier than warp-gate's exit: a quiet
        # warp-gate still leaves 2 s for what it started to say its last.
        activity[0] = max(activity[0], time.monotonic())
        # After warp-gate exits, its last lines are still written on as
        # long as they keep coming: reading stops only once the readers
        # have been idle for _DRAIN_S (a process warp-gate left behind
        # holds a pipe open and says nothing), and within _DRAIN_MAX_S in
        # all. A line being written is let finish.
        stop_at = time.monotonic() + _DRAIN_MAX_S
        while any(reader.is_alive() for reader in readers):
            now = time.monotonic()
            if now >= stop_at:
                break
            # Idle means nothing came and nothing is being written: a
            # reader that pauses holds a write, and the lines after it
            # are still owed.
            if now - activity[0] >= _DRAIN_S and not writing.locked():
                break
            for reader in readers:
                reader.join(0.05)
        with writing:
            done.set()
        if closed.is_set():
            # The last lines could not be written on.
            raise BrokenPipeError("swe's output was closed")
        finished = True
    finally:
        # A reader still blocked on a pipe something else holds open
        # writes and keeps nothing from here on.
        done.set()
        if proc.poll() is None:
            # warp-gate's whole process group: what it started goes too.
            _signal_group(proc, signal.SIGTERM)
            try:
                proc.wait(_STOP_GRACE_S)
            except subprocess.TimeoutExpired:
                _signal_group(proc, signal.SIGKILL)
                proc.wait()
            # Something it started can outlive it (one that ignores
            # SIGTERM): whatever is left of the group after the grace
            # period is killed.
            _end_group(proc.pid, time.monotonic() + _STOP_GRACE_S)
        elif not finished or forwarded:
            # warp-gate is done but swe stops early (its output closed
            # while the last lines came), or warp-gate ended because it
            # was asked to stop: what it started goes too.
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, OSError):
                pass
            else:
                _end_group(proc.pid, time.monotonic() + _STOP_GRACE_S)
    returncode = proc.returncode
    out = b"".join(captured)
    said = b"".join(held).decode("utf-8", errors="replace")
    if said and returncode == 2 and not out:
        failed = subprocess.CompletedProcess(command, 2, "", said)
        raise GateError(_failure(sub, failed))
    err_stream.write(said)
    return _exit_status(returncode), out, b"".join(kept_err).decode("utf-8", errors="replace")


def _sign_in(sub: str, args: list[str]) -> int:
    """``swe mcp gateway login|logout <id>``: warp-gate's sign-in or
    sign-out of a hosted service, passed through as it prints it.

    The output is warp-gate's own, unchanged: its steps and one declared
    state (``signed in``, ``not signed in``, ``stopped``, ``no sign-in
    needed``, ``signed out`` or ``sign-out incomplete``), and its exit
    status by that state (0, 1 or 130). warp-gate keeps the sign-in in
    ``~/.warp-gate/oauth`` and never prints a token, a code or a query
    value; swe reads none of it and logs nothing.
    """
    flags = SIGN_IN_FLAGS[sub]
    forms = [a for a in args if a in SIGN_IN_FORMS]
    machine = bool(forms)
    usage = (f"swe mcp gateway {sub} <id>{''.join(f' [{f}]' for f in flags)} "
             "[--json|--events]")
    ids = [a for a in args if not a.startswith("-")]
    passed = [a for a in args if a in flags]
    if (len(ids) != 1 or len(forms) > 1 or len(set(passed)) != len(passed)
            or len(ids) + len(forms) + len(passed) != len(args)):
        if machine:
            print(f"Usage: {usage}", file=sys.stderr)
            return 1
        return _usage(usage, machine)
    mode = {"--json": "capture", "--events": "lines"}.get(forms[0] if forms else "", "inherit")
    try:
        code, captured, _ = _run_gate_relayed(sub, [sub, ids[0], *passed, *forms], mode)
        if captured:
            buffer = getattr(sys.stdout, "buffer", None)
            if buffer is not None:
                sys.stdout.flush()
                buffer.write(captured)
                buffer.flush()
            else:
                sys.stdout.write(captured.decode("utf-8", errors="replace"))
                sys.stdout.flush()
    except GateError as exc:
        if machine:
            # Plain words for a program reading stderr.
            print(str(exc), file=sys.stderr)
            return 1
        return _refuse(str(exc), machine)
    except BrokenPipeError:
        # The reader went away; warp-gate was stopped with swe. Nothing
        # more can reach it, so both streams go nowhere rather than fail
        # again when Python flushes them on the way out.
        _silence(sys.stdout)
        _silence(sys.stderr)
        return 1
    except OSError as exc:
        # The document could not be written (a full disk): say so once.
        _silence(sys.stdout)
        try:
            print(f"could not write the result: {exc.strerror or exc}", file=sys.stderr)
        except OSError:
            pass
        return 1
    return code


def _silence(stream) -> None:
    """Points ``stream``'s descriptor at the null device, after its
    reader went away. Only the process's own stdout and stderr, as the
    CLI has them: a stream put in their place (a web request's capture)
    is left as it is, and so is one with no descriptor."""
    if stream is not sys.__stdout__ and stream is not sys.__stderr__:
        return
    try:
        fd = stream.fileno()
        null = os.open(os.devnull, os.O_WRONLY)
    except (OSError, ValueError, AttributeError):
        # Best effort: the failure is reported by the caller's status.
        return
    try:
        os.dup2(null, fd)
    except OSError:
        pass
    finally:
        os.close(null)


# -- connect / disconnect -------------------------------------------------


def _connect(args: list[str], connect: bool) -> int:
    """Turn the one ``warp-gate`` entry on or off for the named harnesses.

    The switch is the per-harness off list, under the name ``warp-gate``.
    While the gateway is on and its mode is ``single`` each harness is then
    synced, the entry and the shared servers only: a connected harness
    gets the entry and loses its own entries for the servers behind it; a
    disconnected one loses the entry and gets its own copy of each. In any
    other mode no file holds the entry, so only the list changes.
    """
    import io
    from contextlib import redirect_stdout

    from swe.console import strip_ansi
    from swe.mcp import cli as mcp_cli

    args, json_view = take_json_flag(list(args))
    verb = "connect" if connect else "disconnect"
    names = [a for a in args if not a.startswith("-")]
    if not names or len(names) != len(args):
        return _usage(f"swe mcp gateway {verb} <harness...> [--json]", json_view)
    registry = mcp_cli.load_registry()
    harnesses: list[str] = []
    for name in names:
        harness = mcp_cli.resolve_tool_arg(registry, name)
        if not harness or mcp_cli._unsafe_registry_name(harness):
            return _refuse(f"Unknown harness: {name}", json_view)
        if mcp_cli.is_hub(harness):
            return _refuse(f"{mcp_cli.HUB_LABEL} is the hub, not a harness to {verb}", json_view)
        if not mcp_cli.takes_remote(harness):
            label = mcp_cli.get_tool_config(harness).get("label", harness)
            return _refuse(f"{harness} cannot hold the {gw.GATE_NAME} entry: {label} takes "
                           f"{LOCAL_ONLY}", json_view)
        if harness not in harnesses:
            harnesses.append(harness)

    hub_gate = mcp_cli.get_hub_servers().get(gw.GATE_NAME)
    if hub_gate is not None and not gw.is_single_entry(mcp_cli.normalize_server(hub_gate)):
        # The name is the hub server's until it is renamed: a sync could
        # write no entry, and the switch under the name would be that
        # server's own.
        return _refuse(f"The hub has its own server named {gw.GATE_NAME}, so no harness can "
                       f"be {'connected' if connect else 'disconnected'}. Rename it first: "
                       f"swe mcp rename {gw.GATE_NAME} <new>", json_view)

    settings = current_settings()
    live = settings["enabled"] and settings["mode"] == "single"
    was_off = mcp_cli.disabled_map()
    shared = [name for name, server in sorted(mcp_cli.get_hub_servers().items())
              if gw.runs_on_gateway(server, settings, name)]
    # fnmatch reads [, * and ? in a name as a pattern.
    only = ",".join(n.replace("[", "[[]").replace("*", "[*]").replace("?", "[?]")
                    for n in [gw.GATE_NAME, *shared])
    synced: list[str] = []
    failed: list[dict] = []
    targets: list[dict] = []
    out = error_stream(json_view)
    for harness in harnesses:
        if connect:
            mcp_cli._mark_enabled(harness, gw.GATE_NAME)
        else:
            mcp_cli._mark_disabled(harness, gw.GATE_NAME, None)
        if not live:
            continue
        report = {"source": None, "dry_run": False, "selected": [], "targets": [], "missing": {}}
        said = io.StringIO()
        try:
            # No --force: the run removes or writes only what is swe's own.
            # A definition the harness changed stays, counted as skipped.
            with redirect_stdout(said):
                code = mcp_cli._sync([mcp_cli.HUB_LABEL, harness, f"--only={only}",
                                      "--no-interactive", "--no-adopt"], report, skip_missing=True,
                                     keep_reach=True)
            error = strip_ansi(said.getvalue()).strip() if code else None
        except Exception as exc:  # a config that will not parse or save
            error = str(exc) or exc.__class__.__name__
        if error is None:
            out.write(said.getvalue())
            missing = report.get("missing") or {}
            targets += [{**row, "missing": missing} for row in report["targets"]]
            for server, keys in sorted(missing.items()):
                print(c("yellow", f"  {harness}: {server} left out, no value for "
                                  f"{', '.join(keys)}: swe mcp secret set {keys[0]}"), file=out)
            held = next((row["connected"] for row in connection_rows()
                         if row["harness"] == harness), False)
            if connect and not held:
                # Synced, and still not connected: a server of its own
                # sits under the name, in the harness or in the hub, and
                # sync leaves that alone.
                if any(row.get("gateway_entry") == "conflict" for row in report["targets"]):
                    error = (f"it has its own server named {gw.GATE_NAME}, which stays: "
                             f"rename it (swe mcp rename {gw.GATE_NAME} <new>), then connect again")
                else:
                    error = f"the sync wrote no {gw.GATE_NAME} entry into its config"
                failed.append({"harness": harness, "error": error})
                print(c("red", f"{harness}: not connected: {error}"), file=sys.stderr)
            else:
                synced.append(harness)
            continue
        # Nothing was written for this harness: put its switch back, so the
        # list never says something its file does not.
        if gw.GATE_NAME in was_off.get(harness, []):
            mcp_cli._mark_disabled(harness, gw.GATE_NAME, None)
        else:
            mcp_cli._mark_enabled(harness, gw.GATE_NAME)
        failed.append({"harness": harness, "error": error})
        print(c("red", f"{harness}: not synced, so left as it was: {error}"), file=sys.stderr)

    rows = [row for row in connection_rows() if row["harness"] in harnesses]
    if json_view:
        emit({"action": verb, "enabled": settings["enabled"], "mode": settings["mode"],
              "harnesses": rows, "synced": synced, "failed": failed, "targets": targets})
    elif not live:
        state = "connect" if connect else "stay out"
        why = ("the gateway is off" if not settings["enabled"]
               else "the mode is per_server, which has no single entry")
        print(f"{', '.join(harnesses)}: will {state} once the gateway is on in single mode")
        print(c("dim", f"  no file changed: {why}"))
    else:
        for harness in synced:
            print(f"{c('green', '✓')} {harness} {'connected' if connect else 'disconnected'}")
    return 1 if failed else 0


def cmd_gateway(args: list[str]) -> int:
    from swe.mcp.cli import MCP_HELP

    sub = args[0] if args else "status"
    rest = args[1:]
    if sub in ("-h", "--help", "help") or "--help" in rest or "-h" in rest:
        print(MCP_HELP["gateway"])
        return 0
    handlers = {
        "status": _status,
        "share": lambda a: _share(a, True),
        "unshare": lambda a: _share(a, False),
        "services": _services,
        "tools": _tools,
        "set": _set,
        "add": _add,
        "update": _update,
        "login": lambda a: _sign_in("login", a),
        "logout": lambda a: _sign_in("logout", a),
        "mode": _mode,
        "install": lambda a: _install(a, "install"),
        "uninstall": lambda a: _install(a, "uninstall"),
        "connect": lambda a: _connect(a, True),
        "disconnect": lambda a: _connect(a, False),
    }
    if sub not in handlers:
        print(f"Unknown gateway command: {sub}")
        print(f"Available: {', '.join(handlers)}")
        return 1
    return handlers[sub](rest)

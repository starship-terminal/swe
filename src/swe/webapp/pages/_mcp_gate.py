"""The Warp-Gate view of the MCP servers page (G30).

``GET /v1/app/mcp?view=gateway`` is the page's data: what ``swe mcp gateway
status``, ``services`` and the harness connection rows print, built in
process from the functions those commands use (``gateway_commands``), with
the hub's own facts joined on (which harnesses hold a service, whether swe
can share it). Nothing here ports warp-gate: swe runs the ``warp-gate`` it
finds on PATH and reads its ``--json`` output, and a key is only ever a
name and whether it is saved.

The writes are ``POST /v1/app/mcp/<action>``:

- ``gateway_preview`` and ``gateway_apply`` take one ``change``: ``install``,
  ``uninstall``, ``mode`` (``value``) or ``service`` (``id``, ``on``). A
  preview is swe's own ``_sync --dry-run`` with the ``--assume-*`` flags
  (G32), which plan from the hub as it will read once the change is made,
  so it says what the sync that follows will write, and its fingerprint (an HMAC keyed per hub process)
  is what ``gateway_apply`` must send back. Apply runs the matching
  ``swe mcp gateway`` command, then the sync: the gateway's own entries
  alone (``--gateway-only``), or the full sync when ``catch_up`` is true.
- ``gateway_connect`` is ``swe mcp gateway connect`` / ``disconnect``.
- ``gateway_set``, ``gateway_tools``, ``gateway_add_custom`` and
  ``gateway_add`` are ``set``, ``tools``, ``swe mcp add`` plus ``share``,
  and ``add``.

Every answer to a write carries ``gate``, the page data after it.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import re
import secrets
import sys
import threading
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from swe.webapp.pages import CONFIG_LOCK, PageError, tilde

# What the page shows when warp-gate is not on PATH. The package is its own
# repository (spec Q5): swe does not bundle it.
INSTALL_COMMAND = "pipx install git+https://github.com/starship-terminal/warp-gate"

ACTIONS = ("gateway_preview", "gateway_apply", "gateway_connect", "gateway_set",
           "gateway_tools", "gateway_add_custom", "gateway_add")
CHANGES = ("install", "uninstall", "mode", "service", "sync")
NAME_MAX = 200
COMMAND_WORDS_MAX = 200
KEYS_MAX = 50
_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FINGERPRINT_KEY = secrets.token_bytes(32)

# The full sync (``swe mcp sync swe --all --force``), run one harness at a
# time so a failure names the harness it stopped at. It adopts nothing: a
# page write that pulled other servers into the hub would be a surprise,
# and the preview runs exactly these arguments. A change runs it when its
# catch-up box is ticked, and a service just added runs it for that one.
FULL_SYNC = ["--force", "--no-interactive", "--no-adopt"]
# What the strip's switch, the mode control and a service's On switch run
# (``gateway_commands.GATEWAY_SYNC_COMMAND``, narrowed with ``--only`` for a
# service): the gateway's own entries alone. Its preview also reports the
# full sync's catch-up apart, which the sheet offers as one unticked box.
GATE_SYNC = ["--gateway-only", "--no-interactive"]


# ------------------------------------------------------------------ helpers


def _static() -> Path:
    """The folder the web app serves its flat assets from, ``static/``."""
    from swe.webapp import pages

    return pages.STATIC.parent


# Logo ids for hub servers whose id does not name their logo. warp-gate's
# catalogue names the logo of each built-in service itself (its ``icon``);
# this covers servers outside it. Keys are lowercase. Keep in step with
# ``WarpGate.serverLogos`` on the Mac.
SERVER_LOGOS = {
    "so__hn": "hackernews",
    "rf__phunt": "producthunt",
    "pd__gcalendar": "googlecalendar",
    "pd__gdocs": "googledocs",
    "pd__gdrive": "googledrive",
    "pd__gslides": "googleslides",
    "node_repl": "nodejs",
    "codex-computer-use": "codex",
    "openaideveloperdocs": "openai",
}


def icon_file(service_id: str, icon: object = None) -> str | None:
    """The shipped logo for an MCP server (``harness-<logo>-color.svg``
    first, then ``harness-<logo>.svg``), or None: the page then shows the
    server's first letter. The logo is the first of these the web app
    ships: warp-gate's ``icon`` for the service, swe's ``SERVER_LOGOS``
    entry, the id itself, the id after its ``xx__`` prefix
    (``WarpGate.logoID`` on the Mac)."""
    sid = str(service_id or "").lower()
    candidates = [icon.lower() if isinstance(icon, str) else "", SERVER_LOGOS.get(sid, ""), sid]
    if "__" in sid:
        candidates.append(sid.rsplit("__", 1)[1])
    for logo in candidates:
        if not re.fullmatch(r"[a-z0-9-]+", logo):
            continue
        for name in (f"harness-{logo}-color.svg", f"harness-{logo}.svg"):
            if (_static() / name).is_file():
                return name
    return None


def _readonly_registry() -> dict:
    from swe.harness.registry import load_registry_readonly

    return load_registry_readonly()


def _hub_gate_conflict(hub: dict) -> bool:
    """The hub holds its own server named ``warp-gate``: no entry can be
    written, and sync falls back to one entry per server."""
    from swe.mcp import cli as mcp_cli
    from swe.mcp import gateway as gw

    entry = hub.get(gw.GATE_NAME)
    return entry is not None and not gw.is_single_entry(mcp_cli.normalize_server(entry))


def single_reach(settings: dict | None = None, registry: dict | None = None,
                 hub: dict | None = None) -> set[str]:
    """The harnesses that reach every shared server through the one
    ``warp-gate`` entry: the gateway is on, its mode is ``single`` and the
    harness's file holds the entry now (a harness that has not been synced
    yet, or holds a server of its own under the name, does not). Their own
    copy of a shared server is never written."""
    from swe.mcp import cli as mcp_cli
    from swe.mcp import gateway as gw
    from swe.mcp import gateway_commands as gc

    settings = settings or gc.current_settings()
    if not (settings["enabled"] and settings["mode"] == "single"):
        return set()
    if _hub_gate_conflict(mcp_cli.get_hub_servers() if hub is None else hub):
        return set()
    rows = gc.connection_rows(registry if registry is not None else _readonly_registry())
    return {row["harness"] for row in rows if row["supported"] and row["connected"]}


def entry_holders(registry: dict | None = None) -> set[str]:
    """The harnesses whose file holds the gateway's one entry under the name
    ``warp-gate``: defined as a URL at a loopback ``/mcp``, the same test
    the Connect sheet's rows use. A harness's own server by that name (the
    conflict sync reports) is not in the set."""
    from swe.mcp import gateway_commands as gc

    rows = gc.connection_rows(registry if registry is not None else _readonly_registry())
    return {row["harness"] for row in rows if row["connected"]}


def is_gate_entry(row: dict, holders: set[str]) -> bool:
    """Whether an inventory row is the gateway's own entry: named
    ``warp-gate``, held by no hub server, and every harness that has it
    holds the loopback ``/mcp`` entry (``holders``, from ``entry_holders``).
    A row where one harness holds the entry and another its own server
    under that name is not: it is decided per harness, and the page lists
    the entry's harnesses in ``gate_in``."""
    from swe.mcp import gateway as gw

    places = set(row.get("harnesses") or [])
    return (row.get("name") == gw.GATE_NAME and not row.get("in_hub")
            and bool(places) and places <= holders)


def via_gate(name: str, hub: dict, settings: dict, reach: set[str]) -> list[str]:
    """The harnesses that reach hub server ``name`` through the entry."""
    from swe.mcp import gateway as gw

    return sorted(reach) if gw.runs_on_gateway(hub.get(name), settings, name) else []


class _OwnStream:
    """A stream for ``redirect_stdout``/``redirect_stderr`` that keeps what
    the capturing thread writes and hands every other thread's output on to
    the stream it replaced: the redirect swaps the whole process's streams
    for as long as a sync runs, and a page read on another thread (a parse
    warning) must not end up in a write's error text."""

    def __init__(self, buffer: io.StringIO, original) -> None:
        self._buffer, self._original = buffer, original
        self._owner = threading.get_ident()

    def write(self, text: str) -> int:
        target = self._buffer if threading.get_ident() == self._owner else self._original
        return target.write(text)

    def flush(self) -> None:
        if threading.get_ident() != self._owner:
            self._original.flush()

    def isatty(self) -> bool:
        return False

    def __getattr__(self, name: str):
        return getattr(self._original, name)


def _capture(fn, *args, **kwargs):
    """``(code, stdout, stderr)`` of a command run in process, its ANSI
    colour stripped. The caller holds the write lock: the redirect swaps
    the process's streams, and ``_OwnStream`` keeps other threads' output
    out of what is captured. An exception is a failure whose message is the
    last line of stderr."""
    from swe.console import strip_ansi

    out, err = io.StringIO(), io.StringIO()
    code = 1
    try:
        with redirect_stdout(_OwnStream(out, sys.stdout)), redirect_stderr(_OwnStream(err, sys.stderr)):
            code = fn(*args, **kwargs)
    except PageError:
        raise
    except Exception as exc:  # a config that will not parse or save
        err.write("\n" + (str(exc) or exc.__class__.__name__) + "\n")
    return code, strip_ansi(out.getvalue()), strip_ansi(err.getvalue())


def _last_line(*texts: str) -> str:
    lines = [ln.strip() for text in texts for ln in text.splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def _gateway_cli(argv: list[str]) -> tuple[int, dict | None, str]:
    """``swe mcp gateway <argv> --json`` in process: the exit status, the
    document's ``data`` (None when it printed none), and the message it
    gave on stderr."""
    from swe.mcp import gateway_commands as gc

    code, out, err = _capture(gc.cmd_gateway, [*argv, "--json"])
    try:
        data = json.loads(out)["data"]
    except (ValueError, KeyError, TypeError):
        data = None
    return code, data, "\n".join(ln.strip() for ln in err.splitlines() if ln.strip())


def _refuse(code: str, message: str, status: int = 409) -> PageError:
    return PageError(status, code, message or "swe refused.")


# ------------------------------------------------------------------ the page

LABELS = {"dev": "Dev", "productivity": "Productivity", "research": "Research",
          "social": "Social", "search": "Search", "other": "Other"}


def _categories() -> list[dict]:
    from swe.mcp import gateway as gw

    return [{"id": "all", "label": "All"},
            *({"id": c, "label": LABELS.get(c, c.title())} for c in gw.EXPECTED_TYPES)]


def _category(value) -> str:
    from swe.mcp import gateway as gw

    return value if isinstance(value, str) and value in gw.EXPECTED_TYPES else "other"


def can_add_builtin() -> bool:
    """Whether this swe has ``swe mcp gateway add``: it comes with G29."""
    from swe.mcp import gateway_commands as gc

    return callable(getattr(gc, "_add", None))


def derive_state(binary, enabled: bool, reachable: bool) -> str:
    """Which of the page's four situations holds:

    ============= ======================================================
    not_installed no ``warp-gate`` on PATH
    off           warp-gate is there and the gateway is off
    not_answering the gateway is on and nothing answers on its port
    on            the gateway is on and answering
    ============= ======================================================
    """
    if not binary:
        return "not_installed"
    if not enabled:
        return "off"
    return "on" if reachable else "not_answering"


def offers(state: str, mode: str, supported: bool, off: bool, connected: bool) -> dict:
    """What the Connect sheet offers one harness, and the strip's switch
    and catalogue in each state. Written down once and tested for every
    combination (``tests/test_webapp_mcp_gateway.py``). The page's script
    holds no copy: it reads the answers from the payload's ``offers``.

    ``row``: ``unsupported`` (its config takes local servers only),
    ``connected`` (its file holds the entry), ``connect`` (a Connect
    button: single mode, the gateway on, not switched off), ``would``
    (per_server mode or the gateway off: it would connect once the mode
    is single), ``off`` (switched off: Connect turns it back on), and
    ``blocked`` (no warp-gate to ask).
    """
    if not supported:
        row = "unsupported"
    elif state == "not_installed":
        row = "blocked"
    elif connected:
        row = "connected"
    elif off:
        row = "off"
    elif state in ("on", "not_answering") and mode == "single":
        row = "connect"
    else:
        row = "would"
    return {
        "row": row,
        # The strip's switch: warp-gate must be there to install it.
        "switch": state != "not_installed",
        "switch_on": state in ("on", "not_answering"),
        # The catalogue and cards: greyed out while the gateway is off.
        "catalogue_enabled": state in ("on", "not_answering"),
        # The mode is set through warp-gate, with the gateway on or off: off,
        # it is saved alone and takes effect when the gateway is turned on.
        "mode_control": state != "not_installed",
    }


def gate_payload(ctx, pairs: list | None = None) -> dict:
    """The Warp-Gate view's data. Reads only: it never writes a file and
    never starts a gateway."""
    from swe.configuration import CorruptConfigurationError
    from swe.mcp import cli as mcp_cli
    from swe.mcp import gateway as gw
    from swe.mcp import gateway_commands as gc

    registry = _readonly_registry()
    try:
        status = gc.gateway_status()
        marks = gc.current_settings()  # the sign-in marks ``gc.judge_service`` reads
    except CorruptConfigurationError as exc:
        return {"view": "gateway", "state": "unreadable", "error": str(exc), "services": [],
                "catalogue": [], "not_through": [], "connected": [], "categories": _categories(),
                "install": {"command": INSTALL_COMMAND}, "can_add": can_add_builtin()}
    settings = {k: status[k] for k in ("enabled", "port", "mode", "endpoint")}
    binary = status["binary"]
    state = derive_state(binary, status["enabled"], status["reachable"])

    document, error = None, None
    if binary:
        try:
            document, _ = gc._gate_json(["services", "--json"])
        except gc.GateError as exc:
            error = str(exc)
    hub = mcp_cli.get_hub_servers()
    if pairs is None:
        try:
            from swe.webapp.pages import mcp as page

            pairs = page.inventory()[1]
        except (OSError, ValueError):
            pairs = []
    holders = {row["name"]: row.get("harnesses") or [] for row, _ in pairs}

    services, not_through = [], []
    for row in (document or {}).get("services") or []:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        service = _service_row(row, hub, holders, marks)
        (not_through if not service["gateable"] else services).append(service)
    services.sort(key=lambda s: (s["title"] or s["id"]).casefold())
    not_through.sort(key=lambda s: s["id"].casefold())
    catalogue = [{"id": c["id"], "title": c.get("title") or c["id"],
                  "category": _category(c.get("category")),
                  "addable": bool(c.get("addable")), "why_not": c.get("why_not"),
                  "kind": c.get("kind") if isinstance(c.get("kind"), str) else None,
                  "icon": icon_file(c["id"], c.get("icon"))}
                 for c in (document or {}).get("catalogue") or []
                 if isinstance(c, dict) and isinstance(c.get("id"), str)]
    catalogue.sort(key=lambda c: c["title"].casefold())

    connected = gc.connection_rows(registry)
    return {
        "view": "gateway",
        "state": state,
        "machine": (ctx.machine or {}).get("name"),
        "settings": settings,
        "binary": bool(binary),
        "install": {"command": INSTALL_COMMAND},
        "installed": status["installed"],
        "reachable": status["reachable"],
        "error": error or status.get("error"),
        "services": services,
        "catalogue": catalogue,
        "not_through": not_through,
        "connected": connected,
        "connected_count": sum(1 for r in connected if r["connected"]),
        "connectable": sum(1 for r in connected if r["supported"]),
        "would_connect": sum(1 for r in connected if r["supported"] and not r["off"]),
        "hub_conflict": _hub_gate_conflict(hub),
        "categories": _categories(),
        "can_add": can_add_builtin(),
        "offers": {"connect_rows": {r["harness"]: offers(state, settings["mode"], r["supported"],
                                                         r["off"], r["connected"])["row"]
                                    for r in connected},
                   **{k: v for k, v in offers(state, settings["mode"], True, False, False).items()
                      if k != "row"}},
    }


def _count(value) -> int | None:
    """A count warp-gate printed, or None: a bool or anything else is not one."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _service_row(row: dict, hub: dict, holders: dict, settings: dict) -> dict:
    """One warp-gate service row as the page gets it: every field warp-gate
    printed (a key is a name and ``saved``, never a value), the shipped
    mark, and where the hub's entry lives. A service swe cannot share is
    ``gateable: false`` with its reason, so it lands under "Not through the
    gate": warp-gate's own reason, or swe's (``gc.judge_service``) for an
    entry ``swe mcp gateway share`` refuses. A hosted service reached at a
    URL that warp-gate serves is gateable like a stdio server.
    ``settings`` is the gateway's, with the sign-in marks."""
    from swe.mcp import gateway_commands as gc

    row = gc.judge_service(row, hub, settings)
    out = {k: row.get(k) for k in (
        "id", "title", "description", "source", "on", "gateable", "why_not", "state", "error",
        "indexed_at", "expose", "last_call", "kind", "host", "runs")}
    # Counts reach the page's HTML as they are: only a whole number passes.
    for k in ("tools", "tools_unlisted", "calls", "call_errors"):
        out[k] = _count(row.get(k))
    out["keys"] = [{"name": str(k.get("name")), "saved": bool(k.get("saved"))}
                   for k in row.get("keys") or [] if isinstance(k, dict) and k.get("name")]
    out["category"] = _category(row.get("category"))
    out["title"] = out["title"] or out["id"]
    out["icon"] = icon_file(out["id"], row.get("icon"))
    out["in_hub"] = out["id"] in hub
    out["remote"] = _remote_side(row, hub)
    out["places"] = ["swe", *holders.get(out["id"], [])] if out["in_hub"] else []
    return out


def _remote_side(row: dict, hub: dict) -> bool:
    """Whether a service is reached at a URL, for the gateway pane's Local
    and Remote sections: the hub entry (a URL or a command) decides for a
    service in the hub, else its own row does: a host, or the catalogue's
    ``hosted`` kind (``WarpGateSide.of(_:hubRemote:)``)."""
    from swe.mcp.inventory import _is_url

    entry = hub.get(row.get("id"))
    if entry is not None:
        return _is_url(entry)
    return bool(row.get("host")) or row.get("kind") == "hosted"


# ------------------------------------------------------------------ writes


def post(ctx, action: str, body: dict) -> dict:
    if not isinstance(body, dict):
        raise PageError(422, "bad_body", "expected a JSON object")
    handler = {
        "gateway_preview": _preview, "gateway_apply": _apply, "gateway_connect": _connect,
        "gateway_set": _set, "gateway_tools": _tools, "gateway_add_custom": _add_custom,
        "gateway_add": _add_builtin,
    }[action]
    reply = handler(ctx, body)
    if isinstance(reply, dict) and "gate" not in reply and action != "gateway_preview":
        reply["gate"] = gate_payload(ctx)
    return reply


def _text(body: dict, key: str, what: str) -> str:
    value = body.get(key)
    if (not isinstance(value, str) or not value or len(value) > NAME_MAX
            or value.startswith("-") or any(ch in value for ch in "\n\r\x00")):
        raise PageError(422, f"bad_{key}", f"{key} must be {what}")
    return value


def _service_id(body: dict, key: str = "id") -> str:
    from swe.mcp import cli as mcp_cli

    name = _text(body, key, "a service id")
    if name not in mcp_cli.get_hub_servers():
        raise PageError(404, "unknown_service", f"No service named {name}. Refresh and try again.")
    return name


def _parse_change(body: dict) -> dict:
    from swe.mcp import gateway as gw

    change = body.get("change")
    if not isinstance(change, dict) or change.get("kind") not in CHANGES:
        raise PageError(422, "bad_change", f"change.kind must be one of {', '.join(CHANGES)}")
    kind = change["kind"]
    if kind == "mode":
        if change.get("value") not in gw.MODES:
            raise PageError(422, "bad_mode", f"mode must be {' or '.join(gw.MODES)}")
        return {"kind": kind, "value": change["value"]}
    if kind == "service":
        if not isinstance(change.get("on"), bool):
            raise PageError(422, "bad_on", "on must be true or false")
        return {"kind": kind, "id": _service_id(change), "on": change["on"]}
    # The sync a failed change still owes: a service's alone (``id``), and
    # the gateway's own entries alone (``scope: "gateway"``) unless the
    # change's catch-up box was ticked.
    scope = {"scope": "gateway"} if kind == "sync" and change.get("scope") == "gateway" else {}
    if kind == "sync" and change.get("id") is not None:
        return {"kind": kind, "id": _service_id(change), **scope}
    return {"kind": kind, **scope}


def _assume_flags(change: dict) -> list[str]:
    """The dry-run flags that make ``swe mcp sync`` plan from the hub as it
    will read once ``change`` is made (G32): swe changes the gateway
    settings and the ``shared`` flag in memory for that run and writes
    nothing, so a preview shows the sync that follows without the change
    being made."""
    kind = change["kind"]
    if kind == "sync":
        return []  # the sync a failed change still owes: the hub as it is, no assumption
    if kind in ("install", "uninstall"):
        return [f"--assume-gateway={'on' if kind == 'install' else 'off'}"]
    if kind == "mode":
        return [f"--assume-mode={change['value']}"]
    return [f"--assume-{'shared' if change['on'] else 'unshared'}={change['id']}"]


def _service_sync(name: str, gateway_only: bool = False) -> list[str]:
    """``swe mcp sync swe --all --only=NAME --force``'s arguments, or with
    ``gateway_only`` ``--gateway-only`` in place of ``--force``, one
    harness at a time (``_run_sync`` adds the harness)."""
    from swe.webapp.pages import mcp as page

    return [f"--only={page.only_pattern(name)}", *(GATE_SYNC if gateway_only else FULL_SYNC)]


def _with_catch_up(flags: list[str]) -> list[str]:
    """The full sync in place of a ``--gateway-only`` one, narrowed the
    same way: what a ticked catch-up box runs."""
    return [*[f for f in flags if f.startswith("--only=")], *FULL_SYNC]


def _missing_keys(service: str) -> list[str]:
    """The ``${NAME}`` keys in the hub's entry for ``service`` that have no
    saved value (names only, sorted), the ones the sync refuses on."""
    from swe.mcp import cli as mcp_cli
    from swe.mcp.secrets import unresolved_names

    return unresolved_names(mcp_cli.get_hub_servers().get(service, {}))


def _sync_plan(change: dict, settings: dict | None = None) -> tuple[list[str], list[str], str | None]:
    """``(sync flags, the harnesses it runs on, why none)`` for a change.
    Each syncs the gateway's entries alone (``GATE_SYNC``; ``_apply`` swaps
    in the full sync, narrowed the same way, when the sheet's catch-up box
    is ticked). A mode change, an install or an uninstall syncs every
    harness. A
    service switch, with the gateway on, syncs every harness for that one
    service (``--only=NAME --gateway-only``), in either mode: in ``per_server``
    mode it swaps each harness between its own entry and its gateway URL;
    in ``single`` mode turning it off gives each connected harness its own
    copy (warp-gate stops serving it, so the one entry no longer reaches
    it) and turning it on takes out the copies the entry now covers. With
    the gateway off a switch is the hub flag alone: sync writes the same
    either way. So is turning a service off while one of its keys is not
    saved, since the copy could not be written: the note names the keys. A
    ``sync`` change is a service's sync again (``id``), or every server's,
    after a failure: the gateway's entries alone with ``scope: "gateway"``,
    else the full sync (a ticked box, or a service just added)."""
    from swe.mcp import gateway_commands as gc

    settings = settings or gc.current_settings()
    names = [row["harness"] for row in gc.connection_rows(_readonly_registry())]
    kind = change["kind"]
    if kind == "mode" and not settings["enabled"]:
        # `swe mcp gateway mode` names no sync while the gateway is off: the
        # mode changes nothing sync writes until Warp-Gate is turned on.
        return [], [], ("No harness file changes: the gateway is off, so the mode takes effect when "
                        "Warp-Gate is turned on, and that switch shows the sync first.")
    if kind == "service":
        if not settings["enabled"]:
            return [], [], "The gateway is off, so no harness file changes."
        missing = [] if change["on"] else _missing_keys(change["id"])
        if missing:
            # Turning it off would have the sync write the service's own copy
            # into each harness, which needs its keys: with one unsaved, only
            # the hub flag changes and no sync is owed. A normal sync once the
            # key is saved adds the copy.
            return [], [], f"Off. Not added to your harnesses until you save {', '.join(missing)}."
        return _service_sync(change["id"], gateway_only=True), names, None
    scoped = kind != "sync" or change.get("scope") == "gateway"
    if kind == "sync" and change.get("id"):
        return _service_sync(change["id"], gateway_only=scoped), names, None
    return list(GATE_SYNC if scoped else FULL_SYNC), names, None


def _digest(path) -> str | None:
    """A hash of a config file as it is now (None when there is none), for
    the plan's fingerprint. Never sent."""
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def _run_sync(flags: list[str], wanted: list[str], dry_run: bool) -> dict:
    """``_sync`` in process, from the hub to one harness at a time, so a
    run that stops names the harness it stopped at and the ones it never
    reached (``failed``), and a harness that took its write is never
    counted as failed. A harness whose allow rules could not be taken out
    (G36) is one that failed, since a tool the hub now asks about still
    runs there without a prompt; the run goes on to the next harness. The
    reports are merged; a preview stops at the first refusal."""
    from swe.mcp import cli as mcp_cli

    merged = {"source": "swe", "dry_run": dry_run, "selected": [], "targets": [], "missing": {}}
    # A --gateway-only preview also asks what the full sync would change on
    # top, harness by harness (``catch_up``); the first refusal is its error.
    catch_up = ({"targets": [], "error": None}
                if dry_run and "--gateway-only" in flags else None)
    error, failed = None, []
    for i, harness in enumerate(wanted):
        report = {"source": None, "dry_run": dry_run, "selected": [], "targets": [], "missing": {}}
        args = [mcp_cli.HUB_LABEL, harness, *flags, *(["--dry-run"] if dry_run else [])]
        code, out, err = _capture(mcp_cli._sync, args, report)
        if code:
            error = _last_line(out, err) or "swe mcp sync refused."
            if not dry_run:
                failed += [{"harness": h, "error": error} for h in wanted[i:]]
            break
        for stuck in mcp_cli.rules_stuck(report):
            label = mcp_cli.get_tool_config(stuck["harness"]).get("label", stuck["harness"])
            why = mcp_cli.rules_stuck_words([{**stuck, "harness": label,
                                              "path": tilde(Path(stuck["path"]))}])
            failed.append({"harness": stuck["harness"], "error": why})
            error = error or why
        merged["selected"] = merged["selected"] or report["selected"]
        merged["targets"] += report["targets"]
        merged["missing"].update(report.get("missing") or {})
        if "gateway_services" in report:
            merged["gateway_services"] = report["gateway_services"]
        if catch_up is not None and catch_up["error"] is None:
            try:
                more = mcp_cli._catch_up(args, report)
            except Exception as exc:  # a config that will not parse, say
                more = {"targets": [], "error": str(exc) or exc.__class__.__name__}
            if more["error"]:
                catch_up = {"targets": [], "error": more["error"]}
            else:
                catch_up["targets"] += more["targets"]
    if catch_up is not None:
        merged["catch_up"] = catch_up
    return {"report": merged, "error": error, "failed": failed}


def _plan_rows(report: dict) -> list[dict]:
    """The sync report per harness, as the sheet lists it."""
    from swe.mcp import cli as mcp_cli
    from swe.mcp import permissions as mcp_permissions

    rows = []
    for target in report.get("targets") or []:
        name = target["name"]
        try:
            path = tilde(Path(mcp_cli.get_tool_config(name)["path"]))
        except (OSError, KeyError, TypeError):
            path = None
        entry = target.get("gateway_entry")
        changes = bool(target.get("added") or target.get("updated") or target.get("pruned")
                       or entry in ("added", "updated", "removed")
                       or target.get("gateway_removed"))
        # The harness's allow rules (G36), None where it has no rule format:
        # the file that holds them, and what the sync adds and removes.
        # ``unwritable`` is that file when sync could not write it (or, in
        # a preview, read it): ``added`` and ``removed`` then say what was
        # not done.
        rules = target.get("permissions")
        rule_format = mcp_permissions.format_for(name)
        if isinstance(rules, dict) and rule_format is not None:
            stuck_in = rules.get("unwritable")
            try:
                held_in = tilde(rule_format.path(Path(mcp_cli.get_tool_config(name)["path"])))
            except (OSError, KeyError, TypeError):
                held_in = None
            rules = {"path": held_in,
                     "added": rules.get("added") or [], "removed": rules.get("removed") or [],
                     "unwritable": tilde(Path(stuck_in)) if stuck_in else None}
        else:
            rules = None
        rows.append({
            "harness": name, "path": path, "entry": entry, "changes": changes,
            "local_only": target.get("local_only") is True,
            "added": target.get("added") or [], "updated": target.get("updated") or [],
            "pruned": target.get("pruned") or [], "skipped": target.get("skipped") or [],
            "unsupported": target.get("unsupported") or [],
            "services": target.get("gateway_services") or [],
            "removed": target.get("gateway_removed") or [],
            "via_gateway": target.get("via_gateway") or [],
            "rules": rules,
        })
    return rows


def _state_digest(wanted: list[str]) -> dict:
    """What the plan was made from, as hashes: the hub file, the secrets
    store and each harness's config. A forced sync writes the hub's
    definitions over the harnesses' own, so an edit to any of them after
    the preview is a different plan."""
    from swe.mcp import cli as mcp_cli
    from swe.mcp.secrets import load_secrets

    def path_of(harness):
        try:
            return mcp_cli.get_tool_config(harness)["path"]
        except (KeyError, TypeError):
            return None

    try:
        secrets_hash = hashlib.sha256(json.dumps(load_secrets(), sort_keys=True).encode("utf-8")).hexdigest()
    except (OSError, ValueError):
        secrets_hash = None
    return {"hub": _digest(mcp_cli.MCP_SOURCE_FILE), "secrets": secrets_hash,
            "harnesses": {h: _digest(path_of(h)) for h in wanted}}


def _fingerprint(change: dict, plan: dict) -> str:
    material = json.dumps({"change": change, "rows": plan["harnesses"], "error": plan["error"],
                           "catch_up": plan.get("catch_up"), "state": plan.get("state")},
                          sort_keys=True, default=str)
    return hmac.new(_FINGERPRINT_KEY, material.encode("utf-8"), hashlib.sha256).hexdigest()


def _plan(change: dict) -> dict:
    """What the sync after ``change`` would do, from a dry run that assumes
    the change (``_assume_flags``). The write lock is held."""
    flags, wanted, why = _sync_plan(change)
    if not flags:
        plan = {"sync": False, "note": why, "harnesses": [], "files": [], "error": None}
    else:
        result = _run_sync([*flags, *_assume_flags(change)], wanted, dry_run=True)
        rows = _plan_rows(result["report"])
        plan = {"sync": True, "note": None, "harnesses": rows,
                "files": [r["path"] for r in rows if r["changes"] and r["path"]],
                "error": result["error"], "missing": result["report"].get("missing") or {}}
        if "catch_up" in result["report"]:
            # Its own sync is the gateway's entries alone, and the rest a
            # full sync would do is offered apart.
            catch_up = result["report"]["catch_up"]
            plan["services"] = result["report"].get("gateway_services") or []
            plan["catch_up"] = {"error": catch_up["error"], "harnesses": [
                {"harness": row["name"], "added": row["added"], "updated": row["updated"],
                 "removed": row["removed"]} for row in catch_up["targets"]]}
    plan["state"] = _state_digest(wanted)
    plan["change"] = change
    plan["fingerprint"] = _fingerprint(change, plan)
    return plan


def _preview(ctx, body: dict) -> dict:
    change = _parse_change(body)
    if change["kind"] in ("install", "uninstall"):
        _need_binary()
    with CONFIG_LOCK:
        plan = _plan(change)
    # The state it was made from stays on the hub: only its fingerprint leaves.
    return {k: v for k, v in plan.items() if k != "state"}


def _need_binary() -> None:
    from swe.mcp import gateway_commands as gc

    if gc.warp_gate_path() is None:
        raise _refuse("not_installed", gc.NOT_ON_PATH)


def _apply(ctx, body: dict) -> dict:
    """Make the change, then the sync that has to follow. A refusal before
    anything changes is a 409; a sync that fails after the change is a 200
    that names the harnesses it did not reach, since the hub did change.
    So is one that left an allow rule it should have taken out."""
    change = _parse_change(body)
    fingerprint = body.get("fingerprint")
    if not isinstance(fingerprint, str) or not fingerprint:
        raise PageError(422, "no_fingerprint", "Apply needs the fingerprint of a preview.")
    # The sheet's box: also run the catch-up its preview listed, which is
    # the full sync (narrowed the same way) in place of the gateway's
    # entries alone.
    catch_up = body.get("catch_up", False)
    if not isinstance(catch_up, bool):
        raise PageError(422, "bad_catch_up", "catch_up must be true or false")
    if change["kind"] in ("install", "uninstall"):
        _need_binary()
    with CONFIG_LOCK:
        plan = _plan(change)
        if not hmac.compare_digest(fingerprint.encode("utf-8"), plan["fingerprint"].encode("utf-8")):
            raise PageError(409, "plan_changed",
                            "The configs changed since the preview. Preview again before applying.")
        if plan["error"]:
            # The dry run stopped, so the sync after the change would stop
            # the same way and leave a harness holding an entry the change
            # took away. Nothing has changed yet.
            raise PageError(409, "plan_failed", f"The preview could not finish: {plan['error']} "
                                                "Fix that first; nothing was changed.")
        # Which harnesses the sync runs on is settled before the change, from
        # the files as the preview saw them.
        flags, wanted, why = _sync_plan(change)
        if catch_up:
            if plan.get("catch_up") is None:
                raise PageError(422, "no_catch_up", "This change offers no catch-up to run.")
            if plan["catch_up"]["error"]:
                raise PageError(409, "catch_up_failed",
                                f"The full sync would stop: {plan['catch_up']['error']} "
                                "Nothing was changed.")
            flags = _with_catch_up(flags)
        before = _settings_now()
        kind = change["kind"]
        if kind == "service":
            code, _, err = _capture_cli(["share" if change["on"] else "unshare", change["id"]])
            if code:
                raise _refuse("share_refused", err)
        elif kind == "mode":
            code, data, err = _gateway_cli(["mode", change["value"]])
            if code or data is None:
                raise _refuse("mode_refused", err)
        elif kind == "sync":
            pass  # the change was made by an earlier apply; only its sync is owed
        else:
            code, data, err = _gateway_cli([kind])
            if code or data is None:
                raise _refuse(f"{kind}_refused", err)
        result = {"report": None, "error": None, "failed": []}
        drift = _drift(change, before) if flags else None
        if drift:
            # The change did not leave the hub as the preview assumed (a
            # settings edit between the preview and now, or a command that
            # wrote something else), so the sync would write something the
            # sheet never showed. It stops; preview and finish it.
            error = (f"{drift} The sync was not run; preview it again to finish.")
            result = {"report": None, "error": error,
                      "failed": [{"harness": h, "error": error} for h in wanted]}
        elif flags:
            result = _run_sync(flags, wanted, dry_run=False)
    return {"change": change, "sync": bool(flags), "note": why,
            "harnesses": _plan_rows(result["report"]) if result["report"] else [],
            "error": result["error"], "failed": result["failed"]}


def _settings_now() -> dict:
    """The gateway settings and each hub server's ``shared`` flag, as the
    change is checked against them."""
    from swe.mcp import cli as mcp_cli
    from swe.mcp import gateway as gw
    from swe.mcp import gateway_commands as gc

    settings = gc.current_settings()
    return {**{k: settings[k] for k in ("enabled", "port", "mode")},
            "shared": sorted(n for n, cfg in mcp_cli.get_hub_servers().items() if gw.is_shared(cfg))}


def _drift(change: dict, before: dict) -> str | None:
    """Why the hub is not what the preview assumed after ``change`` (None
    when it is): ``before`` with only the change's own difference applied
    must equal the settings now, port and every shared flag included."""
    expected = {**before, "shared": list(before["shared"])}
    kind = change["kind"]
    if kind in ("install", "uninstall"):
        expected["enabled"] = kind == "install"
    elif kind == "mode":
        expected["mode"] = change["value"]
    elif kind == "service":
        names = set(before["shared"])
        (names.add if change["on"] else names.discard)(change["id"])
        expected["shared"] = sorted(names)
    now = _settings_now()
    wrong = [k for k in ("enabled", "mode", "port", "shared") if now[k] != expected[k]]
    if not wrong:
        return None
    words = {"enabled": "whether the gateway is on", "mode": "its mode", "port": "its port",
             "shared": "which services are shared"}
    return f"The hub's settings are not what the preview assumed ({', '.join(words[k] for k in wrong)})."


def _capture_cli(argv: list[str]) -> tuple[int, str, str]:
    from swe.mcp import gateway_commands as gc

    code, out, err = _capture(gc.cmd_gateway, argv)
    return code, out, _last_line(out, err) if code else err


def _connect(ctx, body: dict) -> dict:
    from swe.mcp import gateway_commands as gc

    harnesses = body.get("harnesses")
    connect = body.get("connect")
    if (not isinstance(harnesses, list) or not harnesses or len(harnesses) > 100
            or not all(isinstance(h, str) and 0 < len(h) <= NAME_MAX and not h.startswith("-")
                       for h in harnesses)):
        raise PageError(422, "bad_harnesses", "harnesses must list the harnesses to change")
    if not isinstance(connect, bool):
        raise PageError(422, "bad_connect", "connect must be true or false")
    known = {row["harness"] for row in gc.connection_rows(_readonly_registry())}
    unknown = [h for h in harnesses if h not in known]
    if unknown:
        raise PageError(422, "unknown_harness", f"No harness named {', '.join(unknown)} here.")
    with CONFIG_LOCK:
        code, data, err = _gateway_cli(["connect" if connect else "disconnect", *harnesses])
    if data is None:
        raise _refuse("connect_refused", err)
    return {"action": data.get("action"), "synced": data.get("synced") or [],
            "failed": data.get("failed") or [], "harnesses": data.get("harnesses") or [],
            "targets": data.get("targets") or [], "message": err or None}


def _set(ctx, body: dict) -> dict:
    """``swe mcp gateway set``. Its ``changed`` and ``sync`` are passed on:
    a non-null ``sync`` is the gateway-only run that rewrites the harness
    allow rules (G36), which the page then owes, as after a failed change."""
    from swe.mcp import gateway_commands as gc

    name = _service_id(body)
    expose = body.get("expose")
    if expose not in gc.EXPOSE_VALUES:
        raise PageError(422, "bad_expose", f"expose must be {' or '.join(gc.EXPOSE_VALUES)}")
    with CONFIG_LOCK:
        code, data, err = _gateway_cli(["set", name, f"--expose={expose}"])
    if code or data is None:
        raise _refuse("set_refused", err)
    changed = data.get("changed")
    sync = data.get("sync")
    return {"service": name, "expose": data.get("expose") or expose,
            "changed": [c for c in changed if isinstance(c, str)] if isinstance(changed, list) else [],
            "sync": sync if isinstance(sync, str) and sync else None}


def _tools(ctx, body: dict) -> dict:
    """A service's tools as warp-gate lists them. ``refresh`` has warp-gate
    list them again first, which may start the service."""
    from swe.mcp import gateway_commands as gc

    name = _service_id(body)
    refresh = body.get("refresh", False)
    if not isinstance(refresh, bool):
        raise PageError(422, "bad_refresh", "refresh must be true or false")
    argv = ["tools", name, "--json", *(["--refresh"] if refresh else [])]
    try:
        data, status = gc._gate_json(argv, gc._SLOW_TIMEOUT_S if refresh else gc._TIMEOUT_S)
    except gc.GateError as exc:
        raise _refuse("tools_failed", str(exc)) from exc
    tools = data.get("tools")
    return {"service": name, "indexed_at": data.get("indexed_at"), "stale": bool(data.get("stale")),
            "error": data.get("error"), "failed": bool(status),
            "tools": None if tools is None else [
                {"name": str(t.get("name")), "description": str(t.get("description") or ""),
                 "read_only": t.get("read_only") is True}
                for t in tools if isinstance(t, dict) and t.get("name")]}


def _add_custom(ctx, body: dict) -> dict:
    """Add custom service: the hub entry through the page's Add server (so
    ``swe mcp add``'s own checks), its keys as ``${NAME}`` env references
    to set afterwards, then ``swe mcp gateway share`` unless the service
    keeps state per session."""
    from swe.webapp.pages import mcp as page

    name, words, keys = body.get("name"), body.get("command"), body.get("keys", [])
    stateful = body.get("stateful", False)
    if not isinstance(stateful, bool):
        raise PageError(422, "bad_stateful", "stateful must be true or false")
    if (not isinstance(keys, list) or len(keys) > KEYS_MAX
            or not all(isinstance(k, str) and _KEY_RE.fullmatch(k) and len(k) <= NAME_MAX for k in keys)):
        raise PageError(422, "bad_keys", "Each key is a name such as MCP_NOTES_TOKEN: "
                                         "letters, digits and underscores.")
    request = {"name": name, "kind": "command", "command": words, "targets": [], "force": False,
               "vars": [{"key": k, "value": "${" + k + "}", "secret": False}
                        for k in dict.fromkeys(keys)]}
    page._add(ctx, request)  # raises PageError with swe's own reasons
    shared, share_error = False, None
    if not stateful:
        with CONFIG_LOCK:
            code, _, err = _capture_cli(["share", name])
        shared = not code
        share_error = err if code else None
    return {"name": name, "shared": shared, "share_error": share_error}


def _add_builtin(ctx, body: dict) -> dict:
    """Add or update a built-in service: ``swe mcp gateway add|update <id>``,
    which pulls and builds its code (warp-gate's G13)."""
    if not can_add_builtin():
        raise PageError(404, "unavailable", "This swe has no `swe mcp gateway add` yet.")
    service = _text(body, "id", "a catalogue id")
    verb = body.get("verb", "add")
    if verb not in ("add", "update"):
        raise PageError(422, "bad_verb", "verb must be add or update")
    with CONFIG_LOCK:
        code, data, err = _gateway_cli([verb, service])
    if code:
        raise _refuse("add_failed", err)
    return {"service": service, "verb": verb, "result": data}

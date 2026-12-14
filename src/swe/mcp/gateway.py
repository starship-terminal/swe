"""Which hub servers the MCP gateway runs, and what sync writes for them.

Every harness session starts its own copy of every stdio server it is
configured with: a dozen Claude Code sessions with 17 servers each is
about 200 processes and 8 GB. A server that keeps no per-session state
(an API client: GitHub, Linear, Notion, Brave) can run once and serve
them all. The gateway daemon does that — the standalone ``warp-gate``
package (``starship-terminal/warp-gate``), which starts each shared
server once and serves it as streamable HTTP on 127.0.0.1 — and
``swe mcp sync`` points harnesses at that URL instead of the command.

A server is shared only when its hub entry says ``"shared": true``
(``swe mcp gateway share``); a browser or REPL server keeps state per
session and stays stdio. warp-gate also serves a shared entry reached at
a URL (a hosted service its ``add`` writes as ``{"url": ...,
"shared": true}``, or one ``share`` marks): it holds the one upstream session, and for a service
it signs in to (``gateway.services.<name>.auth: "oauth"``) the only
token, so a harness can reach that service through the gateway alone.
The gateway's own settings sit beside the servers in mcp.json:

    {"gateway": {"enabled": true, "port": 8478, "mode": "per_server"},
     "mcpServers": {...}}

``enabled`` is set by ``warp-gate install`` and cleared by
``warp-gate uninstall``, so sync never points a harness at a gateway
that isn't installed. ``mode`` says what sync writes: ``per_server`` is
one ``/mcp/<name>`` entry per shared server, ``single`` is one entry
named ``warp-gate`` at ``/mcp``. A warp-gate that serves each harness
only what is not on its off list (``swe.disabled.<harness>``, warp-gate's
G22) says so on ``/health``, and then the entry names the harness:
``/mcp?for=<harness>``. ``token: true`` means warp-gate wants
``Authorization: Bearer <token>`` on every request, the token being the
contents of warp-gate's token file, so sync writes that header into
every gateway entry. warp-gate keeps more keys there (``idle_minutes``,
``services``); swe reads only these four and each service's ``auth``
marker, and must never drop the rest when it saves. Logic only: callers
print.

Hub entries carry a second swe-side flag, ``type``: a free-form label
(``swe mcp set-type``) grouping servers ("dev", "research", ...). It is
metadata like ``shared`` — a harness never receives it — except that
``type`` is also the SSE transport marker on a URL server, so the
transport words stay reserved for the wire and ``without_flags`` strips
any other ``type``.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import stat
import string
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlsplit

GATEWAY_KEY = "gateway"
SHARED_KEY = "shared"
# The hub entry's label key. ``type`` is also the transport marker on a
# URL server — sync writes "sse" — so only a value outside
# ``TRANSPORT_TYPES`` is a label.
TYPE_KEY = "type"
TRANSPORT_TYPES = frozenset({"stdio", "sse", "http", "local", "remote"})
# The labels ``swe mcp set-type`` offers in help and completion; the field
# itself accepts any word that is not a transport marker.
EXPECTED_TYPES = ("dev", "productivity", "research", "social", "search", "other")
HOST = "127.0.0.1"
# Beside the remote hub's 8477.
DEFAULT_PORT = 8478
PATH_PREFIX = "/mcp/"
MODE_KEY = "mode"
DEFAULT_MODE = "per_server"
MODES = (DEFAULT_MODE, "single")
# The one entry a harness holds in ``single`` mode, and the path it points
# at. swe reserves the name: it is never a hub server.
GATE_NAME = "warp-gate"
SINGLE_PATH = "/mcp"
# warp-gate's G22: ``/mcp?for=<harness>`` serves that harness only the
# services it is given (those not on ``swe.disabled.<harness>``). A
# gateway that can says so in ``features`` on ``/health``; one with no
# ``features`` predates it and serves every service whatever the query.
FOR_PARAM = "for"
HARNESS_FEATURE = "harness"
HEALTH_PATH = "/health"
# warp-gate's ``gateway.HARNESS_RE``: what it accepts as ``for``.
HARNESS_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# warp-gate re-reads the manifest at most every 2 s (its RELOAD_EVERY_S),
# when a request or ``/status`` asks. Waiting a little longer, then asking
# ``/status``, means the off list just written is the one it serves from.
STATUS_PATH = "/status"
RELOAD_WAIT_S = 2.2
TOKEN_KEY = "token"
# ``gateway.services.<name>.auth: "oauth"``: warp-gate runs that URL
# service's sign-in itself (its G16), so a harness's own ``oauth`` key on
# the entry no longer keeps it off the gateway.
SERVICES_KEY = "services"
AUTH_OAUTH = "oauth"
# warp-gate's state dir and its access token file (warp-gate's G10):
# ``$WARP_GATE_HOME/token``, else ``~/.warp-gate/token``. swe only reads it.
STATE_DIR_ENV = "WARP_GATE_HOME"
TOKEN_FILE = "token"
AUTH_HEADER = "Authorization"
# What warp-gate accepts as a token file: one token of 32 characters or
# more, the file no bigger than 4096 bytes.
_TOKEN_MIN = 32
_TOKEN_FILE_MAX = 4096
_TOKEN_CHARS = frozenset(string.ascii_letters + string.digits + string.punctuation)

# Names that point at a server holding per-session state. Sharing one
# would hand every session the same browser or REPL, so ``share`` refuses
# them unless told otherwise.
STATEFUL_HINTS = ("playwright", "puppeteer", "browser", "chrome",
                  "computer-use", "computer_use", "repl")


def settings_of(hub_data: dict | None) -> dict:
    """``{"enabled": bool, "port": int, "mode": str, "oauth": [name, ...]}``
    from mcp.json's ``gateway`` key. A ``mode`` that is absent or not
    ``single`` reads as ``per_server``, the same rule warp-gate applies.
    ``oauth`` lists the services whose sign-in warp-gate runs."""
    raw = (hub_data or {}).get(GATEWAY_KEY)
    raw = raw if isinstance(raw, dict) else {}
    port = raw.get("port")
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        port = DEFAULT_PORT
    mode = raw.get(MODE_KEY)
    services = raw.get(SERVICES_KEY)
    services = services if isinstance(services, dict) else {}
    return {"enabled": raw.get("enabled") is True, "port": port,
            "mode": mode if isinstance(mode, str) and mode in MODES else DEFAULT_MODE,
            AUTH_OAUTH: sorted(n for n, v in services.items()
                               if isinstance(v, dict) and v.get("auth") == AUTH_OAUTH)}


def token_on(hub_data: dict | None) -> bool:
    """Whether mcp.json's ``gateway.token`` asks for the access token:
    only the JSON value ``true`` turns it on, as in warp-gate."""
    raw = (hub_data or {}).get(GATEWAY_KEY)
    return isinstance(raw, dict) and raw.get(TOKEN_KEY) is True


def token_path(home: Path | None = None) -> Path:
    """warp-gate's access token file: ``$WARP_GATE_HOME/token``, else
    ``<home>/.warp-gate/token`` (``home`` defaults to the user's). There is
    no variable for the file alone."""
    state = os.environ.get(STATE_DIR_ENV)
    base = Path(state).expanduser() if state else (home or Path.home()) / ".warp-gate"
    return base / TOKEN_FILE


def read_token(path: Path | None = None) -> str | None:
    """The token warp-gate checks, or None when the file is missing,
    unreadable, too big, or holds no single token of 32 characters or
    more. The value is a secret: never print it or put it in a message."""
    path = path or token_path()
    try:
        # Non-blocking, so a FIFO at the path cannot hang the run; only a
        # regular file counts, read at most one byte past the limit.
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        raw = os.read(fd, _TOKEN_FILE_MAX + 1)
        if len(raw) > _TOKEN_FILE_MAX:
            return None
        text = raw.decode("ascii")
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)
    token = text.strip()
    if len(token) < _TOKEN_MIN or any(ch not in _TOKEN_CHARS for ch in token):
        return None
    return token


def auth_header(token: str) -> dict:
    return {AUTH_HEADER: f"Bearer {token}"}


def with_token(canonical: dict, token: str | None) -> dict:
    """A gateway entry with its ``Authorization`` header set to ``token``.
    Every other header stays. With no token the entry comes back as it
    is: swe does not take out a header it cannot tell it wrote."""
    out = dict(canonical)
    if not token:
        return out
    headers = {k: v for k, v in (out.get("headers") or {}).items()
               if k.lower() != AUTH_HEADER.lower()}
    if token:
        headers.update(auth_header(token))
    if headers:
        out["headers"] = headers
    else:
        out.pop("headers", None)
    return out


def strip_token(canonical: dict) -> dict:
    """``canonical`` without an ``Authorization`` header. For a copy of a
    gateway entry that is kept somewhere else (a switched-off server's
    stash, an adoption): the token belongs in harness files only, and
    sync writes it again."""
    out = dict(canonical)
    for key in ("headers", "http_headers"):
        value = out.get(key)
        if isinstance(value, dict):
            kept = {k: v for k, v in value.items() if k.lower() != AUTH_HEADER.lower()}
            if kept:
                out[key] = kept
            else:
                out.pop(key)
    return out


def token_of(canonical) -> str | None:
    """The bearer token a harness's gateway entry sends, or None."""
    if not isinstance(canonical, dict):
        return None
    for key, value in (canonical.get("headers") or {}).items():
        if key.lower() == AUTH_HEADER.lower() and isinstance(value, str):
            scheme, _, token = value.partition(" ")
            if scheme.lower() == "bearer" and token:
                return token
    return None


def is_shared(server) -> bool:
    return isinstance(server, dict) and server.get(SHARED_KEY) is True


def label_of(server) -> str | None:
    """The hub entry's ``type`` label, or None.

    Swe-side metadata like ``shared``: trimmed, free-form, and never
    written into a harness config. A value in ``TRANSPORT_TYPES`` is the
    wire marker (a URL server's "sse"), not a label.
    """
    if not isinstance(server, dict):
        return None
    value = server.get(TYPE_KEY)
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or value.lower() in TRANSPORT_TYPES:
        return None
    return value


def is_transport_marked(server) -> bool:
    """Whether the entry's ``type`` is a live wire marker — a URL server
    tagged ``sse``, the one ``type`` value the canonical shape keeps and
    sync writes. Everywhere else a ``type`` is swe-side: a label, or dead
    weight a label may overwrite."""
    return (isinstance(server, dict) and bool(server.get("url"))
            and str(server.get(TYPE_KEY, "")).strip().lower() == "sse")


def without_flags(server):
    """The hub entry minus the swe-side flags: what a harness would hold.

    ``shared`` never leaves the hub, and neither does a ``type`` label —
    only the "sse" marker on a URL server is wire data sync writes.
    """
    if not isinstance(server, dict):
        return server
    out = {k: v for k, v in server.items() if k != SHARED_KEY}
    if not is_transport_marked(out):
        out.pop(TYPE_KEY, None)
    return out


def gate_shaped(server) -> bool:
    """Whether a hub entry is one a ``/mcp/<name>`` entry can stand for:
    a command and no url (a stdio server warp-gate starts), or a url and
    no command (a service warp-gate reaches at that URL)."""
    return (isinstance(server, dict)
            and bool(server.get("command")) != bool(server.get("url")))


def served(server, settings: dict, name: str | None = None) -> bool:
    """Whether warp-gate serves this hub entry while it runs, whatever
    ``enabled`` says: a shared entry it can start or reach.

    A URL entry is left out when it is marked ``type: sse`` (warp-gate
    speaks streamable HTTP only) or carries a harness's own ``oauth``
    key, unless warp-gate runs that service's sign-in (``name`` in
    ``settings["oauth"]``). Both rules are warp-gate's own
    (``remote.entry_reason``).
    """
    if not (is_shared(server) and gate_shaped(server)):
        return False
    if server.get("command"):
        return True
    if is_transport_marked(server):
        return False
    marked = name is not None and name in (settings.get(AUTH_OAUTH) or ())
    return marked or server.get("oauth") in (None, False)


def unservable(server, settings: dict, name: str | None = None) -> str | None:
    """Why warp-gate would not serve this hub entry once shared, as the
    word the Warp-Gate views use; None when it would (``served``).

    ``invalid`` for an entry with both a command and a url or neither,
    ``sse`` for a URL entry marked ``type: sse``, ``oauth`` for one with a
    harness's own ``oauth`` key that warp-gate does not sign in to.
    ``share`` refuses an entry with a reason, and the views list it under
    "Not through the gate" with it.
    """
    if not gate_shaped(server):
        return "invalid"
    if served({**server, SHARED_KEY: True}, settings, name):
        return None
    # warp-gate's order (``remote.entry_reason``): an unmarked ``oauth``
    # key first, so both name the same reason.
    marked = name is not None and name in (settings.get(AUTH_OAUTH) or ())
    return "oauth" if not marked and server.get("oauth") not in (None, False) else "sse"


def unservable_words(word: str, name: str, server=None) -> str:
    """``unservable``'s word for hub entry ``name``, as a sentence's end."""
    if word == "sse":
        return "uses the old SSE transport; warp-gate serves only streamable HTTP"
    if word == "oauth":
        return ("needs an OAuth sign-in that warp-gate does not run for it yet: "
                f"sign in with warp-gate login {name}")
    both = isinstance(server, dict) and server.get("command") and server.get("url")
    return "has both a command and a url" if both else "has no command or url"


def runs_on_gateway(server, settings: dict, name: str | None = None) -> bool:
    """Whether sync points harnesses at the gateway for this hub entry:
    the gateway is on and serves it (``served``). ``name`` is the entry's
    name in the hub, for warp-gate's sign-in marker."""
    return settings.get("enabled") is True and served(server, settings, name)


def url_for(name: str, port: int) -> str:
    return f"http://{HOST}:{port}{PATH_PREFIX}{name}"


def entry_for(name: str, port: int, token: str | None = None) -> dict:
    """The canonical definition sync writes for a server on the gateway,
    with the access token's header when the gateway asks for one."""
    return with_token({"url": url_for(name, port)}, token)


def _loopback_path(canonical) -> str | None:
    """The path of a canonical definition that is a URL on the gateway's
    host, any port, query included; None for anything else."""
    if not isinstance(canonical, dict) or canonical.get("command"):
        return None
    url = canonical.get("url")
    if not isinstance(url, str):
        return None
    head = f"http://{HOST}:"
    if not url.startswith(head):
        return None
    port, sep, path = url[len(head):].partition("/")
    return "/" + path if port.isdigit() and sep == "/" else None


def loopback_port(canonical) -> int | None:
    """The port of a canonical definition that is a URL on the gateway's
    host; None for anything else."""
    if not isinstance(canonical, dict) or canonical.get("command"):
        return None
    url = canonical.get("url")
    head = f"http://{HOST}:"
    if not isinstance(url, str) or not url.startswith(head):
        return None
    port, sep, _ = url[len(head):].partition("/")
    # ASCII digits only: ``isdigit`` also takes "²", which ``int`` refuses.
    if not (port.isascii() and port.isdigit() and sep == "/"):
        return None
    try:
        return int(port)
    except ValueError:  # longer than int() takes
        return None


def is_gateway_entry(name: str, canonical, settings: dict | None = None) -> bool:
    """Whether a harness's canonical definition is a gateway URL for ``name``.

    Any loopback port counts, not just today's: a harness can still hold
    the URL from before a port change, until it is synced again.
    """
    return _loopback_path(canonical) == PATH_PREFIX + name


def is_harness_name(name) -> bool:
    """Whether warp-gate takes ``name`` as ``for``: 1 to 64 letters,
    digits, ``.``, ``_`` and ``-``, starting with a letter or a digit."""
    return isinstance(name, str) and HARNESS_RE.fullmatch(name) is not None


def single_url(port: int, harness: str | None = None) -> str:
    """The gateway's one endpoint. Named for ``harness``
    (``/mcp?for=<harness>``, warp-gate's G22) it serves that harness only
    the services it is given; plain, every shared server. A name warp-gate
    would refuse gets the plain URL."""
    url = f"http://{HOST}:{port}{SINGLE_PATH}"
    return f"{url}?{FOR_PARAM}={harness}" if is_harness_name(harness) else url


def single_entry(port: int, token: str | None = None, harness: str | None = None) -> dict:
    """The canonical definition of the one ``warp-gate`` entry, named for
    ``harness`` when given, with the access token's header when the
    gateway asks for one."""
    return with_token({"url": single_url(port, harness)}, token)


def is_single_entry(canonical) -> bool:
    """Whether a harness's canonical definition is the gateway's one
    endpoint as swe writes it: no query, or one that holds ``for`` alone
    (named for a harness, or a ``for`` warp-gate would refuse, which sync
    then writes again). Any loopback port counts, as for
    ``is_gateway_entry``. A loopback ``/mcp`` with any other query is not
    swe's: it is the harness's own server under the name."""
    path = _loopback_path(canonical)
    if path is None:
        return False
    head, _, query = path.partition("?")
    if head not in (SINGLE_PATH, SINGLE_PATH + "/"):
        return False
    pairs = parse_qsl(query, keep_blank_values=True)
    return all(key == FOR_PARAM for key, _ in pairs) and (bool(pairs) or not query)


def entry_harness(canonical) -> str | None:
    """The harness a ``warp-gate`` entry names (``/mcp?for=<harness>``), or
    None: a plain entry, another query, or a ``for`` that is empty, given
    twice or of a shape warp-gate refuses."""
    if not is_single_entry(canonical):
        return None
    values = parse_qs(urlsplit(canonical["url"]).query, keep_blank_values=True).get(FOR_PARAM)
    if not values or len(values) != 1 or not is_harness_name(values[0]):
        return None
    return values[0]


def entry_port(canonical) -> int | None:
    """The loopback port a ``warp-gate`` entry goes to, or None when it is
    not one. An entry left on an old port after a port change still goes
    there until a sync rewrites it."""
    if not is_single_entry(canonical):
        return None
    try:
        return urlsplit(canonical["url"]).port
    except ValueError:
        return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects: a listener on the gateway's port that sends the
    request elsewhere must not get the access token sent on with it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _loopback_opener():
    """An opener for the gateway's own loopback endpoints: no proxy (one
    configured without a loopback bypass would see the access token in
    cleartext) and no redirect."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def health_features(port: int, timeout: float = 1.0) -> list[str] | None:
    """What the gateway on ``port`` says it can do (``/health``'s
    ``features``): a list, empty for a gateway that predates them, or None
    when nothing answers with a JSON object. ``/health`` needs no token."""
    try:
        with _loopback_opener().open(f"http://{HOST}:{port}{HEALTH_PATH}",
                                     timeout=timeout) as resp:
            body = json.loads(resp.read() or b"null")
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        # HTTPException: a body cut short (IncompleteRead) answers nothing.
        return None
    if not isinstance(body, dict):
        return None
    features = body.get("features")
    return [f for f in features if isinstance(f, str)] if isinstance(features, list) else []


def wait_for_reload(port: int, token: str | None = None) -> bool:
    """Wait until the gateway on ``port`` serves from the manifest as it is
    now: past its reload interval, then ``/status``, which re-reads it.
    True only when ``/status`` answered, which confirms the reload. A grant
    that widens what a harness may run unasked is written only after a
    confirmed reload, so a service just withheld is never reached under
    it; on False the caller writes no such grant."""
    time.sleep(RELOAD_WAIT_S)
    headers = auth_header(token) if token else {}
    request = urllib.request.Request(f"http://{HOST}:{port}{STATUS_PATH}", headers=headers)
    try:
        with _loopback_opener().open(request, timeout=5.0) as resp:
            resp.read()
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
        return False


def filters_by_harness(features: list[str] | None) -> bool | None:
    """Whether a gateway serves each harness its own services: True when
    ``features`` lists ``harness``, False when it answered without it,
    None when it did not answer."""
    return None if features is None else HARNESS_FEATURE in features


def matches_hub(name: str, hub_server, canonical, settings: dict) -> bool:
    """Whether a harness's definition is what sync writes for the hub's.

    That is the hub's own definition, or a gateway URL for a hub server
    the gateway can stand in for (``gate_shaped``). ``discover`` uses it so
    a synced gateway URL never reads as an edit to pull back into the hub.
    That holds after ``unshare``, ``uninstall`` or a port change too, until
    the harness is synced back: importing the URL would replace the
    command, or a hosted service's own URL, with a URL that points at the
    gateway, which runs that very command or calls that very URL.
    """
    if without_flags(hub_server) == canonical:
        return True
    return gate_shaped(hub_server) and is_gateway_entry(name, canonical, settings)


def looks_stateful(name: str, server) -> bool:
    text = name.lower()
    if isinstance(server, dict):
        text += " " + str(server.get("command", "")).lower()
        text += " " + " ".join(str(a).lower() for a in server.get("args") or [])
    return any(hint in text for hint in STATEFUL_HINTS)

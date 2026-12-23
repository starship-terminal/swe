"""Keeps the demo's server away from the person building it.

Everything the demo bundle holds is recorded from a real hub, so the hub must
have nothing real to read. ``environment`` is the whole environment its
processes get (nothing is inherited), and ``install`` is called before any
``swe`` module is imported. It

- refuses to run unless HOME is a folder ``sample.py`` made (a marker file),
- answers the machine's name, user and system with invented ones,
- hides every file outside the sample, this checkout and Python's own
  folders: opening, listing or looking one up reads as missing, so neither
  this home nor the tools installed here can show,
- refuses every network connection but loopback, and every program but the
  stand-ins in the sample's ``bin`` and git,
- answers the few feeds the pages read (service status) with invented ones.

What it refuses is written to ``guard.log`` beside the sample.
"""

from __future__ import annotations

import io
import json
import os
import platform
import pwd
import shutil
import socket
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MARKER = "DEMO-SAMPLE.txt"
USER = "robin"
HOSTNAME = "quill-hub"
# How the sample's paths read in the bundle, whatever folder it was built in.
SHOWN_HOME = f"/home/{USER}"

# Set by install(): checked again by the recorder on every answer.
REAL_USER = pwd.getpwuid(os.getuid()).pw_name
REAL_HOME = pwd.getpwuid(os.getuid()).pw_dir
REAL_HOST = socket.gethostname()

# The system files Python itself needs. Nothing here says what is installed.
_SYSTEM = ("/dev", "/usr/share/zoneinfo", "/usr/lib", "/lib", "/lib64", "/System", "/var/db/timezone",
           "/private/var/db/timezone", "/etc/localtime", "/private/etc/localtime")


def home_of(root: Path) -> Path:
    return root / "home" / USER


def environment(root: Path) -> dict[str, str]:
    """The only variables a demo process gets."""
    return {
        "HOME": str(home_of(root)),
        "PATH": str(root / "bin"),
        "USER": USER, "LOGNAME": USER,
        "SHELL": "/bin/sh", "TERM": "dumb", "LANG": "en_US.UTF-8", "TZ": "UTC",
        "TMPDIR": str(root / "tmp"),
        "PYTHONPATH": str(REPO / "src"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "SWE_MACHINE_NAME": HOSTNAME,
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        "DEMO_ROOT": str(root),
    }


def _under(path: str, roots) -> bool:
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def install() -> Path:
    """Close this process in; returns the demo's root folder."""
    root = Path(os.environ.get("DEMO_ROOT") or "/nonexistent")
    if not (root / MARKER).is_file() or Path.home() != home_of(root):
        sys.exit("demo: HOME is not a folder tools/demo/build.py made; refusing to run.")
    if _under(str(root), [str(Path(REAL_HOME) / ".swe"), str(Path(REAL_HOME) / ".claude")]):
        sys.exit("demo: the sample may not be built inside a real harness folder.")

    allowed = [str(root), os.path.realpath(root), str(REPO), *_SYSTEM]
    allowed += {os.path.realpath(p) for p in (sys.prefix, sys.base_prefix, sys.exec_prefix, os.path.dirname(os.__file__))}
    allowed += [sys.prefix, sys.base_prefix]
    # Resolving an allowed path looks at each folder above it.
    above = {str(parent) for path in allowed for parent in Path(path).parents}
    bins = os.path.realpath(root / "bin")
    log = open(root / "guard.log", "a", buffering=1, encoding="utf-8")  # noqa: SIM115 - open for the process's life
    seen: set[str] = set()
    busy = threading.local()

    def refuse(what: str) -> None:
        if what not in seen:
            seen.add(what)
            log.write(what + "\n")

    def hook(event: str, args: tuple) -> None:
        if getattr(busy, "on", False) or event not in _WATCHED:
            return
        busy.on = True
        try:
            if event in ("open", "os.listdir", "os.scandir", "sqlite3.connect"):
                path = args[0]
                if path is None:
                    path = "."
                if isinstance(path, int) or path in (":memory:", b":memory:", ""):
                    return
                path = os.fsdecode(path)
                if path.startswith("file:"):
                    path = urllib.request.url2pathname(path[5:].split("?")[0])
                    path = "/" + path.lstrip("/")
                real = os.path.realpath(path)
                if not _under(os.path.abspath(path), allowed) or not _under(real, allowed):
                    refuse(f"{event} {path}")
                    raise FileNotFoundError(2, "No such file or directory", path)
            elif event == "subprocess.Popen":
                name = os.fsdecode(args[0])
                found = name if "/" in name else shutil.which(name, path=str(root / "bin"))
                if not found or not (_under(os.path.realpath(found), [bins])
                                     or os.path.dirname(os.path.abspath(found)) == str(root / "bin")):
                    refuse(f"run {name}")
                    raise FileNotFoundError(2, "No such file or directory", name)
            elif event == "socket.connect":
                address = args[1]
                if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
                    refuse(f"connect {address[0]}")
                    raise ConnectionRefusedError("the demo has no network")
            elif event == "socket.getaddrinfo" and args[0] not in ("127.0.0.1", "::1", "localhost", None):
                refuse(f"resolve {args[0]}")
                raise socket.gaierror(8, "the demo has no network")
        finally:
            busy.on = False

    def hidden(path) -> bool:
        if isinstance(path, int):
            return False
        text = os.path.abspath(os.fsdecode(path))
        return text not in above and not _under(text, allowed)

    def closed(name: str, missing) -> None:
        """Wrap one ``os`` lookup, which raises no audit event."""
        real = getattr(os, name)

        def look(path, *args, **kwargs):
            if kwargs.get("dir_fd") is None and hidden(path):
                refuse(f"{name} {os.fsdecode(path)}")
                return missing(path)
            return real(path, *args, **kwargs)
        setattr(os, name, look)

    def absent(path):
        raise FileNotFoundError(2, "No such file or directory", path)

    _invent(root)
    for name in ("stat", "lstat", "readlink"):
        closed(name, absent)
    closed("access", lambda _path: False)
    sys.addaudithook(hook)
    return root


_WATCHED = {"open", "os.listdir", "os.scandir", "sqlite3.connect", "subprocess.Popen",
            "socket.connect", "socket.getaddrinfo"}


def _invent(root: Path) -> None:
    """This machine's identity and the outside feeds, made up."""
    entry = pwd.struct_passwd((USER, "x", os.getuid(), os.getgid(), "Robin", str(home_of(root)), "/bin/sh"))
    pwd.getpwuid = lambda _uid: entry
    pwd.getpwnam = lambda _name: entry
    socket.gethostname = lambda: HOSTNAME
    platform.node = lambda: HOSTNAME
    # The sample machine is a small Linux box, wherever the bundle is built.
    platform.system = lambda: "Linux"
    platform.release = lambda: "6.12.0"
    platform.machine = lambda: "x86_64"
    platform.platform = lambda *a, **k: "Linux-6.12.0-x86_64"
    urllib.request.urlopen = _urlopen


class _Answer(io.BytesIO):
    status = 200
    headers: dict = {}


def _urlopen(req, *_args, **_kwargs):
    """Every service reads operational: the demo never claims a real company
    is having an incident. Anything else has no network."""
    url = req if isinstance(req, str) else req.full_url
    if url.endswith("/summary.json"):
        body = {"status": {"indicator": "none", "description": "All Systems Operational"},
                "components": [], "incidents": [], "scheduled_maintenances": []}
    elif url.endswith("/incidents.json"):
        body = []
    else:
        raise urllib.error.URLError("the demo has no network")
    return _Answer(json.dumps(body).encode())

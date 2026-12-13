"""A stand-in for the ``warp-gate`` binary, for the ``swe mcp gateway`` tests.

swe runs whatever ``warp-gate`` PATH finds, so the tests put a launcher
for this file on a throwaway PATH. It never touches launchd or a port.

``FAKE_WARP_GATE_DIR`` names a folder it works from:

- every run appends its argv to ``calls.jsonl`` there;
- ``reply.json``, when present, maps a subcommand to
  ``{"stdout": ..., "stderr": ..., "code": ...}`` and wins over everything
  below, so a test can make any command fail or print anything;
- ``services`` and ``tools`` print the real warp-gate output captured
  under ``tests/fixtures/warp_gate/`` (``<command>-output.json`` and
  ``.txt``; a file named ``tools.json`` is one .gitignore drops);
- ``mode``, ``set``, ``install`` and ``uninstall`` edit the ``gateway``
  key of the ``--manifest`` file the way warp-gate does: only the key
  they mean to change; ``set --json`` reports the service's ``expose``,
  ``reads`` and ``writes`` with warp-gate's defaults filled in;
- ``add <id>`` writes the hub entry a pulled built-in service gets
  (its progress on stderr, the result alone on stdout), and ``update
  <id>`` answers as a checkout that moved to a new commit;
- ``login <id>`` and ``logout <id>`` answer as warp-gate's sign-in does
  (its G15 "Explicit sign-in state" and the ``--events`` contract): the
  steps, then one declared state and its exit status, as text, as one
  ``--json`` document (the steps on stderr) or as ``--events`` JSON
  Lines. ``sign-in.json`` in the work folder steers it:
  ``{"fail": "<step id>"}`` fails that step, ``{"wait": true}`` holds
  the browser step (after writing ``waiting`` in the work folder) until
  a ``proceed`` file appears or SIGINT/SIGTERM stops the run, which then
  ends ``stopped`` with exit 130. An id that is not in the manifest ends
  ``not signed in`` before step 1.
"""

import signal

# A stop that comes while the fake is still starting is held, and ends the
# run once the sign-in's own handlers are in.
_EARLY: list[int] = []
for _signum in (signal.SIGINT, signal.SIGTERM):
    signal.signal(_signum, lambda signum, _frame: _EARLY.append(signum))

import json  # noqa: E402
import os  # noqa: E402
import pathlib  # noqa: E402
import sys  # noqa: E402
import time  # noqa: E402

CAPTURED = pathlib.Path(__file__).resolve().parent / "warp_gate"
KNOWN = ("services", "tools", "set", "mode", "install", "uninstall", "add", "update",
         "login", "logout")
CHECKOUTS = "/srv/checkouts"
# What ``set`` reports for a setting the service has none stored for.
SET_DEFAULTS = {"expose": "on_demand", "reads": "allow", "writes": "ask"}


def main(argv: list[str]) -> int:
    work = pathlib.Path(os.environ["FAKE_WARP_GATE_DIR"])
    with (work / "calls.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(argv) + "\n")
    sub = argv[0] if argv else ""
    manifest = next((pathlib.Path(a.split("=", 1)[1]) for a in argv
                     if a.startswith("--manifest=")), None)
    plain = [a for a in argv[1:] if not a.startswith("-")]
    as_json = "--json" in argv

    reply_file = work / "reply.json"
    if reply_file.exists():
        reply = json.loads(reply_file.read_text()).get(sub)
        if reply is not None:
            sys.stdout.write(reply.get("stdout", ""))
            sys.stderr.write(reply.get("stderr", ""))
            return reply.get("code", 0)

    if sub not in KNOWN:
        sys.stderr.write(f"warp-gate: error: argument command: invalid choice: {sub!r}\n")
        return 2
    if sub in ("login", "logout"):
        return sign_in(sub, plain[0], argv, manifest, work)

    def edit_gateway(change) -> dict:
        data = json.loads(manifest.read_text())
        gateway = data.get("gateway") if isinstance(data.get("gateway"), dict) else {}
        change(gateway)
        data["gateway"] = gateway
        manifest.write_text(json.dumps(data, indent=2) + "\n")
        return gateway

    if sub in ("services", "tools"):
        if sub == "tools" and plain[0] == "ghost":
            sys.stderr.write("not in the manifest: ghost\n")
            return 1
        sys.stdout.write(
            (CAPTURED / f"{sub}-output.{'json' if as_json else 'txt'}").read_text())
        return 0
    if sub == "mode":
        stored = json.loads(manifest.read_text()).get("gateway") or {}
        mode = stored.get("mode") if stored.get("mode") == "single" else "per_server"
        if plain:
            mode = plain[0]
            if stored.get("mode") != mode:
                edit_gateway(lambda g: g.__setitem__("mode", mode))
        print(json.dumps({"schema": 1, "data": {"mode": mode}}, indent=2) if as_json else mode)
        return 0
    if sub == "set":
        sid = plain[0]
        asked = {key: a.split("=", 1)[1] for key in SET_DEFAULTS for a in argv
                 if a.startswith(f"--{key}=")}
        if asked:
            edit_gateway(lambda g: g.setdefault("services", {}).setdefault(sid, {})
                         .update(asked))
        gateway = json.loads(manifest.read_text()).get("gateway") or {}
        stored = (gateway.get("services") or {}).get(sid) or {}
        now = {key: stored.get(key, default) for key, default in SET_DEFAULTS.items()}
        if as_json:
            print(json.dumps({"schema": 1, "data": {"id": sid, **now}}, indent=2))
        elif not asked:
            print(now["expose"])
        for key, value in asked.items():
            if not as_json:
                print(f"{sid}: {value}" if key == "expose" else f"{sid}: {key} {value}")
        return 0
    if sub == "add":
        name = plain[0]
        folder = f"{CHECKOUTS}/mcp-{name.split('__')[-1]}"
        key = f"MCP_{name.split('__')[-1].upper()}_TOKEN"
        data = json.loads(manifest.read_text())
        data.setdefault("mcpServers", {})[name] = {
            "command": "uv", "args": ["--directory", folder, "run", "serve"],
            "env": {key: "${" + key + "}"}, "shared": True}
        manifest.write_text(json.dumps(data, indent=2) + "\n")
        sys.stderr.write(f"cloning starship-terminal/mcp-{name.split('__')[-1]}\nbuilding\n")
        result = {"id": name, "source": "builtin", "on": True,
                  "keys": [{"name": key, "saved": False}], "dir": folder}
        if as_json:
            print(json.dumps({"schema": 1, "data": result}, indent=2))
        else:
            print(f"added {name}: on\n  needs {key}: warp-gate secret set {key}")
        return 0
    if sub == "update":
        name = plain[0]
        result = {"id": name, "dir": f"{CHECKOUTS}/mcp-{name.split('__')[-1]}", "ref": "main",
                  "commit": "0a1b2c3d4e5f", "previous": "f5e4d3c2b1a0", "changed": True,
                  "restarted": True, "tools": 3, "error": None}
        sys.stderr.write("fetching\nbuilding\n")
        if as_json:
            print(json.dumps({"schema": 1, "data": result}, indent=2))
        else:
            print(f"updated {name}: f5e4d3c2b1a0 -> 0a1b2c3d4e5f, restarted, 3 tools")
        return 0
    if sub == "install":
        gateway = edit_gateway(lambda g: g.update(enabled=True, port=g.get("port", 8478)))
        print("installed /tmp/fake/com.starship-terminal.warp-gate.plist")
        print(f"  ok answering on http://127.0.0.1:{gateway['port']}")
        print("  point harnesses at it: swe mcp sync swe --all --force")
        return 0
    edit_gateway(lambda g: g.update(enabled=False))
    print("stopped the gateway and removed /tmp/fake/com.starship-terminal.warp-gate.plist")
    return 0


SIGN_IN_STEPS = [("discover", "Find the sign-in server"), ("register", "Register warp-gate"),
                 ("browser", "Sign in in your browser"), ("save", "Save the sign-in"),
                 ("revoke_previous", "Revoke the previous sign-in"),
                 ("reload", "Reload it in the gateway"), ("check", "Check the connection")]
SIGN_OUT_STEPS = [("revoke", "Revoke the sign-in"), ("delete", "Delete the sign-in file"),
                  ("reload", "Reload it in the gateway")]
SIGN_IN_DETAILS = {"discover": "auth.example.test", "register": "new client for this sign-in",
                   "browser": "browser opened, answered after 4 s",
                   "save": "~/.warp-gate/oauth/{id}.json, mode 600",
                   "revoke_previous": "there was no earlier sign-in",
                   "reload": "restarted {id} on port 8478", "check": "12 tools: 9 read, 3 write",
                   "revoke": "auth.example.test", "delete": "~/.warp-gate/oauth/{id}.json"}
# The address the browser step opens: the authorization server's, with
# low-entropy stand-ins for what the real one carries.
SIGN_IN_URL = "https://auth.example.test/authorize?response_type=code&client_id=fake-client"
SIGNED_IN_AT = 1765584000


class Stopped(Exception):
    """SIGINT or SIGTERM: warp-gate ends the run as ``stopped``."""


def sign_in(sub: str, sid: str, argv: list[str], manifest, work: pathlib.Path) -> int:
    """warp-gate's ``login`` or ``logout`` as its contract prints them."""
    events = "--events" in argv
    as_json = "--json" in argv
    steer = json.loads((work / "sign-in.json").read_text()) if (work / "sign-in.json").exists() else {}
    known = sid in (json.loads(manifest.read_text()).get("mcpServers") or {})
    plan = SIGN_IN_STEPS if sub == "login" else SIGN_OUT_STEPS
    title = "Sign in to" if sub == "login" else "Sign out of"

    def emit(event: dict) -> None:
        if events:
            print(json.dumps(event), flush=True)

    def say(text: str) -> None:
        # The text lines: stdout alone, stderr beside a document, none
        # beside events.
        if not events:
            print(text, file=sys.stderr if as_json else sys.stdout, flush=True)

    def raise_stopped(signum, _frame):
        raise Stopped(f"stopped by {signal.Signals(signum).name}")

    signal.signal(signal.SIGINT, raise_stopped)
    signal.signal(signal.SIGTERM, raise_stopped)
    emit({"event": "start", "action": sub, "service": sid, "title": f"{title} {sid}",
          "steps": [{"id": i, "n": n, "title": t} for n, (i, t) in enumerate(plan, 1)]})
    say(f"{title} {sid} at api.example.test")
    steps = []
    state = None

    def step(n: int, sid_: str, name: str, status: str, detail) -> None:
        # A step line's detail is always a string; the state data's may
        # be null.
        steps.append({"id": sid_, "title": name, "status": status, "detail": detail})
        emit({"event": "step", "id": sid_, "n": n, "status": status, "detail": detail or ""})
        say(f"  {n}. {name:<30}{status:<9}{detail or ''}")

    if not known:
        state = "not signed in"
        for n, (i, t) in enumerate(plan, 1):
            step(n, i, t, "skipped", None)
        refusal = f"not in the manifest: {sid}"
    else:
        refusal = None
        failed = False
        try:
            for n, (i, t) in enumerate(plan, 1):
                if _EARLY:
                    raise Stopped(f"stopped by {signal.Signals(_EARLY[0]).name}")
                if failed:
                    step(n, i, t, "skipped", None)
                    continue
                if i == "browser":
                    emit({"event": "step", "id": i, "n": n, "status": "waiting",
                          "detail": "opening your browser"})
                    emit({"event": "url", "url": SIGN_IN_URL, "timeout_s": 300})
                    say(f"  {n}. {t:<30}waiting  opening your browser; if it does not open, visit:")
                    say(f"     {SIGN_IN_URL}")
                    if steer.get("wait"):
                        (work / "waiting").write_text("1")
                        deadline = time.monotonic() + 30
                        while not (work / "proceed").exists() and time.monotonic() < deadline:
                            time.sleep(0.02)
                if steer.get("fail") == i:
                    step(n, i, t, "failed", "the sign-in server answered 400: invalid_client")
                    failed = True
                    continue
                step(n, i, t, "done", SIGN_IN_DETAILS[i].format(id=sid))
            if sub == "login":
                state = "not signed in" if failed else "signed in"
            else:
                state = "sign-out incomplete" if failed else "signed out"
        except Stopped as how:
            state = "stopped"
            done = {s["id"] for s in steps}
            for n, (i, t) in enumerate(plan, 1):
                if i not in done:
                    first = not any(s["status"] == "stopped" for s in steps)
                    step(n, i, t, "stopped" if first else "skipped", str(how) if first else None)
    data = {"state": state, "service": sid, "steps": steps, "refused": None,
            "lines": [refusal] if refusal else (["No sign-in was saved."] if state != "signed in" else
                                                ["The access token lasts 1 h and refreshes on its own."]),
            "title": sid, "host": "api.example.test",
            "retry": None if state in ("signed in", "signed out") else f"warp-gate {sub} {sid}"}
    if sub == "login":
        data["signed_in_at"] = SIGNED_IN_AT if state == "signed in" else None
    emit({"event": "state", "data": data})
    say(f"State: {state}")
    if as_json:
        print(json.dumps({"schema": 1, "data": data}, indent=2), flush=True)
    return {"signed in": 0, "signed out": 0, "no sign-in needed": 0, "stopped": 130}.get(state, 1)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

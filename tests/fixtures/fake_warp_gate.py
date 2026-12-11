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
  <id>`` answers as a checkout that moved to a new commit.
"""

import json
import os
import pathlib
import sys

CAPTURED = pathlib.Path(__file__).resolve().parent / "warp_gate"
KNOWN = ("services", "tools", "set", "mode", "install", "uninstall", "add", "update")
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


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

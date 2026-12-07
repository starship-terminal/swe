#!/usr/bin/env python3
"""G18's live check: the new session view in the iPhone app against a real hub.

Starts ``swe remote serve`` from this checkout on a throwaway HOME (the
keeper runtime on, Claude's adapter pointed at tests/fakes/fake_claude.py),
mints a device credential through the hub's own pair route, launches one
session with two turns, and runs ``SessionWebUITests`` on a simulator with
the hub passed in. Screenshots land in the output folder.

    python3 app/ios/script/session_web_check.py --device <udid> [--out DIR]
        [--appearance light|dark|both] [--only TEST] [--keep] [--derived-data DIR]

Nothing here touches the real ``~/.swe``, the Keychain, or a hub already
running: the hub binds 127.0.0.1 on a free port, and the app holds the
credential in memory only (``-uiTestHubURL``, debug builds). ``--keep``
leaves the hub running and prints its address and credential, for
screenshots taken by hand; stop it with the pid it prints.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
IOS = REPO / "app" / "ios"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(url: str, method: str = "GET", body: dict | None = None,
         credential: str | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if credential:
        req.add_header("Authorization", f"Bearer {credential}")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read() or b"{}")


def wait_for(what: str, check, timeout: float = 60):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            last = check()
        except OSError as exc:
            last = exc
        if last and not isinstance(last, Exception):
            return last
        time.sleep(0.5)
    raise SystemExit(f"timed out waiting for {what}: {last!r}")


def start_hub(work: Path, port: int) -> subprocess.Popen:
    home = work / "home"
    config = home / ".swe" / "config"
    config.mkdir(parents=True)
    fake = work / "fake_claude.py"
    shutil.copy(REPO / "tests" / "fakes" / "fake_claude.py", fake)
    (config / "harness.json").write_text(json.dumps({"claude": {
        "capabilities": {"session": {
            "adapter": "claude_stream",
            "argv": [sys.executable, str(fake)]}}}}))
    env = dict(os.environ, HOME=str(home), PYTHONPATH=str(REPO / "src"),
               FAKE_CLAUDE_REPLY="Here is the build folder: dist/, out/ and a README.")
    swe = [sys.executable, "-m", "swe.cli"]
    subprocess.run(swe + ["config", "set", "remote.session_view", "true"],
                   env=env, check=True, capture_output=True)
    log = open(work / "hub.log", "w")
    hub = subprocess.Popen(
        swe + ["remote", "serve", "--host=127.0.0.1", f"--port={port}"],
        env=env, stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True)
    return hub


def credential_for(work: Path, origin: str) -> str:
    sys.path.insert(0, str(REPO / "src"))
    from swe.remote.pairing import mint_pair_token
    token = mint_pair_token(work / "home")
    status, body = call(f"{origin}/v1/pair", "POST",
                        {"token": token, "name": "G18 simulator"})
    if status != 200 or not body.get("credential"):
        raise SystemExit(f"pairing failed: {status} {body}")
    return body["credential"]


def launch_session(work: Path, origin: str, credential: str) -> str:
    folder = work / "project"
    folder.mkdir()
    (folder / "README.md").write_text("# demo\n")
    status, body = call(f"{origin}/v1/sessions", "POST", {
        "harness": "claude", "cwd": str(folder),
        "prompt": "List the build folder, please."}, credential)
    if status not in (200, 202):
        raise SystemExit(f"launch failed: {status} {body}")
    launch = body["launch_id"]

    def key():
        _, view = call(f"{origin}/v1/launches/{launch}", credential=credential)
        if view.get("state") == "failed":
            raise SystemExit(f"launch failed: {view}")
        return view.get("key")
    found = wait_for("the session key", key, timeout=90)
    path = f"{origin}/v1/sessions/{urllib.parse.quote(found, safe='')}"

    def replies() -> int:
        _, body = call(f"{path}/messages?limit=50", credential=credential)
        return sum(1 for m in body.get("messages", [])
                   if (m.get("data") or {}).get("kind") == "assistant")

    wait_for("the first reply", lambda: replies() >= 1, timeout=60)

    # A second turn, so the timeline has more than one exchange.
    def second() -> bool:
        status, body = call(f"{path}/message", "POST",
                            {"text": "Thanks. Now the tests folder?",
                             "client_id": "g18-check-2"}, credential)
        if status >= 400 and body.get("error", {}).get("code") != "not_idle":
            raise SystemExit(f"the second message failed: {status} {body}")
        return status < 400
    wait_for("the second message to be taken", second, timeout=60)
    wait_for("the second reply", lambda: replies() >= 2, timeout=60)
    return found


def run_tests(device: str, out: Path, appearance: str, env: dict,
              only: str | None, derived: Path) -> int:
    subprocess.run(["xcrun", "simctl", "ui", device, "appearance", appearance],
                   check=False)
    # A fresh simulator's keyboard opens with a swipe-typing tip over it.
    subprocess.run(["xcrun", "simctl", "spawn", device, "defaults", "write",
                    "com.apple.keyboard.preferences",
                    "DidShowContinuousPathIntroduction", "-bool", "true"],
                   check=False)
    target = "SWERemoteUITests/SessionWebUITests"
    if only:
        target += f"/{only}"
    runner = {f"TEST_RUNNER_{k}": v for k, v in env.items()}
    runner["TEST_RUNNER_SWE_SHOT_DIR"] = str(out)
    runner["TEST_RUNNER_SWE_SHOT_APPEARANCE"] = appearance
    cmd = ["xcodebuild", "-project", str(IOS / "SWERemote.xcodeproj"),
           "-scheme", "SWERemote", "-destination", f"id={device}",
           "-derivedDataPath", str(derived), f"-only-testing:{target}",
           "-collect-test-diagnostics", "never", "test"]
    with open(out / f"xcodebuild-{appearance}.log", "w") as log:
        result = subprocess.run(cmd, env=dict(os.environ, **runner),
                                stdout=log, stderr=subprocess.STDOUT)
    for line in (out / f"xcodebuild-{appearance}.log").read_text().splitlines():
        if "Test Case" in line or "error:" in line or "** TEST" in line:
            print(line)
    return result.returncode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", required=True, help="simulator UDID")
    parser.add_argument("--out", default=None)
    parser.add_argument("--appearance", default="light", choices=["light", "dark", "both"])
    parser.add_argument("--only", default=None, help="one test method")
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--derived-data", default=None,
                        help="xcodebuild's DerivedData (default: in --out)")
    args = parser.parse_args()

    out = Path(args.out or tempfile.mkdtemp(prefix="g18-check-")).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="g18-hub-"))
    port = free_port()
    origin = f"http://127.0.0.1:{port}"
    hub = start_hub(work, port)
    try:
        wait_for("the hub", lambda: call(f"{origin}/v1/status")[0] in (200, 401))
        credential = credential_for(work, origin)
        key = launch_session(work, origin, credential)
        print(f"hub {origin} (pid {hub.pid}, home {work / 'home'}), session {key}")
        env = {"SWE_UITEST_HUB": origin, "SWE_UITEST_CREDENTIAL": credential,
               "SWE_UITEST_SESSION": key}
        (out / "live-hub.json").write_text(json.dumps(
            dict(env, pid=hub.pid, home=str(work / "home")), indent=1))
        if args.keep:
            print(f"--keep: hub left running; kill {hub.pid} when done")
            return 0
        looks = ["light", "dark"] if args.appearance == "both" else [args.appearance]
        status = 0
        for look in looks:
            derived = Path(args.derived_data) if args.derived_data else out / "DerivedData"
            status |= run_tests(args.device, out, look, env, args.only, derived)
        print(f"screenshots and logs: {out}")
        return status
    finally:
        if not args.keep:
            os.killpg(hub.pid, signal.SIGTERM)
            hub.wait(timeout=15)


if __name__ == "__main__":
    sys.exit(main())

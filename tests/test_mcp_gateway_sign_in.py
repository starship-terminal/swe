"""``swe mcp gateway login`` and ``logout``: thin wrappers over warp-gate's
sign-in that pass its output through unchanged and keep its exit status.

The fake warp-gate (``tests/fixtures/fake_warp_gate.py``) answers as
warp-gate's G15 "Explicit sign-in state" and its ``--events`` contract
do. The in-process tests check what swe passes on and prints; the
subprocess tests check that a signal sent to swe stops warp-gate, which
still prints how the run ended, and write the Mac app's fixtures.
"""

import io
import json
import os
import pathlib
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from tests.test_mcp_gateway import MAC_FIXTURES, _env, fake_gate, gate_calls


def _alive(pid: int) -> bool:
    """Whether ``pid`` still runs. A zombie counts as gone: in a build
    sandbox whose first process never reaps, a killed orphan stays one."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    stat = pathlib.Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        pass
    try:
        out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return True
    return bool(out) and not out.startswith("Z")

HUB = {"mcpServers": {
    "pd__wispr": {"url": "https://api.example.test/mcp", "shared": True},
    "so__hn": {"command": "node", "args": ["/srv/hn.js"], "shared": True},
}, "gateway": {"enabled": True, "services": {"pd__wispr": {"auth": "oauth"}}}}

SIGN_IN_IDS = ["discover", "register", "browser", "save", "revoke_previous", "reload", "check"]


class SignInInProcessTest(unittest.TestCase):
    def setUp(self):
        from swe.mcp import cli as mcp_cli

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.hub.write_text(json.dumps(HUB) + "\n")
        self.gate_path, self.work = fake_gate(self.home)
        for p in (patch.dict(os.environ, {"HOME": str(self.home), "PATH": self.gate_path,
                                          "FAKE_WARP_GATE_DIR": str(self.work)}),
                  patch.object(mcp_cli, "MCP_SOURCE_FILE", self.hub)):
            p.start()
            self.addCleanup(p.stop)

    def run_cmd(self, *args):
        from swe.mcp.gateway_commands import cmd_gateway

        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cmd_gateway(list(args))
        return code, out.getvalue(), err.getvalue()

    def steer(self, **how):
        (self.work / "sign-in.json").write_text(json.dumps(how))

    def reply(self, sub, **reply):
        (self.work / "reply.json").write_text(json.dumps({sub: reply}))

    # -- the three forms --------------------------------------------------

    def test_json_is_the_document_unchanged_with_the_steps_on_stderr(self):
        code, out, err = self.run_cmd("login", "pd__wispr", "--json")
        self.assertEqual(code, 0)
        document = json.loads(out)
        self.assertEqual(document["schema"], 1)
        data = document["data"]
        self.assertEqual(data["state"], "signed in")
        self.assertEqual([s["id"] for s in data["steps"]], SIGN_IN_IDS)
        self.assertEqual(data["signed_in_at"], 1765584000)
        self.assertIn("1. Find the sign-in server", err)
        self.assertIn("State: signed in", err)
        # Byte for byte what warp-gate printed.
        self.assertTrue(out.startswith('{\n  "schema": 1,'))

    def test_events_are_passed_on_line_by_line_unchanged(self):
        code, out, err = self.run_cmd("login", "pd__wispr", "--events", "--no-browser")
        self.assertEqual((code, err), (0, ""))
        events = [json.loads(line) for line in out.splitlines()]
        self.assertEqual(events[0]["event"], "start")
        self.assertEqual([s["id"] for s in events[0]["steps"]], SIGN_IN_IDS)
        self.assertEqual([e["event"] for e in events].count("url"), 1)
        self.assertEqual(events[-1]["event"], "state")
        self.assertEqual(events[-1]["data"]["state"], "signed in")
        self.assertEqual(gate_calls(self.work),
                         [["login", "pd__wispr", "--no-browser", "--events",
                           f"--manifest={self.hub}"]])

    def test_a_failed_step_ends_not_signed_in_with_exit_1(self):
        self.steer(fail="browser")
        code, out, _ = self.run_cmd("login", "pd__wispr", "--events")
        self.assertEqual(code, 1)
        events = [json.loads(line) for line in out.splitlines()]
        steps = {e["id"]: e["status"] for e in events if e["event"] == "step"}
        self.assertEqual(steps["browser"], "failed")
        self.assertEqual(steps["check"], "skipped")
        self.assertEqual(events[-1]["data"]["state"], "not signed in")

    def test_an_id_not_in_the_manifest_ends_not_signed_in(self):
        code, out, _ = self.run_cmd("login", "ghost", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["data"]["state"], "not signed in")

    def test_logout(self):
        code, out, _ = self.run_cmd("logout", "pd__wispr", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)["data"]
        self.assertEqual(data["state"], "signed out")
        self.assertEqual([s["id"] for s in data["steps"]], ["revoke", "delete", "reload"])
        self.steer(fail="revoke")
        code, out, _ = self.run_cmd("logout", "pd__wispr", "--events")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out.splitlines()[-1])["data"]["state"],
                         "sign-out incomplete")

    # -- refusals ---------------------------------------------------------

    def test_usage_refusals_run_no_warp_gate(self):
        for args in (["login"], ["login", "a", "b"], ["login", "a", "--json", "--events"],
                     ["login", "a", "--bogus"], ["logout", "a", "--no-browser"],
                     ["login", "a", "--no-browser", "--no-browser"],
                     ["login", "a", "--events", "--events"]):
            code, out, err = self.run_cmd(*args)
            self.assertEqual(code, 1, args)
            machine = "--json" in args or "--events" in args
            self.assertIn("Usage:", err if machine else out, args)
            if machine:
                self.assertEqual(out, "", args)
        self.assertEqual(gate_calls(self.work), [])

    def test_no_warp_gate_on_path(self):
        with patch.dict(os.environ, {"PATH": str(self.home / "nothing-here")}):
            for args in (["login", "pd__wispr"], ["login", "pd__wispr", "--events"],
                         ["logout", "pd__wispr", "--json"]):
                code, out, err = self.run_cmd(*args)
                self.assertEqual(code, 1, args)
                said = out if len(args) == 2 else err
                self.assertIn("warp-gate is not on PATH", said, args)
                if len(args) > 2:
                    self.assertEqual(out, "", args)

    def test_a_warp_gate_without_login_is_named_with_the_update_it_needs(self):
        self.reply("login", code=2, stderr=(
            "usage: warp-gate [-h] {serve,status,services} ...\n"
            "warp-gate: error: argument command: invalid choice: 'login'\n"))
        code, out, err = self.run_cmd("login", "pd__wispr", "--events")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("the warp-gate on PATH has no `login` command: update warp-gate", err)
        self.assertNotIn("usage:", err)

    def test_a_warp_gate_without_events_is_named_with_the_update_it_needs(self):
        self.reply("logout", code=2, stderr=(
            "usage: warp-gate logout [-h] [--json] id\n"
            "warp-gate logout: error: unrecognized arguments: --events\n"))
        code, out, err = self.run_cmd("logout", "pd__wispr", "--events")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("the warp-gate on PATH does not take --events for `logout`: update "
                      "warp-gate", err)
        self.assertNotIn("usage:", err)

    def test_a_usage_line_with_another_status_is_passed_on(self):
        self.reply("login", code=1, stderr="usage: not argparse after all\n", stdout="")
        code, _, err = self.run_cmd("login", "pd__wispr", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(err, "usage: not argparse after all\n")

    def test_add_passes_on_no_sign_in_and_no_browser(self):
        code, out, _ = self.run_cmd("add", "so__new", "--no-sign-in", "--no-browser", "--json")
        self.assertEqual(code, 0, out)
        self.assertEqual(gate_calls(self.work)[-1],
                         ["add", "so__new", "--no-sign-in", "--no-browser", "--json",
                          f"--manifest={self.hub}"])
        code, out, _ = self.run_cmd("add", "so__new", "--sign-in", "--json")
        self.assertEqual(code, 1)

    def test_services_rows_carry_the_hosts_hub_url_host_only(self):
        from swe.mcp import gateway_commands as gc

        self.assertEqual(gc.reached_at({"url": "https://api.example.test/mcp?key=abc"}),
                         "api.example.test")
        self.assertIsNone(gc.reached_at({"url": "https://${HOST}/mcp"}))
        self.assertIsNone(gc.reached_at({"command": "node"}))
        self.assertIsNone(gc.reached_at({"url": "http://[::1"}))
        self.assertIsNone(gc.reached_at(None))
        data = gc._with_hosts({"services": [{"id": "pd__wispr"}, {"id": "so__hn"}, "odd",
                                            {"id": "ghost"}, {"id": []}, {}]})
        self.assertEqual(data["services"], [{"id": "pd__wispr", "host": "api.example.test"},
                                            {"id": "so__hn"}, "odd", {"id": "ghost"}, {"id": []}, {}])

    def test_the_relay_restores_the_signal_handlers(self):
        before = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
        self.run_cmd("login", "pd__wispr", "--json")
        self.assertEqual((signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)),
                         before)


class SignInSubprocessTest(unittest.TestCase):
    """``python -m swe.mcp gateway login|logout`` as the Mac app runs it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = pathlib.Path(tmp.name)
        self.path, self.work = fake_gate(self.home)
        self.hub = self.home / ".swe" / "mcp.json"
        self.hub.parent.mkdir(parents=True)
        self.hub.write_text(json.dumps(HUB) + "\n")

    def env(self) -> dict:
        env = _env(self.home, self.path)
        env["FAKE_WARP_GATE_DIR"] = str(self.work)
        return env

    def start(self, *args) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-m", "swe.mcp", "gateway", *args],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                env=self.env())
        self.addCleanup(self.stop, proc)
        return proc

    @staticmethod
    def stop(proc: subprocess.Popen) -> None:
        """After a failed test: SIGTERM, which swe passes to warp-gate, so
        neither outlives the test; SIGKILL only if that does not work."""
        if proc.poll() is not None:
            return
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def wait_for(self, path: pathlib.Path, timeout: float = 30) -> None:
        deadline = time.monotonic() + timeout
        while not path.exists():
            if time.monotonic() > deadline:
                self.fail(f"{path.name} never appeared")
            time.sleep(0.02)

    def check_signal_stops_the_run(self, signum: int, form: str) -> str:
        (self.work / "sign-in.json").write_text(json.dumps({"wait": True}))
        proc = self.start("login", "pd__wispr", form)
        if form == "--events":
            # The events reach swe's stdout while warp-gate still waits.
            # A reader thread, so a swe that stops printing fails the test
            # in 30 s rather than hanging it.
            lines: queue.Queue = queue.Queue()
            threading.Thread(target=lambda: lines.put(proc.stdout.readline()) or None,
                             daemon=True).start()
            seen = []
            while not seen or seen[-1]["event"] != "url":
                try:
                    line = lines.get(timeout=30)
                except queue.Empty:
                    self.fail("no url event within 30 s")
                self.assertTrue(line, "swe's stdout closed before the url event")
                seen.append(json.loads(line))
                if seen[-1]["event"] != "url":
                    threading.Thread(target=lambda: lines.put(proc.stdout.readline()),
                                     daemon=True).start()
            self.assertEqual(seen[-1]["timeout_s"], 300)
        self.wait_for(self.work / "waiting")
        proc.send_signal(signum)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 130, err)
        return out

    def test_sigterm_to_swe_stops_warp_gate_which_says_stopped(self):
        out = self.check_signal_stops_the_run(signal.SIGTERM, "--events")
        last = json.loads(out.splitlines()[-1])
        self.assertEqual(last["event"], "state")
        self.assertEqual(last["data"]["state"], "stopped")
        stopped = [json.loads(line) for line in out.splitlines()
                   if json.loads(line).get("status") == "stopped"]
        self.assertEqual([(e["id"], e["detail"]) for e in stopped],
                         [("browser", "stopped by SIGTERM")])

    def test_sigint_to_swe_stops_a_json_run_with_its_document(self):
        out = self.check_signal_stops_the_run(signal.SIGINT, "--json")
        self.assertEqual(json.loads(out)["data"]["state"], "stopped")

    def test_text_is_warp_gates_own_and_the_exit_status_follows_the_state(self):
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr"],
                                capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual((result.returncode, result.stderr), (0, ""))
        self.assertIn("  1. Find the sign-in server", result.stdout)
        self.assertTrue(result.stdout.rstrip().endswith("State: signed in"))
        self.assertEqual(gate_calls(self.work), [["login", "pd__wispr", f"--manifest={self.hub}"]])
        (self.work / "sign-in.json").write_text(json.dumps({"fail": "save"}))
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr"],
                                capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual(result.returncode, 1)
        self.assertIn("State: not signed in", result.stdout)

    def test_sighup_is_passed_on_too(self):
        self.check_signal_stops_the_run(signal.SIGHUP, "--events")

    def test_a_signal_before_warp_gate_starts_means_it_never_starts(self):
        from swe.mcp import gateway_commands as gc

        real_path = gc.warp_gate_path

        def path_then_a_signal():
            # SIGINT reaches swe after its handlers are in, before warp-gate runs.
            found = real_path()
            os.kill(os.getpid(), signal.SIGINT)
            return found

        out = io.StringIO()
        with patch.dict(os.environ, self.env()), patch.object(gc, "warp_gate_path", path_then_a_signal), \
                patch("swe.mcp.cli.MCP_SOURCE_FILE", self.hub), redirect_stdout(out), \
                redirect_stderr(io.StringIO()):
            code = gc.cmd_gateway(["login", "pd__wispr", "--events"])
        self.assertEqual((code, out.getvalue()), (130, ""))
        self.assertEqual(gate_calls(self.work), [])

    def test_a_stop_held_while_swe_started_means_warp_gate_never_starts(self):
        # The startup hook held a SIGHUP before the relay was loaded; with
        # no warp-gate on PATH too, the run still just ends stopped.
        from swe import early_stop
        from swe.mcp import gateway_commands as gc

        names = [getattr(signal, n) for n in ("SIGINT", "SIGTERM", "SIGHUP")]
        previous = {signum: signal.getsignal(signum) for signum in names}
        self.addCleanup(lambda: [signal.signal(n, h) for n, h in previous.items()])
        early_stop.hold(["gateway", "services"])
        early_stop.hold(["gateway", "add", "pd__granola"])
        self.assertIs(signal.getsignal(signal.SIGHUP), previous[signal.SIGHUP])
        early_stop.hold(["gateway", "add", "pd__granola", "--json"])
        self.assertIsInstance(signal.getsignal(signal.SIGHUP), early_stop.EarlyStop)
        early_stop.hold(["gateway", "login", "pd__wispr"])
        held = signal.getsignal(signal.SIGHUP)
        self.assertIsInstance(held, early_stop.EarlyStop)
        self.assertIs(signal.getsignal(signal.SIGINT), held)
        os.kill(os.getpid(), signal.SIGHUP)
        deadline = time.monotonic() + 5
        while not held.seen and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(held.seen, [signal.SIGHUP])
        for path in (gc.warp_gate_path, lambda: None):
            out, err = io.StringIO(), io.StringIO()
            with patch.dict(os.environ, self.env()), patch.object(gc, "warp_gate_path", path), \
                    patch("swe.mcp.cli.MCP_SOURCE_FILE", self.hub), redirect_stdout(out), \
                    redirect_stderr(err):
                code = gc.cmd_gateway(["login", "pd__wispr", "--events"])
            self.assertEqual((code, out.getvalue(), err.getvalue()), (130, "", ""))
        self.assertEqual(gate_calls(self.work), [])

    def test_a_quiet_warp_gate_still_leaves_time_for_the_last_lines(self):
        # warp-gate says nothing for longer than the idle limit, starts a
        # process and exits; that process's line comes half a second later.
        (self.home / "late.py").write_text(
            "import json, time\n"
            "time.sleep(0.5)\n"
            "print(json.dumps({'event': 'late'}), flush=True)\n")
        (self.home / "quiet.py").write_text(
            "import subprocess, sys, time\n"
            "time.sleep(2.5)\n"
            f"subprocess.Popen([sys.executable, \"{self.home / 'late.py'}\"])\n")
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\n"
            f"exec \"{sys.executable}\" \"{self.home / 'quiet.py'}\"\n")
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr",
                                 "--events"], capture_output=True, text=True, env=self.env(),
                                timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([json.loads(line) for line in result.stdout.splitlines()],
                         [{"event": "late"}])

    def test_add_json_keeps_the_build_limit_and_the_reason(self):
        from swe.mcp import gateway_commands as gc

        from swe.webapp.pages import _mcp_gate

        def run(script: str, limit: float = 60) -> tuple[int, str]:
            (self.home / "add.py").write_text(script)
            (self.home / "bin" / "warp-gate").write_text(
                "#!/bin/sh\n"
                f"exec \"{sys.executable}\" \"{self.home / 'add.py'}\"\n")
            # As the web page runs it: in process, its capture taking only
            # what the request's own thread writes (the relay's live lines
            # go to the server's stderr), so the reason must come back in
            # the refusal itself.
            with patch.dict(os.environ, self.env()), patch.object(gc, "_BUILD_TIMEOUT_S", limit), \
                    patch("swe.mcp.cli.MCP_SOURCE_FILE", self.hub), redirect_stderr(io.StringIO()):
                code, _data, message = _mcp_gate._gateway_cli(["add", "pd__granola"])
            return code, message

        # A failed build says why (on stderr, no document), and swe passes
        # the reason on rather than only the exit status.
        code, said = run("import sys\n"
                         "print('  2. build  failed  see ~/.warp-gate/logs/pd__granola.log', "
                         "file=sys.stderr)\n"
                         "sys.exit(1)\n")
        self.assertEqual(code, 1)
        self.assertIn("pd__granola.log", said)
        # A build that stalls is stopped at the limit.
        started = time.monotonic()
        code, said = run("import time\ntime.sleep(30)\n", limit=1)
        self.assertEqual(code, 1)
        self.assertIn("did not finish in 1s", said)
        self.assertLess(time.monotonic() - started, 15)

    def test_warp_gate_is_stopped_when_swes_output_closes(self):
        from swe.mcp import gateway_commands as gc

        (self.work / "sign-in.json").write_text(json.dumps({"wait": True}))

        class Closed(io.StringIO):
            def write(self, _text):
                raise BrokenPipeError()

        started = []
        real_popen = subprocess.Popen

        def tracked(*args, **kwargs):
            started.append(real_popen(*args, **kwargs))
            return started[-1]

        with patch.dict(os.environ, self.env()), patch.object(gc.subprocess, "Popen", tracked), \
                patch("swe.mcp.cli.MCP_SOURCE_FILE", self.hub), redirect_stdout(Closed()), \
                redirect_stderr(io.StringIO()):
            code = gc.cmd_gateway(["login", "pd__wispr", "--events"])
        self.assertEqual(code, 1)
        # warp-gate did not outlive swe.
        self.assertIsNotNone(started[0].poll())

    def test_a_process_holding_the_output_open_does_not_hang_swe(self):
        from swe.mcp import gateway_commands as gc

        # warp-gate leaves a child behind that holds its stdout and stderr
        # (Python, not /bin/sleep: the Nix sandbox has only /bin/sh).
        holder = self.home / "holder-started"
        self.reply_script = self.home / "bin" / "warp-gate"
        self.reply_script.write_text(
            "#!/bin/sh\n"
            "echo '{\"event\": \"state\", \"data\": {\"state\": \"signed in\"}}'\n"
            f"(\"{sys.executable}\" -c 'import pathlib, time; pathlib.Path(\"{holder}\").touch(); "
            "time.sleep(20)' &)\n"
            "exit 0\n")
        started = time.monotonic()
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr",
                                 "--events"], capture_output=True, text=True, env=self.env(),
                                timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(time.monotonic() - started, 12)
        self.assertIn("signed in", result.stdout)
        self.assertTrue(holder.exists(), "the left-behind process never started")

    def test_last_lines_still_coming_after_warp_gate_exits_are_all_written(self):
        # warp-gate exits; something it left behind writes three more lines,
        # each under the 2 s idle limit apart, then holds the pipe quietly.
        script = (
            "import sys, time\n"
            "for n in range(3):\n"
            "    time.sleep(1.2)\n"
            "    print('{\"event\": \"late\", \"n\": %d}' % n, flush=True)\n"
            "time.sleep(20)\n")
        (self.home / "late.py").write_text(script)
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\n"
            f"(\"{sys.executable}\" \"{self.home / 'late.py'}\" &)\n"
            "echo '{\"event\": \"state\", \"data\": {\"state\": \"signed in\"}}'\n"
            "exit 0\n")
        started = time.monotonic()
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr",
                                 "--events"], capture_output=True, text=True, env=self.env(),
                                timeout=60)
        took = time.monotonic() - started
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([json.loads(line).get("n") for line in result.stdout.splitlines()],
                         [None, 0, 1, 2])
        # Idle for 2 s after the last line, then done: not the holder's 20 s.
        self.assertLess(took, 15)

    def test_a_reader_that_pauses_after_warp_gate_exits_still_gets_every_line(self):
        # warp-gate writes more than a pipe holds and exits; the reader
        # reads nothing for longer than the idle limit, then everything.
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\n"
            f"exec \"{sys.executable}\" -c '\n"
            "import json, sys\n"
            "for i in range(100):\n"
            "    sys.stderr.write((\"line %04d \" % i) + \"x\" * 990 + \"\\n\")\n"
            "sys.stderr.flush()\n"
            "print(json.dumps({\"schema\": 1, \"data\": {\"state\": \"signed in\", \"service\": \"pd__wispr\"}}), flush=True)\n"
            "' \"$@\"\n")
        proc = subprocess.Popen([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr",
                                 "--json"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.env())
        self.addCleanup(self.stop, proc)
        time.sleep(4)  # the reader pauses; warp-gate has long exited
        out, err = proc.communicate(timeout=60)
        lines = [line for line in err.splitlines() if line.startswith(b"line ")]
        self.assertEqual(len(lines), 100, f"{len(lines)} of 100 stderr lines reached the reader")
        self.assertEqual(json.loads(out)["data"]["state"], "signed in")

    def test_warp_gate_is_stopped_when_swes_stderr_closes(self):
        from swe.mcp import gateway_commands as gc

        (self.work / "sign-in.json").write_text(json.dumps({"wait": True}))

        class Closed(io.StringIO):
            def write(self, _text):
                raise BrokenPipeError()

        started = []
        real_popen = subprocess.Popen

        def tracked(*args, **kwargs):
            started.append(real_popen(*args, **kwargs))
            return started[-1]

        with patch.dict(os.environ, self.env()), patch.object(gc.subprocess, "Popen", tracked), \
                patch("swe.mcp.cli.MCP_SOURCE_FILE", self.hub), redirect_stdout(io.StringIO()), \
                redirect_stderr(Closed()):
            # --json: the steps go to stderr as they happen.
            code = gc.cmd_gateway(["login", "pd__wispr", "--json"])
        self.assertEqual(code, 1)
        self.assertIsNotNone(started[0].poll())

    def test_machine_refusals_are_plain_words(self):
        env = self.env()
        env["PATH"] = str(self.home / "nothing-here")
        env["FORCE_COLOR"] = "1"
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr", "--events"],
                                capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("warp-gate is not on PATH", result.stderr)
        self.assertNotIn("\x1b[", result.stderr)
        # A usage refusal too.
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "--events"],
                                capture_output=True, text=True, env=env, timeout=30)
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("Usage: swe mcp gateway login", result.stderr)
        self.assertNotIn("\x1b[", result.stderr)

    def test_a_full_disk_for_the_json_document_is_a_plain_failure(self):
        from swe.mcp import gateway_commands as gc

        class Full(io.StringIO):
            def write(self, _text):
                raise OSError(28, "No space left on device")

        err = io.StringIO()
        with patch.dict(os.environ, self.env()), patch("swe.mcp.cli.MCP_SOURCE_FILE", self.hub), \
                redirect_stdout(Full()), redirect_stderr(err):
            code = gc.cmd_gateway(["login", "pd__wispr", "--json"])
        self.assertEqual(code, 1)
        self.assertIn("could not write the result: No space left on device", err.getvalue())

    def test_a_reader_gone_before_the_json_document_is_a_clean_exit(self):
        r, w = os.pipe()
        os.close(r)
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr", "--json"],
                                stdout=w, stderr=subprocess.PIPE, text=True, env=self.env(), timeout=30)
        os.close(w)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("Traceback", result.stderr)

    def test_machine_output_keeps_its_bytes(self):
        # A document with CRLF line endings arrives with them.
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\nprintf '{\"schema\": 1,\\r\\n \"data\": {\"state\": \"signed in\"}}\\r\\n'\n")
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "login", "pd__wispr", "--json"],
                                capture_output=True, env=self.env(), timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, b'{"schema": 1,\r\n "data": {"state": "signed in"}}\r\n')

    def test_an_old_warp_gate_refusing_a_new_add_flag_is_named_in_text_too(self):
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\necho 'warp-gate add: error: unrecognized arguments: --no-sign-in' >&2\nexit 2\n")
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", "add", "so__new", "--no-sign-in"],
                                capture_output=True, text=True, env=self.env(), timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn("update warp-gate", result.stderr)

    def test_sigint_right_after_swe_starts_ends_stopped_not_a_traceback(self):
        # The app's Cancel can reach swe at any point while it starts: held
        # before the relay is in place (no warp-gate starts, see
        # test_a_stop_held_while_swe_started_means_warp_gate_never_starts),
        # passed on after. Either way: stopped, and no traceback of swe's.
        # A stop passed on in warp-gate's first instants can still end it
        # before its own code runs; what it says then is its own.
        (self.work / "sign-in.json").write_text(json.dumps({"wait": True}))
        # Without coverage's subprocess hook: its .pth line imports coverage
        # under a bare `except:`, which swallows a SIGINT that lands then,
        # so the stop would be lost before swe's first line runs.
        env = {k: v for k, v in self.env().items()
               if k not in ("COVERAGE_PROCESS_START", "COVERAGE_PROCESS_CONFIG")}
        proc = subprocess.Popen([sys.executable, "-m", "swe.cli", "mcp", "gateway", "login",
                                 "pd__wispr", "--events"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, env=env)
        self.addCleanup(self.stop, proc)
        time.sleep(0.15)
        proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=60)
        # swe's own modules, wherever it is installed (the fake's frames
        # are tests/fixtures/fake_warp_gate.py and the standard library).
        self.assertNotRegex(err, r'File "[^"]*/swe/(cli|early_stop|mcp/[^"/]*)\.py"',
                            "a traceback of swe's own")
        self.assertEqual(proc.returncode, 130, err[-400:])

    def test_add_json_relays_the_sign_in_address_while_warp_gate_waits(self):
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\n"
            f"exec \"{sys.executable}\" -c '\n"
            "import json, os, pathlib, sys, time\n"
            "work = pathlib.Path(os.environ[\"FAKE_WARP_GATE_DIR\"])\n"
            "print(\"     https://auth.example.test/authorize?client_id=fake-client\", file=sys.stderr, flush=True)\n"
            "(work / \"waiting\").write_text(\"1\")\n"
            "deadline = time.monotonic() + 20\n"
            "while not (work / \"proceed\").exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
            "print(json.dumps({\"schema\": 1, \"data\": {\"id\": sys.argv[2], \"signed_in\": True}}), flush=True)\n"
            "' \"$@\"\n")
        proc = subprocess.Popen([sys.executable, "-m", "swe.mcp", "gateway", "add", "pd__granola",
                                 "--no-browser", "--json"], stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=self.env())
        self.addCleanup(self.stop, proc)
        seen: list[bytes] = []
        threading.Thread(target=lambda: seen.extend(iter(proc.stderr.readline, b"")), daemon=True).start()
        self.wait_for(self.work / "waiting")
        deadline = time.monotonic() + 10
        while b"authorize" not in b"".join(seen) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIn(b"authorize", b"".join(seen), "the address only came after warp-gate finished")
        (self.work / "proceed").write_text("1")
        out, _ = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads(out)["data"]["id"], "pd__granola")

    def test_stopping_warp_gate_stops_what_it_started(self):
        from swe.mcp import gateway_commands as gc

        # The process warp-gate starts ignores SIGTERM, so only the kill
        # that follows the grace period ends it. Only shell builtins and
        # this Python: the Nix sandbox has no `sleep` on PATH.
        child_pid = self.home / "child.pid"
        (self.home / "child.py").write_text(
            "import os, pathlib, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
            "time.sleep(30)\n")
        (self.home / "leader.py").write_text(
            "import pathlib, subprocess, sys, time\n"
            "pid = pathlib.Path(sys.argv[1])\n"
            "child = subprocess.Popen([sys.executable, sys.argv[2], sys.argv[1]])\n"
            "deadline = time.monotonic() + 20\n"
            "while not pid.exists() or not pid.read_text():\n"
            "    if child.poll() is not None or time.monotonic() > deadline:\n"
            "        sys.exit('the child never wrote its pid')\n"
            "    time.sleep(0.02)\n"
            "print('{\"event\": \"start\"}', flush=True)\n"
            "time.sleep(30)\n")
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\n"
            f"exec \"{sys.executable}\" \"{self.home / 'leader.py'}\" \"{child_pid}\" "
            f"\"{self.home / 'child.py'}\"\n")

        class Closed(io.StringIO):
            def write(self, _text):
                raise BrokenPipeError()

        with patch.dict(os.environ, self.env()), patch("swe.mcp.cli.MCP_SOURCE_FILE", self.hub), \
                redirect_stdout(Closed()), redirect_stderr(io.StringIO()):
            code = gc.cmd_gateway(["login", "pd__wispr", "--events"])
        self.assertEqual(code, 1)
        pid = int(child_pid.read_text())
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and _alive(pid):
            time.sleep(0.05)
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)
            self.fail("a process warp-gate started outlived it")

    def test_a_stop_passed_on_also_ends_what_warp_gate_left(self):
        # warp-gate starts a process that ignores SIGTERM, then ends
        # cleanly (130) when the stop reaches it: that process goes too.
        child_pid = self.home / "child.pid"
        (self.home / "child.py").write_text(
            "import os, pathlib, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))\n"
            "time.sleep(30)\n")
        (self.home / "leader.py").write_text(
            "import json, pathlib, signal, subprocess, sys, time\n"
            "def stop(*_):\n"
            "    print(json.dumps({'event': 'state', 'data': {'state': 'stopped'}}), flush=True)\n"
            "    sys.exit(130)\n"
            "signal.signal(signal.SIGTERM, stop)\n"
            "signal.signal(signal.SIGINT, stop)\n"
            "pid = pathlib.Path(sys.argv[1])\n"
            "child = subprocess.Popen([sys.executable, sys.argv[2], sys.argv[1]])\n"
            "deadline = time.monotonic() + 20\n"
            "while not pid.exists() or not pid.read_text():\n"
            "    if child.poll() is not None or time.monotonic() > deadline:\n"
            "        sys.exit('the child never wrote its pid')\n"
            "    time.sleep(0.02)\n"
            "print(json.dumps({'event': 'start'}), flush=True)\n"
            "time.sleep(30)\n")
        (self.home / "bin" / "warp-gate").write_text(
            "#!/bin/sh\n"
            f"exec \"{sys.executable}\" \"{self.home / 'leader.py'}\" \"{child_pid}\" "
            f"\"{self.home / 'child.py'}\"\n")
        proc = self.start("login", "pd__wispr", "--events")
        self.assertIn("start", proc.stdout.readline())
        proc.terminate()
        _, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 130, err)
        pid = int(child_pid.read_text())
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and _alive(pid):
            time.sleep(0.05)
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)
            self.fail("a process warp-gate started outlived a stop")

    def test_proceeding_ends_signed_in(self):
        (self.work / "sign-in.json").write_text(json.dumps({"wait": True}))
        proc = self.start("login", "pd__wispr", "--events")
        self.wait_for(self.work / "waiting")
        (self.work / "proceed").write_text("1")
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(json.loads(out.splitlines()[-1])["data"]["state"], "signed in")

    # -- the Mac app's fixtures -------------------------------------------

    def check_fixture(self, name: str, *args, code: int = 0, steer: dict | None = None) -> str:
        """Run ``swe mcp gateway <args>`` and hold its stdout to the Mac
        fixture ``name``. Refresh with ``SWE_REFRESH_FIXTURES=1``."""
        if steer is not None:
            (self.work / "sign-in.json").write_text(json.dumps(steer))
        result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", *args],
                                capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual(result.returncode, code, result.stderr)
        target = MAC_FIXTURES / name
        if os.environ.get("SWE_REFRESH_FIXTURES"):
            target.write_text(result.stdout)
        self.assertEqual(result.stdout, target.read_text(), f"{name} is not what swe prints")
        return result.stdout

    def test_fixture_login_events_signed_in(self):
        self.check_fixture("swe-mcp-gateway-login-events.jsonl", "login", "pd__wispr", "--events")

    def test_fixture_login_events_failed(self):
        self.check_fixture("swe-mcp-gateway-login-events-failed.jsonl", "login", "pd__wispr",
                           "--events", code=1, steer={"fail": "browser"})

    def test_fixture_logout_events(self):
        self.check_fixture("swe-mcp-gateway-logout-events.jsonl", "logout", "pd__wispr",
                           "--events")

    def test_nothing_secret_is_printed(self):
        for args in (("login", "pd__wispr", "--events"), ("login", "pd__wispr", "--json"),
                     ("logout", "pd__wispr", "--events")):
            result = subprocess.run([sys.executable, "-m", "swe.mcp", "gateway", *args],
                                    capture_output=True, text=True, env=self.env(), timeout=60)
            for word in ("access_token", "refresh_token", "code_verifier", "client_secret"):
                self.assertNotIn(word, result.stdout + result.stderr, args)


if __name__ == "__main__":
    unittest.main()

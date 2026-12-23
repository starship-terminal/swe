"""Writes the invented home folder the demo hub is run against.

Run by ``build.py`` inside the closed-in environment (``guard.py``): the
harness logs, the registry, one hub folder with skills, a plugin, hooks and
MCP servers, three small git repositories, and the hub's own settings. The
words come from ``content.py``; the figures from a seeded generator, so two
builds on one day differ only in their clock.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import random
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content as C  # noqa: E402
import guard  # noqa: E402

DAY = 86400.0
DAYS = 190
MODELS = {"claude": (("claude-opus-5-5", 5), ("claude-sonnet-5-5", 4), ("claude-haiku-5-5", 1)),
          "codex": (("gpt-6-astra", 3), ("gpt-6.1-sol", 5)),
          "opencode": (("gemini-3.8-flash", 1),)}


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ts * 1000) % 1000:03d}Z"


def write(path: Path, text: str, mode: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode:
        path.chmod(mode)
    return path


def write_json(path: Path, value) -> Path:
    return write(path, json.dumps(value, indent=2) + "\n")


def printed(command: str, rng: random.Random) -> str:
    """What the check would have printed."""
    n, seconds = rng.randint(6, 90), rng.uniform(0.6, 9)
    if command.startswith("pytest"):
        return f"{n} passed in {seconds:.2f}s"
    if command.startswith("pnpm"):
        return f"Test Files  {n // 6 + 1} passed\n     Tests  {n} passed\n  Duration  {seconds:.2f}s"
    if command.startswith("flutter"):
        return f"00:{int(seconds):02d} +{n}: All tests passed!"
    return f"Done in {seconds:.1f}s"


def git(cwd: Path, *args: str, when: float | None = None) -> None:
    dates = {} if when is None else {"GIT_AUTHOR_DATE": f"{int(when)} +0000", "GIT_COMMITTER_DATE": f"{int(when)} +0000"}
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env={**os.environ, **dates})


class Sample:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.home = guard.home_of(root)
        self.hub = self.home / ".swe"
        self.rng = random.Random(20260701)
        self.now = time.time()
        self.sessions: list[dict] = []

    def uid(self) -> str:
        return str(uuid.UUID(int=self.rng.getrandbits(128), version=4))

    # ------------------------------------------------------------ sessions

    def plan(self) -> None:
        """When each session ran, on what and in which harness."""
        rng, jobs = self.rng, []
        going = (1, 10)  # the two still running
        for i, task in enumerate(C.TASKS):
            if i in going:
                continue
            # The written tasks are the recent ones; the newest first in the list.
            jobs.append((0.6 + i * 1.15 + rng.random() * 0.6, task, C.TITLES[i]))
        n = 118
        day = 1.0
        while day < DAYS:
            weekend = datetime.fromtimestamp(self.now - day * DAY, timezone.utc).weekday() >= 5
            for _ in range(rng.choice((0, 0, 1) if weekend else (0, 1, 2, 2, 3))):
                repo, ask, path, command, reply = C.CHORES[n % len(C.CHORES)]
                jobs.append((day + rng.random() * 0.3, (repo, ask.format(n=n), path, command, reply),
                             C.CHORE_TITLES[n % len(C.CHORES)].format(n=n)))
                n -= 1 if n > 20 else -90
            day += 1
        for age, task, title in jobs:
            harness = rng.choices(("claude", "codex", "opencode"), (6, 3, 1))[0]
            start = self.at_work(age)
            model = rng.choices([m for m, _ in MODELS[harness]], [w for _, w in MODELS[harness]])[0]
            self.sessions.append({"harness": harness, "start": start, "task": task, "title": title, "model": model, "id": self.uid(),
                                  "followup": rng.random() < 0.45, "turns": rng.randint(8, 22), "live": False})
        # Two that are still going.
        for i, harness, minutes in zip(going, ("claude", "codex"), (2, 4)):
            task = C.TASKS[i]
            self.sessions.append({"harness": harness, "title": C.TITLES[i], "start": self.now - (minutes + 14) * 60, "task": task,
                                  "model": MODELS[harness][0][0], "id": self.uid(), "followup": False, "turns": 6, "live": True})

    def at_work(self, age: float) -> float:
        """The start of a session ``age`` days ago, moved into the working day."""
        when = self.now - age * DAY
        midnight = when - when % DAY
        start = midnight + (8.5 + ((when % DAY) / DAY) * 9.5) * 3600
        return start if start < self.now - 5 * 3600 else self.now - (5 + self.rng.random() * 2) * 3600

    def steps(self, s: dict) -> list[tuple]:
        """The conversation: (kind, when, payload), with token use per reply."""
        repo, ask, path, command, reply = s["task"]
        rng, t = self.rng, s["start"]
        out: list[tuple] = [("user", t, ask)]
        context = rng.randint(30_000, 70_000)

        def usage() -> dict:
            nonlocal context
            grow = rng.randint(1_500, 11_000)
            context += grow
            return {"fresh": rng.randint(40, 900), "write": grow, "read": context, "out": rng.randint(250, 2_600)}

        t += rng.uniform(4, 9)
        out.append(("think", t, (f"Start with {path} and the test that covers it.", usage())))
        t += rng.uniform(3, 9)
        out.append(("tool", t, ("Read", {"file_path": f"{self.repo(repo)}/{path}"}, f"Read {path}.", usage())))
        for i in range(s["turns"]):
            t += rng.uniform(40, 420)
            if i % 2:
                out.append(("tool", t, ("Edit", {"file_path": f"{self.repo(repo)}/{path}"}, f"Updated {path}.", usage())))
            else:
                out.append(("tool", t, ("Bash", {"command": command, "description": "Run the check"}, printed(command, rng), usage())))
        if s["live"]:
            out.append(("tool", self.now - 20, ("Bash", {"command": command, "description": "Run the check"}, None, usage())))
            return out
        t += rng.uniform(8, 30)
        out.append(("say", t, (reply, usage())))
        if s["followup"]:
            q, a = rng.choice(C.FOLLOWUPS)
            t += rng.uniform(60, 500)
            out.append(("user", t, q))
            t += rng.uniform(8, 60)
            out.append(("say", t, (a.format(slug=Path(path).stem.lower().replace("_", "-")), usage())))
        return out

    def repo(self, name: str) -> str:
        return f"{self.home}/code/{name}"

    def write_claude(self, s: dict, steps: list[tuple]) -> None:
        cwd = self.repo(s["task"][0])
        path = self.home / ".claude/projects" / cwd.replace("/", "-").replace(".", "-") / f"{s['id']}.jsonl"
        base = {"sessionId": s["id"], "cwd": cwd, "version": "2.1.300", "gitBranch": "main", "userType": "external",
                "isSidechain": False}
        rows, parent = [], None

        def row(kind: str, ts: float, message: dict, **more) -> None:
            nonlocal parent
            rows.append({**base, "type": kind, "uuid": self.uid(), "parentUuid": parent, "timestamp": iso(ts), "message": message, **more})
            parent = rows[-1]["uuid"]

        def reply(ts: float, block: dict, use: dict, stop: str) -> None:
            row("assistant", ts, {"id": "msg_" + self.uid().replace("-", "")[:22], "type": "message", "role": "assistant",
                                  "model": s["model"], "content": [block], "stop_reason": stop,
                                  "usage": {"input_tokens": use["fresh"], "output_tokens": use["out"],
                                            "cache_read_input_tokens": use["read"], "cache_creation_input_tokens": use["write"]}},
                requestId="req_" + self.uid().replace("-", "")[:22])

        for kind, ts, data in steps:
            if kind == "user":
                row("user", ts, {"role": "user", "content": data})
            elif kind == "think":
                reply(ts, {"type": "thinking", "thinking": data[0], "signature": ""}, data[1], "tool_use")
            elif kind == "say":
                reply(ts, {"type": "text", "text": data[0]}, data[1], "end_turn")
            else:
                name, args, result, use = data
                call = "toolu_" + self.uid().replace("-", "")[:22]
                reply(ts, {"type": "tool_use", "id": call, "name": name, "input": args}, use, "tool_use")
                if result is not None:
                    row("user", ts + 1.5, {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call, "content": result}]})
        rows.append({"type": "ai-title", "aiTitle": s["title"], "sessionId": s["id"]})
        self.finish(path, rows, steps)

    def write_codex(self, s: dict, steps: list[tuple]) -> None:
        cwd, start = self.repo(s["task"][0]), datetime.fromtimestamp(s["start"], timezone.utc)
        path = self.home / ".codex/sessions" / start.strftime("%Y/%m/%d") / f"rollout-{start.strftime('%Y-%m-%dT%H-%M-%S')}-{s['id']}.jsonl"
        rows = [{"timestamp": iso(s["start"]), "type": "session_meta", "payload": {
                    "id": s["id"], "timestamp": iso(s["start"]), "cwd": cwd, "originator": "codex_cli_rs", "cli_version": "0.167.0", "source": "cli"}},
                {"timestamp": iso(s["start"]), "type": "event_msg", "payload": {"type": "task_started", "started_at": int(s["start"])}},
                {"timestamp": iso(s["start"]), "type": "turn_context", "payload": {"cwd": cwd, "model": s["model"], "approval_policy": "on-request"}}]
        total = [0, 0, 0, 0]

        def add(ts: float, kind: str, payload: dict) -> None:
            rows.append({"timestamp": iso(ts), "type": kind, "payload": payload})

        def count(ts: float, use: dict) -> None:
            last = [use["fresh"] + use["write"] + use["read"], use["read"], use["out"], use["out"] // 4]
            for i, v in enumerate(last):
                total[i] += v
            names = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens")
            add(ts, "event_msg", {"type": "token_count", "info": {
                "total_token_usage": {**dict(zip(names, total)), "total_tokens": total[0] + total[2]},
                "last_token_usage": {**dict(zip(names, last)), "total_tokens": last[0] + last[2]}}})

        for kind, ts, data in steps:
            if kind == "user":
                add(ts, "response_item", {"type": "message", "role": "user", "content": [{"type": "input_text", "text": data}]})
            elif kind == "think":
                add(ts, "response_item", {"type": "reasoning", "summary": [{"type": "summary_text", "text": data[0]}]})
                count(ts, data[1])
            elif kind == "say":
                add(ts, "response_item", {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": data[0]}]})
                count(ts, data[1])
            else:
                name, args, result, use = data
                call = "call_" + self.uid().replace("-", "")[:20]
                command = args.get("command") or f"sed -n 1,200p {args['file_path'].split('/', 5)[-1]}"
                add(ts, "response_item", {"type": "function_call", "name": "shell", "call_id": call,
                                          "arguments": json.dumps({"command": ["bash", "-lc", command]})})
                if result is not None:
                    add(ts + 1.5, "response_item", {"type": "function_call_output", "call_id": call, "output": result})
                count(ts + 1.6, use)
        if not s["live"]:
            add(steps[-1][1] + 0.5, "event_msg", {"type": "task_complete"})
        self.finish(path, rows, steps)
        names = self.home / ".codex/session_index.jsonl"
        with names.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"id": s["id"], "thread_name": s["title"], "updated_at": iso(s["start"] + 4)}) + "\n")

    def finish(self, path: Path, rows: list[dict], steps: list[tuple]) -> None:
        write(path, "".join(json.dumps(r) + "\n" for r in rows))
        os.utime(path, (steps[-1][1] + 2,) * 2)

    def write_opencode(self, chosen: list[tuple[dict, list[tuple]]]) -> None:
        db = self.home / ".local/share/opencode/opencode.db"
        db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(db)
        conn.executescript("""
            CREATE TABLE session (id TEXT PRIMARY KEY, project_id TEXT NOT NULL, parent_id TEXT, directory TEXT NOT NULL,
              title TEXT NOT NULL, workspace_id TEXT, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL);
            CREATE TABLE workspace (id TEXT PRIMARY KEY, provider TEXT NOT NULL);
            CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER NOT NULL,
              time_updated INTEGER NOT NULL, data TEXT NOT NULL);
            CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL,
              time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL, data TEXT NOT NULL);""")
        serial = 0
        for s, steps in chosen:
            sid = "ses_" + s["id"].replace("-", "")[:24]
            conn.execute("INSERT INTO session VALUES (?, 'demo', NULL, ?, ?, NULL, ?, ?)",
                         (sid, self.repo(s["task"][0]), s["title"], int(s["start"] * 1000), int(steps[-1][1] * 1000)))
            for kind, ts, data in steps:
                serial += 1
                mid, ms = f"msg_{serial:06d}", int(ts * 1000)
                use = None if kind == "user" else data[-1]
                info: dict = {"role": "user"} if use is None else {
                    "role": "assistant", "modelID": s["model"], "providerID": "google", "finish": "stop", "cost": 0,
                    "time": {"created": ms, "completed": ms + 900},
                    "tokens": {"input": use["fresh"], "output": use["out"], "reasoning": 0, "cache": {"read": use["read"], "write": use["write"]}}}
                part = ({"type": "text", "text": data if kind == "user" else data[0]} if kind in ("user", "say")
                        else {"type": "reasoning", "text": data[0]} if kind == "think"
                        else {"type": "tool", "tool": data[0].lower(), "state": {"status": "completed", "input": data[1], "output": data[2]}})
                conn.execute("INSERT INTO message VALUES (?, ?, ?, ?, ?)", (mid, sid, ms, ms, json.dumps(info)))
                conn.execute("INSERT INTO part VALUES (?, ?, ?, ?, ?, ?)", (f"prt_{serial:06d}", mid, sid, ms, ms, json.dumps(part)))
        conn.commit()
        conn.close()

    def write_sessions(self) -> None:
        opencode = []
        for s in self.sessions:
            steps = self.steps(s)
            s["end"] = steps[-1][1]
            if s["harness"] == "claude":
                self.write_claude(s, steps)
            elif s["harness"] == "codex":
                self.write_codex(s, steps)
            else:
                opencode.append((s, steps))
        self.write_opencode(opencode)

    # ------------------------------------------------------------ the hub folder

    def write_hub(self) -> None:
        write(self.hub / "AGENTS.md", C.AGENTS_MD)
        for name, (description, body) in C.SKILLS.items():
            title = name.replace("-", " ").capitalize()
            write(self.hub / "skills" / name / "SKILL.md",
                  f"---\nname: {name}\ndescription: {description}\n---\n\n# {title}\n\n{body}\n")
        write(self.hub / "hooks/shared/no-push-to-main.py", C.SHARED_HOOK.replace("\nimport json", "\n# events: [PreToolUse]\nimport json", 1), 0o755)
        write(self.hub / "hooks/claude/format-on-save.py", C.CLAUDE_HOOK, 0o755)
        market = self.hub / "plugins/quillworks"
        plugins = {"git-helpers": ("Branch, commit and pull request helpers", "tidy-branch", "Clean up a branch before review."),
                   "copy-desk": ("Short, clear words for labels and errors", "rename-labels", "Rename labels so a new user understands them.")}
        write_json(market / ".claude-plugin/marketplace.json", {
            "name": "quillworks", "owner": {"name": "Quillworks (invented)"}, "description": "The team's own plugins",
            "plugins": [{"name": n, "source": f"./plugins/{n}", "description": d, "version": "1.2.0"} for n, (d, _, _) in plugins.items()]})
        for n, (d, skill, says) in plugins.items():
            write_json(market / f"plugins/{n}/.claude-plugin/plugin.json", {"name": n, "version": "1.2.0", "description": d})
            write(market / f"plugins/{n}/skills/{skill}/SKILL.md", f"---\nname: {skill}\ndescription: {says}\n---\n\n{says}\n")
        cache = self.home / ".claude/plugins/cache/quillworks/git-helpers/1.2.0"
        for f in sorted((market / "plugins/git-helpers").rglob("*")):
            if f.is_file():
                for home in (cache, self.home / ".codex/plugins/cache/quillworks/git-helpers/1.2.0"):
                    write(home / f.relative_to(market / "plugins/git-helpers"), f.read_text(encoding="utf-8"))
        source = {"source": "directory", "path": str(market)}
        write_json(self.home / ".claude/plugins/known_marketplaces.json",
                   {"quillworks": {"source": source, "installLocation": str(market), "lastUpdated": iso(self.now - 3 * DAY)}})
        write_json(self.home / ".claude/plugins/installed_plugins.json", {"version": 2, "plugins": {
            "git-helpers@quillworks": [{"scope": "user", "installPath": str(cache), "version": "1.2.0", "installedAt": iso(self.now - 20 * DAY)}]}})
        hooks = self.home / ".claude/hooks"
        write_json(self.home / ".claude/settings.json", {
            "enabledPlugins": {"git-helpers@quillworks": True},
            "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": f"{hooks}/_generated/no-push-to-main.py"}]}],
                      "PostToolUse": [{"matcher": "Edit|Write", "hooks": [{"type": "command", "command": f"{hooks}/format-on-save.py", "timeout": 20}]}]}})
        write(self.home / ".codex/config.toml",
              f'model = "gpt-6.1-sol"\n\n[marketplaces.quillworks]\nsource_type = "local"\nsource = "{market}"\n\n'
              '[plugins."git-helpers@quillworks"]\nenabled = true\n')
        write_json(self.home / ".config/opencode/opencode.json", {"$schema": "https://opencode.ai/config.json"})
        write_json(self.hub / "mcp.json", {"mcpServers": C.MCP_SERVERS})
        write_json(self.hub / "config/config.json", {"worktree": {"roots": [f"{self.home}/code"]}})

    def write_repos(self) -> None:
        write(self.home / ".gitconfig", "[user]\n\tname = Robin\n\temail = robin@example.com\n[init]\n\tdefaultBranch = main\n")
        for name, about in C.REPOS.items():
            repo = Path(self.repo(name))
            write(repo / "README.md", f"# {name}\n\n{about}.\n")
            write(repo / "AGENTS.md", f"# {name}\n\n{about}.\n\nRun the tests before you open a pull request.\n")
            for t in C.TASKS:
                if t[0] == name and not (repo / t[2]).exists():
                    write(repo / t[2], "{}\n" if t[2].endswith(".json") else "")
            self.git_init(repo, name, "Start from the current app")
            for row in C.PULLS[name][:2]:
                git(repo, "worktree", "add", "-q", "-b", row[2], f"../{name}-{row[2].split('/')[-1]}")
        dirty = self.home / "code" / "tidepool-api-batch-import"
        write(dirty / "NOTES.md", "Compare 500 and 5,000 stations before merging.\n")

    def git_init(self, repo: Path, name: str, message: str) -> None:
        """A repository whose origin is the invented one, already pushed."""
        git(repo, "init", "-q")
        git(repo, "remote", "add", "origin", f"https://github.com/{C.OWNER}/{name}.git")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", message, when=self.now - self.rng.uniform(1.2, 4) * DAY)
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(repo, "branch", "-q", "--set-upstream-to=origin/main")

    def write_state(self) -> None:
        """What the hub keeps itself: pins, hook runs, tasks and plan limits."""
        from swe.github import repos
        from swe.hooks import shim_runtime
        from swe.remote import tasks
        from swe.sessions import transcript_mirror

        # The hub takes over transcripts nobody has written to for 30 days, in
        # the background: it would move the old chats while they are recorded.
        transcript_mirror.set_handover(None, enabled=False)
        for name in C.REPOS:
            repos.add_pinned(f"{C.OWNER}/{name}")
        shared = str(self.hub / "hooks/claude/_generated/no-push-to-main.py")
        fmt = str(self.hub / "hooks/claude/format-on-save.py")
        for i in range(260):
            ts = self.now - self.rng.random() ** 2 * 29 * DAY
            block = i % 23 == 0
            name, script, event = (("no-push-to-main", shared, "PreToolUse") if i % 3 else ("format-on-save", fmt, "PostToolUse"))
            block = block and name == "no-push-to-main"
            shim_runtime.record(name, "block" if block else "allow", "Open a pull request instead of pushing to main." if block else "",
                                harness="claude", event=event, session_id=self.sessions[i % 40]["id"],
                                cwd=self.repo(self.sessions[i % 40]["task"][0]), duration_ms=self.rng.randint(18, 140),
                                exit_code=2 if block else 0, script=script, ts=ts)
        recent = sorted((s for s in self.sessions if s["harness"] != "opencode"), key=lambda s: -s["end"])
        for s, (repo, kind, row) in zip([s for s in recent if s["task"][0] == "tidepool-api"][:3], (
                ("tidepool-api", "pull", C.PULLS["tidepool-api"][0]), ("tidepool-api", "pull", C.PULLS["tidepool-api"][2]),
                ("tidepool-api", "issue", C.ISSUES["tidepool-api"][0]))):
            ref = tasks.parse_ref({"source": "github", "kind": kind, "repo": f"{C.OWNER}/{repo}", "ref": row[0], "title": row[1]})
            key = s["id"] if s["harness"] == "claude" else f"rollout-{datetime.fromtimestamp(s['start'], timezone.utc):%Y-%m-%dT%H-%M-%S}-{s['id']}"
            tasks.link(None, ref, session_key=f"{s['harness']}:{key}", now=s["end"])

    def limits(self) -> None:
        """Plan limits as the providers last reported them."""
        def window(name: str, used: int, seconds: int, left: float) -> dict:
            return {"window": name, "used_percent": used, "limit_reached": False, "reset_at": self.now + left, "window_seconds": seconds}

        plans = {"claude": ("max", [window("5h", 38, 18000, 2.2 * 3600), window("7d", 61, 604800, 3.1 * DAY)]),
                 "codex": ("pro", [window("5h", 12, 18000, 3.6 * 3600), window("7d", 27, 604800, 5.4 * DAY)]),
                 "cursor": ("pro", [window("30d", 44, 2592000, 12 * DAY)])}
        limits = {}
        for name, (plan, windows) in plans.items():
            top = max(windows, key=lambda w: w["used_percent"])
            limits[name] = {"tool_name": name, "used_percent": top["used_percent"], "limit_reached": False,
                            "reset_at": top["reset_at"], "plan_type": plan, "window_seconds": top["window_seconds"],
                            "window": top["window"], "windows": windows, "email": "robin@example.com"}
        from swe.harness import rate_limits
        rate_limits._save_cached(limits, no_data=("opencode", "gemini"))


def swe(*args: str) -> None:
    """One real ``swe`` command, in process, inside the guard."""
    from swe import cli

    out = io.StringIO()
    argv, sys.argv = sys.argv, ["swe", *args]
    code: object = 0
    try:
        with contextlib.redirect_stdout(out):
            code = cli.main()
    except SystemExit as exc:
        code = exc.code
    finally:
        sys.argv = argv
    if code not in (0, None):
        sys.exit(f"demo: swe {' '.join(args)} failed ({code})\n{out.getvalue()}")


def main() -> None:
    root = guard.install()
    s = Sample(root)
    s.plan()
    s.write_sessions()
    s.write_hub()
    s.write_repos()
    swe("harness", "discover", "--apply")
    for name in ("claude", "codex", "opencode", "cursor"):
        swe("harness", "star", name)
    swe("init")
    swe("hooks", "sync")
    swe("mcp", "sync", "swe", "claude", "codex", "opencode")
    s.git_init(s.hub, "swe-hub", "Shared instructions, skills, hooks and servers")
    s.write_state()
    s.limits()
    print(f"sample: {len(s.sessions)} invented sessions")


if __name__ == "__main__":
    main()

"""Records the real hub's answers over the sample home.

Asks every GET the web app's pages make on first load and on their main
controls, and writes them to ``$DEMO_ROOT/record``:

  index.json   {"schema", "recordedAt", "keys": {request: [file, answer]}}
  <group>.json {answer id: answer}

``demo.js`` answers the app from these. ``key_of`` here and ``keyOf`` there
must name a request the same way; tests/test_demo_bundle.py runs both.
A request the demo misses is named in the browser's console: add it to
``requests``.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import content as C  # noqa: E402
import guard  # noqa: E402
import hub  # noqa: E402

PERIODS = ("today", "7d", "month", "30d", "90d", "365d", "all")
# These only ask the hub to look again, or name the reader's clock; the demo
# has one recording and one clock (UTC).
IGNORED = {"tz", "rescan", "refresh", "force", "fetch", "cached"}
BUDGET = 11 * 1024 * 1024


def _enc(text: str) -> str:
    return quote(text, safe="-_.!~*'()")  # encodeURIComponent's set


def key_of(url: str, today: str = "") -> str:
    """The name an answer is kept under: the path, then the query sorted by name."""
    path, _, query = url.partition("?")
    args = {k: v for k, v in parse_qsl(query, keep_blank_values=True) if k not in IGNORED and v != ""}
    if path == "/v1/app/calendar":
        args = calendar_args(args, today)
    elif path in ("/v1/app/pricing", "/v1/app/models") and "harness" in args:
        args["harness"] = ",".join(sorted(args["harness"].split(",")))
    pairs = sorted(args.items())
    return path + ("?" + "&".join(f"{_enc(k)}={_enc(v)}" for k, v in pairs) if pairs else "")


def calendar_args(args: dict, today: str) -> dict:
    """One recording per range: a week by its first day, a month by its
    first; only those two depend on which day starts the week."""
    mode = args.get("mode") or "week"
    anchor = date.fromisoformat(args.get("anchor") or today)
    first = "7" if args.get("first_weekday") == "7" else "1"
    if mode == "week":
        anchor -= timedelta(days=(anchor.isoweekday() - int(first)) % 7)
    if mode == "month":
        anchor = anchor.replace(day=1)
    out = {"mode": mode, "anchor": anchor.isoformat()}
    if mode in ("week", "month"):
        out["first_weekday"] = first
    if mode == "days":
        out["n"] = args.get("n") or "7"
    return out


def months_back(day: date, count: int) -> date:
    index = day.year * 12 + day.month - 1 - count
    return date(index // 12, index % 12 + 1, 1)


def refs(value) -> list[str]:
    """Every plugin ref a catalogue names."""
    if isinstance(value, dict):
        own = [value["ref"]] if isinstance(value.get("ref"), str) else []
        return own + [r for v in value.values() for r in refs(v)]
    return [r for v in value for r in refs(v)] if isinstance(value, list) else []


def allowed(value):
    """The answer without the rows for Supabase, a service the Status and
    Settings pages offer: the site that shows the demo refuses any file that
    names its address, as a sign of a live backend."""
    if isinstance(value, dict):
        return {k: allowed(v) for k, v in value.items()}
    if isinstance(value, list):
        return [allowed(v) for v in value if not (isinstance(v, dict) and v.get("id") == "supabase")]
    return value


class Recorder:
    def __init__(self, client: hub.Client, root: Path) -> None:
        self.client, self.root, self.out = client, root, root / "record"
        self.keys: dict[str, list[str]] = {}
        self.groups: dict[str, dict[str, object]] = {}
        self.today = time.strftime("%Y-%m-%d", time.gmtime())
        home = str(guard.home_of(root))
        plain = home.replace("/private/tmp/", "/tmp/")
        # Longest first: the home as itself, as /tmp spells it, and as Claude names a project folder.
        self.names = [(home, guard.SHOWN_HOME), (plain, guard.SHOWN_HOME),
                      (home.replace("/", "-"), guard.SHOWN_HOME.replace("/", "-")),
                      # and as a request's query spells it.
                      (_enc(home), _enc(guard.SHOWN_HOME)), (str(root), ""), (str(root).replace("/private/tmp/", "/tmp/"), "")]
        self.leaks = [str(root), root.name, guard.REAL_HOME, guard.REAL_HOST, guard.REAL_HOST.split(".")[0]]
        if guard.REAL_USER not in ("root", "runner", guard.USER):
            self.leaks.append(guard.REAL_USER)

    def shown(self, text: str) -> str:
        for real, name in self.names:
            text = text.replace(real, name)
        return text

    def get(self, path: str, group: str) -> dict:
        """Ask the hub, keep the answer, and return it as the hub gave it."""
        status, kind, body = self.client.get(path)
        text = body.decode("utf-8")
        if status != 200 or "json" not in kind:
            sys.exit(f"demo: GET {path} answered {status}: {text[:300]}")
        shown = self.shown(text)
        key = key_of(self.shown(path), self.today)
        for word in self.leaks:
            for where in (shown, key):
                if word and word.lower() in where.lower():
                    at = where.lower().index(word.lower())
                    sys.exit(f"demo: the answer to {path} names this machine: ...{where[max(0, at - 60):at + 60]}...")
        ident = hashlib.sha256(shown.encode()).hexdigest()[:12]
        self.groups.setdefault(group, {})[ident] = allowed(json.loads(shown))
        self.keys[key] = [group, ident]
        return json.loads(text)

    # ------------------------------------------------------------ what the pages ask

    def requests(self) -> None:
        get = self.get
        for period in PERIODS:
            get(f"/v1/app/overview?period={period}", "usage")
        for page in ("pricing", "models"):
            for period in PERIODS:
                names = get(f"/v1/app/{page}?period={period}", "usage")["harness_options"]
                for bits in range(1, 2 ** len(names)):
                    picked = ",".join(n for i, n in enumerate(names) if bits >> i & 1)
                    get(f"/v1/app/{page}?period={period}&harness={_enc(picked)}", "usage")
        self.calendar()
        self.sessions()
        self.github()
        for path in ("/v1/status", "/v1/machines", "/v1/usage", "/v1/app/harnesses", "/v1/app/harness?view=discover",
                     "/v1/app/tasks", "/v1/app/tasks?harnesses=1", "/v1/app/inbox", "/v1/inbox", "/v1/inbox?done=1",
                     "/v1/app/plugins?view=health", "/v1/app/mcp", "/v1/app/mcp?view=gateway",
                     "/v1/app/status", "/v1/app/status?view=catalogue", "/v1/app/settings", "/v1/app/settings?part=remote",
                     "/v1/app/settings?part=remote_setup", "/v1/app/settings?part=github", "/v1/app/settings?part=hub_sync",
                     "/v1/app/doctor", "/v1/app/setup", "/v1/app/setup?hub=1"):
            get(path, "pages")
        for interval in (3, 10, 30, 60, 300):
            get(f"/v1/app/compute?interval={interval}", "compute")
        for ref in sorted(set(refs(get("/v1/app/plugins?view=explore", "pages")))):
            get(f"/v1/app/plugins?info={_enc(ref)}", "pages")
        skills = get("/v1/app/skills", "pages")["skills"]
        for skill in skills:
            get(f"/v1/app/skills?skill={_enc(skill['path'])}", "pages")
        home = str(guard.home_of(self.root))
        get("/v1/app/agents", "pages")
        for name in C.REPOS:
            get(f"/v1/app/agents?folder={_enc(f'{home}/code/{name}')}", "pages")
        for row in get("/v1/app/hooks", "pages")["hooks"]:
            get(f"/v1/app/hooks?hook={_enc(row['name'])}&harness={row['harness']}&tier={row['tier']}", "pages")
            get(f"/v1/app/hooks?hook={_enc(row['name'])}&harness={row['harness']}", "pages")
        for window in ("24h", "7d", "30d"):
            get(f"/v1/app/hooks?stats={window}", "pages")
        for tree in get("/v1/app/worktrees?scope=all", "pages")["worktrees"]:
            get(f"/v1/app/worktrees?worktree={_enc(tree['path'])}", "pages")
        machine = get("/v1/machines", "pages")["machines"][0]["id"]
        get(f"/v1/folders?machine={machine}", "pages")
        for folder in ("", "/code", *(f"/code/{n}" for n in C.REPOS)):
            get(f"/v1/folders?path={_enc(home + folder)}&machine={machine}", "pages")

    def calendar(self) -> None:
        today = date.fromisoformat(self.today)
        for first in (1, 7):
            for week in range(-1, 9):
                self.get(f"/v1/app/calendar?mode=week&n=7&anchor={self.week(today, first, week)}&first_weekday={first}", f"calendar-week-{first}")
            for month in range(-1, 4):
                self.get(f"/v1/app/calendar?mode=month&n=7&anchor={months_back(today, month)}&first_weekday={first}", "calendar-month")
        for back in range(-1, 15):
            self.get(f"/v1/app/calendar?mode=day&n=7&anchor={today - timedelta(days=back)}&first_weekday=1", "calendar-day")
        for n in range(2, 10):
            for step in (-1, 0, 1):
                self.get(f"/v1/app/calendar?mode=days&n={n}&anchor={today - timedelta(days=step * n)}&first_weekday=1", "calendar-days")

    @staticmethod
    def week(day: date, first: int, back: int) -> date:
        return day - timedelta(days=(day.isoweekday() - first) % 7 + 7 * back)

    def sessions(self) -> None:
        self.get("/v1/sessions", "sessions")
        for row in self.get("/v1/app/sessions", "sessions")["sessions"]:
            key = _enc(row["key"])
            group = "chat-" + hashlib.sha256(row["id"].encode()).hexdigest()[0]
            self.get(f"/v1/sessions?key={key}", group)
            # The hub starts reading a transcript when its chat is first opened.
            for _ in range(300):
                status, _kind, body = self.client.get(f"/v1/sessions/{key}/messages?limit=500")
                if status == 200 and json.loads(body).get("messages"):
                    break
                time.sleep(0.05)
            else:
                sys.exit(f"demo: the chat of {row['key']} never loaded; the hub answered {status}: {body[:200]!r}")
            self.settle(key)
            self.get(f"/v1/sessions/{key}/messages?limit=500", group)
            self.get(f"/v1/sessions/{key}/queue", group)
            self.get(f"/v1/sessions/{key}/commands", "sessions")

    def settle(self, key: str) -> None:
        """Wait until a transcript has been read to its end."""
        last = None
        while True:
            now = self.client.get(f"/v1/sessions/{key}/messages?limit=500")[2]
            if now == last:
                return
            last = now
            time.sleep(0.06)

    def github(self) -> None:
        self.get("/v1/pulls", "pages")
        self.get("/v1/app/repositories", "pages")
        self.get("/v1/app/repositories?harnesses=1", "pages")
        for repo in C.REPOS:
            name = _enc(f"{C.OWNER}/{repo}")
            self.get(f"/v1/app/repositories?repo={name}", "pages")
            for row in C.PULLS[repo]:
                self.get(f"/v1/app/repositories?repo={name}&pr={row[0]}", "pages")
                self.get(f"/v1/pulls/{C.OWNER}/{repo}/{row[0]}", "pages")
            for row in C.ISSUES[repo]:
                self.get(f"/v1/issues/{C.OWNER}/{repo}/{row[0]}", "pages")

    def write(self) -> None:
        self.out.mkdir()
        sizes = {}
        for group, answers in self.groups.items():
            text = json.dumps(answers, ensure_ascii=False, separators=(",", ":"))
            (self.out / f"{group}.json").write_text(text, encoding="utf-8")
            sizes[group] = len(text.encode())
        if sum(sizes.values()) > BUDGET:
            sys.exit(f"demo: the recording is over its budget: {sizes}")
        index = {"schema": 1, "recordedAt": time.time(), "today": self.today, "keys": self.keys}
        (self.out / "index.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"record: {len(self.keys)} answers, {sum(sizes.values()) / 1048576:.1f} MB in {len(sizes)} files")


def main() -> None:
    with hub.running() as (client, root):
        recorder = Recorder(client, root)
        recorder.requests()
        recorder.write()


if __name__ == "__main__":
    main()

"""The real hub, started in this process over the sample home.

``running()`` yields a client that asks it over loopback HTTP as one paired
device, the way the web app does. The only parts swapped out are the ones that
would read this machine: the Compute page samples an invented /proc.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard  # noqa: E402

UPTIME = 6 * 86400  # how long the invented machine has been up


class Client:
    """One kept-open connection: a recording asks thousands of times."""

    def __init__(self, port: int, credential: str) -> None:
        self.port, self.credential = port, credential
        self.conn: http.client.HTTPConnection | None = None

    def get(self, path: str) -> tuple[int, str, bytes]:
        for last in (False, True):
            if self.conn is None:
                self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
            try:
                self.conn.request("GET", path, headers={"Authorization": f"Bearer {self.credential}", "X-Swe-Pair": "1"})
                resp = self.conn.getresponse()
                return resp.status, resp.headers.get("Content-Type") or "", resp.read()
            except (ConnectionError, http.client.RemoteDisconnected):
                # The hub closes an idle connection; ask once more on a new one.
                self.conn.close()
                self.conn = None
                if last:
                    raise
        raise AssertionError("unreachable")


# pid, parent, threads, memory MB, share of one core, hours up, command
PROCESSES = [
    (4101, 1, 1, 9, 0.0, 30, ["/bin/sh", "-l"]),
    (4110, 4101, 14, 1486, 0.31, 0.3, ["claude"]),
    (4131, 4110, 11, 284, 0.04, 0.3, ["node", "/usr/lib/node_modules/docs-search-mcp/index.js"]),
    (4132, 4110, 13, 921, 0.09, 0.3, ["node", "/usr/lib/node_modules/browser-mcp/index.js", "--headless"]),
    (4170, 4110, 4, 418, 0.72, 0.01, ["python3", "-m", "pytest", "tests/test_limits.py", "-q"]),
    (4188, 4101, 22, 2230, 0.18, 0.4, ["codex"]),
    (4201, 4188, 11, 278, 0.02, 0.4, ["node", "/usr/lib/node_modules/docs-search-mcp/index.js"]),
    (3902, 1, 11, 874, 0.0, 41, ["node", "/usr/lib/node_modules/browser-mcp/index.js", "--headless"]),
]


def invented_proc(root: Path, now: float, at: float) -> Path:
    """A /proc as Linux lays it out, at time ``at``."""
    tick = os.sysconf("SC_CLK_TCK")
    proc, boot = root / "proc", now - UPTIME

    def put(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    up = at - boot
    wave = 1 + 0.4 * ((int(at) // 10 * 7919) % 10 - 5) / 5
    busy = int(up * tick * 0.21 * 8)
    put(proc / "stat", f"cpu  {busy} 0 {busy // 5} {int(up * tick * 8) - busy} 0 0 0 0 0 0\nbtime {int(boot)}\n")
    put(proc / "loadavg", "1.42 1.18 0.97 2/310 4999\n")
    put(proc / "meminfo", "MemTotal: 32768000 kB\nMemFree: 9000000 kB\nMemAvailable: 21400000 kB\nBuffers: 400000 kB\n"
                          "Cached: 9800000 kB\nSwapTotal: 8192000 kB\nSwapFree: 8192000 kB\n")
    for pid, ppid, threads, mb, share, hours, argv in PROCESSES:
        base, began = proc / str(pid), now - hours * 3600
        ticks = int(max(0.0, at - began) * tick * share)
        fields = ["S", str(ppid), "0", "0", "0", "0", "0", "0", "0", "0", "0", str(ticks), "0", "0", "0", "20", "0",
                  str(threads), "0", str(int((began - boot) * tick)), "0"]
        put(base / "stat", f"{pid} ({os.path.basename(argv[0])[:15]}) {' '.join(fields)}\n")
        put(base / "cmdline", "\0".join(argv) + "\0")
        put(base / "status", f"RssAnon:\t{int(mb * 1024 * (0.9 + wave / 10))} kB\nVmSwap:\t0 kB\n")
        put(base / "cgroup", "0::/user.slice\n")
        if not (base / "cwd").is_symlink():
            (base / "cwd").symlink_to(guard.home_of(root) / "code" / "tidepool-api")
    return proc


def compute(root: Path) -> None:
    """The hub's Compute model, sampled every ten seconds of an invented past."""
    from swe.webapp import compute as module

    now = time.time()
    clock = [now - 1020]
    model = module.ComputeModel(proc=invented_proc(root, now, clock[0]), sys_root=root / "sys", nvidia=lambda: None,
                                nvidia_processes=lambda: None, clock=lambda: clock[0], self_pid=1,
                                signaller=lambda *_: False)
    model.home = guard.home_of(root)
    while clock[0] <= now:
        invented_proc(root, now, clock[0])
        model.sample(force=True)
        clock[0] += 10
    model.sample = lambda force=False: None
    module._model = model
    module.supported = lambda: True
    module.start_ticker = lambda: None


@contextlib.contextmanager
def running():
    root = guard.install()
    from swe.remote import hub, pairing

    # What the hub tells the page about this machine; set once the standard
    # library has been imported, since parts of it choose by it at import.
    sys.platform = "linux"
    os.cpu_count = lambda: 8

    state = hub.HubState()
    state.webapp.download_prices = False
    compute(root)
    state.catalog.fetch_github = state._fetch_github_rows
    server = hub.make_server(state, "127.0.0.1", 0)
    port = server.server_address[1]
    hub.configure(state, "127.0.0.1", port)
    state.start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        token = pairing.mint_pair_token(state.home)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        conn.request("POST", "/v1/pair", json.dumps({"token": token, "name": "Robin's laptop",
                     "device": {"kind": "browser", "client": "SWE Web", "os": "Linux"}}), {"Content-Type": "application/json"})
        yield Client(port, json.loads(conn.getresponse().read())["credential"]), root
    finally:
        server.shutdown()
        state.stop()

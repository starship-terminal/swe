"""The demo bundle's tools (tools/demo/, docs/demo-bundle.md): the names a
recorded answer is kept under, what the closed-in process may see, the gh
stand-in, and the page addresses the bundle rewrites. The whole build and its
browser check run in .github/workflows/demo.yml."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from tests._tempdir import temp_dir

TOOLS = Path(__file__).resolve().parent.parent / "tools" / "demo"


def _load(name):
    """tools/demo/<name>.py under a name of its own: its siblings import each
    other plainly, and ``record`` or ``hub`` must not shadow another module."""
    before = set(sys.modules)
    sys.path.insert(0, str(TOOLS))
    try:
        spec = importlib.util.spec_from_file_location(f"swe_demo_{name}", TOOLS / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(TOOLS))
        for extra in {"content", "guard", "hub"} - before:
            sys.modules.pop(extra, None)


TODAY = "2026-12-23"  # a Wednesday
KEYS = {
    "/v1/usage?refresh=1": "/v1/usage",
    "/v1/app/overview?period=month&tz=Asia%2FSingapore&rescan=1": "/v1/app/overview?period=month",
    "/v1/app/pricing?period=7d&harness=codex%2Cclaude": "/v1/app/pricing?harness=claude%2Ccodex&period=7d",
    "/v1/app/calendar?mode=week&n=7&anchor=&tz=UTC&first_weekday=1": "/v1/app/calendar?anchor=2026-12-21&first_weekday=1&mode=week",
    "/v1/app/calendar?mode=week&n=7&anchor=2026-12-20&first_weekday=7": "/v1/app/calendar?anchor=2026-12-20&first_weekday=7&mode=week",
    "/v1/app/calendar?mode=week&n=7&anchor=2026-12-20&first_weekday=1": "/v1/app/calendar?anchor=2026-12-14&first_weekday=1&mode=week",
    "/v1/app/calendar?mode=month&n=7&anchor=2026-11-30&first_weekday=6": "/v1/app/calendar?anchor=2026-11-01&first_weekday=1&mode=month",
    "/v1/app/calendar?mode=days&n=4&anchor=2026-12-02&first_weekday=7": "/v1/app/calendar?anchor=2026-12-02&mode=days&n=4",
    "/v1/app/skills?skill=%2Fhome%2Frobin%2F.swe%2Fskills%2Fa b": "/v1/app/skills?skill=%2Fhome%2Frobin%2F.swe%2Fskills%2Fa%20b",
    "/v1/sessions/claude%3Aabc/messages?limit=500": "/v1/sessions/claude%3Aabc/messages?limit=500",
}


class KeyTest(unittest.TestCase):
    def test_the_recorder_names_a_request(self):
        key_of = _load("record").key_of
        self.assertEqual({url: key_of(url, TODAY) for url in KEYS}, KEYS)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_page_names_it_the_same_way(self):
        script = (TOOLS / "demo.js").read_text(encoding="utf-8")
        script = script.replace("/*today*/", TODAY).replace("/*recordedAt*/0/**/", "1798000000")
        run = ("globalThis.window = { fetch() {} }; globalThis.document = { addEventListener() {} };\n" + script +
               f"\nprocess.stdout.write(JSON.stringify({json.dumps(list(KEYS))}.map(window.SweDemo.keyOf)));")
        done = subprocess.run(["node", "-e", run], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), list(KEYS.values()))


@unittest.skipIf(os.name == "nt", "the demo is built on macOS and Linux")
class GuardTest(unittest.TestCase):
    """A demo process sees the sample and nothing of this machine."""

    def setUp(self):
        self.guard = _load("guard")
        self.root = Path(os.path.realpath(temp_dir(self)))
        for folder in (self.guard.home_of(self.root), self.root / "tmp", self.root / "bin"):
            folder.mkdir(parents=True)

    def run_guarded(self, code, marked=True):
        if marked:
            (self.root / self.guard.MARKER).write_text("test")
        env = self.guard.environment(self.root)
        return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, {str(TOOLS)!r})\nimport guard; guard.install()\n{code}"],
                              env=env, cwd=self.root, capture_output=True, text=True, timeout=60)

    def test_it_refuses_a_home_the_build_did_not_make(self):
        done = self.run_guarded("print('ran')", marked=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("ran", done.stdout)

    def test_what_is_outside_the_sample_is_missing(self):
        outside = Path(os.path.realpath(temp_dir(self))) / "secret.txt"
        outside.write_text("private")
        inside = self.guard.home_of(self.root) / "note.txt"
        inside.write_text("sample")
        done = self.run_guarded(f"""
import json, os, pwd, platform, socket, subprocess, urllib.request
def says(call):
    try: return repr(call())
    except Exception as exc: return type(exc).__name__
print(json.dumps({{
    "read": says(lambda: open({str(outside)!r}).read()),
    "exists": says(lambda: os.path.exists({str(outside)!r})),
    "list": says(lambda: os.listdir({str(outside.parent)!r})),
    "inside": says(lambda: open({str(inside)!r}).read()),
    "program": says(lambda: subprocess.run(["/bin/ls"])),
    "network": says(lambda: socket.socket().connect(("192.0.2.1", 80))),
    "lookup": says(lambda: socket.getaddrinfo("example.com", 80)),
    "page": says(lambda: urllib.request.urlopen("https://example.com/")),
    "who": [pwd.getpwuid(os.getuid()).pw_name, platform.node(), socket.gethostname()],
}}))""")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout), {
            "read": "FileNotFoundError", "exists": "False", "list": "FileNotFoundError", "inside": "'sample'",
            "program": "FileNotFoundError", "network": "ConnectionRefusedError", "lookup": "gaierror", "page": "URLError",
            "who": [self.guard.USER, self.guard.HOSTNAME, self.guard.HOSTNAME]})
        log = (self.root / "guard.log").read_text()
        self.assertIn(str(outside), log)


class StandInTest(unittest.TestCase):
    def gh(self, *args):
        return subprocess.run([sys.executable, "-I", str(TOOLS / "gh.py"), *args], capture_output=True, text=True, timeout=60)

    def test_reads_answer_with_the_invented_repositories(self):
        content = _load("content")
        repo = f"{content.OWNER}/tidepool-api"
        pulls = json.loads(self.gh("pr", "list", "--repo", repo).stdout)
        self.assertEqual([p["number"] for p in pulls], [row[0] for row in content.PULLS["tidepool-api"]])

    def test_anything_else_fails(self):
        for args in (("pr", "merge", "1", "--repo", "a/b"), ("api", "--method", "PATCH", "notifications"), ("pr", "list", "--repo", "a/b")):
            self.assertNotEqual(self.gh(*args).returncode, 0, args)


class PageTest(unittest.TestCase):
    """The app's files, as the bundle rewrites them, load nothing from a site's root."""

    def test_no_root_address_is_left(self):
        bundle = _load("bundle")
        html = bundle.index_html()
        self.assertLess(html.index('src="demo.js"'), html.index('src="format.js"'))
        texts = {"index.html": html, "pages.js": bundle.pages_js(list((bundle.STATIC / "pages").iterdir()))}
        texts |= {p.name: bundle.relative(p.read_text(encoding="utf-8")) for p in bundle.STATIC.glob("*.js")}
        for name, text in texts.items():
            self.assertIsNone(bundle.ROOT_URL.search(text), name)
            self.assertIsNone(bundle.FORBIDDEN.search(text), name)
        self.assertIsNone(re.search(r"\bnew Function\b|\beval\(", texts["pages.js"]))


if __name__ == "__main__":
    unittest.main()

"""Packs the web app and the recording as ``swe-demo.tar.gz``.

``bundle.py --record=DIR --out=DIR [--draft]`` copies ``src/swe/webapp/static`` as it is
but for these: root addresses become relative, the page scripts are joined the
way the hub joins them (as plain functions, with no eval), and ``demo.js`` and
``demo.css`` go in. The session view and the install manifest are left out.
It packs only files git tracks, and refuses when the app or these tools differ
from the commit ``demo.json`` names (``--draft`` packs them anyway, for trying
a change). It refuses anything the contract in docs/demo-bundle.md forbids.
"""

from __future__ import annotations

import gzip
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
STATIC = REPO / "src" / "swe" / "webapp" / "static"
LEFT_OUT = {"index.html", "manifest.webmanifest"}
MAX_BYTES, MAX_FILES, MAX_FILE = 15 * 1024 * 1024, 500, 5 * 1024 * 1024
TEXT = {".html", ".js", ".css", ".json", ".svg", ".txt"}
FORBIDDEN = re.compile(r"supabase\.co|VITE_SUPABASE|fonts\.googleapis\.com|os\.ryo\.lu|workbox|serviceWorker\.register\s*\(|(?i:pusher)")
ROOT_URL = re.compile(r"""\b(src|href|poster|data)=(\\?["'])/(?!/)""")
# The browser itself then refuses any request that would leave the folder's site.
POLICY = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
          "connect-src 'self'; base-uri 'none'; form-action 'none'")
BAR = ('<div id="demo-bar" role="note"><span>Sample data, all invented. Nothing is saved.'
       '<span class="more"> This is SWE\'s real web app, answering from a recording.</span></span></div>')


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO, check=True, capture_output=True, text=True).stdout


def tracked() -> list[Path]:
    """The app's own files: a stray local one never reaches the archive."""
    return [REPO / name for name in git("ls-files", "-z", "--", str(STATIC)).split("\0") if name]


def relative(text: str) -> str:
    """``src="/x"`` as ``src="x"``: the bundle is served from any folder."""
    return ROOT_URL.sub(r"\1=\2", text)


def index_html() -> str:
    text = relative((STATIC / "index.html").read_text(encoding="utf-8"))
    for old, new in (('<meta charset="utf-8">', f'<meta charset="utf-8">\n<meta http-equiv="Content-Security-Policy" content="{POLICY}">'),
                     ('<link rel="manifest" href="manifest.webmanifest">\n', ""),
                     ("</head>", '<link rel="stylesheet" href="demo.css">\n</head>'),
                     ('<div class="window">', BAR + '\n<div class="window">'),
                     ('<script src="format.js">', '<script src="demo.js"></script>\n<script src="format.js">')):
        if text.count(old) != 1:
            sys.exit(f"demo: index.html changed: expected {old!r} once")
        text = text.replace(old, new)
    return text


def pages_js(files: list[Path]) -> str:
    """Every page script in its own function, in name order, as the hub's
    /pages.js runs them; one that throws is logged and the rest still load."""
    return "\n".join(
        f"/* {p.name} */\ntry {{ (function () {{\n{relative(p.read_text(encoding='utf-8'))}\n}})(); }}\n"
        f"catch (err) {{ console.error('web app page {p.name} failed to load:', err); }}"
        for p in sorted(files) if p.parent == STATIC / "pages" and p.suffix == ".js")


def stage(record: Path, folder: Path) -> None:
    folder.mkdir(parents=True)
    files = tracked()
    for path in files:
        if path.parent != STATIC or path.name in LEFT_OUT:
            continue
        if path.is_symlink():
            sys.exit(f"demo: {path} is a link")
        if path.suffix in (".js", ".css"):
            (folder / path.name).write_text(relative(path.read_text(encoding="utf-8")), encoding="utf-8")
        else:
            shutil.copyfile(path, folder / path.name)
    index = json.loads((record / "index.json").read_text(encoding="utf-8"))
    script = (HERE / "demo.js").read_text(encoding="utf-8")
    for mark, value in (("/*recordedAt*/0/**/", repr(index["recordedAt"])), ("/*today*/", index["today"])):
        if script.count(mark) != 1:
            sys.exit(f"demo: demo.js has no {mark}")
        script = script.replace(mark, value)
    (folder / "demo.js").write_text(script, encoding="utf-8")
    shutil.copyfile(HERE / "demo.css", folder / "demo.css")
    (folder / "index.html").write_text(index_html(), encoding="utf-8")
    (folder / "pages.js").write_text(pages_js(files), encoding="utf-8")
    (folder / "pages.css").write_text("\n".join(p.read_text(encoding="utf-8") for p in sorted(files) if p.parent == STATIC / "pages" and p.suffix == ".css"),
                                      encoding="utf-8")
    shutil.copyfile(STATIC / "icon-192.png", folder / "icon.png")
    shutil.copyfile(REPO / "LICENSE", folder / "LICENSE.txt")
    shutil.copytree(record, folder / "demo-api")
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    commit = git("rev-parse", "HEAD").strip()
    (folder / "demo.json").write_text(json.dumps({
        "schema": 1, "id": "swe", "name": "SWE", "version": project["version"], "commit": commit,
        "builtAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "entry": "index.html", "icon": "icon.png",
        "summary": "One home for every AI coding CLI: sessions, usage, limits, skills and MCP servers.",
        "sourceUrl": "https://github.com/starship-terminal/swe", "license": project["license"],
    }, indent=2) + "\n", encoding="utf-8")


def problems(folder: Path) -> list[str]:
    """What the contract forbids, in the staged folder."""
    found, total = [], 0
    files = [p for p in sorted(folder.rglob("*")) if p.is_file()]
    for path in files:
        name, size = path.relative_to(folder).as_posix(), path.stat().st_size
        total += size
        if path.is_symlink():
            found.append(f"{name} is a link")
        if size > MAX_FILE:
            found.append(f"{name} is {size} bytes, over the limit of {MAX_FILE}")
        if path.suffix not in TEXT:
            continue
        text = path.read_text(encoding="utf-8")
        if hit := FORBIDDEN.search(text):
            found.append(f"{name} holds {hit.group(0)!r}")
        if path.suffix != ".json" and (hit := ROOT_URL.search(text)):
            found.append(f"{name} loads a root address: {text[hit.start():hit.start() + 60]!r}")
        if path.suffix in (".css", ".html") and re.search(r"url\(\s*['\"]?(/|https?:)|@import", text):
            found.append(f"{name} loads a stylesheet or image from outside the folder")
    if total > MAX_BYTES:
        found.append(f"the bundle is {total} bytes, over the limit of {MAX_BYTES}")
    if len(files) > MAX_FILES:
        found.append(f"the bundle has {len(files)} files, over the limit of {MAX_FILES}")
    print(f"bundle: {len(files)} files, {total / 1048576:.1f} MB unpacked")
    return found


def pack(folder: Path, target: Path) -> None:
    """A tar of plain files owned by nobody, with no name of who packed it."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                info = tarfile.TarInfo(path.relative_to(folder).as_posix())
                info.size, info.mode = path.stat().st_size, 0o644
                with path.open("rb") as f:
                    tar.addfile(info, f)
    target.write_bytes(gzip.compress(raw.getvalue(), mtime=0))


def main() -> None:
    args = dict(a[2:].split("=", 1) for a in sys.argv[1:] if "=" in a)
    changed = git("status", "--porcelain", "--", "src/swe", "tools/demo")
    if changed and "--draft" not in sys.argv:
        sys.exit(f"demo: commit these first, or pass --draft to try them:\n{changed}")
    out = Path(args["out"])
    folder, target = out / "swe", out / "swe-demo.tar.gz"
    if folder.exists():
        shutil.rmtree(folder)
    stage(Path(args["record"]), folder)
    if found := problems(folder):
        sys.exit("demo: the bundle breaks its contract:\n  " + "\n  ".join(found))
    pack(folder, target)
    print(f"bundle: {target} ({target.stat().st_size / 1048576:.1f} MB)")


if __name__ == "__main__":
    main()

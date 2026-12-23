"""Builds the demo bundle: ``python3 tools/demo/build.py [--out=DIR] [--draft] [--keep]``.

Makes a new folder under /tmp, writes the invented
home there (``sample.py``), records the real hub's answers over it
(``record.py``) and packs them with the web app (``bundle.py``). Each step is
its own process with nothing inherited from this one (``guard.environment``).
See docs/demo-bundle.md.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guard  # noqa: E402

VERSIONS = {"claude": "2.1.300 (Claude Code)", "codex": "codex-cli 0.167.0", "opencode": "2.2.6",
            "cursor-agent": "2026.11.05", "gemini": "0.31.0", "node": "v24.11.0", "npm": "11.6.0"}


def stage(root: Path) -> None:
    """The empty home, the marker and the only programs a demo process finds."""
    (root / guard.MARKER).write_text("Made by tools/demo/build.py. Everything in this folder is invented.\n", encoding="utf-8")
    for folder in (guard.home_of(root), root / "tmp", root / "bin"):
        folder.mkdir(parents=True)
    git, du = shutil.which("git"), shutil.which("du")
    if not git or not du:
        sys.exit("demo: git and du are needed to build the sample")
    scripts = {name: f"echo '{version}'" for name, version in VERSIONS.items()}
    scripts["npm"] = f'case "$1" in -*) echo {VERSIONS["npm"]};; *) echo "{root}";; esac'
    scripts["npx"] = scripts["python3"] = "exit 1"
    scripts["git"] = f'exec "{git}" "$@"'
    scripts["du"] = f'exec "{du}" "$@"'
    scripts["gh"] = f'exec "{sys.executable}" -I "{HERE / "gh.py"}" "$@"'
    for name, body in scripts.items():
        path = root / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        path.chmod(0o755)


def run(root: Path, script: str, *args: str) -> None:
    done = subprocess.run([sys.executable, str(HERE / script), *args], env=guard.environment(root), cwd=root, check=False)
    if done.returncode:
        sys.exit(f"demo: {script} failed")


def main() -> None:
    out = Path(next((a[6:] for a in sys.argv[1:] if a.startswith("--out=")), HERE.parents[1] / "build" / "demo")).resolve()
    # A build that fails leaves no older bundle to be taken for its own.
    (out / "swe-demo.tar.gz").unlink(missing_ok=True)
    root = Path(os.path.realpath(tempfile.mkdtemp(prefix="swe-demo-", dir="/tmp")))
    try:
        stage(root)
        run(root, "sample.py")
        if "--sample-only" in sys.argv:
            print(root)
            return
        run(root, "record.py")
        done = subprocess.run([sys.executable, str(HERE / "bundle.py"), f"--record={root / 'record'}", f"--out={out}", *({"--draft"} & set(sys.argv))],
                              env={**guard.environment(root), "PATH": os.environ.get("PATH", os.defpath)}, check=False)
        if done.returncode:
            sys.exit("demo: bundle.py failed")
    finally:
        if not {"--keep", "--sample-only"} & set(sys.argv):
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()

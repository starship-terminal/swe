"""`swe find` — show where the shared assets live and what links to them."""

from __future__ import annotations

import sys
from pathlib import Path

from swe import paths
from swe.console import c, elide, sanitize, terminal_width, truncate
from swe.find.models import DriftRow
from swe.flags import expand_value_flags
from swe.harness.registry import load_registry_if_present
from swe.init.layout import classify_skill_root, skill_folder_scan
from swe.json_output import emit, error_stream, take_json_flag
from swe.find.tree import (
    agents_tree,
    flat_skills,
    node_scope,
    plugin_tree,
    scan_agents,
    scan_skill_roots,
    skills_tree,
)
from swe.find.plugin_drift import (
    KINDS as DRIFT_KINDS,
    FixError,
    apply_fix,
    hub_marketplaces,
    plugin_drift,
    swe_plugins,
)
from swe.find.plugins import discover_plugins, filter_plugins
from swe.find.summary import Group, plural, print_sections
from swe.find.tree import filter_scope
from swe.find.roots import (
    HARNESS_DEFAULT,
    HARNESS_STATES,
    _capability_aliases,
    dir_label,
    harness_filter,
    harness_footer_text,
    normalise_harness,
    resolve_harness,
)

# Colour by what you would do about it, not by filesystem type.
STATE_COLOR = {
    "unlinked": "yellow",
    "linked": "green",
    "keep": "yellow",
    "absorb": "cyan",
    "relink": "yellow",
    "conflict": "red",
    "create": "cyan",
    "skipped": "dim",
}
STATE_WORD = {
    "unlinked": "own copy",
    "linked": "synced",
    "keep": "separate",
    "absorb": "unsynced",
    "relink": "wrong target",
    "conflict": "in the way",
    "create": "missing",
    "skipped": "not installed",
}

TREE_MID, TREE_END, TREE_BAR = "├─ ", "└─ ", "│  "


def _short(path: Path, home: Path) -> str:
    # Filenames are attacker-writable bytes: a directory named with an
    # OSC-52 payload would otherwise reach the terminal untouched.
    if path == home:
        return "~"
    try:
        return sanitize("~/" + str(path.relative_to(home)))
    except ValueError:
        return sanitize(str(path))


def _branch(i: int, total: int) -> str:
    return TREE_END if i == total - 1 else TREE_MID


def _scan_root(root_flag: bool) -> Path:
    """Where to scan from: the directory holding ~/.swe, or the cwd."""
    return paths.swe_dir_for().parent if root_flag else Path.cwd()


PATH_WIDTH = 104


def _rel(path: Path, root: Path, home: Path, width: int = PATH_WIDTH) -> str:
    """Path relative to the scan root, so a deep tree stays readable.

    Falls back to the ~/ form when the path sits outside the root, which a
    symlink target usually does.
    """
    try:
        text = "./" + str(path.relative_to(root))
    except ValueError:
        text = _short(path, home)
    return elide(sanitize(text), width).ljust(width) + " "


# A path can be both a result and a parent of results: ~/.codex/vendor_imports/
# skills holds another skills/ inside it. So every trie value is a dict, and a
# node attaches under this sentinel key rather than replacing the dict.
LEAF = "\x00leaf"


def _build_trie(nodes, root: Path, home: Path) -> dict:
    """Nest nodes by path segment. A node attaches at LEAF on its own dict."""
    trie: dict = {}
    for n in nodes:
        try:
            parts = list(n.path.relative_to(root).parts)
        except ValueError:
            parts = [_short(n.path, home)]
        cur = trie
        for seg in parts:
            cur = cur.setdefault(seg, {})
        cur[LEAF] = n
    return trie


def _is_pure_leaf(sub: dict) -> bool:
    """A result with nothing nested under it."""
    return LEAF in sub and len(sub) == 1


def _collapse(trie: dict) -> dict:
    """Fold single-child directory chains into one segment.

    Without this a vendored path becomes a staircase of one-child levels:
    plugins/ then cache/ then openai-curated/, each saying nothing on its own.
    A directory holding exactly one file collapses onto that file's row too.
    """
    out: dict = {}
    for name, child in trie.items():
        if name == LEAF:
            out[name] = child
            continue
        child = _collapse(child)
        while len(child) == 1 and LEAF not in child:
            only_name, only_child = next(iter(child.items()))
            name = f"{name}/{only_name}"
            child = only_child
        out[name] = child
    return out


def _walk_trie(trie: dict, prefix: str = ""):
    """Yield (indent, label, node_or_None) in display order, files first."""
    items = [(k, v) for k, v in trie.items() if k != LEAF]
    # Files before subdirectories: a directory's own entry is what you are
    # looking for, and burying it under nested branches hides it.
    items.sort(key=lambda kv: (not _is_pure_leaf(kv[1]), kv[0].lower()))
    for i, (name, child) in enumerate(items):
        last = i == len(items) - 1
        branch = TREE_END if last else TREE_MID
        deeper = prefix + ("   " if last else TREE_BAR)
        # Keys stay raw — sanitizing them here would collapse two distinct
        # names onto one key — and each label is cleaned only for display.
        if _is_pure_leaf(child):
            yield prefix + branch, sanitize(name), child[LEAF]
            continue
        # Both a result and a parent: show it on its own row, then descend.
        yield prefix + branch, sanitize(name) + "/", child.get(LEAF)
        yield from _walk_trie(child, deeper)


def _render_tree(nodes, root: Path, home: Path) -> None:
    """Print nodes as a nested tree with the status column aligned."""
    rows = list(_walk_trie(_collapse(_build_trie(nodes, root, home))))
    if not rows:
        return
    # Fit the longest row when everything is short, which is the common case
    # and means no elision at all. Only once something exceeds the cap does a
    # percentile take over, so one deeply vendored path cannot pad every other
    # row out to match it.
    lengths = sorted(len(indent + label) for indent, label, _ in rows)
    if lengths[-1] <= PATH_WIDTH:
        width = lengths[-1]
    else:
        p95 = lengths[min(len(lengths) - 1, int(len(lengths) * 0.95))]
        width = max(min(p95, PATH_WIDTH), 24)

    for indent, label, node in rows:
        line = indent + label
        if len(line) > width:
            # Elide the label, never the indent: the branch lines carry the
            # structure and are meaningless once broken.
            label = elide(label, max(4, width - len(indent)))
            line = indent + label
        if node is None:
            print(c("dim", line))
            continue
        colour = STATE_COLOR.get(node.state, "dim")
        word = STATE_WORD.get(node.state, node.state)
        extra = ""
        if node.target:
            extra = f" {c('dim', '-> ' + _short(node.target, home))}"
        elif node.count:
            extra = f" {c('dim', str(node.count) + ' skills')}"
        print(f"{c('dim', indent)}{c(colour, label.ljust(width - len(indent)))}"
              f"  {c(colour, word.ljust(13))}{extra}")


SCAN_SCOPE_LABEL = {"global": "loaded in every session",
                    "local": "project files",
                    "all": "everything"}


def _scan_header(title: str, root: Path, home: Path, scope: str) -> None:
    """The bold title, the scope note, and where the scan started."""
    label = SCAN_SCOPE_LABEL[scope]
    print(f"\n{c('bold', title)}  {c('dim', f'--scope={scope} · {label}')}")
    print(f"  {c('dim', elide('scanning ' + _short(root, home), _path_budget(4)))}\n")


def _render_scan(title: str, root: Path, nodes, home: Path, empty: str,
                 scope: str = "global", collapse_synced: bool = False) -> None:
    nodes, vendored = filter_scope(nodes, scope, home)
    _scan_header(title, root, home, scope)
    if not nodes:
        print(f"  {c('dim', empty)}\n")
        return
    shown = nodes
    if collapse_synced:
        # Forty rows all reading "synced -> the same place" carry no more
        # information than their count, and they bury the rows that differ.
        # Print the count once and keep only the interesting rows as a tree.
        linked = [n for n in nodes if n.state == "linked"]
        shown = [n for n in nodes if n.state != "linked"]
        if linked:
            # Show where the links LAND, not their first hop: a Home
            # Manager chain's readlink is a store path, but every synced
            # row resolves to the one shared copy.
            try:
                target = linked[0].path.resolve()
            except OSError:
                target = linked[0].target
            where = f" -> {_short(target, home)}" if target else ""
            print(f"  {c('green', f'{len(linked)} synced')}"
                  f"{c('dim', where + ' · -i browses each one')}")
    if shown:
        _render_tree(shown, root, home)
    synced = sum(1 for n in nodes if n.state == "linked")
    print(f"\n  {c('dim', f'{len(nodes)} found · {synced} synced to the shared copy')}")
    if vendored:
        # Plugin caches and vendored repos ship their own instruction files.
        # You never see them while coding, so name the count even when hiding
        # them: an unexpected jump here is worth a look.
        print(f"  {_vendored_note(vendored)}")
    print()


def _harness_summary(home: Path, visible=lambda label: True) -> None:
    """The nine files swe actually manages, called out from the scan noise.

    A recursive scan finds every AGENTS.md on the machine, most of them
    project files swe has no business touching. This names the ones it does.
    """
    canonical, nodes = agents_tree(home)
    live = [n for n in nodes if n.state != "skipped" and visible(n.label)]
    synced = sum(1 for n in live if n.state == "linked")
    print(f"  {c('bold', 'Managed by swe')}  {c('dim', _short(canonical, home))}")
    for i, n in enumerate(live):
        colour = STATE_COLOR.get(n.state, "dim")
        print(f"  {c('dim', _branch(i, len(live)))}"
              f"{c(colour, _short(n.path, home).ljust(32))}"
              f"{c(colour, STATE_WORD.get(n.state, n.state))}")
    print(f"\n  {c('dim', f'{synced} of {len(nodes)} harnesses synced')}\n")


# --- summary view -------------------------------------------------------
#
# Every view below prints this short form unless --full is given: one tally
# line per section instead of one row per path, the way `swe init` does.
# Each summary reads the same data its full view computes, nothing more.

# Order a tally reads in: settled first, then work to do, then absent.
_TALLY_ORDER = ("linked", "unlinked", "create", "relink", "absorb", "keep",
                "conflict", "skipped")


def _state_groups(nodes, name) -> list[Group]:
    """Group nodes by link state, in tally order, named by ``name(node)``."""
    by_state: dict[str, list] = {}
    for n in nodes:
        by_state.setdefault(n.state, []).append(n)

    def rank(state: str) -> tuple[int, str]:
        pos = _TALLY_ORDER.index(state) if state in _TALLY_ORDER else len(_TALLY_ORDER)
        return pos, state

    return [
        Group(len(by_state[s]), STATE_WORD.get(s, s), STATE_COLOR.get(s, "dim"),
              [name(n) for n in by_state[s]])
        for s in sorted(by_state, key=rank)
    ]


def _scan_name(path: Path, root: Path, home: Path) -> str:
    """The harness a scanned path belongs to, else its path from the scan root."""
    label = dir_label(path, home)
    if label:
        return label
    try:
        return str(path.relative_to(root))
    except ValueError:
        return _short(path, home)


def _vendored_note(vendored: int) -> str:
    note = f"{vendored} more inside harness directories"
    tail = "(plugin caches, vendored repos), see --scope=all"
    if len(note) + len(tail) + 3 > terminal_width():
        tail = "see --scope=all"
    return f"{c('yellow', note)} {c('dim', tail)}"


def _full_hint(topic: str | None, root_flag: bool, scope: str, harness: str) -> str:
    """`swe find skills -r --full lists every path.`, echoing the flags given,
    since the full view of -r or --scope=all is not the plain full view."""
    parts = ["swe find"]
    if topic:
        parts.append(topic)
    if root_flag:
        parts.append("-r")
    if scope != "global":
        parts.append(f"--scope={scope}")
    if harness != HARNESS_DEFAULT:
        parts.append(f"--harness={harness}")
    return " ".join(parts + ["--full"]) + " lists every path."


def _print_footer(lines: list[str], hint: str | None = None) -> None:
    """Close a summary: a blank line, the footers that carry meaning, the hint."""
    if hint:
        lines = lines + [c("dim", hint)]
    print()
    for line in lines:
        print(f"  {line}")
    if lines:
        print()


def _summarise_agents(root: Path, nodes, home: Path, scope: str,
                      root_flag: bool, visible) -> int:
    """Section tallies for `swe find amd`. Returns the vendored count."""
    shown, vendored = filter_scope(nodes, scope, home)
    _scan_header("AGENTS.md", root, home, scope)
    sections = []
    heading = "Files found"
    if root_flag:
        _canonical, managed = agents_tree(home)
        # Same filter _harness_summary applies, in the same order, so the
        # archived-hidden footer counts the same harnesses in both views.
        live = [n for n in managed if n.state != "skipped" and visible(n.label)]
        absent = [n for n in managed if n.state == "skipped" and visible(n.label)]
        # skipped sorts last, so "not installed" closes the tally.
        groups = _state_groups(live + absent, lambda n: n.label)
        sections.append(("Managed by swe", groups, "none"))
        mine = {n.path for n in managed}
        shown = [n for n in shown if n.path not in mine]
        heading = "Other files"
    sections.append((heading, _state_groups(shown, lambda n: _scan_name(n.path, root, home)),
                     "none here"))
    print_sections(sections)
    return vendored


def cmd_find_agents(args=None, root_flag: bool = False, scope: str = "global",
                    harness: str = HARNESS_DEFAULT, full: bool = False,
                    hint: bool = True) -> int:
    home = Path.home()
    root = _scan_root(root_flag)
    harness = normalise_harness(harness)
    visible, hidden = harness_filter(load_registry_if_present(), harness)
    nodes = [n for n in scan_agents(root, home) if visible(dir_label(n.path, home))]
    if not full:
        vendored = _summarise_agents(root, nodes, home, scope, root_flag, visible)
        footer = [_vendored_note(vendored)] if vendored else []
        if hidden:
            footer.append(c("dim", harness_footer_text(len(hidden))))
        _print_footer(footer, _full_hint("amd", root_flag, scope, harness) if hint else None)
        return 0
    _render_scan("AGENTS.md", root, nodes, home,
                 "no agent instruction files here", scope,
                 collapse_synced=root == home)
    if root_flag:
        _harness_summary(home, visible)
    if hidden:
        print(f"  {c('dim', harness_footer_text(len(hidden)))}\n")
    return 0


def _flow(items: list[str], indent: str = "      ", sep: str = " · ",
          limit: int = 0, colour: str = "dim", head: str = "") -> None:
    """Pack names onto as few lines as fit, wrapping on the real width.

    A fixed grid sizes every column to the longest name in the set, so one
    long entry pads every short one and a list of a dozen short names
    spans four rows it does not need. Flowing them costs the alignment
    down the columns, which nothing here was reading anyway, and buys back
    most of the vertical space.
    """
    shown = items if not limit or len(items) <= limit else items[:limit]
    if len(shown) < len(items):
        shown = shown + [f"and {len(items) - len(shown)} more"]

    # A hanging indent: the first run sits beside its label, the rest line
    # up under it. Putting the label on a line of its own would give back
    # a row for every group, which is what this was meant to save.
    room = max(20, terminal_width() - len(indent))
    prefix = head or indent
    line: list[str] = []
    used = 0
    for name in shown:
        addition = len(name) + (len(sep) if line else 0)
        if line and used + addition > room:
            print(prefix + c(colour, sep.join(line)))
            prefix = indent
            line, used = [], 0
            addition = len(name)
        line.append(name)
        used += addition
    if line:
        print(prefix + c(colour, sep.join(line)))


def _summarise_skill_scan(root: Path, nodes, home: Path, scope: str) -> int:
    """Section tally for `swe find skills` without -r. Returns the vendored count."""
    shown, vendored = filter_scope(nodes, scope, home)
    _scan_header("Skills", root, home, scope)
    print_sections([("Skill roots",
                     _state_groups(shown, lambda n: _scan_name(n.path, root, home)),
                     "none here")])
    return vendored


def _summarise_skill_roots(root: Path, home: Path, scope: str, shared: Path,
                           nodes, plugins, flat, strays) -> None:
    """Section tallies for `swe find skills -r`."""
    _scan_header("Skills", root, home, scope)
    in_plugins = sum(len(p.skills) for p in plugins)
    shared_groups = [
        Group(len(flat), "always-on", "green"),
        Group(in_plugins, "from " + plural(len(plugins), "plugin"), "cyan",
              [p.name for p in plugins]),
    ]
    root_groups = _state_groups([n for n in nodes if n.state != "skipped"],
                                lambda n: n.label)
    root_groups.append(Group(len(strays), "on disk but unregistered", "yellow",
                             [_scan_name(p, root, home) for p in strays]))
    print_sections([("Shared skills", shared_groups, "none"),
                    ("Harness roots", root_groups, "none")])


def _skills_json(home: Path, registry: dict, nodes, scope: str) -> dict:
    """The ``swe find skills --json`` document.

    ``skills`` is the shared library (``~/.swe/skills``). ``roots`` is
    where harnesses read skills from, one entry per skills directory with
    its link state: swe links a whole directory, not single skills, so
    there is no per-skill, per-harness state to report. ``harness`` is the
    registry name, or null for a root that sits under no harness directory
    (a project's own ``.claude/skills``). ``count`` is how many skills the
    root exposes, following symlinks, so a linked root counts the shared tree.
    """
    shared = paths.skills_dir_for(home)
    aliases = _capability_aliases(registry)
    shown, _vendored = filter_scope(nodes, scope, home)
    roots = []
    for node in shown:
        label = dir_label(node.path, home)
        # The scan keeps the state but drops the reason; the app wants it.
        _state, detail = classify_skill_root(node.path, home)
        names, scan_complete = skill_folder_scan(node.path)
        roots.append({
            "harness": resolve_harness(label, registry, aliases) or label,
            "path": str(node.path),
            "scope": node_scope(node, home),
            "kind": node.kind,
            "state": node.state,
            # A capped walk only saw part of the root: the count is a lower
            # bound, and count_complete says so rather than letting the app
            # print it as the real total.
            "count": len(names),
            "count_complete": scan_complete,
            "detail": detail,
        })
    return {
        "shared_dir": str(shared),
        "skills": [
            {"name": folder.name, "path": str(folder), "scope": "global"}
            for folder in _shared_skill_folders(shared)
        ],
        "roots": roots,
    }


def _shared_skill_folders(shared: Path) -> list[Path]:
    """Every folder holding a SKILL.md under the shared tree, at any depth.

    Follows symlinks, as `skill_folder_names` does for a root's count, so a
    library nested in team folders or linked in from a vendor repo is listed
    at the path the skill really sits at. Directories already walked (by
    device and inode) are skipped, so a symlink loop ends.
    """
    import os

    if not shared.is_dir():
        return []
    seen: set[tuple[int, int]] = set()
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(shared, followlinks=True):
        try:
            st = os.stat(dirpath)
        except OSError:
            dirnames[:] = []
            continue
        if (st.st_dev, st.st_ino) in seen:
            dirnames[:] = []
            continue
        seen.add((st.st_dev, st.st_ino))
        # No dot filter: skill_folder_names counts a dot-named skill in a
        # root's total, and the two lists must agree.
        dirnames[:] = sorted(dirnames)
        if "SKILL.md" in filenames:
            found.append(Path(dirpath))
    return sorted(found, key=lambda path: (path.name, str(path)))


def cmd_find_skills(args=None, root_flag: bool = False, scope: str = "global",
                    harness: str = HARNESS_DEFAULT, full: bool = False,
                    hint: bool = True, json_view: bool = False) -> int:
    home = Path.home()
    root = _scan_root(root_flag)
    harness = normalise_harness(harness)
    registry = load_registry_if_present()
    visible, hidden = harness_filter(registry, harness)
    scanned = [n for n in scan_skill_roots(root, home)
              if visible(dir_label(n.path, home))]
    if json_view:
        return emit(_skills_json(home, registry, scanned, scope))
    hint_text = _full_hint("skills", root_flag, scope, harness) if hint else None
    if not root_flag:
        if not full:
            vendored = _summarise_skill_scan(root, scanned, home, scope)
            footer = [_vendored_note(vendored)] if vendored else []
            if hidden:
                footer.append(c("dim", harness_footer_text(len(hidden))))
            _print_footer(footer, hint_text)
            return 0
        _render_scan("Skills", root, scanned, home,
                     "no skills directories here", scope,
                     collapse_synced=root == home)
        if hidden:
            print(f"  {c('dim', harness_footer_text(len(hidden)))}\n")
        return 0
    # -r mode used to print the raw scan AND the summary below, which listed
    # every synced root twice under two identical "Skills" headers. The scan
    # keeps only its unique contributions here: the scope note, the vendored
    # count, and any root found on disk that the configured table has never
    # heard of.
    scanned, vendored = filter_scope(scanned, scope, home)
    shared, nodes = skills_tree(home)
    nodes = [n for n in nodes if visible(n.label)]
    plugins = plugin_tree(home)
    flat = flat_skills(home)
    # Roots the disk scan found that the configured table does not know.
    known = {n.path for n in nodes} | {shared}
    strays = sorted(n.path for n in scanned if n.path not in known)

    if not full:
        _summarise_skill_roots(root, home, scope, shared, nodes, plugins, flat, strays)
        footer = []
        if vendored:
            footer.append(_vendored_note(vendored))
        if hidden:
            footer.append(c("dim", harness_footer_text(len(hidden))))
        _print_footer(footer, hint_text)
        return 0

    total = len(flat) + sum(len(p.skills) for p in plugins)
    _scan_header("Skills", root, home, scope)
    print(f"  {c('green', _short(shared, home))}"
          f"  {c('dim', f'{len(flat)} always-on')}")
    if flat:
        _flow(flat, indent="    ")

    # Plugins, grouped by the marketplace directory holding them.
    by_market: dict[str, list] = {}
    for p in plugins:
        by_market.setdefault(p.marketplace, []).append(p)
    if plugins:
        print(f"  {c('green', _short(shared.parent / 'plugins', home))}"
              f"  {c('dim', f'{sum(len(p.skills) for p in plugins)} in {len(plugins)} plugins')}")
        for market in sorted(by_market):
            group = by_market[market]
            head = f"{market}@" if market else ""
            print(f"    {c('cyan', head or '(flat)')}")
            for i, p in enumerate(group):
                print(f"      {c('dim', _branch(i, len(group)))}"
                      f"{c('cyan', p.name.ljust(16))}{c('dim', f'{len(p.skills):3} skills')}")

    linked = [n for n in nodes if n.state == "linked"]
    other = [n for n in nodes if n.state not in ("linked", "skipped")]

    # One line for the happy path: 40-odd identical "synced" rows say
    # nothing a count cannot. The browser (-i) still lists each one.
    print(f"\n  {c('bold', 'Harness roots')}")
    if linked:
        print(f"  {c('green', f'{len(linked)} synced')}"
              f"  {c('dim', '-> ' + _short(shared, home) + ' · swe find skills -i to browse them')}")

    if other:
        for i, n in enumerate(other):
            colour = STATE_COLOR.get(n.state, "dim")
            print(f"  {c('dim', _branch(i, len(other)))}"
                  f"{c(colour, _short(n.path, home).ljust(30))}"
                  f"{c(colour, STATE_WORD.get(n.state, n.state).ljust(12))}"
                  f"{c('dim', elide(n.detail, _path_budget(48)))}")
            # These roots hold the only copy of what is in them, so their
            # contents are the part worth seeing.
            names, scan_complete = skill_folder_scan(n.path)
            _flow(sorted(names), indent="      ", limit=40)
            if not scan_complete:
                print(f"      {c('dim', '… (partial listing: scan hit the directory cap)')}")

    if strays:
        print(f"  {c('yellow', f'{len(strays)} on disk but unregistered:')}"
              f"  {c('dim', ' · '.join(_short(p, home) for p in strays[:6]))}"
              f"{c('dim', ' …' if len(strays) > 6 else '')}")

    summary = (f"{total} skills · {len(linked)} roots synced · "
               f"{len(other)} left alone")
    print(f"\n  {c('dim', elide(summary, terminal_width() - 4))}")
    if vendored:
        print(f"  {_vendored_note(vendored)}")
    if hidden:
        print(f"  {c('dim', harness_footer_text(len(hidden)))}")
    print()
    return 0


def _path_budget(used: int = 34) -> int:
    """Room left for a path once the fixed columns have taken theirs."""
    return max(16, terminal_width() - used)


def _is_retired(path: Path) -> bool:
    from swe.mcp.cli import retired_configs

    try:
        real = path.resolve()
        return any(real == row["path"].resolve() for row in retired_configs())
    except (OSError, RuntimeError):
        return False


def _summarise_mcps(hub, total: int, views, configs, unregistered, stray) -> None:
    """Section tallies for `swe find mcps`."""
    from swe.find.mcps import PREFIX_UNFILED

    prefixes = [p for p in sorted(hub.by_prefix) if p != PREFIX_UNFILED]
    unfiled = hub.by_prefix.get(PREFIX_UNFILED, [])
    up = [t for t in views if len(t.present) >= total]
    behind = [t for t in views if len(t.present) < total]
    print_sections([
        ("Hub", [
            Group(total, "server" if total == 1 else "servers", "green", prefixes),
            Group(len(unfiled), "without a prefix", "yellow", unfiled),
        ], "empty"),
        ("Harness configs", [
            Group(len(up), "up to date", "green", [t.name for t in up]),
            Group(len(behind), "behind", "yellow",
                  [f"{t.name} {len(t.present)}/{total}" for t in behind]),
        ], "none registered"),
        ("Unread configs", [
            Group(len(unregistered), f"of {len(configs)} on disk", "yellow",
                  [cfg.harness for cfg in unregistered]),
        ], f"none of {len(configs)} on disk"),
        ("Unmanaged", [
            Group(len(stray), "not in the hub", "yellow", sorted(stray)),
        ], "none"),
        ("Duplicates", [
            Group(len(hub.duplicates), "filed twice", "yellow",
                  [" == ".join(pair) for pair in hub.duplicates]),
        ], "none"),
    ])


def _render_mcps_full(hub, total: int, views, configs, unregistered, stray,
                      home: Path) -> None:
    """The full `swe find mcps` listing: every server, config and stray."""
    from swe.find.mcps import PREFIX_UNFILED

    print(f"  {c('green', '~/.swe/mcp.json')}  {c('dim', f'{total} servers')}")
    for prefix in sorted(hub.by_prefix, key=lambda p: (p == PREFIX_UNFILED, p)):
        names = hub.by_prefix[prefix]
        short = [n.split("__")[-1] for n in names]
        label = f"{prefix}@" if prefix else "(none)"
        head = c("cyan" if prefix else "yellow", label.ljust(7))
        # The heading shares the first line with the names it labels, so a
        # five-prefix hub costs five lines rather than fifteen. Only when
        # they do not fit does the run move onto its own wrapped lines.
        _flow(short, indent="    " + " " * 7, head=f"    {head}")
        if not prefix:
            # The known prefixes need no gloss, you chose them. This group
            # is the one worth naming: it is the work still to do.
            print(f"    {' ' * 7}{c('dim', 'no prefix, outside the taxonomy')}")

    if views:
        print(f"\n  {c('bold', 'Harness configs')}")
        for i, t in enumerate(views):
            got = len(t.present)
            colour = "green" if got == total else "yellow" if got else "red"
            bar = f"{got}/{total}"
            print(f"  {c('dim', _branch(i, len(views)))}"
                  f"{c(colour, t.name.ljust(18))}"
                  f"{c(colour, bar.ljust(9))}"
                  f"{c('dim', elide(_short(Path(t.path), home) if t.path else '', _path_budget()))}")
            if t.only_here:
                print(f"      {c('yellow', 'only here: ')}"
                      f"{c('dim', ', '.join(sorted(t.only_here)[:6]))}")

    if unregistered:
        print(f"\n  {c('bold', 'Configs swe does not read')}")
        for i, cfg in enumerate(unregistered):
            marks = f"{len(cfg.local)} local"
            if cfg.remote:
                marks += f", {len(cfg.remote)} remote"
            print(f"  {c('dim', _branch(i, len(unregistered)))}"
                  f"{c('yellow', cfg.harness.ljust(18))}"
                  f"{c('dim', marks.ljust(20))}"
                  f"{c('dim', elide(_short(cfg.path, home), _path_budget(44)))}")

    if stray:
        print(f"\n  {c('bold', 'On disk but not in the hub')}")
        for name in sorted(stray):
            where = ", ".join(sorted({x.harness for x in stray[name]}))
            kind = "remote" if any(name in x.remote for x in stray[name]) else "local"
            print(f"    {c('yellow', name.ljust(28))}"
                  f"{c('dim', kind.ljust(8))}{c('dim', where)}")

    if hub.duplicates:
        print(f"\n  {c('bold', 'Same server under two names')}")
        print(f"  {c('dim', 'one local and one remote copy is fine; two of a kind is not')}")
        for pair in hub.duplicates:
            print(f"    {c('yellow', ' == '.join(pair))}")

    behind = [t for t in views if len(t.present) < total]
    summary = (f"{total} servers · {len(configs)} configs on disk · "
               f"{len(behind)} tools behind the hub")
    if stray:
        summary += f" · {len(stray)} unmanaged"
    print(f"\n  {c('dim', elide(summary, terminal_width() - 4))}")


def cmd_find_mcps(args=None, root_flag: bool = False, scope: str = "global",
                  harness: str = HARNESS_DEFAULT, full: bool = False,
                  hint: bool = True) -> int:
    """Where MCP servers live, and how far the hub has reached.

    `swe mcp list` gives the tool-by-server matrix, which is the right
    shape once you know what you are looking for. This answers the prior
    question: what the hub holds, and which harnesses are behind it.
    """
    from swe.find.mcps import (
        hub_view,
        scan_configs,
        tool_views,
        unmanaged,
    )

    home = Path.home()
    harness = normalise_harness(harness)
    visible, hidden_harnesses = harness_filter(load_registry_if_present(), harness)
    hub = hub_view()
    total = len(hub.servers)

    print(f"\n{c('bold', 'MCP servers')}"
          f"  {c('dim', '--scope=' + scope)}\n")

    if not total:
        print(f"  {c('dim', 'no hub yet — swe mcp discover --apply')}\n")
        return 0

    views = [t for t in tool_views(hub.servers) if visible(t.name)]

    # The registered config paths above say how far a sync got. The disk
    # scan is where a config nobody registered hides.
    configs = scan_configs(home, scope=scope)
    # A config file its harness stopped reading (Antigravity's old
    # ~/.gemini/antigravity/mcp_config.json) is never adopted from, so its
    # leftovers are not unmanaged servers: `swe mcp sync` names them.
    configs = [cfg for cfg in configs if not _is_retired(cfg.path)]
    stray = unmanaged(home, hub.servers, scope=scope, configs=configs)
    # Compare resolved paths, not harness names: ~/.factory/mcp.json is read
    # under the name "droid", and ~/.gemini has four config files of which
    # swe reads exactly one.
    known = set()
    for t in views:
        if t.path:
            try:
                known.add(Path(t.path).expanduser().resolve())
            except (OSError, RuntimeError):
                # RuntimeError: ``~missing-user`` has no home to expand into.
                pass
    hub_path = (paths.swe_dir_for(home) / "mcp.json").resolve()
    known.add(hub_path)

    unregistered = []
    for cfg in configs:
        try:
            real = cfg.path.resolve()
        except OSError:
            continue
        if real not in known and visible(cfg.harness):
            unregistered.append(cfg)

    if full:
        _render_mcps_full(hub, total, views, configs, unregistered, stray, home)
        if hidden_harnesses:
            print(f"  {c('dim', harness_footer_text(len(hidden_harnesses)))}")
        print()
        return 0

    _summarise_mcps(hub, total, views, configs, unregistered, stray)
    footer = []
    if hidden_harnesses:
        footer.append(c("dim", harness_footer_text(len(hidden_harnesses))))
    _print_footer(footer, _full_hint("mcps", root_flag, scope, harness) if hint else None)
    return 0


def _plugin_state(p) -> str:
    """enabled, disabled, or cached when the harness keeps no install record."""
    if p.enabled is None:
        return "cached"
    return "enabled" if p.enabled else "disabled"


# How each drift kind reads in a tally, and its colour. unregistered is red:
# nothing from that marketplace can reach the harness at all.
DRIFT_WORD = {
    "unregistered": ("unregistered", "red"),
    "not-installed": ("not installed", "yellow"),
    "linked-manifest": ("linked manifest", "yellow"),
    "stale": ("stale", "yellow"),
    "disabled-here": ("disabled here", "yellow"),
}
# The kind column fits the longest word above and a two-space gap.
DRIFT_WORD_W = max(len(word) for word, _ in DRIFT_WORD.values()) + 2
DRIFT_TITLE = "Drift"
DRIFT_NONE = "none, claude and codex run what ~/.swe/plugins holds"


def _swe_drift(home: Path, visible) -> list | None:
    """Drift findings for this view, or None when ~/.swe/plugins is empty.

    None and [] differ on purpose: a machine with no swe plugins has no
    drift section at all, one whose plugins all match says so. A
    marketplace whose plugins all come from GitHub has no local plugin for
    swe_plugins to find but still needs registering, so it counts too,
    the same rule plugin_drift keeps.
    """
    if not swe_plugins(home) and not hub_marketplaces(home):
        return None
    return [f for f in plugin_drift(home) if visible(f.harness)]


def _drift_json(f) -> dict:
    return DriftRow.of(f).to_json()


def _plugins_json(home: Path, harness: str) -> dict:
    """The ``swe find plugins --json`` document: drift, with fix ids.

    ``sources`` counts the plugins under ~/.swe/plugins, so a caller can
    tell "nothing to reach the harnesses" (0) from "all reached" (drift []).
    """
    visible, _ = harness_filter(load_registry_if_present(), normalise_harness(harness))
    drift = _swe_drift(home, visible) or []
    return {"sources": len(swe_plugins(home)),
            "drift": [_drift_json(f) for f in drift]}


def _fix_plugin_drift(fix_id: str, json_view: bool, fail) -> int:
    """``swe find plugins --fix=<id>``: run the commands one finding names."""
    try:
        finding = apply_fix(Path.home(), fix_id)
    except FixError as exc:
        return fail(c("red", str(exc)))
    if json_view:
        return emit({"fixed": _drift_json(finding)})
    print(f"  {c('green', '✓')} {finding.harness} {finding.ref}: {finding.fix}")
    return 0


def _drift_groups(drift: list) -> list[Group]:
    groups = []
    for kind in DRIFT_KINDS:
        hits = [f for f in drift if f.kind == kind]
        word, colour = DRIFT_WORD[kind]
        groups.append(Group(len(hits), word, colour, [f"{f.harness} {f.ref}" for f in hits]))
    return groups


def _render_drift_full(drift: list) -> None:
    """Every drift finding with the command that fixes it."""
    print(f"  {c('bold', DRIFT_TITLE)}  {c('dim', 'where ~/.swe/plugins has not reached a harness')}")
    if not drift:
        print(f"  {c('dim', DRIFT_NONE)}\n")
        return
    ref_w = min(max(len(f.ref) for f in drift) + 2, 34)
    for i, f in enumerate(drift):
        last = i == len(drift) - 1
        word, colour = DRIFT_WORD[f.kind]
        print(f"  {c('dim', TREE_END if last else TREE_MID)}"
              f"{c('bold', f.harness.ljust(8))}"
              f"{c(colour, elide(f.ref, ref_w - 1).ljust(ref_w))}"
              f"{c(colour, word.ljust(DRIFT_WORD_W))}"
              f"{c('dim', elide(f.detail, _path_budget(ref_w + 14 + DRIFT_WORD_W)))}")
        bar = "   " if last else TREE_BAR
        print(f"  {c('dim', bar)}{c('cyan', f.fix)}")
    print()


def _summarise_plugins(tree: dict, drift: list | None = None) -> None:
    """One tally line per harness for `swe find plugins`.

    Rendering only: it takes the harness -> marketplace -> plugins tree that
    cmd_find_plugins builds from discover_plugins/filter_plugins, and reads
    nothing else.
    """
    sections = []
    for hname in sorted(tree):
        markets = tree[hname]
        every = [p for m in markets.values() for p in m]
        word = ("plugin" if len(every) == 1 else "plugins") + " in " + plural(len(markets), "marketplace")
        # "(none)" is the placeholder row for plugins outside any marketplace;
        # as a name in parentheses it would read as a typo.
        named = sorted(m for m in markets if m != "(none)")
        groups = [Group(len(every), word, "green", named)]
        for state, colour in (("disabled", "yellow"), ("cached", "dim")):
            names = sorted(p.name for p in every if _plugin_state(p) == state)
            groups.append(Group(len(names), state, colour, names))
        sections.append((hname, groups, "none"))
    if drift is not None:
        sections.append((DRIFT_TITLE, _drift_groups(drift), DRIFT_NONE))
    print_sections(sections)
    print()


def _render_plugins_full(tree: dict) -> None:
    """The full `swe find plugins` tree: harness, marketplace, plugin rows."""
    for hname in sorted(tree):
        markets = tree[hname]
        # cursor and grok expose no install record, so say so once per harness
        # rather than implying every cached copy is active.
        unknown = all(p.enabled is None for m in markets.values() for p in m)
        note = c("dim", "  (cached; no install record)") if unknown else ""
        print(f"  {c('bold', hname)}{note}")

        every = [p for m in markets.values() for p in m]
        name_w = min(max(len(p.name) for p in every) + 2, 34)
        ver_w = min(max(len(p.version or "-") for p in every) + 2, 16)

        for mi, market in enumerate(sorted(markets)):
            m_last = mi == len(markets) - 1
            print(f"  {c('dim', TREE_END if m_last else TREE_MID)}{c('cyan', market + '/')}")
            bar = "   " if m_last else TREE_BAR
            group = sorted(markets[market], key=lambda p: p.name)
            for i, p in enumerate(group):
                branch = TREE_END if i == len(group) - 1 else TREE_MID
                state = _plugin_state(p)
                colour = {"enabled": "green", "disabled": "yellow", "cached": "dim"}[state]
                parts = ", ".join(f"{n} {k}" for k, n in sorted(p.components.items()))
                print(f"  {c('dim', bar + branch)}"
                      f"{c(colour, elide(p.name, name_w - 1).ljust(name_w))}"
                      f"{c('dim', elide(p.version or '-', ver_w - 1).ljust(ver_w))}"
                      f"{c(colour, state.ljust(9))}"
                      f"{c('dim', truncate(parts, _path_budget(name_w + ver_w + 17)))}")
        print()


def cmd_find_plugins(args=None, root_flag: bool = False, scope: str = "global",
                     harness: str = HARNESS_DEFAULT, full: bool = False,
                     hint: bool = True) -> int:
    """Plugins across every harness that has a plugin system.

    Nested harness -> marketplace -> plugin, because that is the directory
    layout on disk: ~/.swe/plugins/dv/cloudflare, and claude's cache
    mirrors it at ~/.claude/plugins/cache/dv/cloudflare/0.1.0.
    """
    home = Path.home()
    harness = normalise_harness(harness)
    visible, hidden_harnesses = harness_filter(load_registry_if_present(), harness)
    plugins = discover_plugins(home)
    shown, hidden = filter_plugins(plugins, scope)
    # discover_plugins already emits canonical registry names, so a plugin's
    # own .harness is what visible() resolves — same rule as every other view.
    shown = [p for p in shown if visible(p.harness)]
    drift = _swe_drift(home, visible)

    label = {"global": "installed and enabled",
             "local": "installed but disabled",
             "all": "everything on disk"}[scope]
    print(f"\n{c('bold', 'Plugins')}  {c('dim', f'--scope={scope} · {label}')}\n")
    if not shown:
        print(f"  {c('dim', 'none')}\n")
        if drift is not None:
            # Nothing installed is exactly when an unregistered marketplace
            # is worth naming, so the drift section does not wait on plugins.
            if full:
                _render_drift_full(drift)
            else:
                print_sections([(DRIFT_TITLE, _drift_groups(drift), DRIFT_NONE)])
                print()
        if hidden_harnesses:
            print(f"  {c('dim', harness_footer_text(len(hidden_harnesses)))}\n")
        return 0

    tree: dict = {}
    for p in shown:
        tree.setdefault(p.harness, {}).setdefault(p.marketplace or "(none)", []).append(p)

    if full:
        _render_plugins_full(tree)
        if drift is not None:
            _render_drift_full(drift)
    else:
        _summarise_plugins(tree, drift)

    totals: dict = {}
    for p in shown:
        for k, n in p.components.items():
            totals[k] = totals.get(k, 0) + n
    n_markets = sum(len(m) for m in tree.values())
    summary = f"{len(shown)} plugins · {n_markets} marketplaces · {len(tree)} harnesses"
    if totals:
        summary += "  ·  " + ", ".join(f"{n} {k}" for k, n in sorted(totals.items()))
    print(f"  {c('dim', elide(summary, terminal_width() - 4))}")
    if hidden:
        print(f"  {c('yellow', f'{hidden} more')} "
              f"{c('dim', 'not in this scope — see --scope=all')}")
    if hidden_harnesses:
        print(f"  {c('dim', harness_footer_text(len(hidden_harnesses)))}")
    if not full and hint:
        print(f"  {c('dim', _full_hint('plugins', root_flag, scope, harness))}")
    print()
    return 0


def cmd_find(args) -> int:
    args = list(args or [])
    # Anywhere, not just first: `swe find plugins --help` should print help
    # rather than the listing.
    if any(a in ("-h", "--help", "help") for a in args):
        print_find_help()
        return 0

    args, json_view = take_json_flag(args)

    def fail(message: str) -> int:
        # --json promises stdout holds one document or nothing, so a
        # failure speaks on stderr and leaves stdout empty.
        print(message, file=error_stream(json_view))
        return 1

    root_flag = any(a in ("--root", "-r") for a in args)
    args = [a for a in args if a not in ("--root", "-r")]

    try:
        args = expand_value_flags(args, {"--scope", "--harness", "--fix"})
    except ValueError as exc:
        return fail(c("red", str(exc)))

    scope = "global"
    harness = HARNESS_DEFAULT
    fix_id = None
    i = 0
    while i < len(args):
        if args[i] == "--scope":
            scope = args[i + 1]
            del args[i : i + 2]
        elif args[i] == "--harness":
            harness = args[i + 1]
            del args[i : i + 2]
        elif args[i] == "--fix":
            fix_id = args[i + 1]
            del args[i : i + 2]
        else:
            i += 1
    if scope not in ("all", "global", "local"):
        return fail(f"Unknown scope: {scope or '(empty)'}. Use all, global, or local.")

    # --harness picks up the same idea swe list's --scope already uses for
    # archived rows: hidden by default, one flag away from showing them.
    # Same treatment as --scope above — an unrecognised value is a hard
    # error at the CLI, not a silent fallback, so a typo is caught here
    # rather than quietly running as --harness=active.
    if harness not in HARNESS_STATES:
        return fail(f"Unknown harness state: {harness or '(empty)'}. Use active or all.")

    # -i turns the printed listing into a browser over the same data. It
    # matters most for plugins: the listing says "11 skills" and gives you
    # no way to see which, and nothing else in swe answers that.
    interactive = any(a in ("--interactive", "-i") for a in args)
    args = [a for a in args if a not in ("--interactive", "-i")]

    # Every view prints section tallies by default, like swe init; --full
    # gives back the tree with one row per path.
    full = "--full" in args
    args = [a for a in args if a != "--full"]

    topic = args[0] if args else None
    rest = args[1:]
    if rest:
        return fail(f"Unexpected args: {' '.join(rest)}")
    if fix_id is not None:
        if topic not in ("plugins", "plugin"):
            return fail("--fix is only available for plugins: "
                        "swe find plugins --fix=<id>")
        return _fix_plugin_drift(fix_id, json_view, fail)
    if json_view:
        if interactive:
            return fail("--json cannot be combined with --interactive")
        if topic in ("plugins", "plugin"):
            return emit(_plugins_json(Path.home(), harness))
        if topic not in ("skills", "skill"):
            return fail("--json is only available for skills and plugins: "
                        "swe find skills --json")
        return cmd_find_skills(args[1:], root_flag, scope, harness,
                               json_view=True)
    if interactive:
        return _browse(topic, scope, harness)

    if topic in ("amd", "agents", "agents.md", "instructions"):
        return cmd_find_agents(args[1:], root_flag, scope, harness, full=full)
    if topic in ("skills", "skill"):
        return cmd_find_skills(args[1:], root_flag, scope, harness, full=full)
    if topic in ("plugins", "plugin"):
        return cmd_find_plugins(args[1:], root_flag, scope, harness, full=full)
    if topic in ("mcp", "mcps", "servers"):
        return cmd_find_mcps(args[1:], root_flag, scope, harness, full=full)
    if topic is None:
        # One hint for the whole run rather than four.
        cmd_find_agents([], root_flag, scope, harness, full=full, hint=False)
        cmd_find_skills([], root_flag, scope, harness, full=full, hint=False)
        cmd_find_plugins([], root_flag, scope, harness, full=full, hint=False)
        cmd_find_mcps([], root_flag, scope, harness, full=full, hint=False)
        if not full:
            print(f"  {c('dim', _full_hint(None, root_flag, scope, harness))}\n")
        return 0

    print(f"Unknown topic: {topic}")
    print_find_help()
    return 1


BROWSE_TOPICS = {
    "amd": "agents", "agents": "agents", "agents.md": "agents",
    "instructions": "agents",
    "skills": "skills", "skill": "skills",
    "plugins": "plugins", "plugin": "plugins",
}


def _browse(topic: str | None, scope: str, harness: str = HARNESS_DEFAULT) -> int:
    """Open the interactive browser for one resource type."""
    from swe.find.browser import browse
    from swe.find import roots as _roots

    key = BROWSE_TOPICS.get(topic or "")
    if key is None:
        # Deliberately not defaulting to one of them: browsing is per
        # resource, and guessing which would land you in the wrong tree.
        print(c("red", f"  Cannot browse {topic or '(nothing)'}."))
        print(c("dim", "  Try: swe find plugins -i  ·  skills -i  ·  amd -i"))
        return 1

    getter = {"agents": _roots.agents_roots,
              "skills": _roots.skills_roots,
              "plugins": _roots.plugins_roots}[key]
    entries = getter(scope=scope, harness=harness)
    if not entries:
        print(c("dim", f"  nothing to browse for {key} at --scope={scope}"))
        return 0
    return browse(entries, title=f" {key.title()} --scope={scope}")


def print_find_help() -> None:
    print(f"""
  Run this when a skill, plugin, or MCP server isn't showing up somewhere and you want to know why.

  {c('bold', 'swe find')} — where the shared assets live and what links to them

  {c('cyan', 'swe find')}              Counts for every view below
  {c('cyan', 'swe find amd')}          AGENTS.md and every harness pointing at it
  {c('cyan', 'swe find skills')}       Skills, plugins, and every harness skill root
  {c('cyan', 'swe find plugins')}      Plugins across every harness that has them
  {c('cyan', 'swe find mcps')}         MCP servers in the hub, and which harnesses have them

  {c('bold', 'Counts or every path')}  {c('cyan', '--full')}
    Every view prints one line of counts per section by default, naming the
    harnesses in each state, the way swe init does. {c('cyan', '--full')} prints the
    whole tree instead, one row per path. Works with every flag below.

  {c('bold', 'Plugin drift')}  in {c('cyan', 'swe find plugins')}
    Claude Code and Codex run a cached copy of each plugin, not the one in
    ~/.swe/plugins. The Drift line counts marketplaces a harness never
    registered, plugins it never installed, copies that differ from the
    source, and plugins disabled in one harness but enabled in the other.
    {c('cyan', '--full')} lists each one with the command that fixes it. Read-only.
    {c('cyan', 'swe find plugins --json')} prints the findings with an id each, and
    {c('cyan', '--fix=<id>')} runs that finding's commands (no shell) after checking
    it still applies. The one write in swe find, and only when asked.

  {c('dim', 'swe mcp list gives the tool-by-server matrix once you know what')}
  {c('dim', 'you are looking for; swe find mcps answers what the hub holds.')}

  {c('bold', 'Machine-readable')}  {c('cyan', 'swe find skills --json')}
    One JSON document on stdout, nothing else: the shared skills and each
    skills root with its link state. Honours --root, --scope and --harness.
    {c('cyan', 'swe find plugins --json')} prints plugin drift the same way.

  {c('bold', 'Browse instead of print')}  {c('cyan', '--interactive')} / {c('cyan', '-i')}
    Works on {c('cyan', 'amd')}, {c('cyan', 'skills')} and {c('cyan', 'plugins')}. Three panes: where you came
    from, where you are, and what the highlighted row holds. A file shows
    its contents there rather than a folder listing.
    {c('cyan', 'arrows')} move and descend  {c('cyan', 'g')}/{c('cyan', 'G')} jump  {c('cyan', '[ ]')} and {c('cyan', '{{ }}')} resize  {c('cyan', 'q')} quits

  {c('bold', 'Where it scans')}
    default        the current directory, recursively
    {c('cyan', '--root')} / {c('cyan', '-r')}   from wherever ~/.swe lives, recursively

  {c('bold', 'What it shows')}  {c('cyan', '--scope=global|local|all')}
    {c('cyan', 'global')}   (default) files a harness loads into every session:
             ones sitting directly in ~/.<tool>/ or ~/.config/<tool>/,
             plus anything symlinked to the shared copy
    {c('cyan', 'local')}    project files, loaded only when you work in that tree
    {c('cyan', 'all')}      both, plus the vendored ones

  Files nested deeper inside a harness directory (plugin caches, vendored
  repos, editor extensions) ship their own instructions and never show up
  while you code. They are counted in every view and listed under --scope=all.

  {c('bold', 'Whose rows show')}  {c('cyan', '--harness=active|all')}
    {c('cyan', 'active')}   (default) hides rows whose harness you archived
    {c('cyan', 'all')}      shows archived harnesses' rows too
    When anything was hidden, the output ends with
    {c('dim', 'N archived harnesses hidden; --harness=all to show')}.
    A row that maps to no harness is never hidden.

  {c('dim', 'Two independent gates: --scope asks where a file lives, --harness asks')}
  {c('dim', 'whose it is. (In swe list, --scope means the archived question instead.)')}

  {c('bold', 'States')}
    {c('green', 'synced')}         symlinked to the shared copy
    {c('yellow', 'own copy')}       a real file holding its own content, not a link to the shared copy
    {c('cyan', 'unsynced')}       a real directory that could be absorbed
    {c('yellow', 'separate')}       holds content that exists nowhere else, left alone
    {c('yellow', 'wrong target')}   symlink pointing somewhere unexpected
    {c('red', 'in the way')}     a real file where a link should be
    {c('dim', 'not installed')}  harness absent from this machine

  {c('dim', 'swe init links what is unsynced · swe init --check previews it')}
  {c('dim', 'These are the same five ideas swe list legend (✓ ○ ↻ ✗) and swe init')}
  {c('dim', '(linked/create/relink/conflict) print under different names.')}
""")

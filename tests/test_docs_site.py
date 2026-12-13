"""Tests for scripts/docs_site.py, the generator behind the
app/landing-page/{overview,cli,changelog,contributing} pages."""

import importlib.util
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "docs_site.py"
docs_site = None
if SCRIPT.exists():
    _SPEC = importlib.util.spec_from_file_location("docs_site", SCRIPT)
    docs_site = importlib.util.module_from_spec(_SPEC)
    sys.modules.setdefault("docs_site", docs_site)
    _SPEC.loader.exec_module(docs_site)

SCRIPT_MISSING = "scripts/ is not part of this source tree (Nix package build)"

try:
    import mistune  # noqa: F401
    HAVE_MISTUNE = True
except ImportError:
    HAVE_MISTUNE = False
MISTUNE_MISSING = "mistune is not installed (pip install -r docs/requirements.txt)"


def _repo(test: unittest.TestCase, files: dict) -> Path:
    """Write ``files`` (repo-relative path -> text) into a fake repo root."""
    root = Path(tempfile.mkdtemp(prefix="swe-docs-test-"))
    test.addCleanup(shutil.rmtree, root, True)
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


@unittest.skipUnless(SCRIPT.exists(), SCRIPT_MISSING)
class RewriteLinksTests(unittest.TestCase):
    def setUp(self):
        self.missing = []

    def rewrite(self, text, src="README.md", root=None):
        return docs_site.rewrite_links(text, src, root or Path("/nonexistent"),
                                       self.missing)

    def test_a_link_to_another_staged_page_becomes_relative(self):
        out = self.rewrite("see [changelog](CHANGELOG.md)")
        self.assertEqual(out, "see [changelog](../changelog/)")

    def test_a_repo_file_links_to_github(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "LICENSE").write_text("MIT")
            out = self.rewrite("[license](LICENSE)", root=root)
        self.assertEqual(
            out,
            "[license](https://github.com/starship-terminal/swe/blob/main/LICENSE)")

    def test_a_repo_directory_links_to_github_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            out = self.rewrite("[docs](docs)", root=root)
        self.assertEqual(
            out,
            "[docs](https://github.com/starship-terminal/swe/tree/main/docs)")

    def test_an_image_links_to_raw_github(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "img").mkdir(parents=True)
            (root / "docs" / "img" / "shot.png").write_bytes(b"\x89PNG")
            out = self.rewrite(
                "![shot](../docs/img/shot.png)", src="docs/guide.md", root=root)
        self.assertEqual(
            out,
            "![shot](https://raw.githubusercontent.com/starship-terminal/swe/main/"
            "docs/img/shot.png)")

    def test_absolute_and_anchor_links_pass_through(self):
        text = ("[x](https://example.com/a) [y](#frag) "
                "[z](mailto:a@b.c) [w](//cdn.example.com/x)")
        self.assertEqual(self.rewrite(text), text)
        self.assertEqual(self.missing, [])

    def test_links_inside_code_are_left_alone(self):
        text = "`[x](README.md)`\n\n```\n[y](CHANGELOG.md)\n```"
        self.assertEqual(self.rewrite(text), text)

    def test_a_missing_target_is_reported_and_left_alone(self):
        out = self.rewrite("[gone](no/such/file.md)", root=Path("/nonexistent"))
        self.assertEqual(out, "[gone](no/such/file.md)")
        self.assertEqual(self.missing, ["README.md: no/such/file.md"])

    def test_inline_html_targets_are_rewritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "LICENSE").write_text("MIT")
            out = self.rewrite('<a href="LICENSE">x</a>', root=root)
        self.assertEqual(
            out,
            '<a href="https://github.com/starship-terminal/swe/blob/main/LICENSE">'
            "x</a>")


@unittest.skipUnless(SCRIPT.exists(), SCRIPT_MISSING)
@unittest.skipUnless(HAVE_MISTUNE, MISTUNE_MISSING)
class RenderTests(unittest.TestCase):
    def test_headings_get_github_style_anchors(self):
        render = docs_site._renderer()
        html = render("## Nix\n\n### `swe list` (ls)\n\n## Nix")
        self.assertIn('id="nix"', html)
        self.assertIn('id="swe-list-ls"', html)
        self.assertIn('id="nix-1"', html)  # second heading dedupes

    def test_anchor_slugs_match_github_for_punctuation(self):
        # GitHub drops punctuation rather than hyphenating it, so a
        # fragment copied from a repo page resolves here too.
        self.assertEqual(docs_site.github_slug("1.1.1 - 2026-10-26"),
                         "111---2026-10-26")
        self.assertEqual(docs_site.github_slug("`swe report` (report!)"),
                         "swe-report-report")

    def test_slug_counters_are_per_page(self):
        # One document's heading names never shift another page's anchors.
        pages = {}
        for _ in range(2):
            render = docs_site._renderer()
            pages[render("## Install")] = True
        self.assertEqual(len(pages), 1)

    def test_pages_render_the_site_chrome(self):
        render = docs_site._renderer()
        page = docs_site.render_page("changelog", render("# Hi\n\nbody"))
        for needle in ('<nav>', "../logo-rounded.svg", "../favicon.ico",
                       "../overview/",
                       "swe is MIT licensed", 'id="hi"'):
            self.assertIn(needle, page)

    def test_a_dated_changelog_heading_shows_a_readable_date(self):
        render = docs_site._renderer(changelog=True)
        html = render("## [1.2.2] - 2026-11-04\n\n"
                      "[1.2.2]: https://example.com/v1.2.2\n")
        # The id is still the one GitHub gives the heading as written.
        self.assertIn('<h2 id="122---2026-11-04" class="release">', html)
        self.assertIn('<a href="https://example.com/v1.2.2">1.2.2</a>', html)
        self.assertIn('<time datetime="2026-11-04">4 Nov 2026</time>', html)
        self.assertNotIn(" - 2026-11-04", html)

    def test_a_version_without_a_link_loses_its_brackets(self):
        # No "[1.1.0]: ..." definition, so Markdown keeps the brackets.
        html = docs_site._renderer(changelog=True)("## [1.1.0] - 2026-10-26")
        self.assertIn('<h2 id="110---2026-10-26" class="release">', html)
        self.assertIn('</a>1.1.0</span>', html)
        self.assertNotIn("[1.1.0]", html)

    def test_readable_dates_do_not_follow_the_locale(self):
        self.assertEqual(docs_site.readable_date("2026-08-25"), "25 Aug 2026")
        self.assertEqual(docs_site.readable_date("2026-12-01"), "1 Dec 2026")
        self.assertIsNone(docs_site.readable_date("2026-13-45"))

    def test_a_heading_with_an_impossible_date_is_left_alone(self):
        render = docs_site._renderer(changelog=True)
        html = render("## 9.9.9 - 2026-13-45")
        self.assertIn('<h2 id="999---2026-13-45">', html)
        self.assertIn("9.9.9 - 2026-13-45</h2>", html)
        self.assertNotIn("<time", html)

    def test_a_version_marked_unreleased_shows_the_pill_not_a_date(self):
        render = docs_site._renderer(changelog=True)
        html = render("## 1.2.4 - Unreleased\n\n- A fix.\n\n"
                      "## [1.2.3] - 2026-11-15\n")
        self.assertIn(
            '<h2 id="124---unreleased" class="release">'
            '<span><a class="anchor" href="#124---unreleased"></a>1.2.4</span>'
            ' <span class="pill">Not released yet</span></h2>', html)
        self.assertNotIn(" - Unreleased", html)
        # Only the top Unreleased section carries the note and its date.
        self.assertNotIn('class="release-note"', html)
        self.assertNotIn("changelog-updated", html)
        self.assertIn("<li>A fix.</li>", html)
        self.assertIn('<time datetime="2026-11-15">15 Nov 2026</time>', html)
        # Brackets with no link definition go, and case does not matter.
        html = docs_site._renderer(changelog=True)("## [1.2.4] - unreleased")
        self.assertIn('</a>1.2.4</span> <span class="pill">', html)
        self.assertNotIn("[1.2.4]", html)

    def test_unreleased_is_empty_when_a_pending_version_follows(self):
        html = docs_site._renderer(changelog=True)(
            "## [Unreleased]\n\n## 1.2.4 - Unreleased\n\n- A fix.\n")
        self.assertIn(docs_site.UNRELEASED_EMPTY_NOTE, html)
        self.assertEqual(html.count("Not released yet"), 1)
        self.assertIn('<h2 id="124---unreleased" class="release">', html)

    def test_unreleased_says_it_has_not_shipped(self):
        text = ("## [Unreleased]\n\n### Added\n\n- A thing.\n\n"
                "## [1.0.0] - 2026-10-13\n")
        html = docs_site._renderer(changelog=True)(text)
        self.assertIn('<h2 id="unreleased" class="release">', html)
        self.assertIn('<span class="pill">Not released yet</span>', html)
        self.assertIn(docs_site.UNRELEASED_NOTE, html)
        # The slot the page fills with the last-updated date.
        self.assertIn('<span id="changelog-updated"></span>', html)
        # Only h2s are releases: "### Added" keeps its plain heading.
        self.assertIn('<h3 id="added">', html)

    def test_an_empty_unreleased_section_says_so(self):
        text = "## [Unreleased]\n\n## [1.0.0] - 2026-10-13\n"
        html = docs_site._renderer(changelog=True)(text)
        self.assertIn('<h2 id="unreleased" class="release">', html)
        self.assertIn(docs_site.UNRELEASED_EMPTY_NOTE, html)
        self.assertNotIn("Not released yet", html)
        self.assertNotIn(docs_site.UNRELEASED_NOTE, html)
        self.assertNotIn("changelog-updated", html)

    def test_unreleased_is_empty_in_every_shape_of_nothing(self):
        def is_empty(text: str) -> bool:
            html = docs_site._renderer(changelog=True)(text)
            # No placeholder survives, whichever way it was settled.
            self.assertNotIn("\x00", html)
            self.assertIn('class="release-note"', html)
            empty = docs_site.UNRELEASED_EMPTY_NOTE in html
            self.assertNotEqual(empty, docs_site.UNRELEASED_NOTE in html)
            self.assertNotEqual(empty, "Not released yet" in html)
            return empty

        # No release yet: Unreleased ends the file, or only links follow.
        self.assertTrue(is_empty("# Changelog\n\n## [Unreleased]\n"))
        self.assertTrue(is_empty("# Changelog\n\n## [Unreleased]"))
        self.assertTrue(is_empty(
            "## [Unreleased]\n\n[Unreleased]: https://x.test\n"))
        # Every spelling of the heading Markdown accepts: no brackets,
        # escaped brackets, a linked name, the underlined form.
        self.assertTrue(is_empty("## Unreleased\n\n## 1.0.0 - 2026-10-13\n"))
        self.assertTrue(is_empty(
            "## \\[Unreleased\\]\n\n## [1.0.0] - 2026-10-13\n"))
        self.assertTrue(is_empty(
            "## [Unreleased]\n\n## [1.0.0] - 2026-10-13\n\n"
            "[Unreleased]: https://x.test\n"))
        self.assertTrue(is_empty(
            "Unreleased\n----------\n\n## 1.0.0 - 2026-10-13\n"))
        # A sub-heading, an entry or a sentence is content.
        self.assertFalse(is_empty(
            "## [Unreleased]\n\n### Added\n\n## [1.0.0] - 2026-10-13\n"))
        self.assertFalse(is_empty("## [Unreleased]\n\n- A thing.\n"))
        self.assertFalse(is_empty(
            "## \\[Unreleased\\]\n\nSoon.\n\n[x]: https://x.test\n"))

    def test_what_follows_unreleased_is_kept_whole(self):
        # Settling the placeholders reads ahead; it must not eat anything.
        html = docs_site._renderer(changelog=True)(
            "## [Unreleased]\n\n## [1.0.0] - 2026-10-13\n\n- First.\n")
        self.assertIn('<h2 id="100---2026-10-13" class="release">', html)
        self.assertIn("<li>First.</li>", html)
        html = docs_site._renderer(changelog=True)(
            "## [Unreleased]\n\n### Added\n\n- New.\n")
        self.assertIn('<h3 id="added">', html)
        self.assertIn("<li>New.</li>", html)

    def test_a_heading_reads_with_a_space_as_plain_text(self):
        # Feed readers and scrapers drop the tags: "1.2.2 4 Nov 2026",
        # not "1.2.24 Nov 2026".
        import re
        html = docs_site._renderer(changelog=True)(
            "## [Unreleased]\n\n- x\n\n## 1.2.2 - 2026-11-04\n")
        plain = re.sub(r"<[^>]+>", "", html)
        self.assertIn("Unreleased Not released yet", plain)
        self.assertIn("1.2.2 4 Nov 2026", plain)

    def test_other_pages_keep_plain_headings(self):
        # README or CONTRIBUTING may have a heading shaped like a release.
        html = docs_site._renderer()("## 1.1.1 - 2026-10-26\n\n## Unreleased")
        self.assertIn('<h2 id="111---2026-10-26">', html)
        self.assertNotIn("<time", html)
        self.assertNotIn('class="release"', html)
        self.assertNotIn("Not released yet", html)

    def test_only_the_changelog_page_carries_its_styles_and_script(self):
        body = docs_site._renderer(changelog=True)("## [Unreleased]\n\n- x\n")
        page = docs_site.render_page("changelog", body)
        self.assertIn(".doc h2.release", page)
        self.assertIn("commits?path=CHANGELOG.md", page)
        # After a release there is no slot, so the page asks for nothing.
        empty = docs_site._renderer(changelog=True)(
            "## [Unreleased]\n\n## [1.0.0] - 2026-10-13\n")
        self.assertNotIn("api.github.com",
                         docs_site.render_page("changelog", empty))
        other = docs_site.render_page("overview", docs_site._renderer()("# Hi"))
        self.assertNotIn("h2.release", other)
        self.assertNotIn("api.github.com", other)

    def test_committed_output_is_fresh(self):
        """The generated pages under app/landing-page/ match the sources —
        fails when a Markdown source or `swe help` changed without regen."""
        pages, missing = docs_site.build_pages(ROOT)
        self.assertEqual(missing, [])
        for slug, html in pages.items():
            committed = ROOT / "app" / "landing-page" / slug / "index.html"
            self.assertTrue(committed.is_file(),
                            f"{committed} missing; run scripts/docs_site.py")
            self.assertEqual(
                committed.read_text(encoding="utf-8"), html,
                f"{committed} is stale; run scripts/docs_site.py")


if __name__ == "__main__":
    unittest.main()

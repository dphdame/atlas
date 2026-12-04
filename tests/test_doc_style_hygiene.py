"""Documentation style-hygiene gate for README.md and docs/*.md.

The public docs carry ATLAS's plain-English voice. This module fails the suite when
prose drifts into filler adverbs, "never" framing, AI contrast rhetoric, or
promotional adjectives, and it holds README.md to its plain-English structure with
developer material kept inside a collapsed <details> block.

Fenced code blocks and inline `code spans` are stripped before any prose rule runs,
so a literal cue token such as `not` or `never` quoted in backticks stays legal.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
README_PATH = REPO_ROOT / "README.md"
DOCS_DIR = REPO_ROOT / "docs"

FENCE_LINE_RE = re.compile(r"^[ \t]*```")
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")

BANNED_ADVERBS = [
    "strictly",
    "automatically",
    "explicitly",
    "separately",
    "actually",
    "directly",
    "currently",
    "completely",
    "entirely",
    "purely",
    "simply",
    "solely",
    "merely",
    "clearly",
    "carefully",
    "literally",
    "obviously",
    "basically",
    "essentially",
    "accurately",
    "deterministically",
    "cleanly",
    "significantly",
]

PROMOTIONAL_TERMS = [
    r"powerful",
    r"seamless",
    r"cutting-edge",
    r"revolutionary",
    r"effortless",
    r"best-in-class",
    r"world-class",
    r"game-chang",
    r"unlock",
    r"supercharge",
    r"blazing",
    r"stunning",
    r"robust",
    r"easiest",
    r"in 10 seconds",
]

CONTRAST_PATTERNS = [
    r"\bnot\b[^.\n]{1,60}(?:,|—|;)\s*(?:but|rather|instead)\b",
    r"\brather than\b",
    r"\binstead of\b",
]

REQUIRED_README_SECTIONS = [
    "## Ways to Run ATLAS",
    "## How Analysis Works",
    "## Privacy and Network Behavior",
    "## Guides",
]

# Developer material that must stay behind the collapsed <details> block.
DEVELOPER_MARKERS = ["git clone", "streamlit run", "from atlas_engine"]


def strip_code(text: str) -> str:
    """Blank out fenced code blocks and inline code spans, keeping the line count.

    Code is replaced line for line rather than collapsed, so a line number reported
    against the stripped prose still points at the same line of the source file.
    """
    kept: list[str] = []
    in_fence = False
    for line in text.splitlines(keepends=True):
        newline = "\n" if line.endswith("\n") else ""
        if FENCE_LINE_RE.match(line):
            in_fence = not in_fence
            kept.append(newline)
        elif in_fence:
            # An unterminated fence renders as code to the end of the file.
            kept.append(newline)
        else:
            kept.append(INLINE_CODE_RE.sub(" ", line))
    return "".join(kept)


def doc_paths() -> list[Path]:
    paths = [README_PATH]
    if DOCS_DIR.is_dir():
        paths.extend(sorted(DOCS_DIR.glob("*.md")))
    return paths


def find_line_violations(text: str, pattern: re.Pattern[str], label: str) -> list[str]:
    """Return one 'file:line: label -> excerpt' message per offending line."""
    hits: list[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = pattern.search(line)
        if match:
            hits.append(f"line {number}: {label} -> {match.group(0).strip()!r}")
    return hits


def compile_terms(terms: list[str]) -> re.Pattern[str]:
    alternation = "|".join(terms)
    return re.compile(rf"\b(?:{alternation})\b", re.IGNORECASE)


BANNED_ADVERB_RE = compile_terms(BANNED_ADVERBS)


def compile_stems(terms: list[str]) -> re.Pattern[str]:
    """Match a stem plus any suffix, so 'unlock' also catches 'unlocking'."""
    alternation = "|".join(terms)
    return re.compile(rf"(?<![A-Za-z])(?:{alternation})[A-Za-z]*", re.IGNORECASE)


PROMOTIONAL_RE = compile_stems(PROMOTIONAL_TERMS)
NEVER_RE = re.compile(r"\bnever\b", re.IGNORECASE)
CONTRAST_RES = [re.compile(pattern, re.IGNORECASE) for pattern in CONTRAST_PATTERNS]
STATISTICAL_RE = re.compile(r"statistically\s+significant(?:ly)?", re.IGNORECASE)


class StripCodeTests(unittest.TestCase):
    """The prose rules are only meaningful if the stripper removes code."""

    def test_fenced_block_removed(self) -> None:
        text = "Prose here.\n\n```bash\npip install simply\n```\n\nMore prose.\n"
        self.assertNotIn("simply", strip_code(text))
        self.assertIn("Prose here.", strip_code(text))
        self.assertIn("More prose.", strip_code(text))

    def test_inline_code_span_removed(self) -> None:
        text = "A word like `not`, `no`, or `never` sat near the match.\n"
        stripped = strip_code(text)
        self.assertNotRegex(stripped, NEVER_RE)
        self.assertIn("sat near the match", stripped)

    def test_unterminated_fence_discards_remainder(self) -> None:
        text = "Prose.\n```python\nsimply = 1\n"
        self.assertNotIn("simply", strip_code(text))

    def test_line_numbers_survive_a_fenced_block(self) -> None:
        text = (
            "Intro prose.\n"                  # line 1
            "\n"                              # line 2
            "```bash\n"                       # line 3
            "echo simply\n"                   # line 4
            "echo clearly\n"                  # line 5
            "```\n"                           # line 6
            "\n"                              # line 7
            "The tool never phones home.\n"   # line 8
        )
        hits = find_line_violations(strip_code(text), NEVER_RE, "'never' framing")
        self.assertEqual(len(hits), 1, hits)
        self.assertTrue(hits[0].startswith("line 8:"), hits)

    def test_code_inside_fence_is_not_reported(self) -> None:
        text = "Prose.\n\n```bash\npip install simply\n```\n"
        self.assertEqual(find_line_violations(strip_code(text), BANNED_ADVERB_RE, "adverb"), [])

    def test_line_count_preserved_for_real_docs(self) -> None:
        for path in doc_paths():
            source = path.read_text(encoding="utf-8")
            with self.subTest(doc=path.name):
                self.assertEqual(
                    len(strip_code(source).splitlines()),
                    len(source.splitlines()),
                )

    def test_reported_line_matches_source_file(self) -> None:
        """A violation's line number indexes the same line of the file on disk."""
        for path in doc_paths():
            source = path.read_text(encoding="utf-8")
            lines = source.splitlines()
            prose = strip_code(source)
            for pattern, label in [
                (BANNED_ADVERB_RE, "adverb"),
                (NEVER_RE, "never"),
                (PROMOTIONAL_RE, "promotional"),
                *[(pattern, "contrast") for pattern in CONTRAST_RES],
            ]:
                for hit in find_line_violations(prose, pattern, label):
                    number = int(hit.split()[1].rstrip(":"))
                    with self.subTest(doc=path.name, line=number, rule=label):
                        self.assertTrue(pattern.search(lines[number - 1]), hit)


class ProseRulesTests(unittest.TestCase):
    """Each prose rule runs over every README.md and docs/*.md line."""

    def test_no_banned_filler_adverbs(self) -> None:
        failures: list[str] = []
        for path in doc_paths():
            prose = strip_code(path.read_text(encoding="utf-8"))
            # "statistically significant(ly)" is a statistics term, not filler.
            prose = STATISTICAL_RE.sub(" [STATS] ", prose)
            for hit in find_line_violations(prose, BANNED_ADVERB_RE, "filler adverb"):
                failures.append(f"{path.relative_to(REPO_ROOT)} {hit}")
        self.assertEqual(failures, [], msg="\n".join(failures))

    def test_no_never_framing(self) -> None:
        failures: list[str] = []
        for path in doc_paths():
            prose = strip_code(path.read_text(encoding="utf-8"))
            for hit in find_line_violations(prose, NEVER_RE, "'never' framing"):
                failures.append(f"{path.relative_to(REPO_ROOT)} {hit}")
        self.assertEqual(failures, [], msg="\n".join(failures))

    def test_no_ai_contrast_rhetoric(self) -> None:
        failures: list[str] = []
        for path in doc_paths():
            prose = strip_code(path.read_text(encoding="utf-8"))
            for pattern in CONTRAST_RES:
                for hit in find_line_violations(prose, pattern, "contrast rhetoric"):
                    failures.append(f"{path.relative_to(REPO_ROOT)} {hit}")
        self.assertEqual(failures, [], msg="\n".join(failures))

    def test_no_promotional_language(self) -> None:
        failures: list[str] = []
        for path in doc_paths():
            prose = strip_code(path.read_text(encoding="utf-8"))
            for hit in find_line_violations(prose, PROMOTIONAL_RE, "promotional term"):
                failures.append(f"{path.relative_to(REPO_ROOT)} {hit}")
        self.assertEqual(failures, [], msg="\n".join(failures))


class ReadmeStructureTests(unittest.TestCase):
    """README.md reads as a plain-English document, with developer detail collapsed."""

    def setUp(self) -> None:
        self.text = README_PATH.read_text(encoding="utf-8")

    def test_plain_english_sections_present(self) -> None:
        for heading in REQUIRED_README_SECTIONS:
            with self.subTest(heading=heading):
                self.assertIn(heading, self.text.splitlines())

    def test_developer_material_collapsed_in_details(self) -> None:
        blocks = re.findall(r"<details>.*?</details>", self.text, re.DOTALL)
        self.assertTrue(blocks, "README.md has no <details> block for developer material")
        joined = "\n".join(blocks)
        for marker in DEVELOPER_MARKERS:
            with self.subTest(marker=marker):
                self.assertIn(marker, joined)

    def test_no_developer_material_outside_details(self) -> None:
        visible = re.sub(r"<details>.*?</details>", " ", self.text, flags=re.DOTALL)
        for marker in DEVELOPER_MARKERS:
            with self.subTest(marker=marker):
                self.assertNotIn(marker, visible)


if __name__ == "__main__":
    unittest.main()

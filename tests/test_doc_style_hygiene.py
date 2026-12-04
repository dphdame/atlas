"""Writing-style gate for public ATLAS prose (README.md and docs/*.md).

The public-facing docs must read as plain, tentative explanation. This test
fails on AI-flavoured surface patterns: decorative filler adverbs, absolute
"never" framing, "not X but Y" contrast rhetoric, promotional vocabulary, and
intensity adverbs that decorate an effect without stating its size.

Code is not prose. Fenced blocks and inline spans are stripped before checking,
so ``never`` inside a backticked keyword or a YAML comment is allowed.

Scope note: ``docs/local_ai/ATLAS_LocalAI_Methods_Blueprint.md`` is excluded. It
is an internal engineering specification, not reader-facing prose, and its
"never" statements are load-bearing invariants ("the model never supplies quote
text") that a reader relies on. Every other ``docs/*.md`` file and README.md is
held to the strict rule.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Internal engineering spec; excluded from the prose gate. See module docstring.
INTERNAL_SPECS = {
    "docs/local_ai/ATLAS_LocalAI_Methods_Blueprint.md",
}

FENCE_RE = re.compile(r"```.*?```", re.S)
INLINE_RE = re.compile(r"`[^`\n]*`")

FILLER_ADVERBS = [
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

# Only the statistical sense survives; "statistically significantly" is allowed.
SIGNIFICANCE_ALLOWANCE = "statistically"

CONTRAST_PATTERNS = [
    re.compile(r"\bnot\b[^.\n]{1,60}(?:,|—|;)\s*(?:but|rather|instead)\b", re.IGNORECASE),
    re.compile(r"\brather than\b", re.IGNORECASE),
    re.compile(r"\binstead of\b", re.IGNORECASE),
]

PROMOTIONAL_TERMS = [
    "powerful",
    "seamless",
    "cutting-edge",
    "revolutionary",
    "effortless",
    "best-in-class",
    "world-class",
    "game-chang",
    "unlock",
    "supercharge",
    "blazing",
    "stunning",
    "robust",
    "easiest",
    "in 10 seconds",
]

README_REQUIRED_SECTIONS = [
    "## Ways to Run ATLAS",
    "## How Analysis Works",
    "## Privacy and Network Behavior",
    "## Guides",
]

# Intensity adjectives that decorate an effect instead of characterizing it.
# These are barred outright rather than conditionally: a regex cannot tell
# whether a number elsewhere on the line measures the intensified claim, and
# "random_state=42 ... runs substantially faster" shows how loose that test is.
# The project rule allows such a word when a number explains the size, so a
# writer who has the measurement writes the measurement and drops the adverb.
UNSUPPORTED_INTENSIFIERS = [
    "substantially",
    "markedly",
    "dramatically",
    "considerably",
    "strikingly",
    "profoundly",
    "meaningfully",
]

README_DEVELOPER_TERMS = ["command line", "python api"]


def doc_paths() -> list[Path]:
    """README.md plus every docs/*.md file, minus the excluded internal spec."""
    paths = [REPO_ROOT / "README.md"]
    paths.extend(sorted((REPO_ROOT / "docs").glob("*.md")))
    kept = []
    for path in paths:
        rel = path.relative_to(REPO_ROOT).as_posix()
        if rel not in INTERNAL_SPECS:
            kept.append(path)
    return kept


def strip_code(text: str) -> str:
    """Blank out fenced blocks and inline spans, preserving line numbering."""
    # Collapse each fenced block to its own newlines so line numbers stay aligned.
    without_fences = FENCE_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    # Inline spans never contain a newline, so a space keeps the line intact.
    return INLINE_RE.sub(" ", without_fences)


def prose_lines(text: str) -> list[tuple[int, str]]:
    return [(i, line) for i, line in enumerate(strip_code(text).splitlines(), start=1)]


def snippet(line: str, start: int, end: int) -> str:
    """A short window around a match, so failure output stays readable."""
    left = max(0, start - 45)
    right = min(len(line), end + 45)
    return ("…" if left else "") + line[left:right].strip() + ("…" if right < len(line) else "")


def find_hits_in_text(rel: str, text: str) -> list[str]:
    """Return one message per style violation, carrying file, line and context."""
    hits: list[str] = []

    for lineno, line in prose_lines(text):
        lowered = line.lower()

        for adverb in FILLER_ADVERBS:
            for match in re.finditer(rf"\b{re.escape(adverb)}\b", line, re.IGNORECASE):
                if adverb == "significantly":
                    window = lowered[max(0, match.start() - len(SIGNIFICANCE_ALLOWANCE) - 1) : match.start()]
                    if window.strip() == SIGNIFICANCE_ALLOWANCE:
                        continue
                hits.append(
                    f"{rel}:{lineno}: filler adverb {adverb!r} "
                    f"in {snippet(line, match.start(), match.end())!r}"
                )

        for match in re.finditer(r"\bnever\b", line, re.IGNORECASE):
            hits.append(
                f"{rel}:{lineno}: 'never' framing in {snippet(line, match.start(), match.end())!r}"
            )

        for pattern in CONTRAST_PATTERNS:
            for match in pattern.finditer(line):
                hits.append(
                    f"{rel}:{lineno}: contrast rhetoric {match.group(0)!r} "
                    f"in {snippet(line, match.start(), match.end())!r}"
                )

        for term in PROMOTIONAL_TERMS:
            if term in lowered:
                start = lowered.index(term)
                hits.append(
                    f"{rel}:{lineno}: promotional term {term!r} "
                    f"in {snippet(line, start, start + len(term))!r}"
                )

        for intensifier in UNSUPPORTED_INTENSIFIERS:
            for match in re.finditer(rf"\b{re.escape(intensifier)}\b", line, re.IGNORECASE):
                hits.append(
                    f"{rel}:{lineno}: unquantified intensity {intensifier!r} "
                    f"in {snippet(line, match.start(), match.end())!r}"
                )

    return hits


def find_hits(path: Path) -> list[str]:
    rel = path.relative_to(REPO_ROOT).as_posix()
    return find_hits_in_text(rel, path.read_text(encoding="utf-8"))


class TestDocStyleHygiene(unittest.TestCase):
    """README.md and every reader-facing docs/*.md file stay free of AI prose tells."""

    def test_doc_set_is_complete(self):
        rels = {p.relative_to(REPO_ROOT).as_posix() for p in doc_paths()}
        self.assertIn("README.md", rels)
        self.assertIn("docs/ATLAS_Local_AI_Guide.md", rels)
        self.assertIn("docs/ATLAS_User_Guide.md", rels)
        self.assertIn("docs/ATLAS_GBI_Analyst_Quick_Start.md", rels)
        self.assertIn("docs/ATLAS_Methodology_and_Reference_Manual.md", rels)
        self.assertIn(
            "docs/ATLAS_Practitioner_Field_Guide_Program_Evaluation.md", rels
        )
        self.assertNotIn("docs/local_ai/ATLAS_LocalAI_Methods_Blueprint.md", rels)
        self.assertGreaterEqual(len(rels), 6)

    def test_code_stripping_keeps_line_numbers_aligned(self):
        raw = "alpha\n```\nnever\n```\nbeta `never` gamma\n"
        stripped = strip_code(raw).splitlines()
        self.assertEqual(len(stripped), len(raw.splitlines()))
        self.assertEqual(stripped[0], "alpha")
        self.assertEqual(stripped[4], "beta   gamma")

    def test_style_rules_catch_planted_violations(self):
        """The checkers themselves must be able to fail, or the gate is theater."""
        scratches = [
            "This is strictly correct.",
            "The tool automatically retries.",
            "Prompt words never inflate counts.",
            "It is a highlighter, not a model, but a counter.",
            "One approach rather than another.",
            "Use this instead of that.",
            "A seamless workflow.",
            "A robust pipeline.",
            "TF-IDF + NMF runs substantially faster.",
            # A number elsewhere on the line must not excuse the adverb.
            "NMF uses random_state=42 and runs substantially faster than LDA.",
            "Counts rose substantially, from 3 to 29.",
        ]
        for text in scratches:
            with self.subTest(text=text):
                self.assertTrue(
                    find_hits_in_text("probe.md", text + "\n"), f"no hit raised for {text!r}"
                )

    def test_zero_style_violations_in_reader_facing_docs(self):
        violations: list[str] = []
        for path in doc_paths():
            violations.extend(find_hits(path))
        self.assertEqual(violations, [], "Style violations:\n" + "\n".join(violations))

    def test_readme_has_plain_english_sections(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        for section in README_REQUIRED_SECTIONS:
            with self.subTest(section=section):
                self.assertIn(section, readme)

    def test_readme_developer_detail_sits_inside_details_block(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        open_tag = readme.find("<details>")
        close_tag = readme.find("</details>")
        self.assertNotEqual(open_tag, -1, "README.md has no <details> block")
        self.assertNotEqual(close_tag, -1, "README.md has no </details> block")
        self.assertLess(open_tag, close_tag)

        inside = readme[open_tag:close_tag].lower()
        for term in README_DEVELOPER_TERMS:
            with self.subTest(term=term):
                self.assertIn(term, inside, f"developer {term!r} missing from <details> block")

        # No developer heading may escape the collapsed block.
        for heading in re.findall(r"^#{1,6}\s+(.*)$", readme, re.MULTILINE):
            if "cli" in heading.lower() or "api" in heading.lower():
                with self.subTest(heading=heading):
                    self.assertNotIn(heading, readme[:open_tag])
                    self.assertNotIn(heading, readme[close_tag:])


if __name__ == "__main__":
    unittest.main()

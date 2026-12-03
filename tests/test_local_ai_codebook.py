"""Slice 3 RED-first TDD tests for atlas_ai_codebook (YAML v2.1 compatibility & framing presets)."""

from __future__ import annotations

import unittest
from pathlib import Path

import atlas_ai_codebook as cb_mod
from atlas_ai_types import (
    BARRIER_FACILITATOR_LABELS,
    CHANGE_OVER_TIME_LABELS,
    EXPERIENCE_LABELS,
    STANCE_LABELS,
    FramingPreset,
)

REPO = Path(__file__).resolve().parent.parent


class TestCodebookV21AndFraming(unittest.TestCase):
    def test_plain_english_v21_without_keywords_loads_and_round_trips(self):
        raw = """
project: "Workplace Collaboration Study"
version: "2.1"
default_framing: "barriers_vs_facilitators"
domains:
  - id: "remote_flexibility"
    name: "Remote Work Flexibility"
    description: "Scheduling control, commuting relief, and workspace autonomy"
    include_when:
      - "Speaker describes working from home, hybrid schedules, or commute savings"
    exclude_when:
      - "Speaker discusses office equipment without mentioning location or schedule"
  - id: "team_coordination"
    name: "Team Coordination"
    description: "Meetings, handoffs, and async communication across teammates"
"""
        cb = cb_mod.load_codebook(raw.encode("utf-8"))
        self.assertEqual(cb.version, "2.1")
        self.assertEqual(cb.framing.preset, FramingPreset.BARRIERS_FACILITATORS)
        self.assertEqual(tuple(lbl.label for lbl in cb.framing.labels), BARRIER_FACILITATOR_LABELS)
        self.assertEqual(len(cb.domains), 2)
        self.assertEqual(cb.domains[0].roots_en, ())
        self.assertEqual(cb.domains[0].include_examples, ("Speaker describes working from home, hybrid schedules, or commute savings",))

        dumped = cb_mod.dump_codebook_yaml(cb)
        cb2 = cb_mod.load_codebook(dumped.encode("utf-8"))
        self.assertEqual(cb2.canonical_sha256, cb.canonical_sha256)
        self.assertEqual(cb2.domains, cb.domains)
        self.assertEqual(cb2.framing.preset, cb.framing.preset)

    def test_legacy_v1_and_v2_codebooks_load_with_unchanged_ids_and_description_fallback(self):
        legacy_topics = """
project: "Legacy Topics"
version: "1.0"
topics:
  transit_access:
    label: "Transit Access"
    roots_en: ["bus", "train"]
"""
        cb = cb_mod.load_codebook(legacy_topics)
        self.assertEqual(cb.domains[0].id, "transit_access")
        self.assertEqual(cb.domains[0].description, "Transit Access")
        self.assertEqual(cb.domains[0].roots_en, ("bus", "train"))

        # Existing repo starter YAML files must all load cleanly
        for p in sorted((REPO / "config").glob("*.yaml")):
            with self.subTest(config=p.name):
                loaded = cb_mod.load_codebook(p.read_bytes())
                self.assertGreater(len(loaded.domains), 0)

    def test_all_three_framing_presets_have_exact_labels_and_operational_anchors(self):
        s = cb_mod.get_framing_preset("stance")
        self.assertEqual(tuple(x.label for x in s.labels), STANCE_LABELS)
        self.assertTrue(all(len(x.definition.split()) >= 6 for x in s.labels))

        bf = cb_mod.get_framing_preset("barriers_vs_facilitators")
        self.assertEqual(tuple(x.label for x in bf.labels), BARRIER_FACILITATOR_LABELS)
        self.assertTrue(all(len(x.definition.split()) >= 6 for x in bf.labels))

        ed = cb_mod.get_framing_preset("experience_direction")
        self.assertEqual(tuple(x.label for x in ed.labels), EXPERIENCE_LABELS)
        self.assertTrue(all(len(x.definition.split()) >= 6 for x in ed.labels))

        cot = cb_mod.get_framing_preset("change_over_time")
        self.assertEqual(tuple(x.label for x in cot.labels), CHANGE_OVER_TIME_LABELS)
        self.assertTrue(all(len(x.definition.split()) >= 6 for x in cot.labels))
        self.assertIn("compared with before", cot.labels[0].definition.lower())

    def test_custom_framing_reserves_unclear_and_rejects_bad_definitions(self):
        custom = cb_mod.build_custom_framing(
            [
                {"label": "urgent_blocker", "definition": "The speaker reports a failure that completely stops them from finishing a task."},
                {"label": "minor_friction", "definition": "The speaker reports an annoyance that slows work down without stopping completion."},
            ],
            prompt_anchor="Code based on task completion impact, not polite wording.",
        )
        self.assertEqual(custom.preset, FramingPreset.CUSTOM)
        labels = [x.label for x in custom.labels]
        self.assertEqual(labels, ["urgent_blocker", "minor_friction", "unclear"])

        # Reject empty definition, duplicate labels, duplicate definitions, single-label custom, tone-only definition
        with self.assertRaises(cb_mod.CodebookValidationError):
            cb_mod.build_custom_framing([{"label": "only_one", "definition": "The speaker mentions one category only here."}])
        with self.assertRaises(cb_mod.CodebookValidationError):
            cb_mod.build_custom_framing([
                {"label": "dup", "definition": "The speaker reports one outcome clearly in words."},
                {"label": "dup", "definition": "The speaker reports a second outcome clearly in words."},
            ])
        with self.assertRaises(cb_mod.CodebookValidationError):
            cb_mod.build_custom_framing([
                {"label": "a", "definition": "The speaker describes the exact same criterion here."},
                {"label": "b", "definition": "The speaker describes the exact same criterion here."},
            ])
        with self.assertRaises(cb_mod.CodebookValidationError):
            cb_mod.build_custom_framing([
                {"label": "a", "definition": "good positive"},
                {"label": "b", "definition": "bad negative"},
            ])

    def test_rejects_duplicate_ids_unknown_version_and_invalid_preset(self):
        bad_yamls = [
            "version: '9.9'\ndomains:\n  - id: a\n    name: A\n    description: Desc A\n",
            "version: '2.1'\ndomains:\n  - id: dup\n    name: A\n    description: Desc A\n  - id: dup\n    name: B\n    description: Desc B\n",
            "version: '2.1'\ndefault_framing: 'made_up_preset'\ndomains:\n  - id: a\n    name: A\n    description: Desc A\n",
            "version: '2.1'\ndomains: []\n",
        ]
        for raw in bad_yamls:
            with self.subTest(raw=raw[:40]):
                with self.assertRaises(cb_mod.CodebookValidationError):
                    cb_mod.load_codebook(raw)

    def test_four_domain_neutral_starter_templates_exist_and_load(self):
        starter_dir = REPO / "config" / "local_ai_starters"
        expected = [
            "program_service_evaluation.yaml",
            "implementation_barriers_facilitators.yaml",
            "public_comments_feedback.yaml",
            "user_stakeholder_interviews.yaml",
        ]
        for fname in expected:
            p = starter_dir / fname
            self.assertTrue(p.is_file(), f"Missing starter template: {p}")
            cb = cb_mod.load_codebook(p.read_bytes())
            self.assertEqual(cb.version, "2.1")
            self.assertGreaterEqual(len(cb.domains), 5)
            # Must be strictly domain-neutral (no GBI/agency mentions)
            low = p.read_text(encoding="utf-8").lower()
            self.assertNotIn("gbi", low)
            self.assertNotIn("guaranteed basic income", low)


if __name__ == "__main__":
    unittest.main()

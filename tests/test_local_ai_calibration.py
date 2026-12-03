"""Slice 5 RED-first TDD tests for atlas_calibration (exact oracle math & diff)."""

from __future__ import annotations

import unittest

import pandas as pd
from sklearn.metrics import cohen_kappa_score

import atlas_calibration as cal
from atlas_ai_types import Annotation, AnnotationKey, EvidenceSpan, RowKey, TopicAssignment


def _key(i: int, dom: str = "t1") -> AnnotationKey:
    return AnnotationKey(RowKey("s.txt", f"u{i}", i), dom)


class TestCalibrationOracleAndEdgeCases(unittest.TestCase):
    def test_exact_oracle_tp3_tn5_fp1_fn1_equals_kappa_7_12_and_prf_075(self):
        # 10 items: 3 TP ("yes"/"yes"), 5 TN ("no"/"no"), 1 FP ("no"/"yes"), 1 FN ("yes"/"no")
        pairs = [
            ("yes", "yes"), ("yes", "yes"), ("yes", "yes"),
            ("no", "no"), ("no", "no"), ("no", "no"), ("no", "no"), ("no", "no"),
            ("no", "yes"),
            ("yes", "no"),
        ]
        universe = [_key(i) for i in range(len(pairs))]
        human = [Annotation(universe[i], pairs[i][0]) for i in range(len(pairs))]
        ai = [Annotation(universe[i], pairs[i][1]) for i in range(len(pairs))]

        rep = cal.calibrate(human, ai, universe=universe, labels=["yes", "no"])
        self.assertAlmostEqual(rep.overall_kappa, 7.0 / 12.0, places=12)
        m_yes = rep.per_label["yes"]
        self.assertEqual((m_yes.tp, m_yes.tn, m_yes.fp, m_yes.fn), (3, 5, 1, 1))
        self.assertAlmostEqual(m_yes.precision, 0.75, places=12)
        self.assertAlmostEqual(m_yes.recall, 0.75, places=12)
        self.assertAlmostEqual(m_yes.f1, 0.75, places=12)
        self.assertAlmostEqual(m_yes.kappa, 7.0 / 12.0, places=12)
        self.assertEqual(len(rep.disagreements), 2)

    def test_degenerate_missing_quarantined_inverse_and_multiclass_vs_sklearn(self):
        # All-negative -> pe == 1 -> kappa is None, precision/recall/f1 for "yes" are None (never manufactured!)
        u3 = [_key(i) for i in range(3)]
        rep_all_neg = cal.calibrate(
            [Annotation(k, "no") for k in u3],
            [Annotation(k, "no") for k in u3],
            universe=u3,
            labels=["yes", "no"],
        )
        self.assertIsNone(rep_all_neg.overall_kappa)
        self.assertIn("pe", rep_all_neg.overall_kappa_reason.lower())
        self.assertIsNone(rep_all_neg.per_label["yes"].precision)
        self.assertIsNone(rep_all_neg.per_label["yes"].recall)
        self.assertIsNone(rep_all_neg.per_label["yes"].f1)

        # Empty universe -> kappa is None
        rep_empty = cal.calibrate([], [], universe=[], labels=["yes", "no"])
        self.assertIsNone(rep_empty.overall_kappa)

        # Missing / abstained / quarantined AI predictions counted separately, never turned into negatives!
        u4 = [_key(i) for i in range(4)]
        h4 = [Annotation(k, "yes") for k in u4]
        a4 = [
            Annotation(u4[0], "yes", "present"),
            Annotation(u4[1], None, "abstained"),
            Annotation(u4[2], None, "quarantined"),
            # u4[3] omitted -> missing!
        ]
        rep_part = cal.calibrate(h4, a4, universe=u4, labels=["yes", "no"])
        m_y = rep_part.per_label["yes"]
        self.assertEqual(m_y.n_paired, 1)
        self.assertEqual(m_y.abstained_ai, 1)
        self.assertEqual(m_y.quarantined_ai, 1)
        self.assertEqual(m_y.missing_ai, 1)
        self.assertEqual(m_y.fn, 0)

        # Multiclass 4-label agreement checked directly against scikit-learn oracle
        h_lbls = ["supportive", "critical", "mixed", "neutral", "supportive", "critical", "neutral", "mixed"]
        a_lbls = ["supportive", "critical", "neutral", "neutral", "critical", "critical", "neutral", "mixed"]
        u8 = [_key(i) for i in range(8)]
        rep_mc = cal.calibrate(
            [Annotation(u8[i], h_lbls[i]) for i in range(8)],
            [Annotation(u8[i], a_lbls[i]) for i in range(8)],
            universe=u8,
            labels=["supportive", "critical", "mixed", "neutral"],
        )
        expected_k = float(cohen_kappa_score(h_lbls, a_lbls))
        self.assertAlmostEqual(rep_mc.overall_kappa, expected_k, places=12)

        # Duplicate key rejected fail-closed
        with self.assertRaises(ValueError):
            cal.calibrate([Annotation(u3[0], "yes"), Annotation(u3[0], "no")], [], universe=u3, labels=["yes", "no"])

    def test_diff_assignments_covers_all_five_categories_and_retains_trails(self):
        u = [_key(i, "d1") for i in range(5)]
        det_df = pd.DataFrame([
            {"source_id": "s.txt", "unit_id": "u0", "line_number": 0, "domain_id": "d1", "match_text": "kw0"},
            {"source_id": "s.txt", "unit_id": "u1", "line_number": 1, "domain_id": "d1", "match_text": "kw1"},
        ])
        span0 = EvidenceSpan(1, u[0].row_key, 0, 5, "text0", "a" * 64, "b" * 64, "verbatim_quote")
        span2 = EvidenceSpan(2, u[2].row_key, 0, 5, "text2", "a" * 64, "b" * 64, "verbatim_quote")
        ai_items = [
            TopicAssignment("a0", u[0].row_key, "d1", "D1", "positive", (span0,), "ai"),
            TopicAssignment("a2", u[2].row_key, "d1", "D1", "negative", (span2,), "ai"),
        ]
        diffs = cal.diff_assignments(
            {"quotes_df": det_df},
            ai_items,
            universe=u,
            unavailable_keys=frozenset({u[4]}),
        )
        cats = [d.category for d in diffs]
        self.assertEqual(cats, ["both_positive", "deterministic_only", "ai_only", "both_negative", "ai_unavailable"])
        self.assertEqual(diffs[0].deterministic_evidence, ("kw0",))
        self.assertEqual(diffs[0].ai_evidence, (span0,))
        self.assertEqual(diffs[2].ai_frame, "negative")


if __name__ == "__main__":
    unittest.main()

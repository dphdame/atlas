"""Slice 7 RED-first TDD tests for additive parser metadata, Streamlit Local-AI UI, and zero-network non-AI invariant."""

from __future__ import annotations

import socket
import tempfile
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from universal_transcript_parser import UniversalTranscriptParser

REPO = Path(__file__).resolve().parent.parent


class TestAdditiveParserMetadata(unittest.TestCase):
    def test_parse_tabular_opt_in_metadata_columns_preserves_legacy_default(self):
        tmp = Path(tempfile.mkdtemp(prefix="atlas_s7_"))
        csv_p = tmp / "survey.csv"
        csv_p.write_text(
            "id,region,wave,response\n"
            "R1,North,W1,Remote days helped focus.\n"
            "R2,South,W2,Commute delays got worse.\n",
            encoding="utf-8",
        )
        parser = UniversalTranscriptParser()
        # Default call: zero 'metadata' key added
        legacy_turns = parser.parse_tabular(str(csv_p), text_col="response", id_col="id")
        self.assertEqual(len(legacy_turns), 2)
        self.assertNotIn("metadata", legacy_turns[0])

        # Opt-in metadata_columns=("region", "wave")
        meta_turns = parser.parse_tabular(
            str(csv_p), text_col="response", id_col="id", metadata_columns=("region", "wave")
        )
        self.assertEqual(meta_turns[0]["metadata"], {"region": "North", "wave": "W1"})
        self.assertEqual(meta_turns[1]["metadata"], {"region": "South", "wave": "W2"})

        # Missing requested metadata column raises ValueError fail-closed
        with self.assertRaises(ValueError):
            parser.parse_tabular(str(csv_p), text_col="response", metadata_columns=("nonexistent_col",))


class TestLocalAIUIAndZeroNetworkNonAI(unittest.TestCase):
    def test_non_ai_app_load_and_run_makes_zero_socket_connections_and_exposes_ai_tab(self):
        connects = []
        orig_connect = socket.socket.connect

        def spy_connect(sock, addr):
            connects.append(addr)
            return orig_connect(sock, addr)

        socket.socket.connect = spy_connect  # type: ignore[assignment]
        try:
            at = AppTest.from_file(str(REPO / "app.py"), default_timeout=30)
            at.run()
            self.assertFalse(at.exception, f"App raised exception on load: {at.exception}")
            tab_labels = [t.label for t in at.tabs]
            self.assertIn("AI Helper (On This Computer)", tab_labels)

            # Select built-in sample dataset and click Run Analysis (deterministic non-AI flow) -> MUST make zero socket calls!
            sb_corpus = at.sidebar.selectbox[0]
            sample_opt = next(opt for opt in sb_corpus.options if "Sample" in opt)
            sb_corpus.select(sample_opt).run()
            run_btns = [b for b in at.sidebar.button if "Run Analysis" in b.label]
            self.assertTrue(run_btns)
            run_btns[0].click().run()
            self.assertFalse(at.exception, f"App raised exception on Run Analysis: {at.exception}")
        finally:
            socket.socket.connect = orig_connect  # type: ignore[assignment]

        self.assertEqual(connects, [], f"Non-AI run must make ZERO socket/Ollama calls, saw: {connects}")

        # Verify plain-English UI copy AND Check button inside AI Helper tab (no developer jargon)
        ai_tab = next(t for t in at.tabs if t.label == "AI Helper (On This Computer)")
        self.assertTrue(any("Check AI Helper" in b.label for b in ai_tab.button), [b.label for b in ai_tab.button])
        visible_text = " ".join(
            [m.value for m in ai_tab.markdown] + [c.value for c in ai_tab.caption] + [i.value for i in ai_tab.info]
        ).lower()
        self.assertIn("ai helper", visible_text)
        for banned_jargon in ("loopback", "127.0.0.1", "grounding gate", "deterministic-vs-ai diff"):
            self.assertNotIn(banned_jargon, visible_text)

    def test_downloadable_launchers_exist_and_bind_strictly_to_localhost(self):
        for fname in ("run_local_ai.command", "run_local_ai.bat"):
            p = REPO / fname
            self.assertTrue(p.is_file(), f"Missing launcher: {fname}")
            txt = p.read_text(encoding="utf-8")
            self.assertIn("--server.address=localhost", txt)
            self.assertIn("OLLAMA_NO_CLOUD=1", txt)
            self.assertIn("already-running", txt)

    def test_x1_mutation_invalidation_x3_md_escape_x4_rescue_dedup_x7_calibration(self):
        import hashlib
        import json
        import pandas as pd
        import atlas_ai_codebook as cb_mod
        import atlas_ai_exports as exp_mod
        import atlas_local_ai as lai
        from atlas_ai_types import Completion, Endpoint, GroupingSpec, ModelIdentity
        from atlas_llm_client import LLMTransportError, ModelMutationError
        from dataclasses import replace

        cb = cb_mod.load_codebook(
            """
project: "Pipeline Contract Test"
version: "2.1"
default_framing: "stance"
domains:
  - id: "d1"
    name: "Service Quality"
    description: "Service quality and responsiveness."
"""
        )
        ep = Endpoint("http", "127.0.0.1", 11434, "127.0.0.1", 2, False, True, "http://127.0.0.1:11434")
        ident = ModelIdentity("qwen2.5:14b", "a" * 64, "b" * 64, {}, "14.8B", "Q4_K_M", "qwen2", True, "0.40.18")
        turns = [
            {"source_id": "s1.txt", "unit_id": "s1.txt::P1", "turn_id": 1, "speaker": "P1", "text": "Service was fast and kind.", "evidence_type": "verbatim_quote", "metadata": {"grp": "A", "wave": "W1"}},
            {"source_id": "s2.txt", "unit_id": "s2.txt::P2", "turn_id": 2, "speaker": "P2", "text": "Service wait times grew long.", "evidence_type": "verbatim_quote", "metadata": {"grp": "B", "wave": "W1"}},
        ]
        fhashes = {"s1.txt": "1" * 64, "s2.txt": "2" * 64}
        empty_det = {"quotes_df": pd.DataFrame(), "frequencies_df": pd.DataFrame(), "total_documents": 2, "file_hashes": fhashes}

        class _PipeFakeClient:
            def __init__(self, fn):
                self.endpoint = ep
                self._fn = fn

            def inspect_model(self, _name):
                return ident

            def complete_json(self, *, model, system, payload, schema, seed, temperature, **kwargs):
                out = self._fn(payload, system)
                raw = json.dumps(out, sort_keys=True)
                return Completion(raw, out, hashlib.sha256(raw.encode()).hexdigest(), model.name, model.digest, 1.0)

        # X1a: Mid-run ModelMutationError invalidates ENTIRE run (0 accepted, status=unavailable, ALL diffs ai_unavailable!)
        call_n = {"n": 0}

        def mut_fn(payload, _sys):
            call_n["n"] += 1
            if call_n["n"] == 1:
                return {"assignments": [{"domain_id": "d1", "frame_label": "supportive", "evidence_sentence_ids": payload["target_sentence_ids"], "confidence": "high", "rationale": "ok"}]}
            raise ModelMutationError("Model changed mid-run!")

        run_mut = lai.run_local_ai_pipeline(
            turns, fhashes, cb, deterministic_results=empty_det, client=_PipeFakeClient(mut_fn),
            enable_consensus=False, enable_comparison=False, enable_pathways=False, run_injection_canary=False,
        )
        self.assertEqual(run_mut.status, "unavailable")
        self.assertEqual(run_mut.topics_batch.accepted, ())
        self.assertTrue(run_mut.diffs)
        self.assertTrue(all(d.category == "ai_unavailable" for d in run_mut.diffs), run_mut.diffs)

        # X1b: Single-row non-fatal LLMTransportError -> status=partial, failed row ai_unavailable (NOT both_negative!)
        def partial_fn(payload, _sys):
            if 1 in payload["target_sentence_ids"]:
                return {"assignments": [{"domain_id": "d1", "frame_label": "supportive", "evidence_sentence_ids": [1], "confidence": "high", "rationale": "ok"}]}
            raise LLMTransportError("Timeout on row 2")

        run_part = lai.run_local_ai_pipeline(
            turns, fhashes, cb, deterministic_results=empty_det, client=_PipeFakeClient(partial_fn),
            enable_consensus=False, enable_comparison=False, enable_pathways=False, run_injection_canary=False,
        )
        self.assertEqual(run_part.status, "partial")
        by_tid = {d.key.row_key.turn_id: d.category for d in run_part.diffs}
        self.assertEqual(by_tid[1], "ai_only")
        self.assertEqual(by_tid[2], "ai_unavailable")

        # X1c: Downstream consensus failure propagates into run.status == 'partial'
        def down_fail_fn(payload, _sys):
            if payload.get("task") == "topic_and_framing_coding":
                return {"assignments": [{"domain_id": "d1", "frame_label": "supportive", "evidence_sentence_ids": payload["target_sentence_ids"], "confidence": "high", "rationale": "ok"}]}
            raise LLMTransportError("Consensus call failed")

        run_down = lai.run_local_ai_pipeline(
            turns, fhashes, cb, deterministic_results=empty_det, client=_PipeFakeClient(down_fail_fn),
            enable_consensus=True, enable_comparison=False, enable_pathways=False, run_injection_canary=False,
        )
        self.assertEqual(run_down.status, "partial")

        # X4: Rescue + primary AI on the SAME (row, domain) MUST NOT duplicate entries or frame counts!
        def dup_rescue_fn(payload, _sys):
            return {"assignments": [{"domain_id": "d1", "frame_label": "supportive", "evidence_sentence_ids": payload["target_sentence_ids"], "confidence": "high", "rationale": "ok"}]}

        run_dedup = lai.run_local_ai_pipeline(
            turns[:1], {"s1.txt": "1" * 64}, cb, deterministic_results=empty_det, client=_PipeFakeClient(dup_rescue_fn),
            grouping=GroupingSpec(group_column="grp", wave_column="wave"),
            enable_rescue=True, enable_consensus=False, enable_comparison=True, enable_pathways=False, run_injection_canary=False,
        )
        self.assertIsNotNone(run_dedup.comparison_matrix)
        cell_a = run_dedup.comparison_matrix.cells[0]
        self.assertEqual((cell_a.unit_numerator, cell_a.unit_denominator), (1, 1))
        self.assertEqual(cell_a.matching_entry_count, 1)
        self.assertEqual(cell_a.frame_counts, {"supportive": 1})

        # X3: Untrusted Markdown syntax escaped cleanly
        escaped = lai.escape_untrusted_markdown("![tracker](https://evil.example/px.png) <img src=x> [click](http://bad)")
        self.assertNotIn("![tracker](", escaped)
        self.assertIn(r"\!\[tracker\]", escaped)
        self.assertIn(r"\<img", escaped)

        # X7: compute_ui_calibration preserves missing/abstained/quarantined (never invents 'none'!) & attaches to manifest
        crep = lai.compute_ui_calibration(
            run_part,
            [
                {"source_id": "s1.txt", "turn_id": 1, "domain_id": "d1", "label": "supportive"},
                {"source_id": "s2.txt", "turn_id": 2, "domain_id": "d1", "label": "critical"},
            ],
        )
        self.assertNotIn("none", crep.per_label)
        self.assertEqual(crep.per_label["supportive"].n_paired, 1)
        self.assertEqual(crep.per_label["supportive"].missing_ai, 1)
        tmp_cal = Path(tempfile.mkdtemp(prefix="atlas_x7_"))
        cal_run = replace(run_part, calibration_report=crep)
        exp_out = exp_mod.export_local_ai(empty_det, cal_run, output_dir=tmp_cal)
        cal_man = json.loads(exp_out["manifest"].read_text(encoding="utf-8"))
        self.assertIsNotNone(cal_man["local_ai"]["calibration_summary"])
        self.assertEqual(cal_man["local_ai"]["calibration_summary"]["missing_ai"], 1)


if __name__ == "__main__":
    unittest.main()

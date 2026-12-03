"""Slice 6 RED-first TDD tests for Provenance Manifest v2, Word/Excel exports, and tamper detection."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import openpyxl
from docx import Document

import atlas_ai_codebook as cb_mod
import atlas_ai_exports as exp_mod
import atlas_ai_features as feat
import atlas_ai_provenance as prov
from atlas_ai_types import (
    Batch,
    ConsensusFinding,
    Endpoint,
    GroupingSpec,
    ModelIdentity,
    Quarantine,
    ReportedPathway,
    SpeakerPosition,
    TopicAssignment,
)
from atlas_engine import AtlasEngine

REPO = Path(__file__).resolve().parent.parent


class TestProvenanceAndExports(unittest.TestCase):
    def _make_sample_run(self, *, reviewed: bool = True):
        # Run genuine AtlasEngine on built-in sample codebook + temp text file so legacy workbook is 100% real!
        tmp = Path(tempfile.mkdtemp(prefix="atlas_s6_"))
        f1 = tmp / "group_north.txt"
        f2 = tmp / "group_south.txt"
        f1.write_text(
            "P1: The new scheduling portal saved me hours each week.\n"
            "P2: The bus ran late. Because of that delay, I missed my clinic visit.\n",
            encoding="utf-8",
        )
        f2.write_text(
            "P3: The scheduling portal helped our staff coordinate appointments.\n"
            "P4: =HYPERLINK(\"http://evil.example\",\"click\") The wait time was still long.\n",
            encoding="utf-8",
        )
        cb_path = REPO / "config" / "local_ai_starters" / "program_service_evaluation.yaml"
        cb = cb_mod.load_codebook(cb_path.read_bytes())
        engine = AtlasEngine(str(cb_path))
        det_res = engine.process_corpus([str(f1), str(f2)], root_dir=str(tmp))

        turns = [
            {"source_id": "group_north.txt", "unit_id": "group_north.txt", "turn_id": 1, "speaker": "P1", "text": "The new scheduling portal saved me hours each week.", "evidence_type": "verbatim_quote", "metadata": {"region": "North", "wave": "W1"}},
            {"source_id": "group_north.txt", "unit_id": "group_north.txt", "turn_id": 2, "speaker": "P2", "text": "The bus ran late. Because of that delay, I missed my clinic visit.", "evidence_type": "verbatim_quote", "metadata": {"region": "North", "wave": "W1"}},
            {"source_id": "group_south.txt", "unit_id": "group_south.txt", "turn_id": 1, "speaker": "P3", "text": "The scheduling portal helped our staff coordinate appointments.", "evidence_type": "verbatim_quote", "metadata": {"region": "South", "wave": "W1"}},
            {"source_id": "group_south.txt", "unit_id": "group_south.txt", "turn_id": 2, "speaker": "P4", "text": "=HYPERLINK(\"http://evil.example\",\"click\") The wait time was still long.", "evidence_type": "verbatim_quote", "metadata": {"region": "South", "wave": "W1"}},
        ]
        corpus = feat.build_grounded_corpus(turns, det_res["file_hashes"], analysis_unit="group")
        idx = corpus.index

        a1 = TopicAssignment("ai_00001", idx.by_id[1].row_key, "day_to_day_experience", "Day-to-Day Experience", "supportive", (idx.extract_span(1),), "ai", "high", "Saved hours", "accepted" if reviewed else "unreviewed")
        a2 = TopicAssignment("ai_00002", idx.by_id[4].row_key, "day_to_day_experience", "Day-to-Day Experience", "supportive", (idx.extract_span(4),), "ai", "high", "Helped staff", "accepted" if reviewed else "unreviewed")
        a3 = TopicAssignment("ai_00003", idx.by_id[5].row_key, "day_to_day_experience", "Day-to-Day Experience", "critical", (idx.extract_span(5),), "ai", "high", "Long wait", "accepted" if reviewed else "unreviewed")

        topics_b = Batch(
            accepted=(a1, a2, a3),
            quarantined=(Quarantine("bad_1", "out_of_range_sentence_id", "c" * 64, "ID 99"),),
            total_attempted=4,
            status="complete",
            metadata={"prompt_version": "atlas-local-ai-prompts-v1.0", "prompt_sha256": "d" * 64, "canary_passed": True, "blocked": False},
        )
        cons_b = Batch(
            accepted=(
                ConsensusFinding(
                    "cons_day_to_day_experience",
                    "day_to_day_experience",
                    "Day-to-Day Experience",
                    "Scheduling portal usefulness",
                    (SpeakerPosition("group::group_north.txt", "group_north.txt", "group_north.txt", "support", (idx.extract_span(1),)),),
                    observed_support=2,
                    observed_oppose=0,
                    observed_mixed=0,
                    observed_unknown=0,
                    majority_position="support",
                    minority_evidence=(),
                    status="said much the same thing (small set: 2 observed)",
                ),
            ),
            quarantined=(),
            total_attempted=1,
        )
        mat = feat.build_comparison_matrix(corpus, [a1, a2, a3], GroupingSpec(group_column="region", wave_column="wave"), analysis_unit="group")
        pw_b = Batch(
            accepted=(
                ReportedPathway(
                    "pw_00001",
                    idx.by_id[2].row_key,
                    "group::group_north.txt",
                    "day_to_day_experience",
                    "Late bus arrival",
                    "Missed clinic visit",
                    (idx.extract_span(2),),
                    (idx.extract_span(3),),
                    (idx.extract_span(3),),
                    "explicit",
                ),
            ),
            quarantined=(),
            total_attempted=1,
        )

        model = ModelIdentity("qwen2.5:14b", "a" * 64, "b" * 64, {"family": "qwen2"}, "14.8B", "Q4_K_M", "qwen2", True, "0.40.18")
        ep = Endpoint("http", "127.0.0.1", 11434, "127.0.0.1", 2, False, True, "http://127.0.0.1:11434")
        review = (
            {
                "ai_00001": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:00Z"},
                "ai_00002": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:01Z"},
                "ai_00003": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:02Z"},
                "cons_day_to_day_experience": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:03Z"},
                "pw_00001": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:04Z"},
            }
            if reviewed
            else {}
        )
        run = prov.LocalAIRun(
            run_id="run_test_001",
            corpus=corpus,
            codebook=cb,
            model=model,
            endpoint=ep,
            seed=20261122,
            temperature=0.0,
            topics_batch=topics_b,
            consensus_batch=cons_b,
            comparison_matrix=mat,
            pathways_batch=pw_b,
            review_decisions=review,
            grouping=GroupingSpec(group_column="region", wave_column="wave"),
            snapshot_sha256="e" * 64,
        )
        return tmp, engine, det_res, run

    def test_exports_pass_both_legacy_and_local_ai_verifiers_and_detect_tampering(self):
        tmp, engine, det_res, run = self._make_sample_run(reviewed=True)
        out_dir = tmp / "exports"
        paths = exp_mod.export_local_ai(det_res, run, output_dir=out_dir, deterministic_engine=engine)
        wb_path = paths["workbook"]
        man_path = paths["manifest"]
        doc_path = paths["word_report"]

        # 1. Legacy verifier MUST pass unchanged on the same workbook + manifest!
        legacy_ok, legacy_errs = AtlasEngine.verify_workbook_integrity(str(wb_path), str(man_path))
        self.assertTrue(legacy_ok, f"Legacy verifier failed: {legacy_errs}")

        # 2. New Local-AI verifier MUST pass!
        ai_ok, ai_errs = exp_mod.verify_local_ai_exports(wb_path, man_path)
        self.assertTrue(ai_ok, f"Local-AI verifier failed: {ai_errs}")

        # 3. Manifest v2 verification passes, persists per-item review_decisions, and leaks zero paths/text
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
        m_ok, m_errs = prov.verify_manifest_v2(manifest, corpus=run.corpus)
        self.assertTrue(m_ok, f"Manifest v2 invalid: {m_errs}")
        self.assertIn("ai_00001", manifest["local_ai"].get("review_decisions") or {})
        self.assertEqual(manifest["local_ai"]["review_decisions"]["ai_00001"]["reviewer"], "VC")
        self.assertEqual(manifest["local_ai"]["review_decisions"]["ai_00001"]["reviewed_at_utc"], "2026-11-29T18:00:00Z")
        man_txt = man_path.read_text(encoding="utf-8")
        self.assertNotIn("/Users/", man_txt)
        self.assertNotIn("The new scheduling portal saved me hours", man_txt)

        # 3b. Excel AI_Topics_Framing MUST reflect effective review_state, reviewer, and reviewed_at_utc!
        wb_chk = openpyxl.load_workbook(wb_path)
        t_headers = [c.value for c in wb_chk["AI_Topics_Framing"][1]]
        t_row2 = [c.value for c in wb_chk["AI_Topics_Framing"][2]]
        self.assertIn("reviewer", t_headers)
        self.assertIn("reviewed_at_utc", t_headers)
        self.assertEqual(t_row2[t_headers.index("review_state")], "accepted")
        self.assertEqual(t_row2[t_headers.index("reviewer")], "VC")
        self.assertEqual(t_row2[t_headers.index("reviewed_at_utc")], "2026-11-29T18:00:00Z")

        # 4. Formula injection neutralized in Excel cells!
        wb = openpyxl.load_workbook(wb_path)
        ev_ws = wb["AI_Evidence_Spans"]
        found_sanitized = False
        for row in ev_ws.iter_rows(min_row=2, values_only=True):
            for cell in row:
                if isinstance(cell, str) and "HYPERLINK" in cell:
                    self.assertTrue(cell.startswith("'="), f"Unsanitized formula cell: {cell!r}")
                    found_sanitized = True
        self.assertTrue(found_sanitized, "Expected sanitized HYPERLINK test row in AI_Evidence_Spans")

        # 5. Tampering with ONE AI cell MUST be caught by verify_local_ai_exports!
        wb["AI_Topics_Framing"]["E2"] = "TAMPERED_FRAME"
        wb.save(wb_path)
        tampered_ok, tampered_errs = exp_mod.verify_local_ai_exports(wb_path, man_path)
        self.assertFalse(tampered_ok)
        self.assertTrue(any("AI_Topics_Framing" in e for e in tampered_errs), tampered_errs)

        # 6. Word report contains plain-English Front Half, participant-reported label, Technical Appendix disclosure, zero banned words
        doc = Document(doc_path)
        full_txt = "\n".join(p.text for p in doc.paragraphs) + "\n" + "\n".join(
            c.text for t in doc.tables for r in t.rows for c in r.cells
        )
        self.assertIn("How this report was made", full_txt)
        self.assertIn("Pathways Participants Described (not tested causes)", full_txt)
        self.assertIn("participant-reported", full_txt.lower())
        self.assertIn("AI Use Disclosure", full_txt)
        self.assertIn("@dphdame", full_txt)
        self.assertIn("hello@tooearlytosay.com", full_txt)
        for banned in (
            "proves that", "effect of the program", "impact of the program",
            "longitudinal", "binomial", "/api/show", "python", "framing: stance",
        ):
            self.assertNotIn(banned, full_txt.lower(), f"Forbidden jargon/causal phrase found in DOCX: {banned!r}")
        self.assertIn("Ollama 0.40.18", full_txt)
        self.assertIn("Not checked by ATLAS", full_txt)
        self.assertIn("Initials: VC", full_txt)

    def test_unreviewed_features_and_disabled_safety_and_single_column_and_internal_endpoint(self):
        from dataclasses import replace

        # 1. Keeping ONLY 1 topic must NOT put unreviewed Consensus or Pathways into Front Half,
        #    and Excel AI_Topics_Framing must record effective review_state ('accepted' on ai_00001, 'unreviewed' on ai_00002)!
        tmp, engine, det_res, run = self._make_sample_run(reviewed=True)
        partial_run = replace(
            run,
            review_decisions={
                "ai_00001": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:00Z"},
                "ai_00002": {"decision": "rejected", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:05Z"},
            },
            topics_batch=replace(
                run.topics_batch,
                accepted=tuple(replace(a, review_state="unreviewed") for a in run.topics_batch.accepted),
            ),
            pathways_batch=replace(
                run.pathways_batch,
                accepted=tuple(replace(p, review_state="unreviewed") for p in run.pathways_batch.accepted),
            ),
        )
        p_paths = exp_mod.export_local_ai(det_res, partial_run, output_dir=tmp / "exp_partial", deterministic_engine=engine)
        p_doc = Document(p_paths["word_report"])
        p_txt = "\n".join(p.text for p in p_doc.paragraphs)
        self.assertIn("Shared Views and Different Views — Not Yet Reviewed", p_txt)
        self.assertIn("Pathways Participants Described — Not Yet Reviewed", p_txt)
        p_wb = openpyxl.load_workbook(p_paths["workbook"])
        p_hdrs = [c.value for c in p_wb["AI_Topics_Framing"][1]]
        p_states = {r[0]: r[p_hdrs.index("review_state")] for r in p_wb["AI_Topics_Framing"].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(p_states["ai_00001"], "accepted")
        self.assertEqual(p_states["ai_00002"], "rejected")
        self.assertEqual(p_states["ai_00003"], "unreviewed")

        # 1b. Removed topic MUST be excluded from reviewed consensus counts in Word Front Half!
        rem_run = replace(
            partial_run,
            review_decisions={
                "ai_00001": {"decision": "rejected", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:00Z"},
                "ai_00002": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:01Z"},
                "cons_day_to_day_experience": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:02Z"},
            },
        )
        r_paths = exp_mod.export_local_ai(det_res, rem_run, output_dir=tmp / "exp_removed_cons", deterministic_engine=engine)
        r_doc = Document(r_paths["word_report"])
        r_tbl_txt = "\n".join(c.text for t in r_doc.tables for r in t.rows for c in r.cells)
        # ai_00001 was the only speaker_position (group_north) in cons_day_to_day_experience -> once rejected, support drops to 0!
        self.assertNotIn("Support: 2", r_tbl_txt)

        # 2. Single-column comparison (< 2 columns) is suppressed with plain-English note!
        one_col_run = replace(
            run,
            grouping=GroupingSpec(file_group_map={"group_north.txt": "All", "group_south.txt": "All"}, file_wave_map={"group_north.txt": "W1", "group_south.txt": "W1"}),
        )
        o_paths = exp_mod.export_local_ai(det_res, one_col_run, output_dir=tmp / "exp_onecol", deterministic_engine=engine)
        o_doc = Document(o_paths["word_report"])
        o_txt = "\n".join(p.text for p in o_doc.paragraphs)
        self.assertIn("At least two groups or two time periods are needed", o_txt)

        # 3. Safety test switched off -> AI sections held out of Front Half!
        no_safety_run = replace(
            run,
            topics_batch=replace(run.topics_batch, metadata={**dict(run.topics_batch.metadata), "canary_passed": None}),
        )
        s_paths = exp_mod.export_local_ai(det_res, no_safety_run, output_dir=tmp / "exp_nosafe", deterministic_engine=engine)
        s_doc = Document(s_paths["word_report"])
        s_txt = "\n".join(p.text for p in s_doc.paragraphs)
        self.assertIn("Safety Test Not Run", s_txt)

        # 4. Internal non-loopback endpoint says "approved internal server", NEVER "on this computer"!
        int_run = replace(
            run,
            endpoint=Endpoint("http", "10.0.0.5", 11434, "10.0.0.5", 2, True, False, "http://10.0.0.5:11434"),
        )
        i_paths = exp_mod.export_local_ai(det_res, int_run, output_dir=tmp / "exp_internal", deterministic_engine=engine)
        i_doc = Document(i_paths["word_report"])
        i_txt = "\n".join(p.text for p in i_doc.paragraphs)
        self.assertIn("approved internal server", i_txt)
        self.assertNotIn("AI helper on this computer", i_txt)

    def test_unreviewed_ai_suggestions_kept_out_of_word_front_half(self):
        tmp, engine, det_res, run = self._make_sample_run(reviewed=False)
        paths = exp_mod.export_local_ai(det_res, run, output_dir=tmp / "exports_unrev", deterministic_engine=engine)
        doc = Document(paths["word_report"])
        full_txt = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Not Yet Reviewed", full_txt)

    def test_unsupported_manifest_version_rejected(self):
        _, _, _, run = self._make_sample_run(reviewed=True)
        bad_manifest = {"local_ai": {"schema_version": "99.0-unsupported"}}
        ok, errs = prov.verify_manifest_v2(bad_manifest, corpus=run.corpus)
        self.assertFalse(ok)
        self.assertTrue(any("schema_version" in e for e in errs))

    def test_c1_zero_kept_themes_holds_out_consensus_and_x6_snapshot_and_x8_tamper_checks(self):
        from dataclasses import replace
        from openpyxl.comments import Comment

        tmp, engine, det_res, run = self._make_sample_run(reviewed=True)

        # C1: All 3 themes removed (0 kept), shared view kept -> Front Half holds out shared view (ZERO Support: counts!)
        zero_theme_run = replace(
            run,
            topics_batch=replace(
                run.topics_batch,
                accepted=tuple(replace(a, review_state="unreviewed") for a in run.topics_batch.accepted),
            ),
            review_decisions={
                "ai_00001": {"decision": "rejected", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:00Z"},
                "ai_00002": {"decision": "rejected", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:01Z"},
                "ai_00003": {"decision": "rejected", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:02Z"},
                "cons_day_to_day_experience": {"decision": "accepted", "reviewer": "VC", "reviewed_at_utc": "2026-11-29T18:00:03Z"},
            },
        )
        c1_paths = exp_mod.export_local_ai(det_res, zero_theme_run, output_dir=tmp / "exp_c1", deterministic_engine=engine)
        c1_doc = Document(c1_paths["word_report"])
        c1_txt = "\n".join(p.text for p in c1_doc.paragraphs) + "\n" + "\n".join(
            c.text for t in c1_doc.tables for r in t.rows for c in r.cells
        )
        self.assertIn("Shared Views and Different Views — Held Out", c1_txt)
        self.assertNotIn("Support: 2", c1_txt)

        # X6: Snapshot hash MUST change when speaker, metadata, analysis_unit, or grouping changes!
        base_turns = [
            {"source_id": "a.txt", "unit_id": "a.txt", "turn_id": 1, "speaker": "P1", "text": "Bus ran late.", "evidence_type": "verbatim_quote", "metadata": {"region": "North"}},
        ]
        c_base = feat.build_grounded_corpus(base_turns, {"a.txt": "1" * 64}, analysis_unit="individual")
        c_spk = feat.build_grounded_corpus([{**base_turns[0], "speaker": "P2"}], {"a.txt": "1" * 64}, analysis_unit="individual")
        c_meta = feat.build_grounded_corpus([{**base_turns[0], "metadata": {"region": "South"}}], {"a.txt": "1" * 64}, analysis_unit="individual")
        c_grp_mode = feat.build_grounded_corpus(base_turns, {"a.txt": "1" * 64}, analysis_unit="group")
        s_base = prov.compute_snapshot_sha256(c_base, run.codebook, run.model, 1, 0.0, grouping=GroupingSpec(group_column="region"))
        self.assertNotEqual(s_base, prov.compute_snapshot_sha256(c_spk, run.codebook, run.model, 1, 0.0, grouping=GroupingSpec(group_column="region")))
        self.assertNotEqual(s_base, prov.compute_snapshot_sha256(c_meta, run.codebook, run.model, 1, 0.0, grouping=GroupingSpec(group_column="region")))
        self.assertNotEqual(s_base, prov.compute_snapshot_sha256(c_grp_mode, run.codebook, run.model, 1, 0.0, grouping=GroupingSpec(group_column="region")))
        self.assertNotEqual(s_base, prov.compute_snapshot_sha256(c_base, run.codebook, run.model, 1, 0.0, grouping=GroupingSpec(group_column="wave")))

        # X8: Complete manifest metadata + hardened verify_local_ai_exports tamper checks
        out_dir = tmp / "exp_x8"
        paths = exp_mod.export_local_ai(det_res, run, output_dir=out_dir, deterministic_engine=engine)
        wb_path, man_path = paths["workbook"], paths["manifest"]
        man_obj = json.loads(man_path.read_text(encoding="utf-8"))
        lai = man_obj["local_ai"]
        self.assertIn("engine_revision", lai)
        self.assertIn("grouping", lai)
        self.assertIn("generation", lai)
        self.assertIn("downstream_hashes", lai)
        self.assertIn("export_hashes", lai)
        self.assertEqual(len(lai["export_hashes"]["workbook_sha256"]), 64)
        self.assertEqual(len(lai["export_hashes"]["word_report_sha256"]), 64)

        # (a) Unsupported schema version rejected by verify_local_ai_exports
        bad_ver_man = out_dir / "man_bad_ver.json"
        m1 = json.loads(man_path.read_text(encoding="utf-8"))
        m1["local_ai"]["schema_version"] = "99.0"
        bad_ver_man.write_text(json.dumps(m1), encoding="utf-8")
        ok, errs = exp_mod.verify_local_ai_exports(wb_path, bad_ver_man)
        self.assertFalse(ok)
        self.assertTrue(any("schema_version" in e for e in errs), errs)

        # (b) Malformed model digest rejected by verify_local_ai_exports
        bad_dig_man = out_dir / "man_bad_dig.json"
        m2 = json.loads(man_path.read_text(encoding="utf-8"))
        m2["local_ai"]["model"]["digest"] = "not-a-valid-hex"
        bad_dig_man.write_text(json.dumps(m2), encoding="utf-8")
        ok, errs = exp_mod.verify_local_ai_exports(wb_path, bad_dig_man)
        self.assertFalse(ok)
        self.assertTrue(any("digest" in e for e in errs), errs)

        # (c) Removing a required AI sheet AND its hash entry MUST FAIL!
        wb_drop = out_dir / "wb_drop.xlsx"
        man_drop = out_dir / "man_drop.json"
        wb_d = openpyxl.load_workbook(wb_path)
        del wb_d["AI_Topics_Framing"]
        wb_d.save(wb_drop)
        m3 = json.loads(man_path.read_text(encoding="utf-8"))
        m3["local_ai"]["ai_sheet_hashes"].pop("AI_Topics_Framing", None)
        man_drop.write_text(json.dumps(m3), encoding="utf-8")
        ok, errs = exp_mod.verify_local_ai_exports(wb_drop, man_drop)
        self.assertFalse(ok)
        self.assertTrue(any("AI_Topics_Framing" in e for e in errs), errs)

        # (d) Adding an AI cell comment MUST FAIL!
        wb_cmt = out_dir / "wb_cmt.xlsx"
        wb_c = openpyxl.load_workbook(wb_path)
        wb_c["AI_Topics_Framing"]["A1"].comment = Comment("Injected comment", "attacker")
        wb_c.save(wb_cmt)
        ok, errs = exp_mod.verify_local_ai_exports(wb_cmt, man_path)
        self.assertFalse(ok)
        self.assertTrue(any("comment" in e.lower() for e in errs), errs)

        # (e) Adding an external hyperlink on an AI cell MUST FAIL!
        wb_lnk = out_dir / "wb_lnk.xlsx"
        wb_l = openpyxl.load_workbook(wb_path)
        wb_l["AI_Topics_Framing"]["A1"].hyperlink = "https://evil.example/exfil"
        wb_l.save(wb_lnk)
        ok, errs = exp_mod.verify_local_ai_exports(wb_lnk, man_path)
        self.assertFalse(ok)
        self.assertTrue(any("hyperlink" in e.lower() for e in errs), errs)


if __name__ == "__main__":
    unittest.main()

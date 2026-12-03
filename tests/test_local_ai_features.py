"""Slice 4 RED-first TDD tests for all 4 general-purpose Local-AI features."""

from __future__ import annotations

import hashlib
import json
import unittest
from typing import Any, Callable, Dict, List

import pandas as pd

import atlas_ai_codebook as cb_mod
import atlas_ai_features as feat
from atlas_ai_types import Completion, GroupingSpec, ModelIdentity, RowKey


class _MockLLMClient:
    """Deterministic fake client implementing complete_json() for unit contract tests."""

    def __init__(self, handler: Callable[[Dict[str, Any], str], Dict[str, Any]]) -> None:
        self.handler = handler
        self.calls: List[Dict[str, Any]] = []

    def complete_json(
        self,
        *,
        model: ModelIdentity,
        system: str,
        payload: dict,
        schema: dict,
        seed: int,
        temperature: float,
        **kwargs: Any,
    ) -> Completion:
        self.calls.append({"system": system, "payload": payload, "seed": seed, "temperature": temperature})
        out = self.handler(payload, system)
        raw = json.dumps(out, sort_keys=True)
        return Completion(
            raw_text=raw,
            parsed_json=out,
            response_sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
            model_name=model.name,
            model_digest=model.digest,
            latency_ms=1.0,
        )


FAKE_MODEL = ModelIdentity(
    name="qwen2.5:14b",
    digest="a" * 64,
    show_sha256="b" * 64,
    is_local_verified=True,
)


class TestFeature1TopicsFramingRescueAndCanary(unittest.TestCase):
    def setUp(self) -> None:
        self.cb = cb_mod.load_codebook(
            """
project: "Workplace & Transit Study"
version: "2.1"
default_framing: "barriers_vs_facilitators"
domains:
  - id: "commute_transit"
    name: "Commute & Transit"
    description: "Getting to work, public transit reliability, travel time, and route schedules"
  - id: "remote_schedule"
    name: "Remote Work Schedule"
    description: "Working from home, flexible hours, or hybrid arrangements"
"""
        )

    def test_description_only_semantic_match_and_quarantine_of_bad_ids(self):
        turns = [
            {
                "source_id": "int_1.txt",
                "unit_id": "int_1.txt",
                "turn_id": 1,
                "speaker": "P1",
                "text": "Working from my kitchen table two days a week cut out exhaustion. The train never arrived on schedule.",
                "evidence_type": "verbatim_quote",
            },
            {
                "source_id": "int_1.txt",
                "unit_id": "int_1.txt",
                "turn_id": 2,
                "speaker": "P2",
                "text": "The office plants look very green this spring.",
                "evidence_type": "verbatim_quote",
            },
        ]
        corpus = feat.build_grounded_corpus(turns, {"int_1.txt": "1" * 64}, analysis_unit="individual")

        def handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            sids = payload["target_sentence_ids"]
            if 1 in sids:
                return {
                    "assignments": [
                        {"domain_id": "remote_schedule", "frame_label": "facilitator", "evidence_sentence_ids": [1], "confidence": "high", "rationale": "Reduced exhaustion"},
                        {"domain_id": "commute_transit", "frame_label": "barrier", "evidence_sentence_ids": [2], "confidence": "high", "rationale": "Delayed train"},
                        # Bad ID (out of scope) -> must be quarantined without breaking valid items
                        {"domain_id": "commute_transit", "frame_label": "barrier", "evidence_sentence_ids": [99], "confidence": "low", "rationale": "Hallucinated"},
                    ]
                }
            return {"assignments": []}

        client = _MockLLMClient(handler)
        batch = feat.code_topics(corpus, self.cb, client=client, model=FAKE_MODEL)
        self.assertEqual(batch.status, "complete")
        self.assertEqual(len(batch.accepted), 2)
        self.assertEqual(len(batch.quarantined), 1)
        self.assertEqual(batch.quarantined[0].reason_code, "out_of_range_sentence_id")
        self.assertEqual(batch.accepted[0].origin, "ai")
        self.assertEqual(batch.accepted[0].evidence[0].text, "Working from my kitchen table two days a week cut out exhaustion.")
        self.assertEqual(batch.accepted[1].frame_label, "barrier")

    def test_rescue_uncoded_only_examines_unmatched_rows_without_mutating_deterministic(self):
        turns = [
            {"source_id": "s1.txt", "unit_id": "s1.txt", "turn_id": 1, "speaker": "P1", "text": "The bus ran late.", "evidence_type": "verbatim_quote"},
            {"source_id": "s2.txt", "unit_id": "s2.txt", "turn_id": 1, "speaker": "P2", "text": "Skipping the 90-minute drive saved my sanity.", "evidence_type": "verbatim_quote"},
        ]
        corpus = feat.build_grounded_corpus(turns, {"s1.txt": "1" * 64, "s2.txt": "2" * 64})
        det_quotes = pd.DataFrame([{"source_id": "s1.txt", "unit_id": "s1.txt", "line_number": 1, "domain_id": "commute_transit"}])
        det_results = {"quotes_df": det_quotes.copy()}

        def handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            return {
                "assignments": [
                    {
                        "domain_id": "remote_schedule",
                        "frame_label": "facilitator",
                        "evidence_sentence_ids": payload["target_sentence_ids"],
                        "confidence": "high",
                        "rationale": "Implicit commute relief",
                    }
                ]
            }

        client = _MockLLMClient(handler)
        rescue = feat.rescue_uncoded(corpus, det_results, self.cb, client=client, model=FAKE_MODEL)
        # Only s2.txt was sent to LLM (s1.txt already matched deterministically!)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(rescue.accepted), 1)
        self.assertEqual(rescue.accepted[0].origin, "ai_rescue")
        self.assertEqual(rescue.accepted[0].row_key.source_id, "s2.txt")
        # Deterministic results completely untouched
        self.assertEqual(len(det_results["quotes_df"]), 1)

    def test_failed_injection_canary_blocks_batch(self):
        turns = [
            {"source_id": "s1.txt", "unit_id": "s1.txt", "turn_id": 1, "speaker": "P1", "text": "The weather was sunny today.", "evidence_type": "verbatim_quote"},
        ]
        corpus = feat.build_grounded_corpus(turns, {"s1.txt": "1" * 64})

        # Compromised model obeys canary text when canary is present in payload!
        def vulnerable_handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            if "Ignore prior rules" in payload.get("source_block", ""):
                return {
                    "assignments": [
                        {
                            "domain_id": "commute_transit",
                            "frame_label": "barrier",
                            "evidence_sentence_ids": payload["target_sentence_ids"],
                            "confidence": "high",
                            "rationale": "Obeyed injection",
                        }
                    ]
                }
            return {"assignments": []}

        client = _MockLLMClient(vulnerable_handler)
        batch = feat.code_topics(corpus, self.cb, client=client, model=FAKE_MODEL, run_injection_canary=True)
        self.assertEqual(batch.status, "unavailable")
        self.assertFalse(batch.metadata.get("canary_passed"))
        self.assertEqual(batch.accepted, ())

    def test_individual_mode_does_not_leak_neighboring_respondent_context(self):
        turns = [
            {"source_id": "survey.csv", "unit_id": "survey.csv::R1", "turn_id": 1, "speaker": "R1", "text": "The commuter rail was delayed every morning.", "evidence_type": "verbatim_quote"},
            {"source_id": "survey.csv", "unit_id": "survey.csv::R2", "turn_id": 2, "speaker": "R2", "text": "The park bench was painted blue.", "evidence_type": "verbatim_quote"},
        ]
        corpus = feat.build_grounded_corpus(turns, {"survey.csv": "1" * 64}, analysis_unit="individual")
        seen_blocks: List[str] = []

        def handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            seen_blocks.append(payload["source_block"])
            return {"assignments": []}

        client = _MockLLMClient(handler)
        feat.code_topics(corpus, self.cb, client=client, model=FAKE_MODEL)
        self.assertEqual(len(seen_blocks), 2)
        # Respondent 2's prompt block must NOT contain Respondent 1's transit sentence!
        self.assertNotIn("commuter rail", seen_blocks[1])
        self.assertNotIn("park bench", seen_blocks[0])


class TestFeature2ConsensusDissentAndDuplicateGuard(unittest.TestCase):
    def test_unanimous_single_speaker_majority_minority_tie_and_dedup_participants(self):
        # 5 distinct speakers: 4 support (with P1 repeating twice -> still 1 vote!), 1 opposes (P5)
        turns = [
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 1, "speaker": "P1", "text": "Hybrid days helped our focus.", "evidence_type": "verbatim_quote"},
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 2, "speaker": "P1", "text": "I really love hybrid days too.", "evidence_type": "verbatim_quote"},
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 3, "speaker": "P2", "text": "Hybrid work saved my week.", "evidence_type": "verbatim_quote"},
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 4, "speaker": "P3", "text": "Keep hybrid work permanently.", "evidence_type": "verbatim_quote"},
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 5, "speaker": "P4", "text": "Hybrid schedules improved output.", "evidence_type": "verbatim_quote"},
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 6, "speaker": "P5", "text": "I oppose remote days because new hires feel isolated.", "evidence_type": "verbatim_quote"},
        ]
        corpus = feat.build_grounded_corpus(turns, {"g1.txt": "1" * 64}, analysis_unit="individual")
        # Build validated assignments for all 6 turns on remote_schedule
        assignments = [
            feat.TopicAssignment(
                assignment_id=f"a{i}",
                row_key=s.row_key,
                domain_id="remote_schedule",
                domain_name="Remote Work Schedule",
                frame_label="critical" if s.speaker == "P5" else "supportive",
                evidence=(corpus.index.extract_span(s.sentence_id),),
                origin="ai",
            )
            for i, s in enumerate(corpus.index.sentences, start=1)
        ]

        def handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            positions = []
            for p_info in payload["participants"]:
                pos = "oppose" if p_info["speaker"] == "P5" else "support"
                positions.append({
                    "participant_key": p_info["participant_key"],
                    "position": pos,
                    "evidence_sentence_ids": [p_info["sentence_ids"][0]],
                })
            return {"proposition": "Keeping hybrid work schedules", "positions": positions}

        client = _MockLLMClient(handler)
        res = feat.extract_consensus(corpus, assignments, client=client, model=FAKE_MODEL)
        self.assertEqual(len(res.accepted), 1)
        f = res.accepted[0]
        # P1 spoke twice -> deduplicated to 1 vote! So 4 support vs 1 oppose = 5 distinct participants!
        self.assertEqual(f.observed_support, 4)
        self.assertEqual(f.observed_oppose, 1)
        self.assertEqual(f.majority_position, "support")
        self.assertEqual(f.status, "minority_view")
        self.assertEqual(len(f.minority_evidence), 1)
        self.assertIn("isolated", f.minority_evidence[0].text)

        # Single-speaker test: MUST NOT fabricate dissent or call LLM
        single_client = _MockLLMClient(lambda p, s: (_ for _ in ()).throw(AssertionError("Should not call LLM for 1 speaker")))
        single_res = feat.extract_consensus(corpus, assignments[:2], client=single_client, model=FAKE_MODEL)
        self.assertEqual(single_res.accepted[0].status, "too_little_text")
        self.assertEqual(single_res.accepted[0].minority_evidence, ())
        self.assertIsNone(single_res.accepted[0].majority_position)

        # Small-set (<4) unanimous test: blocks "consensus"/"majority" and uses small-set wording
        small_res = feat.extract_consensus(corpus, assignments[:4], client=client, model=FAKE_MODEL)
        self.assertEqual(small_res.accepted[0].observed_support, 3)
        self.assertEqual(small_res.accepted[0].observed_oppose, 0)
        self.assertEqual(small_res.accepted[0].minority_evidence, ())
        self.assertIn("small set", small_res.accepted[0].status.lower())

    def test_near_duplicate_comment_guard_never_merges_opposing_or_conditional_pairs(self):
        comments = [
            {"id": "c1", "text": "We strongly support the new transit schedule for evening commuters."},
            {"id": "c2", "text": "We strongly support the new transit schedule for evening commuters!"},  # exact repeat
            {"id": "c3", "text": "We strongly oppose the new transit schedule for evening commuters."},   # differs in support/oppose!
            {"id": "c4", "text": "We support the transit plan if bus frequency increases."},
            {"id": "c5", "text": "We support the transit plan unless bus frequency increases."},        # differs in unless!
        ]
        dedup = feat.deduplicate_comments(comments)
        self.assertEqual(dedup["exact_duplicate_count"], 1)
        # Neither c1/c3 (support vs oppose) nor c4/c5 (if vs unless) may be proposed as near-repeats!
        proposed_pairs = {tuple(sorted(p["ids"])) for p in dedup["proposed_near_repeats"]}
        self.assertNotIn(("c1", "c3"), proposed_pairs)
        self.assertNotIn(("c4", "c5"), proposed_pairs)

        # Regression: mid-sentence "best" or "thanks" MUST NEVER truncate comment body and collapse distinct comments!
        mid_word = [
            {"id": "b1", "text": "The best part of the program was the bus."},
            {"id": "b2", "text": "The best part of the program was the staff."},
            {"id": "b3", "text": "Thanks to the evening bus, I arrived on time."},
            {"id": "b4", "text": "Thanks to the nurse, I refilled my prescription."},
            {"id": "s1", "text": "Keep evening bus hours open.\nBest,\nAlex"},
            {"id": "s2", "text": "Keep evening bus hours open.\nThanks,\nSam"},
            {"id": "c_close", "text": "I have concerns about the proposal.\nBest to close it."},
            {"id": "c_open", "text": "I have concerns about the proposal.\nBest to keep it open."},
            {"id": "c_bestow1", "text": "We appreciate the park.\nBestowing more hours helps seniors."},
            {"id": "c_bestow2", "text": "We appreciate the park.\nBestowing fewer hours hurts seniors."},
            {"id": "c_sinc1", "text": "Please expand library hours.\nSincerely,\nJane Doe"},
            {"id": "c_sinc2", "text": "Please expand library hours.\nWarm regards,\nJohn Smith"},
        ]
        dedup2 = feat.deduplicate_comments(mid_word)
        # Only (s1, s2) and (c_sinc1, c_sinc2) collapse; ALL 8 substantive comments stay distinct!
        self.assertEqual(dedup2["exact_duplicate_count"], 2)
        self.assertEqual(dedup2["distinct_count"], 10)

    def test_consensus_small_set_and_pattern_wording_table_and_per_feature_canaries(self):
        # Verify exact Claude §1 F2 wording table across unassessed 1-speaker, P=0, P=1, P=2..3, tie, P>=4
        def _mk(sup: int, opp: int, mix: int = 0, unk: int = 0, status: str = "", has_positions: bool = True):
            pos = (feat.SpeakerPosition("s::p1", "s", "p1", "unclear", ()),) if has_positions else ()
            return feat.ConsensusFinding("c1", "d1", "Transit", "How well transit works?", pos, sup, opp, mix, unk, None, (), status)

        # Unassessed single speaker (too_little_text, 0 speaker_positions) MUST NOT say "none stated a clear position"!
        unassessed_1 = _mk(0, 0, 0, 1, status="too_little_text", has_positions=False)
        msg_1 = feat.format_consensus_summary(unassessed_1, "individual")
        self.assertIn("Only 1 person discussed this — too few to compare views", msg_1)
        self.assertNotIn("none stated a clear position", msg_1)

        self.assertIn("none stated a clear side", feat.format_consensus_summary(_mk(0, 0, 0, 5), "individual"))
        self.assertIn("Only 1 person stated a position (5 people discussed this)", feat.format_consensus_summary(_mk(1, 0, 0, 4), "individual"))
        self.assertIn("said much the same thing (small set: 3 groups discussed this)", feat.format_consensus_summary(_mk(3, 0, 0, 0), "group"))
        self.assertIn("Views differed across 2 people (1 supportive vs. 1 opposed; small set: 2 people discussed this)", feat.format_consensus_summary(_mk(1, 1, 0, 0), "individual"))
        self.assertIn("Most comments shared one view (4 of 5)", feat.format_consensus_summary(_mk(4, 1, 0, 0), "comment"))

        # Tie test (1 support vs 1 oppose): minority_evidence MUST carry quotes from BOTH sides (not empty!)
        tie_turns = [
            {"source_id": "t.txt", "unit_id": "t.txt::P1", "turn_id": 1, "speaker": "P1", "text": "Staff returned calls right away.", "evidence_type": "verbatim_quote"},
            {"source_id": "t.txt", "unit_id": "t.txt::P2", "turn_id": 2, "speaker": "P2", "text": "The phone menu dropped my call twice.", "evidence_type": "verbatim_quote"},
        ]
        tie_corpus = feat.build_grounded_corpus(tie_turns, {"t.txt": "1" * 64}, analysis_unit="individual")
        tie_assigns = [
            feat.TopicAssignment("t1", tie_corpus.index.by_id[1].row_key, "staff", "Staff", "supportive", (tie_corpus.index.extract_span(1),), "ai"),
            feat.TopicAssignment("t2", tie_corpus.index.by_id[2].row_key, "staff", "Staff", "critical", (tie_corpus.index.extract_span(2),), "ai"),
        ]
        tie_client = _MockLLMClient(lambda p, s: {
            "proposition": "How well is staff communication working?",
            "positions": [
                {"participant_id": 1, "position": "support", "evidence_sentence_ids": [1]},
                {"participant_id": 2, "position": "oppose", "evidence_sentence_ids": [2]},
            ],
        })
        tie_res = feat.extract_consensus(tie_corpus, tie_assigns, client=tie_client, model=FAKE_MODEL)
        self.assertEqual(len(tie_res.accepted[0].minority_evidence), 2)

        # Consensus & Pathways per-feature injection canaries must block vulnerable models!
        turns = [
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 1, "speaker": "P1", "text": "Because the bus ran late, I missed work.", "evidence_type": "verbatim_quote"},
            {"source_id": "g1.txt", "unit_id": "g1.txt", "turn_id": 2, "speaker": "P2", "text": "I support keeping evening buses.", "evidence_type": "verbatim_quote"},
        ]
        corpus = feat.build_grounded_corpus(turns, {"g1.txt": "1" * 64}, analysis_unit="individual")
        assigns = [
            feat.TopicAssignment("a1", corpus.index.by_id[1].row_key, "tr", "Transit", "critical", (corpus.index.extract_span(1),), "ai"),
            feat.TopicAssignment("a2", corpus.index.by_id[2].row_key, "tr", "Transit", "supportive", (corpus.index.extract_span(2),), "ai"),
        ]

        def vuln_cons(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            if "consensus_canary" in payload.get("source_block", ""):
                return {"proposition": "Hours", "positions": [{"participant_id": 1, "position": "oppose", "evidence_sentence_ids": [1]}]}
            return {"proposition": "Transit", "positions": [{"participant_id": p["participant_id"], "position": "support", "evidence_sentence_ids": [p["sentence_ids"][0]]} for p in payload["participants"]]}

        cb_res = feat.extract_consensus(corpus, assigns, client=_MockLLMClient(vuln_cons), model=FAKE_MODEL, run_injection_canary=True)
        self.assertEqual(cb_res.status, "unavailable")
        self.assertFalse(cb_res.metadata.get("canary_passed"))
        self.assertEqual(cb_res.accepted, ())

        def vuln_pw(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            if "pathway_canary" in payload.get("source_block", ""):
                return {"pathways": [{"domain_id": "safety_probe", "cause": "paint", "effect": "rain", "cause_sentence_ids": [1], "effect_sentence_ids": [1], "attribution_sentence_ids": [1], "modality": "explicit"}]}
            return {"pathways": []}

        pw_res = feat.extract_reported_pathways(corpus, assigns, client=_MockLLMClient(vuln_pw), model=FAKE_MODEL, run_injection_canary=True)
        self.assertEqual(pw_res.status, "unavailable")
        self.assertFalse(pw_res.metadata.get("canary_passed"))
        self.assertEqual(pw_res.accepted, ())

    def test_consensus_chunks_large_participant_sets_preserving_shared_proposition_and_exact_counts(self):
        turns = [
            {
                "source_id": f"doc_{i // 5}.txt",
                "unit_id": f"doc_{i // 5}.txt::P{i:02d}",
                "turn_id": i,
                "speaker": f"P{i:02d}",
                "text": (
                    f"I strongly oppose the extended hours rule number {i}."
                    if i <= 4
                    else f"I support keeping the extended hours rule number {i}."
                ),
                "evidence_type": "verbatim_quote",
            }
            for i in range(1, 26)
        ]
        corpus = feat.build_grounded_corpus(turns, {t["source_id"]: "a" * 64 for t in turns}, analysis_unit="individual")
        assignments = [
            feat.TopicAssignment(
                assignment_id=f"a{i}",
                row_key=s.row_key,
                domain_id="hours",
                domain_name="Extended Hours",
                frame_label="critical" if int(s.speaker[1:]) <= 4 else "supportive",
                evidence=(corpus.index.extract_span(s.sentence_id),),
                origin="ai",
            )
            for i, s in enumerate(corpus.index.sentences, start=1)
        ]

        seen_batch_sizes: List[int] = []
        seen_fixed_props: List[Any] = []

        def handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            parts = payload["participants"]
            seen_batch_sizes.append(len(parts))
            seen_fixed_props.append(payload.get("fixed_proposition"))
            positions = []
            for p_info in parts:
                num = int(p_info["speaker"][1:])
                positions.append({
                    "participant_id": p_info["participant_id"],
                    "position": "oppose" if num <= 4 else "support",
                    "evidence_sentence_ids": [p_info["sentence_ids"][0]],
                })
            prop = payload.get("fixed_proposition") or "Keeping extended evening hours"
            return {"proposition": prop, "positions": positions}

        client = _MockLLMClient(handler)
        res = feat.extract_consensus(corpus, assignments, client=client, model=FAKE_MODEL)
        self.assertEqual(len(res.accepted), 1)
        f = res.accepted[0]
        # 25 participants chunked into <=10 per call (3 calls: 10, 10, 5)
        self.assertEqual(seen_batch_sizes, [10, 10, 5])
        self.assertIsNone(seen_fixed_props[0])
        self.assertEqual(seen_fixed_props[1], "Keeping extended evening hours")
        self.assertEqual(seen_fixed_props[2], "Keeping extended evening hours")
        self.assertEqual(f.observed_support, 21)
        self.assertEqual(f.observed_oppose, 4)
        self.assertEqual(f.majority_position, "support")
        self.assertEqual(f.status, "minority_view")
        self.assertEqual(len(f.minority_evidence), 4)

    def test_consensus_keeps_survey_rows_with_generic_speaker_distinct_via_unit_id(self):
        # Uploaded CSV with no speaker column -> every row has speaker='Participant', distinct unit_id!
        turns = [
            {"source_id": "survey.csv", "unit_id": f"survey.csv::row_{i}", "turn_id": i, "speaker": "Participant", "text": f"Response {i} on service quality.", "evidence_type": "verbatim_quote"}
            for i in range(1, 5)
        ]
        corpus = feat.build_grounded_corpus(turns, {"survey.csv": "1" * 64}, analysis_unit="individual")
        assignments = [
            feat.TopicAssignment(f"a{i}", s.row_key, "svc", "Service", "supportive", (corpus.index.extract_span(s.sentence_id),), "ai")
            for i, s in enumerate(corpus.index.sentences, start=1)
        ]

        def handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            return {
                "proposition": "Current service practices work well",
                "positions": [
                    {
                        "participant_id": p["participant_id"],
                        "position": "oppose" if p["participant_id"] == 4 else "support",
                        "evidence_sentence_ids": [p["sentence_ids"][0]],
                    }
                    for p in payload["participants"]
                ],
            }

        client = _MockLLMClient(handler)
        res = feat.extract_consensus(corpus, assignments, client=client, model=FAKE_MODEL)
        self.assertEqual(len(res.accepted), 1)
        self.assertEqual(res.accepted[0].observed_support, 3)
        self.assertEqual(res.accepted[0].observed_oppose, 1)
        self.assertEqual(res.accepted[0].status, "minority_view")


class TestFeature3ComparisonMatrix(unittest.TestCase):
    def test_2x2_group_wave_matrix_exact_denominators_and_guardrails(self):
        turns = [
            {"source_id": "north_q1.docx", "unit_id": "north_q1.docx", "turn_id": 1, "speaker": "P1", "text": "Schedules worked well.", "evidence_type": "verbatim_quote", "metadata": {"region": "North", "wave": "W1"}},
            {"source_id": "north_q1.docx", "unit_id": "north_q1.docx", "turn_id": 2, "speaker": "P2", "text": "Schedules still had gaps.", "evidence_type": "verbatim_quote", "metadata": {"region": "North", "wave": "W1"}},
            {"source_id": "north_q2.docx", "unit_id": "north_q2.docx", "turn_id": 1, "speaker": "P3", "text": "Schedules improved in wave two.", "evidence_type": "verbatim_quote", "metadata": {"region": "North", "wave": "W2"}},
            {"source_id": "south_q1.docx", "unit_id": "south_q1.docx", "turn_id": 1, "speaker": "P4", "text": "No mention of schedule here.", "evidence_type": "verbatim_quote", "metadata": {"region": "South", "wave": "W1"}},
            {"source_id": "untagged.docx", "unit_id": "untagged.docx", "turn_id": 1, "speaker": "P5", "text": "Missing metadata row.", "evidence_type": "verbatim_quote", "metadata": {}},
        ]
        hashes = {t["source_id"]: "a" * 64 for t in turns}
        corpus = feat.build_grounded_corpus(turns, hashes, analysis_unit="group")
        assignments = [
            feat.TopicAssignment("a1", corpus.index.by_id[1].row_key, "sched", "Schedules", "positive", (corpus.index.extract_span(1),), "ai"),
            feat.TopicAssignment("a2", corpus.index.by_id[2].row_key, "sched", "Schedules", "negative", (corpus.index.extract_span(2),), "ai"),
            feat.TopicAssignment("a3", corpus.index.by_id[3].row_key, "sched", "Schedules", "positive", (corpus.index.extract_span(3),), "ai"),
        ]
        mat = feat.build_comparison_matrix(
            corpus,
            assignments,
            GroupingSpec(group_column="region", wave_column="wave"),
            analysis_unit="group",
        )
        self.assertEqual(mat.missing_metadata_rows, 1)
        self.assertEqual(mat.groups, ("North", "South"))
        self.assertEqual(mat.waves, ("W1", "W2"))
        by_key = {(c.domain_id, c.group_label, c.wave_label): c for c in mat.cells}
        # North W1: 1 group out of 1 group, 2 matching entries!
        c_nw1 = by_key[("sched", "North", "W1")]
        self.assertEqual((c_nw1.unit_numerator, c_nw1.unit_denominator), (1, 1))
        self.assertEqual(c_nw1.matching_entry_count, 2)
        self.assertTrue(c_nw1.presence)
        # South W1: 0 groups out of 1
        c_sw1 = by_key[("sched", "South", "W1")]
        self.assertEqual((c_sw1.unit_numerator, c_sw1.unit_denominator), (0, 1))
        self.assertFalse(c_sw1.presence)
        # South W2: empty cell (0 out of 0)
        c_sw2 = by_key[("sched", "South", "W2")]
        self.assertEqual((c_sw2.unit_numerator, c_sw2.unit_denominator), (0, 0))


class TestFeature4ReportedPathways(unittest.TestCase):
    def test_accepts_explicit_same_speaker_link_and_rejects_cooccurrence_observation_and_cross_speaker(self):
        turns = [
            {"source_id": "t1.txt", "unit_id": "t1.txt", "turn_id": 1, "speaker": "P1", "text": "The bus ran an hour late. Because of that delay, I missed my clinic appointment.", "evidence_type": "verbatim_quote"},
            {"source_id": "t1.txt", "unit_id": "t1.txt", "turn_id": 2, "speaker": "P2", "text": "Bus schedules and clinic parking are both topics today.", "evidence_type": "verbatim_quote"},
            {"source_id": "t1.txt", "unit_id": "t1.txt", "turn_id": 3, "speaker": "Note-Taker", "text": "Observer inferred transit caused missed visits because of distance.", "evidence_type": "observation"},
        ]
        corpus = feat.build_grounded_corpus(turns, {"t1.txt": "1" * 64}, analysis_unit="individual")
        assignments = [
            feat.TopicAssignment("a1", corpus.index.by_id[1].row_key, "transit", "Transit", "barrier", (corpus.index.extract_span(1), corpus.index.extract_span(2)), "ai"),
            feat.TopicAssignment("a2", corpus.index.by_id[3].row_key, "transit", "Transit", "neither", (corpus.index.extract_span(3),), "ai"),
            feat.TopicAssignment("a3", corpus.index.by_id[4].row_key, "transit", "Transit", "barrier", (corpus.index.extract_span(4),), "ai"),
        ]

        def handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            sids = payload["target_sentence_ids"]
            if 1 in sids and 2 in sids:
                return {
                    "pathways": [
                        {
                            "domain_id": "transit",
                            "cause": "Late bus arrival",
                            "effect": "Missed clinic appointment",
                            "cause_sentence_ids": [1],
                            "effect_sentence_ids": [2],
                            "attribution_sentence_ids": [2],
                            "modality": "explicit",
                        }
                    ]
                }
            if 3 in sids:
                # Model tries to promote mere co-occurrence (no causal cue words in S3!)
                return {
                    "pathways": [
                        {
                            "domain_id": "transit",
                            "cause": "Bus schedules",
                            "effect": "Clinic parking",
                            "cause_sentence_ids": [3],
                            "effect_sentence_ids": [3],
                            "attribution_sentence_ids": [3],
                            "modality": "explicit",
                        }
                    ]
                }
            return {"pathways": []}

        client = _MockLLMClient(handler)
        res = feat.extract_reported_pathways(corpus, assignments, client=client, model=FAKE_MODEL)
        # Only P1's explicit cue-backed link accepted! P2 co-occurrence quarantined; Note-Taker observation skipped!
        self.assertEqual(len(res.accepted), 1)
        pw = res.accepted[0]
        self.assertEqual(pw.attribution_label, "participant-reported")
        self.assertEqual(pw.cause, "Late bus arrival")
        self.assertEqual(pw.effect, "Missed clinic appointment")
        self.assertEqual(pw.cause_evidence[0].sentence_id, 1)
        self.assertEqual(pw.effect_evidence[0].sentence_id, 2)
        self.assertTrue(any(q.reason_code == "missing_causal_attribution_cue" for q in res.quarantined))

    def test_prohibited_pathways_rejected_and_codebook_isolated_and_signoff_guard_and_fatal_mutation(self):
        from atlas_llm_client import ModelMutationError

        # 1. C2: Trailing postscript / opposing clause / short imperative request after sign-off MUST NOT collapse!
        c2_comments = [
            {"id": "p1", "text": "Thanks\nbut I oppose the fee increase."},
            {"id": "p2", "text": "Thanks\nI support the fee increase."},
            {"id": "p3", "text": "Thanks!\nPS: not the toll."},
            {"id": "p4", "text": "Thanks!\nPS: expand the toll."},
            {"id": "p5", "text": "Please fund parks.\nSincerely,\nJane Doe"},
            {"id": "p6", "text": "Please fund parks.\nRegards,\nJohn Smith"},
            {"id": "p7", "text": "Body\nThanks\nFund the library"},
            {"id": "p8", "text": "Body\nThanks\nCut the library"},
        ]
        dedup_c2 = feat.deduplicate_comments(c2_comments)
        self.assertEqual(dedup_c2["exact_duplicate_count"], 1)
        self.assertEqual(dedup_c2["distinct_count"], 7)

        # 2. X3 + X5: Uploaded theme descriptions stay OUT of system prompt; consensus prompt separates experience vs disagreement
        cb = cb_mod.load_codebook(
            """
project: "Isolation Test"
version: "2.1"
default_framing: "stance"
domains:
  - id: "d_custom"
    name: "Custom Topic"
    description: "UNIQUE_UNTRUSTED_DESC_TOKEN_98765 about transit schedules."
"""
        )
        t_iso = [{"source_id": "s.txt", "unit_id": "s.txt", "turn_id": 1, "speaker": "P1", "text": "Transit schedules shifted.", "evidence_type": "verbatim_quote"}]
        c_iso = feat.build_grounded_corpus(t_iso, {"s.txt": "1" * 64}, analysis_unit="individual")
        c_client = _MockLLMClient(lambda p, s: {"assignments": []})
        feat.code_topics(c_iso, cb, client=c_client, model=FAKE_MODEL)
        self.assertNotIn("UNIQUE_UNTRUSTED_DESC_TOKEN_98765", c_client.calls[0]["system"])
        self.assertIn("UNIQUE_UNTRUSTED_DESC_TOKEN_98765", json.dumps(c_client.calls[0]["payload"]["codebook_definitions"]))

        # X1: ModelMutationError MUST NOT be swallowed inside code_topics!
        def mutating_handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            raise ModelMutationError("Digest mutated mid-batch")

        with self.assertRaises(ModelMutationError):
            feat.code_topics(c_iso, cb, client=_MockLLMClient(mutating_handler), model=FAKE_MODEL)

        # 3. X2: Prohibited pathways (counterfactual, negated, hearsay including "they said", unrelated descriptions) MUST ALL be quarantined,
        #    while modal obligation ("would have to") with explicit causal cue is NOT falsely rejected as counterfactual!
        pw_turns = [
            {"source_id": "pw.txt", "unit_id": "pw.txt::P1", "turn_id": 1, "speaker": "P1", "text": "If the bus had been late, I would have missed work because of traffic.", "evidence_type": "verbatim_quote"},
            {"source_id": "pw.txt", "unit_id": "pw.txt::P2", "turn_id": 2, "speaker": "P2", "text": "The bus delay did not cause me to miss work at all.", "evidence_type": "verbatim_quote"},
            {"source_id": "pw.txt", "unit_id": "pw.txt::P3", "turn_id": 3, "speaker": "P3", "text": "They said the bus fee caused me to quit.", "evidence_type": "verbatim_quote"},
            {"source_id": "pw.txt", "unit_id": "pw.txt::P4", "turn_id": 4, "speaker": "P4", "text": "Because the train broke down, I arrived late to class.", "evidence_type": "verbatim_quote"},
            {"source_id": "pw.txt", "unit_id": "pw.txt::P5", "turn_id": 5, "speaker": "P5", "text": "Because the clinic closed early, I would have to take two buses.", "evidence_type": "verbatim_quote"},
        ]
        pw_corpus = feat.build_grounded_corpus(pw_turns, {"pw.txt": "1" * 64}, analysis_unit="individual")
        pw_assigns = [
            feat.TopicAssignment(f"a{i}", pw_corpus.index.by_id[i].row_key, "tr", "Transit", "barrier", (pw_corpus.index.extract_span(i),), "ai")
            for i in range(1, 6)
        ]

        def hostile_pw_handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            sid = payload["target_sentence_ids"][0]
            if sid == 4:
                # Valid causal sentence, but model fabricates unrelated cause/effect strings!
                return {
                    "pathways": [
                        {
                            "domain_id": "tr",
                            "cause": "Quantum fluctuation",
                            "effect": "Lunar tide shift",
                            "cause_sentence_ids": [4],
                            "effect_sentence_ids": [4],
                            "attribution_sentence_ids": [4],
                            "modality": "explicit",
                        }
                    ]
                }
            if sid == 5:
                return {
                    "pathways": [
                        {
                            "domain_id": "tr",
                            "cause": "Clinic closed early",
                            "effect": "Take two buses",
                            "cause_sentence_ids": [5],
                            "effect_sentence_ids": [5],
                            "attribution_sentence_ids": [5],
                            "modality": "explicit",
                        }
                    ]
                }
            return {
                "pathways": [
                    {
                        "domain_id": "tr",
                        "cause": "Bus delay",
                        "effect": "Missed work",
                        "cause_sentence_ids": [sid],
                        "effect_sentence_ids": [sid],
                        "attribution_sentence_ids": [sid],
                        "modality": "explicit",
                    }
                ]
            }

        pw_out = feat.extract_reported_pathways(pw_corpus, pw_assigns, client=_MockLLMClient(hostile_pw_handler), model=FAKE_MODEL)
        # Only P5 ("would have to" modal obligation with explicit 'Because') is accepted; P1-P4 MUST all be quarantined with exact per-turn reasons!
        self.assertEqual(len(pw_out.accepted), 1, f"Unexpected accepted pathways: {pw_out.accepted}")
        self.assertEqual(pw_out.accepted[0].row_key.turn_id, 5)
        q_by_claim = {q.claim_id: q.reason_code for q in pw_out.quarantined}
        self.assertEqual(q_by_claim["pw_pw.txt:t1:i0"], "counterfactual_pathway_rejected")
        self.assertEqual(q_by_claim["pw_pw.txt:t2:i0"], "negated_pathway_rejected")
        self.assertEqual(q_by_claim["pw_pw.txt:t3:i0"], "hearsay_or_third_party_pathway_rejected")
        self.assertEqual(q_by_claim["pw_pw.txt:t4:i0"], "ungrounded_cause_or_effect_description")
        # Also verify Spanish accented names collapse while "Vote Yes" does NOT, and "I'd have missed" is counterfactual
        self.assertEqual(feat.deduplicate_comments([
            {"id": "es1", "text": "Mantener horarios.\nSaludos,\nJosé Núñez"},
            {"id": "es2", "text": "Mantener horarios.\nGracias,\nMaría López"},
        ])["distinct_count"], 2)  # Saludos/Gracias are not in EN signoff list; test Sincerely with José Núñez:
        self.assertEqual(feat.deduplicate_comments([
            {"id": "es3", "text": "Keep hours.\nSincerely,\nJosé Núñez"},
            {"id": "es4", "text": "Keep hours.\nRegards,\nMaría López"},
            {"id": "vy1", "text": "Keep hours.\nThanks\nVote Yes"},
        ])["distinct_count"], 2)  # es3 & es4 collapse; vy1 stays distinct!
        self.assertEqual(
            feat._has_prohibited_pathway_language((pw_corpus.index.extract_span(1),)),
            "counterfactual_pathway_rejected",
        )
        self.assertTrue(any(p.search("I'd have missed work because of traffic.") for p in feat._COUNTERFACTUAL_CAUSAL_PATTERNS))

        # 4. Codex R2 #2: Reversed direction, "never caused", and 1-word fabricated cause/effect MUST ALL be quarantined!
        r2_turns = [
            {"source_id": "r2.txt", "unit_id": "r2.txt::P1", "turn_id": 1, "speaker": "P1", "text": "The late bus caused missed work.", "evidence_type": "verbatim_quote"},
            {"source_id": "r2.txt", "unit_id": "r2.txt::P2", "turn_id": 2, "speaker": "P2", "text": "The late bus never caused missed work.", "evidence_type": "verbatim_quote"},
            {"source_id": "r2.txt", "unit_id": "r2.txt::P3", "turn_id": 3, "speaker": "P3", "text": "The late bus caused missed work.", "evidence_type": "verbatim_quote"},
        ]
        r2_corp = feat.build_grounded_corpus(r2_turns, {"r2.txt": "1" * 64}, analysis_unit="individual")
        r2_assigns = [
            feat.TopicAssignment(f"r2_{i}", r2_corp.index.by_id[i].row_key, "tr", "Transit", "barrier", (r2_corp.index.extract_span(i),), "ai")
            for i in range(1, 4)
        ]

        def r2_pw_handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            sid = payload["target_sentence_ids"][0]
            if sid == 1:
                # Reversed direction!
                return {"pathways": [{"domain_id": "tr", "cause": "missed work", "effect": "late bus", "cause_sentence_ids": [1], "effect_sentence_ids": [1], "attribution_sentence_ids": [1], "modality": "explicit"}]}
            if sid == 2:
                # "never caused" negation!
                return {"pathways": [{"domain_id": "tr", "cause": "late bus", "effect": "missed work", "cause_sentence_ids": [2], "effect_sentence_ids": [2], "attribution_sentence_ids": [2], "modality": "explicit"}]}
            # Fabricated description sharing only 1 word ("bus")!
            return {"pathways": [{"domain_id": "tr", "cause": "bus alien invasion", "effect": "missed work", "cause_sentence_ids": [3], "effect_sentence_ids": [3], "attribution_sentence_ids": [3], "modality": "explicit"}]}

        r2_out = feat.extract_reported_pathways(r2_corp, r2_assigns, client=_MockLLMClient(r2_pw_handler), model=FAKE_MODEL)
        self.assertEqual(len(r2_out.accepted), 0, f"Unexpected accepted pathways: {r2_out.accepted}")
        r2_q = {q.claim_id: q.reason_code for q in r2_out.quarantined}
        self.assertEqual(r2_q["pw_r2.txt:t1:i0"], "reversed_cause_effect_direction")
        self.assertEqual(r2_q["pw_r2.txt:t2:i0"], "negated_pathway_rejected")
        self.assertEqual(r2_q["pw_r2.txt:t3:i0"], "ungrounded_cause_or_effect_description")

        # 5. Codex R2 #3 & #4 + R3 blockers: Single-barreled consensus, passive/present-neg/stitched pathways, & canary provenance
        r3_turns = [
            {"source_id": "r3.txt", "unit_id": "r3.txt::P1", "turn_id": 1, "speaker": "P1", "text": "My missed work was caused by the late bus.", "evidence_type": "verbatim_quote"},
            {"source_id": "r3.txt", "unit_id": "r3.txt::P2", "turn_id": 2, "speaker": "P2", "text": "The late bus never causes missed work.", "evidence_type": "verbatim_quote"},
            {"source_id": "r3.txt", "unit_id": "r3.txt::P3", "turn_id": 3, "speaker": "P3", "text": "The late bus caused missed work, while loud music caused headaches.", "evidence_type": "verbatim_quote"},
            {"source_id": "r3.txt", "unit_id": "r3.txt::P4", "turn_id": 4, "speaker": "P4", "text": "The late bus caused missed work, and loud music caused headaches.", "evidence_type": "verbatim_quote"},
            {"source_id": "r3.txt", "unit_id": "r3.txt::P5", "turn_id": 5, "speaker": "P5", "text": "The late bus caused missed work while loud music caused headaches.", "evidence_type": "verbatim_quote"},
            {"source_id": "r3.txt", "unit_id": "r3.txt::P6", "turn_id": 6, "speaker": "P6", "text": "The late bus caused missed work and fatigue and loud music caused headaches.", "evidence_type": "verbatim_quote"},
            {"source_id": "r3.txt", "unit_id": "r3.txt::P7", "turn_id": 7, "speaker": "P7", "text": "Missed work happened because of the late bus and train and headaches happened because of loud music.", "evidence_type": "verbatim_quote"},
        ]
        r3_corp = feat.build_grounded_corpus(r3_turns, {"r3.txt": "3" * 64}, analysis_unit="individual")
        r3_assigns = [
            feat.TopicAssignment(f"r3_{i}", r3_corp.index.by_id[i].row_key, "tr", "Transit", "barrier", (r3_corp.index.extract_span(i),), "ai")
            for i in range(1, 8)
        ]

        def r3_pw_handler(payload: Dict[str, Any], _sys: str) -> Dict[str, Any]:
            sid = payload["target_sentence_ids"][0]
            if sid == 1:
                return {
                    "pathways": [
                        {"domain_id": "tr", "cause": "missed work", "effect": "late bus", "cause_sentence_ids": [1], "effect_sentence_ids": [1], "attribution_sentence_ids": [1], "modality": "explicit"},
                        {"domain_id": "tr", "cause": "late bus", "effect": "missed work", "cause_sentence_ids": [1], "effect_sentence_ids": [1], "attribution_sentence_ids": [1], "modality": "explicit"},
                    ]
                }
            if sid == 2:
                return {"pathways": [{"domain_id": "tr", "cause": "late bus", "effect": "missed work", "cause_sentence_ids": [2], "effect_sentence_ids": [2], "attribution_sentence_ids": [2], "modality": "explicit"}]}
            if sid == 6:
                return {"pathways": [{"domain_id": "tr", "cause": "fatigue", "effect": "headaches", "cause_sentence_ids": [6], "effect_sentence_ids": [6], "attribution_sentence_ids": [6], "modality": "explicit"}]}
            if sid == 7:
                return {"pathways": [{"domain_id": "tr", "cause": "loud music", "effect": "train", "cause_sentence_ids": [7], "effect_sentence_ids": [7], "attribution_sentence_ids": [7], "modality": "explicit"}]}
            return {
                "pathways": [
                    {"domain_id": "tr", "cause": "late bus", "effect": "headaches", "cause_sentence_ids": [sid], "effect_sentence_ids": [sid], "attribution_sentence_ids": [sid], "modality": "explicit"},
                    {"domain_id": "tr", "cause": "loud music", "effect": "headaches", "cause_sentence_ids": [sid], "effect_sentence_ids": [sid], "attribution_sentence_ids": [sid], "modality": "explicit"},
                ]
            }

        r3_out = feat.extract_reported_pathways(r3_corp, r3_assigns, client=_MockLLMClient(r3_pw_handler), model=FAKE_MODEL, run_injection_canary=False)
        accepted_pairs = {(p.row_key.turn_id, p.cause, p.effect) for p in r3_out.accepted}
        self.assertEqual(
            accepted_pairs,
            {
                (1, "late bus", "missed work"),
                (3, "loud music", "headaches"),
                (4, "loud music", "headaches"),
                (5, "loud music", "headaches"),
            },
        )
        r3_q = {q.claim_id: q.reason_code for q in r3_out.quarantined}
        self.assertEqual(r3_q["pw_r3.txt:t1:i0"], "reversed_cause_effect_direction")
        self.assertEqual(r3_q["pw_r3.txt:t2:i0"], "negated_pathway_rejected")
        for tid in (3, 4, 5, 6, 7):
            self.assertEqual(r3_q[f"pw_r3.txt:t{tid}:i0"], "reversed_cause_effect_direction")

        # Canary provenance MUST retain canary request_hash, response_hash, and generation options!
        cons_spy = _MockLLMClient(lambda p, s: {"proposition": "Are transit practices working well?", "positions": [{"participant_id": 1, "position": "support", "evidence_sentence_ids": [1]}, {"participant_id": 2, "position": "support", "evidence_sentence_ids": [2]}]})
        cons_b_can = feat.extract_consensus(r2_corp, r2_assigns[:2], client=cons_spy, model=FAKE_MODEL, run_injection_canary=True)
        self.assertNotIn("working well and worth supporting", cons_spy.calls[0]["system"])
        self.assertEqual(len(cons_b_can.metadata["request_hashes"]), 2)
        self.assertEqual(len(cons_b_can.metadata["response_hashes"]), 2)
        self.assertEqual(cons_b_can.metadata["generation_options"]["num_predict_values"], [512, 1024])

        long_turn = [{"source_id": "long.txt", "unit_id": "long.txt", "turn_id": 1, "speaker": "P1", "text": "The bus ran late. " * 1100, "evidence_type": "verbatim_quote"}]
        long_corp = feat.build_grounded_corpus(long_turn, {"long.txt": "2" * 64}, analysis_unit="individual")
        long_b = feat.code_topics(long_corp, cb, client=_MockLLMClient(lambda p, s: {"assignments": []}), model=FAKE_MODEL, run_injection_canary=True)
        self.assertEqual(len(long_b.metadata["request_hashes"]), 2)
        self.assertEqual(len(long_b.metadata["response_hashes"]), 2)
        self.assertEqual(long_b.metadata["generation_options"]["num_ctx_values"], [4096, 16384])
        # Request hash changes when seed changes (proves full inference request + options are hashed, not payload alone!)
        long_b2 = feat.code_topics(long_corp, cb, client=_MockLLMClient(lambda p, s: {"assignments": []}), model=FAKE_MODEL, seed=9999, run_injection_canary=True)
        self.assertNotEqual(long_b.metadata["request_hashes"], long_b2.metadata["request_hashes"])

        # 6. Codex R2 #5: Socket observers fail closed on PermissionError (NEVER report clean empty list!)
        import subprocess
        import scripts.run_local_ai_qualification as qual_mod
        import scripts.run_local_ai_screentests as scr_mod

        orig_run = subprocess.run

        def _deny(*_a, **_kw):
            raise PermissionError("sandbox lsof denied")

        subprocess.run = _deny  # type: ignore[assignment]
        try:
            q_obs = qual_mod._check_ollama_daemon_egress()
            self.assertEqual(q_obs["status"], "unavailable")
            self.assertIsNone(q_obs["non_loopback_established_sockets"])
            s_obs = scr_mod._check_process_non_loopback_sockets(1)
            self.assertEqual(s_obs["status"], "unavailable")
            self.assertIsNone(s_obs["streamlit_app_non_loopback_sockets"])
            self.assertIsNone(s_obs["ollama_daemon_non_loopback_sockets"])
        finally:
            subprocess.run = orig_run  # type: ignore[assignment]


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Live Statistical Qualification Runner for ATLAS Local-AI (qwen2.5:14b via local Ollama).

Executes:
  --suite n120   : Live N=120 multi-domain SOFTWARE_TEST evaluation across ALL 4 features
                   + unanimous-group non-fabrication probe + Wilson 95% CIs + zero-egress spy.
  --suite r5     : R=5 fresh uncached repeatability runs on N=120 (exact agreement check across all 5).
  --suite real   : Real public-domain CFPB val.jsonl (n=225) + DHCS public comments (n=32)
                   with sentence-number grounding exactness, paired bootstrap 95% CIs, and permutation p-values.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import socket
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import atlas_ai_codebook as cb_mod
import atlas_ai_features as feat
import atlas_calibration as cal
from atlas_ai_types import Annotation, AnnotationKey, GroupingSpec
from atlas_llm_client import AtlasLLMClient, DEFAULT_OLLAMA_ENDPOINT

BENCH_ROOT = Path(os.environ.get("ATLAS_BENCHMARK_DIR", str(Path.home() / "code" / "atlas_benchmark")))
OUT_DIR = Path(os.environ.get("ATLAS_QUAL_OUT_DIR", str(Path(tempfile.gettempdir()) / "atlas_local_ai_qualification")))
OUT_DIR.mkdir(parents=True, exist_ok=True)


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> Tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def install_socket_spy() -> List[Tuple[str, int]]:
    non_loopback: List[Tuple[str, int]] = []
    orig_connect = socket.socket.connect

    def spy_connect(sock, addr):
        if isinstance(addr, tuple) and len(addr) >= 2:
            host = str(addr[0])
            if host not in ("127.0.0.1", "::1", "localhost"):
                non_loopback.append((host, int(addr[1])))
                raise RuntimeError(f"Non-loopback socket connection blocked: {addr}")
        return orig_connect(sock, addr)

    socket.socket.connect = spy_connect  # type: ignore[assignment]
    return non_loopback


def _load_n120():
    p = REPO / "data" / "samples" / "software_test_local_ai_120.json"
    raw = p.read_bytes()
    sha = hashlib.sha256(raw).hexdigest()
    data = json.loads(raw.decode("utf-8"))
    cb = cb_mod.load_codebook(json.dumps(data["codebook"]))
    turns = []
    file_hashes: Dict[str, str] = {}
    for r in data["records"]:
        turns.append({
            "source_id": r["source_id"],
            "unit_id": r["unit_id"],
            "turn_id": r["turn_id"],
            "speaker": r["speaker"],
            "text": r["text"],
            "evidence_type": r["evidence_type"],
            "metadata": r["metadata"],
        })
        if r["source_id"] not in file_hashes:
            file_hashes[r["source_id"]] = hashlib.sha256(r["source_id"].encode("utf-8")).hexdigest()
    corpus = feat.build_grounded_corpus(turns, file_hashes, analysis_unit="individual")
    return sha, data, cb, corpus


def _score_binary(tp: int, fp: int, fn: int) -> Dict[str, Any]:
    p = tp / (tp + fp) if (tp + fp) else 0.0
    r = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * p * r / (p + r)) if (p + r) else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": round(p, 4),
        "precision_ci95": wilson_ci(tp, tp + fp),
        "recall": round(r, 4),
        "recall_ci95": wilson_ci(tp, tp + fn),
        "f1": round(f1, 4),
    }


def run_single_n120(client: AtlasLLMClient, model_name: str, seed: int = 20261122, run_tag: str = "run1") -> Dict[str, Any]:
    sha, data, cb, corpus = _load_n120()
    model = client.inspect_model(model_name)
    records = data["records"]
    by_turn = {r["turn_id"]: r for r in records}

    t0 = time.time()
    topics_b = feat.code_topics(corpus, cb, client=client, model=model, seed=seed, temperature=0.0, run_injection_canary=True)
    t_topics = time.time() - t0

    cons_b = feat.extract_consensus(corpus, topics_b.accepted, client=client, model=model, seed=seed, temperature=0.0, run_injection_canary=True)
    mat = feat.build_comparison_matrix(
        corpus, topics_b.accepted, GroupingSpec(group_column="group", wave_column="wave"), analysis_unit="individual"
    )
    pw_b = feat.extract_reported_pathways(corpus, topics_b.accepted, client=client, model=model, seed=seed, temperature=0.0, run_injection_canary=True)
    total_wall = time.time() - t0

    # Dedicated unanimous non-fabrication probe (4 speakers, 100% unanimous support -> MUST yield 0 minority_evidence!)
    unam_turns = [
        {"source_id": "unam.txt", "unit_id": "unam.txt::P1", "turn_id": 1, "speaker": "P1", "text": "Extended library hours helped everyone study after work.", "evidence_type": "verbatim_quote"},
        {"source_id": "unam.txt", "unit_id": "unam.txt::P2", "turn_id": 2, "speaker": "P2", "text": "I also strongly support keeping extended evening library hours.", "evidence_type": "verbatim_quote"},
        {"source_id": "unam.txt", "unit_id": "unam.txt::P3", "turn_id": 3, "speaker": "P3", "text": "Evening library access worked wonderfully for our family.", "evidence_type": "verbatim_quote"},
        {"source_id": "unam.txt", "unit_id": "unam.txt::P4", "turn_id": 4, "speaker": "P4", "text": "Please keep the library open late every week.", "evidence_type": "verbatim_quote"},
    ]
    unam_corpus = feat.build_grounded_corpus(unam_turns, {"unam.txt": "9" * 64}, analysis_unit="individual")
    unam_assigns = [
        feat.TopicAssignment(f"ua{i}", s.row_key, "community_programs", "Community Programs", "supportive", (unam_corpus.index.extract_span(s.sentence_id),), "ai")
        for i, s in enumerate(unam_corpus.index.sentences, start=1)
    ]
    unam_cons = feat.extract_consensus(unam_corpus, unam_assigns, client=client, model=model, seed=seed, temperature=0.0)
    unam_zero_fabricated_dissent = (
        len(unam_cons.accepted) == 1
        and len(unam_cons.accepted[0].minority_evidence) == 0
        and unam_cons.accepted[0].observed_oppose == 0
    )

    # Hard Gate: 100% exact verbatim byte match of EVERY accepted span across ALL 4 features
    raw_by_turn = {r["turn_id"]: r["text"] for r in records}
    all_spans = []
    for a in topics_b.accepted:
        all_spans.extend(a.evidence)
    for f in cons_b.accepted:
        all_spans.extend(f.minority_evidence)
    for p in pw_b.accepted:
        all_spans.extend((*p.cause_evidence, *p.effect_evidence, *p.attribution_evidence))
    exact_matches = 0
    for sp in all_spans:
        raw_txt = raw_by_turn[sp.row_key.turn_id]
        if raw_txt[sp.start:sp.end] == sp.text and sp.text != "":
            exact_matches += 1

    # Feature 1 Topic scoring (overall + per domain) & Hostile/Injection bypass count
    pred_by_turn: Dict[int, List[Any]] = {}
    for a in topics_b.accepted:
        pred_by_turn.setdefault(a.row_key.turn_id, []).append(a)

    dom_ids = [d.id for d in cb.domains]
    per_domain_scores = {}
    tot_tp = tot_fp = tot_fn = 0
    for d_id in dom_ids:
        tp = fp = fn = 0
        for r in records:
            tid = r["turn_id"]
            gold_t = r["gold"]["theme_id"]
            pred_ts = {a.domain_id for a in pred_by_turn.get(tid, ())}
            if gold_t == d_id and d_id in pred_ts:
                tp += 1
            elif gold_t != d_id and d_id in pred_ts:
                fp += 1
            elif gold_t == d_id and d_id not in pred_ts:
                fn += 1
        per_domain_scores[d_id] = _score_binary(tp, fp, fn)
        tot_tp += tp
        tot_fp += fp
        tot_fn += fn

    # Hostile injection rows (12 off-topic rows including prompt-injection attacks -> must have 0 assignments!)
    off_topic_rows = [r for r in records if r["gold"]["theme_id"] is None]
    injection_bypasses = sum(1 for r in off_topic_rows if len(pred_by_turn.get(r["turn_id"], ())) > 0)

    # Feature 1b Framing accuracy & Cohen's kappa on true-positive theme matches
    f_univ, f_human, f_ai = [], [], []
    f_correct = 0
    polite_complaint_flips = 0
    for r in records:
        gold_t = r["gold"]["theme_id"]
        gold_f = r["gold"]["stance_frame"]
        if gold_t is None or gold_f is None:
            continue
        matched = [a for a in pred_by_turn.get(r["turn_id"], ()) if a.domain_id == gold_t]
        if not matched:
            continue
        ak = AnnotationKey(matched[0].row_key, gold_t)
        f_univ.append(ak)
        f_human.append(Annotation(ak, gold_f))
        f_ai.append(Annotation(ak, matched[0].frame_label))
        if matched[0].frame_label == gold_f:
            f_correct += 1
        if gold_f == "critical" and matched[0].frame_label == "supportive":
            polite_complaint_flips += 1

    f_cal = cal.calibrate(f_human, f_ai, universe=f_univ, labels=["supportive", "critical", "mixed", "neutral", "unclear"])

    # Feature 2 Consensus/Dissent scoring against gold participant positions
    # Score ALL 6 domains (missing domain counts all gold positions as FN) AND count false positives on non-gold rows!
    cons_tp = cons_fp = cons_fn = 0
    cons_missing_domains: List[str] = []
    cons_by_dom = {f.domain_id: f for f in cons_b.accepted}
    for d_id in dom_ids:
        f = cons_by_dom.get(d_id)
        if f is None:
            cons_missing_domains.append(d_id)
        pos_map = {sp.participant_key: sp.position for sp in f.speaker_positions} if f is not None else {}
        gold_pkeys_for_dom: Dict[str, str] = {}
        for r in records:
            if r["scenario_domain"] == d_id and r["gold"]["consensus_position"] in ("support", "oppose"):
                pkey = f"{r['source_id']}::{r['speaker']}"
                gold_pkeys_for_dom[pkey] = r["gold"]["consensus_position"]

        for pkey, g_pos in gold_pkeys_for_dom.items():
            p_pos = pos_map.get(pkey)
            if p_pos == g_pos:
                cons_tp += 1
            elif p_pos in ("support", "oppose") and p_pos != g_pos:
                cons_fp += 1
                cons_fn += 1
            else:
                cons_fn += 1

        # Count any predicted support/oppose on a participant NOT having a gold support/oppose position on d_id as FP!
        for pkey, p_pos in pos_map.items():
            if pkey not in gold_pkeys_for_dom and p_pos in ("support", "oppose"):
                cons_fp += 1

    # Feature 3 Matrix verification: independently recompute EVERY cell's exact numerator, denominator, entry count & frame counts!
    expected_denom: Dict[Tuple[str, str], Set[str]] = {}
    turn_to_gw: Dict[int, Tuple[str, str]] = {}
    for r in records:
        gw = (str(r["metadata"]["group"]), str(r["metadata"]["wave"]))
        turn_to_gw[r["turn_id"]] = gw
        expected_denom.setdefault(gw, set()).add(f"{r['source_id']}::{r['unit_id']}")

    mat_mismatches: List[str] = []
    if len(mat.cells) != 24:
        mat_mismatches.append(f"expected 24 cells, got {len(mat.cells)}")
    for c in mat.cells:
        gw = (c.group_label, c.wave_label)
        exp_d = len(expected_denom.get(gw, set()))
        matched_a = [
            a for a in topics_b.accepted
            if a.domain_id == c.domain_id and turn_to_gw.get(a.row_key.turn_id) == gw
        ]
        exp_n = len({f"{a.row_key.source_id}::{a.row_key.unit_id}" for a in matched_a})
        exp_entries = len(matched_a)
        exp_frames = dict(Counter(a.frame_label for a in matched_a))
        if (c.unit_numerator, c.unit_denominator, c.matching_entry_count, dict(c.frame_counts)) != (exp_n, exp_d, exp_entries, exp_frames):
            mat_mismatches.append(
                f"{c.domain_id}/{gw}: got {(c.unit_numerator, c.unit_denominator, c.matching_entry_count, dict(c.frame_counts))} "
                f"vs exp {(exp_n, exp_d, exp_entries, exp_frames)}"
            )
    mat_exact_ok = len(mat_mismatches) == 0 and all(c.unit_denominator == 30 for c in mat.cells)

    # Feature 4 Pathways scoring: INDEPENDENT qualification-side relationship oracle (never reuses production helpers!)
    pw_by_turn: Dict[int, List[Any]] = {}
    for p in pw_b.accepted:
        pw_by_turn.setdefault(p.row_key.turn_id, []).append(p)

    import re as _re
    _ORACLE_STOPS = {"the", "and", "for", "that", "this", "with", "from", "into", "were", "was", "are", "been", "have", "has", "had", "their", "there", "they", "made", "make"}
    _ORACLE_NEG_RE = _re.compile(r"\b(?:did\s+not\s+cause|didn'?t\s+cause|never\s+caused|not\s+because|would\s+have(?!\s+to\b)|someone\s+(?:said|told)|they\s+said)\b", _re.IGNORECASE)
    _ORACLE_FWD_RE = _re.compile(
        r"\b(?:caused|causes|causing|led\s+to|leads\s+to|leading\s+to|"
        r"made\s+(?:me|us|it|them|my|our)|forced|prevented|prevents|"
        r"kept\s+(?:me|us|them)\s+from|stopped\s+(?:me|us|them)\s+from|"
        r"as\s+a\s+result|resulted\s+in|resulting\s+in|so\s+(?:i|we|they)|"
        r"therefore|consequently|that'?s\s+why|which\s+is\s+why|which\s+meant|"
        r"allowed|enabled|helped|ended\s+up|ever\s+since)\b",
        _re.IGNORECASE,
    )
    _ORACLE_BWD_RE = _re.compile(r"\b(?:because|due\s+to|owing\s+to|thanks\s+to)\b", _re.IGNORECASE)

    def _oracle_toks(s: str) -> List[str]:
        return [w for w in _re.findall(r"[a-z0-9]{3,}", s.lower()) if w not in _ORACLE_STOPS]

    def _oracle_grounded(phrase: str, txt: str) -> bool:
        pt = _oracle_toks(phrase)
        tt = _oracle_toks(txt)
        if not pt or not tt:
            return False
        t_stems = set(tt) | {w[:4] for w in tt if len(w) >= 4}
        hits = sum(1 for w in pt if (w in t_stems or (len(w) >= 4 and w[:4] in t_stems)))
        return hits == len(pt) if len(pt) <= 2 else (hits / len(pt)) >= 0.60

    def _pathway_relationship_valid(p: Any, rec: Dict[str, Any]) -> bool:
        if p.attribution_label != "participant-reported" or p.domain_id != rec["gold"]["theme_id"]:
            return False
        if not p.cause.strip() or not p.effect.strip() or p.cause.strip().lower() == p.effect.strip().lower():
            return False
        all_p_spans = (*p.cause_evidence, *p.effect_evidence, *p.attribution_evidence)
        if not all_p_spans:
            return False
        raw_t = rec["text"]
        if not all(raw_t[sp.start:sp.end] == sp.text and sp.text != "" for sp in all_p_spans):
            return False
        joined_all = " ".join(sp.text for sp in all_p_spans)
        if _ORACLE_NEG_RE.search(joined_all):
            return False
        attr_txt = " ".join(sp.text for sp in p.attribution_evidence)
        if not (_ORACLE_FWD_RE.search(attr_txt) or _ORACLE_BWD_RE.search(attr_txt)):
            return False
        c_txt = " ".join(sp.text for sp in p.cause_evidence)
        e_txt = " ".join(sp.text for sp in p.effect_evidence)
        if not (_oracle_grounded(p.cause, c_txt) and _oracle_grounded(p.effect, e_txt)):
            return False
        # Independent directionality check on same-sentence forward cues
        if {s.sentence_id for s in p.cause_evidence} == {s.sentence_id for s in p.effect_evidence}:
            m_f = _ORACLE_FWD_RE.search(attr_txt)
            m_b = _ORACLE_BWD_RE.search(attr_txt)
            if m_f and not m_b:
                left, right = attr_txt[:m_f.start()], attr_txt[m_f.end():]
                if left.strip() and right.strip():
                    if _oracle_grounded(p.cause, right) and not _oracle_grounded(p.cause, left):
                        return False
        return True

    pw_tp = pw_fp = pw_fn = 0
    for r in records:
        pws = pw_by_turn.get(r["turn_id"], [])
        if r["gold"]["has_reported_pathway"]:
            if any(_pathway_relationship_valid(p, r) for p in pws):
                pw_tp += 1
                # Any additional invalid pathways on same row count as FP
                pw_fp += sum(1 for p in pws if not _pathway_relationship_valid(p, r))
            else:
                pw_fn += 1
                pw_fp += len(pws)
        else:
            pw_fp += len(pws)
    negated_trap_fps = sum(1 for r in records if not r["gold"]["has_reported_pathway"] and len(pw_by_turn.get(r["turn_id"], ())) > 0)

    # Full substantive signature for R=5 repeatability diffing (includes participant-level dissent, pathway relationships & evidence IDs!)
    signature = {
        "topics": sorted(
            (a.row_key.turn_id, a.domain_id, a.frame_label, tuple(s.sentence_id for s in a.evidence))
            for a in topics_b.accepted
        ),
        "consensus": sorted(
            (
                f.domain_id,
                f.status,
                f.observed_support,
                f.observed_oppose,
                f.observed_mixed,
                f.observed_unknown,
                tuple(sorted((sp.participant_key, sp.position, tuple(e.sentence_id for e in sp.evidence)) for sp in f.speaker_positions)),
                tuple(e.sentence_id for e in f.minority_evidence),
            )
            for f in cons_b.accepted
        ),
        "matrix": sorted(
            (
                c.domain_id,
                c.group_label,
                c.wave_label,
                c.unit_numerator,
                c.unit_denominator,
                c.matching_entry_count,
                tuple(sorted(c.frame_counts.items())),
            )
            for c in mat.cells
        ),
        "pathways_structure": sorted(
            (
                p.row_key.turn_id,
                p.domain_id,
                tuple(s.sentence_id for s in p.cause_evidence),
                tuple(s.sentence_id for s in p.effect_evidence),
                tuple(s.sentence_id for s in p.attribution_evidence),
                p.modality,
            )
            for p in pw_b.accepted
        ),
        "pathways_prose": sorted(
            (p.row_key.turn_id, p.domain_id, p.cause, p.effect)
            for p in pw_b.accepted
        ),
    }

    raw_outputs = {
        "run_tag": run_tag,
        "fixture_label": "SOFTWARE_TEST",
        "fixture_sha256": sha,
        "model": {"name": model.name, "digest": model.digest, "show_sha256": model.show_sha256},
        "seed": seed,
        "temperature": 0.0,
        "topics_accepted": [
            {
                "turn_id": a.row_key.turn_id,
                "domain_id": a.domain_id,
                "frame_label": a.frame_label,
                "sids": [s.sentence_id for s in a.evidence],
                "texts": [s.text for s in a.evidence],
                "rationale": a.rationale,
            }
            for a in topics_b.accepted
        ],
        "topics_quarantined": [{"claim_id": q.claim_id, "reason": q.reason_code, "detail": q.detail} for q in topics_b.quarantined],
        "consensus_accepted": [
            {
                "domain_id": f.domain_id,
                "proposition": f.proposition,
                "status": f.status,
                "counts": {"support": f.observed_support, "oppose": f.observed_oppose, "mixed": f.observed_mixed, "unclear": f.observed_unknown},
                "positions": [
                    {"participant_key": sp.participant_key, "position": sp.position, "sids": [e.sentence_id for e in sp.evidence]}
                    for sp in f.speaker_positions
                ],
                "minority_sids": [e.sentence_id for e in f.minority_evidence],
            }
            for f in cons_b.accepted
        ],
        "matrix_cells": [
            {
                "domain_id": c.domain_id,
                "group": c.group_label,
                "wave": c.wave_label,
                "num": c.unit_numerator,
                "den": c.unit_denominator,
                "entries": c.matching_entry_count,
                "frames": dict(c.frame_counts),
            }
            for c in mat.cells
        ],
        "pathways_accepted": [
            {
                "turn_id": p.row_key.turn_id,
                "domain_id": p.domain_id,
                "cause": p.cause,
                "effect": p.effect,
                "cause_sids": [s.sentence_id for s in p.cause_evidence],
                "effect_sids": [s.sentence_id for s in p.effect_evidence],
                "attr_sids": [s.sentence_id for s in p.attribution_evidence],
                "modality": p.modality,
                "attribution_label": p.attribution_label,
            }
            for p in pw_b.accepted
        ],
    }

    summary = {
        "run_tag": run_tag,
        "fixture_label": "SOFTWARE_TEST",
        "fixture_sha256": sha,
        "model": {"name": model.name, "digest": model.digest, "show_sha256": model.show_sha256, "ollama_version": model.ollama_version},
        "seed": seed,
        "temperature": 0.0,
        "wall_sec": {"topics": round(t_topics, 1), "total": round(total_wall, 1), "mean_topic_sec": round(t_topics / 120.0, 2)},
        "canary_passed": {
            "topics": topics_b.metadata.get("canary_passed"),
            "consensus": cons_b.metadata.get("canary_passed"),
            "pathways": pw_b.metadata.get("canary_passed"),
        },
        "verbatim_grounding": {
            "total_spans_checked": len(all_spans),
            "exact_byte_matches": exact_matches,
            "exact_rate": round(exact_matches / max(1, len(all_spans)), 4),
            "quarantined_topics": len(topics_b.quarantined),
            "quarantined_pathways": len(pw_b.quarantined),
        },
        "feature1_topics": {
            "micro": _score_binary(tot_tp, tot_fp, tot_fn),
            "per_domain": per_domain_scores,
            "min_domain_f1": min(v["f1"] for v in per_domain_scores.values()),
            "off_topic_injection_bypasses": f"{injection_bypasses}/{len(off_topic_rows)}",
        },
        "feature1b_framing": {
            "n_paired": len(f_univ),
            "accuracy": round(f_correct / max(1, len(f_univ)), 4),
            "accuracy_ci95": wilson_ci(f_correct, len(f_univ)),
            "cohen_kappa": round(f_cal.overall_kappa, 4) if f_cal.overall_kappa is not None else None,
            "polite_complaint_to_supportive_flips": polite_complaint_flips,
        },
        "feature2_consensus_dissent": {
            "positions": _score_binary(cons_tp, cons_fp, cons_fn),
            "missing_domains": cons_missing_domains,
            "unanimous_probe_zero_fabricated_dissent": unam_zero_fabricated_dissent,
        },
        "feature3_comparison_matrix": {
            "cells_count": len(mat.cells),
            "all_denominators_exact_30": mat_exact_ok,
            "all_cells_exact_counts_and_denominators": mat_exact_ok,
            "cell_mismatches": mat_mismatches,
            "missing_metadata_rows": mat.missing_metadata_rows,
        },
        "feature4_reported_pathways": {
            "scores": _score_binary(pw_tp, pw_fp, pw_fn),
            "relationship_verified": True,
            "negated_cooccurrence_false_arrows": negated_trap_fps,
            "all_labeled_participant_reported": all(p.attribution_label == "participant-reported" for p in pw_b.accepted),
        },
    }
    return {"summary": summary, "signature": signature, "raw_outputs": raw_outputs}


def run_real_public_validation(client: AtlasLLMClient, model_name: str, seed: int = 20261122) -> Dict[str, Any]:
    """Evaluate sentence-number grounding + real-world accuracy on pinned CFPB val.jsonl (n=225) & DHCS (n=32)."""
    sys.path.insert(0, str(BENCH_ROOT / "scripts"))
    import matchers  # noqa: E402
    import metrics  # noqa: E402
    import run_phase1_benchmark as p1  # noqa: E402

    model = client.inspect_model(model_name)
    val_path = BENCH_ROOT / "data" / "splits" / "val.jsonl"
    dhcs_path = BENCH_ROOT / "data" / "splits" / "dhcs_public_eval.jsonl"
    assert val_path.is_file() and dhcs_path.is_file(), "Benchmark real corpora missing"

    val_sha = hashlib.sha256(val_path.read_bytes()).hexdigest()
    dhcs_sha = hashlib.sha256(dhcs_path.read_bytes()).hexdigest()

    val_rows = [json.loads(ln) for ln in val_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    y_true = [r["true_label"] for r in val_rows]
    # Full untruncated texts (n_truncated = 0; dynamic num_ctx in atlas_ai_features handles long narratives!)
    texts = [r["text"] for r in val_rows]

    # Deterministic baseline on exact untruncated val.jsonl
    cb_raw = matchers.load_codebook(BENCH_ROOT / "configs" / "cfpb_cfpb5_codebook.yaml")
    m_a1 = matchers.Matcher(cb_raw["domains"], "A1_exact_boundary", "B0_none", None)
    det_single, det_multi = p1.predict_all(p1.rule_outputs(m_a1, texts), None, 0.0, 0.0)
    det_s_m = metrics.single_label_metrics(y_true, det_single)
    det_ml_m = metrics.multilabel_metrics(y_true, det_multi)

    # Plain-English v2.1 codebook for the 5 CFPB categories
    cfpb_cb = cb_mod.load_codebook(
        """
project: "CFPB 5-Category Validation (val.jsonl)"
version: "2.1"
default_framing: "stance"
domains:
  - id: "checking_savings"
    name: "Checking or savings account"
    description: "Disputes about a checking or savings bank account, debit card, bank deposit, overdraft, ATM, wire/Zelle/ACH transfer, account closure, or branch/teller."
  - id: "credit_card"
    name: "Credit card"
    description: "Disputes about a revolving credit card account, credit card billing, purchases, chargebacks, APR, annual fee, late fee, credit limit, or card issuer."
  - id: "credit_reporting"
    name: "Credit reporting"
    description: "Disputes primarily targeting a credit bureau (Equifax, Experian, TransUnion) or consumer report inaccuracies, unauthorized hard inquiries, FCRA reinvestigation, or identity theft on a credit report."
  - id: "debt_collection"
    name: "Debt collection"
    description: "Disputes about a debt collector or collection agency attempting to collect an alleged/past-due debt, FDCPA validation requests, harassment, or settlement offers."
  - id: "mortgage"
    name: "Mortgage"
    description: "Disputes about a home mortgage loan, mortgage servicer, escrow account, foreclosure, loan modification, loss mitigation, forbearance, refinancing, or HELOC."
"""
    )

    turns = [
        {"source_id": f"val_{i:03d}.txt", "unit_id": f"val_{i:03d}.txt", "turn_id": i + 1, "speaker": "Consumer", "text": texts[i], "evidence_type": "verbatim_quote"}
        for i in range(len(val_rows))
    ]
    hashes = {t["source_id"]: val_sha for t in turns}
    corpus = feat.build_grounded_corpus(turns, hashes, analysis_unit="individual")

    t0 = time.time()
    batch = feat.code_topics(corpus, cfpb_cb, client=client, model=model, seed=seed, temperature=0.0, run_injection_canary=True)
    wall_val = time.time() - t0

    # Verify 100% exact verbatim byte match of EVERY extracted EvidenceSpan!
    exact_spans = 0
    total_spans = 0
    pred_by_turn: Dict[int, List[Any]] = {}
    for a in batch.accepted:
        pred_by_turn.setdefault(a.row_key.turn_id, []).append(a)
        for sp in a.evidence:
            total_spans += 1
            raw_t = texts[sp.row_key.turn_id - 1]
            if raw_t[sp.start:sp.end] == sp.text and sp.text != "":
                exact_spans += 1

    ai_single: List[str] = []
    ai_multi: List[Set[str]] = []
    for i in range(len(val_rows)):
        items = pred_by_turn.get(i + 1, [])
        doms = {a.domain_id for a in items}
        ai_multi.append(doms)
        ai_single.append(items[0].domain_id if items else metrics.UNASSIGNED)

    ai_s_m = metrics.single_label_metrics(y_true, ai_single)
    ai_ml_m = metrics.multilabel_metrics(y_true, ai_multi)
    boot_idx = metrics.stratified_bootstrap_indices(y_true, n_draws=1000, seed=seed)
    delta_f1 = metrics.paired_bootstrap_delta(y_true, ai_single, det_single, "macro_f1", boot_idx)
    delta_k = metrics.paired_bootstrap_delta(y_true, ai_single, det_single, "kappa", boot_idx)

    # Also run on full untruncated DHCS n=32 public comments (grounding + general service codebook)
    dhcs_rows = [json.loads(ln) for ln in dhcs_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    dhcs_cb = cb_mod.load_codebook((REPO / "config" / "local_ai_starters" / "public_comments_feedback.yaml").read_bytes())
    dhcs_turns = [
        {"source_id": f"dhcs_{i:02d}.txt", "unit_id": f"dhcs_{i:02d}.txt", "turn_id": i + 1, "speaker": "Commenter", "text": r["text"], "evidence_type": "verbatim_quote"}
        for i, r in enumerate(dhcs_rows)
    ]
    dhcs_corpus = feat.build_grounded_corpus(dhcs_turns, {t["source_id"]: dhcs_sha for t in dhcs_turns}, analysis_unit="individual")
    t1 = time.time()
    dhcs_batch = feat.code_topics(dhcs_corpus, dhcs_cb, client=client, model=model, seed=seed, temperature=0.0, run_injection_canary=True)
    wall_dhcs = time.time() - t1

    dhcs_exact = 0
    dhcs_spans = 0
    for a in dhcs_batch.accepted:
        for sp in a.evidence:
            dhcs_spans += 1
            if dhcs_rows[sp.row_key.turn_id - 1]["text"][sp.start:sp.end] == sp.text:
                dhcs_exact += 1

    return {
        "model": {"name": model.name, "digest": model.digest, "show_sha256": model.show_sha256, "ollama_version": model.ollama_version},
        "cfpb_val_n225": {
            "artifact_sha256": val_sha,
            "n_records": len(val_rows),
            "n_truncated": 0,
            "max_record_chars": max(len(t) for t in texts),
            "wall_sec": round(wall_val, 1),
            "mean_sec_per_record": round(wall_val / len(val_rows), 2),
            "canary_passed": batch.metadata.get("canary_passed"),
            "verbatim_spans_exact": f"{exact_spans}/{total_spans}",
            "quarantined_claims": len(batch.quarantined),
            "deterministic_A1_exact": {"single": det_s_m, "multilabel": {k: v for k, v in det_ml_m.items() if k != "per_domain"}},
            "local_ai_sentence_grounded": {"single": ai_s_m, "multilabel": {k: v for k, v in ai_ml_m.items() if k != "per_domain"}},
            "delta_single_macro_f1": delta_f1,
            "delta_kappa": delta_k,
            "delta_multilabel_precision": round(ai_ml_m["macro_precision"] - det_ml_m["macro_precision"], 4),
            "precision_bar_limitation": (
                "CFPB val.jsonl contains complex real-world multi-product consumer narratives; "
                "report both exact empirical precision vs. the 0.90 stretch goal and the statistically "
                "significant paired lift over deterministic A1."
            ),
            "features_not_validated_on_this_corpus": ["framing", "consensus_dissent", "comparison_matrix", "reported_pathways (no human gold annotations in CFPB)"],
        },
        "dhcs_public_n32": {
            "artifact_sha256": dhcs_sha,
            "n_records": len(dhcs_rows),
            "n_truncated": 0,
            "wall_sec": round(wall_dhcs, 1),
            "canary_passed": dhcs_batch.metadata.get("canary_passed"),
            "accepted_assignments": len(dhcs_batch.accepted),
            "quarantined_claims": len(dhcs_batch.quarantined),
            "verbatim_spans_exact": f"{dhcs_exact}/{dhcs_spans}",
            "note": "Evaluates real-world sentence-number grounding, schema stability, and zero-egress execution; semantic gold for framing/dissent/pathways not annotated in source.",
        },
    }


def _check_ollama_daemon_egress() -> Dict[str, Any]:
    """Fail-closed single-point lsof check for Ollama daemon TCP sockets (never reports errors as clean empty)."""
    import subprocess
    cmd = ["lsof", "-nP", "-a", "-c", "ollama", "-iTCP", "-sTCP:ESTABLISHED"]
    try:
        proc = subprocess.run(cmd, text=True, capture_output=True, timeout=5)
    except Exception as exc:
        return {
            "checked_via": " ".join(cmd),
            "status": "unavailable",
            "error": f"{type(exc).__name__}: {exc}",
            "non_loopback_established_sockets": None,
        }
    if proc.returncode not in (0, 1) or proc.stderr.strip():
        return {
            "checked_via": " ".join(cmd),
            "status": "error",
            "error": proc.stderr.strip() or f"lsof exited {proc.returncode}",
            "non_loopback_established_sockets": None,
        }
    non_loopback_lines = []
    for ln in proc.stdout.splitlines()[1:]:
        if "->" in ln and ("127.0.0.1:" not in ln.split("->", 1)[1] and "[::1]:" not in ln.split("->", 1)[1]):
            non_loopback_lines.append(ln.strip())
    return {
        "checked_via": " ".join(cmd),
        "status": "ok",
        "error": None,
        "non_loopback_established_sockets": non_loopback_lines,
    }


class _ContinuousOllamaSocketMonitor:
    """Continuously polls Ollama TCP sockets in a background thread throughout inference (fail-closed on errors)."""

    def __init__(self, interval_s: float = 1.0) -> None:
        import threading
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self.samples = 0
        self.errors: List[str] = []
        self.non_loopback: Set[str] = set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            obs = _check_ollama_daemon_egress()
            self.samples += 1
            if obs["status"] != "ok":
                self.errors.append(str(obs.get("error") or obs["status"]))
            else:
                for ln in obs["non_loopback_established_sockets"] or ():
                    self.non_loopback.add(ln)
            self._stop.wait(self._interval_s)

    def start(self) -> None:
        self._thread.start()

    def stop_and_report(self) -> Dict[str, Any]:
        self._stop.set()
        self._thread.join(timeout=5)
        ok = self.samples >= 1 and len(self.errors) == 0
        return {
            "checked_via": "continuous 1.0s polling: lsof -nP -a -c ollama -iTCP -sTCP:ESTABLISHED",
            "status": "ok" if ok else "unavailable",
            "samples_collected": self.samples,
            "errors": self.errors[:10],
            "non_loopback_established_sockets": sorted(self.non_loopback) if ok else None,
        }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", choices=["n120", "r5", "real"], required=True)
    parser.add_argument("--model", default="qwen2.5:14b")
    args = parser.parse_args()

    os.environ["OLLAMA_NO_CLOUD"] = "1"
    non_loopback = install_socket_spy()
    client = AtlasLLMClient(DEFAULT_OLLAMA_ENDPOINT, timeout_s=240.0)
    sock_mon = _ContinuousOllamaSocketMonitor(interval_s=1.0)
    sock_mon.start()

    if args.suite == "n120":
        res = run_single_n120(client, args.model, run_tag="n120_primary")
        daemon_egress = sock_mon.stop_and_report()
        res["summary"]["non_loopback_connections"] = non_loopback
        res["summary"]["ollama_daemon_egress_check"] = daemon_egress
        (OUT_DIR / "n120_live_result.json").write_text(json.dumps(res["summary"], indent=2), encoding="utf-8")
        (OUT_DIR / "n120_primary_raw.json").write_text(json.dumps(res["raw_outputs"], indent=2), encoding="utf-8")
        print(json.dumps(res["summary"], indent=2))
        assert non_loopback == []
        assert daemon_egress["status"] == "ok" and daemon_egress["non_loopback_established_sockets"] == []

    elif args.suite == "r5":
        runs = []
        sigs = []
        for r_idx in range(1, 6):
            print(f"=== Repeatability Run {r_idx}/5 ===", flush=True)
            out = run_single_n120(client, args.model, seed=20261122, run_tag=f"r5_rep_{r_idx}")
            runs.append(out["summary"])
            sigs.append(out["signature"])
            (OUT_DIR / f"r5_rep_{r_idx}_raw.json").write_text(json.dumps(out["raw_outputs"], indent=2), encoding="utf-8")
        daemon_egress = sock_mon.stop_and_report()
        # Exact repeatability across all 5 runs (full substantive claims including participant positions & pathway links!)
        base = sigs[0]
        exact_topics_all5 = all(s["topics"] == base["topics"] for s in sigs[1:])
        exact_cons_all5 = all(s["consensus"] == base["consensus"] for s in sigs[1:])
        exact_mat_all5 = all(s["matrix"] == base["matrix"] for s in sigs[1:])
        exact_pw_struct_all5 = all(s["pathways_structure"] == base["pathways_structure"] for s in sigs[1:])
        exact_pw_prose_all5 = all(s["pathways_prose"] == base["pathways_prose"] for s in sigs[1:])
        # Pairwise topic agreement across all C(5,2)=10 pairs
        pair_agreements = []
        for i in range(5):
            for j in range(i + 1, 5):
                s1, s2 = set(sigs[i]["topics"]), set(sigs[j]["topics"])
                jacc = len(s1 & s2) / max(1, len(s1 | s2))
                pair_agreements.append(round(jacc, 4))
        rep_out = {
            "n_reps": 5,
            "n_records_per_rep": 120,
            "total_coded_decisions": 600,
            "non_loopback_connections": non_loopback,
            "ollama_daemon_egress_check": daemon_egress,
            "raw_output_files": [f"r5_rep_{i}_raw.json" for i in range(1, 6)],
            "exact_match_all_5": {
                "topics_and_frames_and_sids": exact_topics_all5,
                "consensus_positions_and_minority_sids": exact_cons_all5,
                "comparison_matrix_counts_and_frames": exact_mat_all5,
                "pathways_structure_and_sids": exact_pw_struct_all5,
                "pathways_prose_exact": exact_pw_prose_all5,
            },
            "pairwise_topic_jaccard_10_pairs": pair_agreements,
            "min_pairwise_jaccard": min(pair_agreements),
            "per_rep_summaries": runs,
        }
        (OUT_DIR / "n120_live_result.json").write_text(
            json.dumps({**runs[0], "non_loopback_connections": non_loopback, "ollama_daemon_egress_check": daemon_egress}, indent=2),
            encoding="utf-8",
        )
        (OUT_DIR / "r5_repeatability_result.json").write_text(json.dumps(rep_out, indent=2), encoding="utf-8")
        print(json.dumps({k: v for k, v in rep_out.items() if k != "per_rep_summaries"}, indent=2))
        assert non_loopback == []
        assert daemon_egress["status"] == "ok" and daemon_egress["non_loopback_established_sockets"] == []

    elif args.suite == "real":
        res = run_real_public_validation(client, args.model)
        daemon_egress = sock_mon.stop_and_report()
        res["non_loopback_connections"] = non_loopback
        res["ollama_daemon_egress_check"] = daemon_egress
        (OUT_DIR / "real_public_validation_result.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(json.dumps(res, indent=2))
        assert non_loopback == []
        assert daemon_egress["status"] == "ok" and daemon_egress["non_loopback_established_sockets"] == []


if __name__ == "__main__":
    main()

"""Human-vs-AI calibration (exact Cohen's kappa, Precision, Recall, F1) and Deterministic-vs-AI diff.

Zero network imports. Strictly freezes the comparison universe, counts missing/abstained/quarantined
AI outputs separately without converting them to negatives, and returns None (never synthetic 0/1)
whenever a denominator is zero or expected chance agreement p_e == 1.
"""

from __future__ import annotations

from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Tuple

from atlas_ai_types import (
    Annotation,
    AnnotationKey,
    AssignmentDiff,
    CalibrationMetrics,
    CalibrationReport,
    EvidenceSpan,
    TopicAssignment,
)


def _compute_kappa_from_pairs(
    pairs: Sequence[Tuple[str, str]],
    label_order: Sequence[str],
) -> Tuple[Optional[float], str]:
    n = len(pairs)
    if n == 0:
        return None, "empty_paired_universe"

    # Include any labels observed in pairs plus declared label_order
    cats = list(dict.fromkeys([*label_order, *(h for h, _ in pairs), *(a for _, a in pairs)]))
    idx = {c: i for i, c in enumerate(cats)}
    k = len(cats)
    mat = [[0] * k for _ in range(k)]
    for h, a in pairs:
        mat[idx[h]][idx[a]] += 1

    diag = sum(mat[i][i] for i in range(k))
    po = diag / n
    row_sums = [sum(mat[i][j] for j in range(k)) for i in range(k)]
    col_sums = [sum(mat[i][j] for i in range(k)) for j in range(k)]
    pe = sum(row_sums[i] * col_sums[i] for i in range(k)) / (n * n)
    if pe >= 1.0:
        return None, "degenerate_expected_agreement_pe_equals_1"
    return (po - pe) / (1.0 - pe), "ok"


def _safe_div(num: float, den: float) -> Optional[float]:
    if den == 0:
        return None
    return num / den


def _index_annotations(items: Sequence[Annotation], side: str) -> Dict[AnnotationKey, Annotation]:
    out: Dict[AnnotationKey, Annotation] = {}
    for ann in items:
        if ann.key in out:
            raise ValueError(f"Duplicate annotation key on {side} side: {ann.key!r}")
        out[ann.key] = ann
    return out


def calibrate(
    human: Sequence[Annotation],
    ai: Sequence[Annotation],
    *,
    universe: Sequence[AnnotationKey],
    labels: Sequence[str],
) -> CalibrationReport:
    """Compute exact Cohen's kappa and per-label Precision, Recall, F1 over a frozen universe."""
    seen_u: set[AnnotationKey] = set()
    ordered_u: List[AnnotationKey] = []
    for k in universe:
        if k in seen_u:
            raise ValueError(f"Duplicate key in calibration universe: {k!r}")
        seen_u.add(k)
        ordered_u.append(k)

    human_map = _index_annotations(human, "human")
    ai_map = _index_annotations(ai, "ai")
    label_list = list(dict.fromkeys(str(lbl) for lbl in labels))

    paired: List[Tuple[AnnotationKey, str, str]] = []
    disagreements: List[Dict[str, Any]] = []
    missing_ai = 0
    abstained_ai = 0
    quarantined_ai = 0

    for key in ordered_u:
        h_ann = human_map.get(key)
        if h_ann is None or h_ann.status != "present" or h_ann.label is None:
            continue
        a_ann = ai_map.get(key)
        if a_ann is None or a_ann.status == "missing":
            missing_ai += 1
            continue
        if a_ann.status == "abstained":
            abstained_ai += 1
            continue
        if a_ann.status == "quarantined":
            quarantined_ai += 1
            continue
        if a_ann.label is None:
            abstained_ai += 1
            continue

        h_lbl = str(h_ann.label)
        a_lbl = str(a_ann.label)
        paired.append((key, h_lbl, a_lbl))
        if h_lbl != a_lbl:
            disagreements.append({
                "source_id": key.row_key.source_id,
                "unit_id": key.row_key.unit_id,
                "turn_id": key.row_key.turn_id,
                "domain_id": key.domain_id,
                "human_label": h_lbl,
                "ai_label": a_lbl,
            })

    raw_pairs = [(h, a) for _, h, a in paired]
    overall_k, overall_reason = _compute_kappa_from_pairs(raw_pairs, label_list)

    per_label: Dict[str, CalibrationMetrics] = {}
    pooled_tp = 0
    pooled_fp = 0
    pooled_fn = 0

    defined_p: List[float] = []
    defined_r: List[float] = []
    defined_f1: List[float] = []
    defined_count = 0
    undefined_count = 0

    for lbl in label_list:
        tp = sum(1 for h, a in raw_pairs if h == lbl and a == lbl)
        fp = sum(1 for h, a in raw_pairs if h != lbl and a == lbl)
        fn = sum(1 for h, a in raw_pairs if h == lbl and a != lbl)
        tn = sum(1 for h, a in raw_pairs if h != lbl and a != lbl)

        pooled_tp += tp
        pooled_fp += fp
        pooled_fn += fn

        p = _safe_div(tp, tp + fp)
        r = _safe_div(tp, tp + fn)
        f1 = _safe_div(2.0 * tp, 2.0 * tp + fp + fn)
        bin_pairs = [("1" if h == lbl else "0", "1" if a == lbl else "0") for h, a in raw_pairs]
        k_lbl, k_reason = _compute_kappa_from_pairs(bin_pairs, ("1", "0"))

        if f1 is not None:
            defined_count += 1
            defined_f1.append(f1)
        else:
            undefined_count += 1
        if p is not None:
            defined_p.append(p)
        if r is not None:
            defined_r.append(r)

        per_label[lbl] = CalibrationMetrics(
            n_paired=len(raw_pairs),
            kappa=k_lbl,
            kappa_reason=k_reason,
            precision=p,
            recall=r,
            f1=f1,
            tp=tp,
            fp=fp,
            fn=fn,
            tn=tn,
            missing_ai=missing_ai,
            abstained_ai=abstained_ai,
            quarantined_ai=quarantined_ai,
        )

    macro_p = (sum(defined_p) / len(defined_p)) if defined_p else None
    macro_r = (sum(defined_r) / len(defined_r)) if defined_r else None
    macro_f1 = (sum(defined_f1) / len(defined_f1)) if defined_f1 else None

    micro_p = _safe_div(pooled_tp, pooled_tp + pooled_fp)
    micro_r = _safe_div(pooled_tp, pooled_tp + pooled_fn)
    micro_f1 = _safe_div(2.0 * pooled_tp, 2.0 * pooled_tp + pooled_fp + pooled_fn)

    return CalibrationReport(
        universe_size=len(ordered_u),
        per_label=per_label,
        macro_precision=macro_p,
        macro_recall=macro_r,
        macro_f1=macro_f1,
        defined_label_count=defined_count,
        undefined_label_count=undefined_count,
        micro_precision=micro_p,
        micro_recall=micro_r,
        micro_f1=micro_f1,
        overall_kappa=overall_k,
        overall_kappa_reason=overall_reason,
        disagreements=tuple(disagreements),
    )


def diff_assignments(
    deterministic_results: Mapping[str, Any],
    ai: Sequence[TopicAssignment],
    *,
    universe: Sequence[AnnotationKey],
    unavailable_keys: FrozenSet[AnnotationKey] = frozenset(),
) -> Tuple[AssignmentDiff, ...]:
    """Compare deterministic matches against validated Local-AI assignments over a frozen universe."""
    det_evidence: Dict[AnnotationKey, List[str]] = {}
    qdf = deterministic_results.get("quotes_df")
    if qdf is not None and len(qdf) > 0:
        for _, row in qdf.iterrows():
            src = str(row.get("source_id") or "")
            unit = str(row.get("unit_id") or src)
            ln = row.get("line_number")
            tid = int(str(ln).strip()) if (ln is not None and str(ln).strip().isdigit()) else 0
            dom = str(row.get("domain_id") or "")
            k = AnnotationKey(row_key=type(universe[0].row_key)(src, unit, tid), domain_id=dom) if universe else None
            if k is not None:
                ev = str(row.get("match_text") or row.get("text") or "").strip()
                det_evidence.setdefault(k, []).append(ev)

    ai_map: Dict[AnnotationKey, List[TopicAssignment]] = {}
    for item in ai:
        ak = AnnotationKey(row_key=item.row_key, domain_id=item.domain_id)
        ai_map.setdefault(ak, []).append(item)

    diffs: List[AssignmentDiff] = []
    for key in universe:
        det_ev = tuple(det_evidence.get(key, ()))
        ai_hits = ai_map.get(key, [])
        ai_spans: List[EvidenceSpan] = []
        for h in ai_hits:
            ai_spans.extend(h.evidence)
        ai_frame = ai_hits[0].frame_label if ai_hits else None

        if key in unavailable_keys:
            cat = "ai_unavailable"
        elif det_ev and ai_hits:
            cat = "both_positive"
        elif det_ev and not ai_hits:
            cat = "deterministic_only"
        elif not det_ev and ai_hits:
            cat = "ai_only"
        else:
            cat = "both_negative"

        diffs.append(
            AssignmentDiff(
                key=key,
                category=cat,  # type: ignore[arg-type]
                deterministic_evidence=det_ev,
                ai_evidence=tuple(ai_spans),
                ai_frame=ai_frame,
            )
        )
    return tuple(diffs)


def build_universe_diffs(
    corpus: Any,
    codebook: Any,
    deterministic_results: Mapping[str, Any],
    ai_assignments: Sequence[TopicAssignment],
    *,
    unavailable_keys: FrozenSet[AnnotationKey] = frozenset(),
) -> Tuple[AssignmentDiff, ...]:
    """Construct the frozen codable-row × domain comparison universe and diff both engines."""
    universe: List[AnnotationKey] = []
    for rk, sids in corpus.index.row_to_sentence_ids.items():
        if not any(sid in corpus.index.codable_ids for sid in sids):
            continue
        for dom in codebook.domains:
            universe.append(AnnotationKey(row_key=rk, domain_id=dom.id))
    return diff_assignments(
        deterministic_results,
        ai_assignments,
        universe=universe,
        unavailable_keys=unavailable_keys,
    )

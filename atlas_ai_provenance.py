"""Additive Provenance Manifest v2 and verification for ATLAS Local-AI.

Zero network imports. Preserves 100% of legacy ATLAS manifest fields so
AtlasEngine.verify_workbook_integrity() passes unchanged, while adding full
model digest, prompt version, grounding coverage, review summary, and AI sheet hashes.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from atlas_ai_features import GroundedCorpus, PROMPT_VERSION
from atlas_ai_types import (
    AssignmentDiff,
    Batch,
    CalibrationReport,
    CodebookV21,
    ComparisonMatrix,
    ConsensusFinding,
    Endpoint,
    GroupingSpec,
    ModelIdentity,
    ReportedPathway,
    TopicAssignment,
)
from atlas_engine import audit_digest, validate_manifest
from atlas_grounding import SEGMENTATION_VERSION

MANIFEST_V2_SCHEMA_VERSION = "2.0-local-ai"
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_ABS_PATH_RE = re.compile(r"(?:/[Uu]sers/[^/\s]+/|[Cc]:\\[Uu]sers\\[^\\\s]+\\)")


@dataclass(frozen=True)
class LocalAIRun:
    run_id: str
    corpus: GroundedCorpus
    codebook: CodebookV21
    model: ModelIdentity
    endpoint: Endpoint
    seed: int
    temperature: float
    topics_batch: Batch[TopicAssignment]
    rescue_batch: Optional[Batch[TopicAssignment]] = None
    consensus_batch: Optional[Batch[ConsensusFinding]] = None
    comparison_matrix: Optional[ComparisonMatrix] = None
    pathways_batch: Optional[Batch[ReportedPathway]] = None
    calibration_report: Optional[CalibrationReport] = None
    diffs: Tuple[AssignmentDiff, ...] = ()
    review_decisions: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    duplicate_summary: Optional[Mapping[str, Any]] = None
    grouping: Optional[GroupingSpec] = None
    snapshot_sha256: str = ""
    status: str = "complete"


def compute_snapshot_sha256(
    corpus: GroundedCorpus,
    codebook: CodebookV21,
    model: ModelIdentity,
    seed: int,
    temperature: float,
    *,
    grouping: Optional[GroupingSpec] = None,
    endpoint_url: str = "",
    deduplicate_public_comments: bool = False,
) -> str:
    grouping_canon = None
    if grouping is not None:
        grouping_canon = {
            "group_column": grouping.group_column,
            "wave_column": grouping.wave_column,
            "file_group_map": sorted(grouping.file_group_map.items()),
            "file_wave_map": sorted(grouping.file_wave_map.items()),
        }
    payload = {
        "corpus_sha256": corpus.corpus_sha256,
        "analysis_unit": corpus.analysis_unit,
        "codebook_sha256": codebook.canonical_sha256,
        "framing_preset": codebook.framing.preset.value,
        "framing_labels": [(lbl.label, lbl.definition) for lbl in codebook.framing.labels],
        "framing_anchor": codebook.framing.prompt_anchor,
        "grouping": grouping_canon,
        "deduplicate_public_comments": bool(deduplicate_public_comments),
        "endpoint_url": endpoint_url,
        "model_name": model.name,
        "model_digest": model.digest,
        "model_show_sha256": model.show_sha256,
        "seed": int(seed),
        "temperature": float(temperature),
        "segmentation_version": SEGMENTATION_VERSION,
        "prompt_version": PROMPT_VERSION,
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _legacy_manifest_base(deterministic_results: Mapping[str, Any]) -> Dict[str, Any]:
    file_hashes = dict(deterministic_results.get("file_hashes") or {})
    total_docs = int(deterministic_results.get("total_documents") or 0)
    domains_out: List[Dict[str, Any]] = []
    freq_df = deterministic_results.get("frequencies_df")
    if freq_df is not None and len(freq_df) > 0:
        for _, row in freq_df.iterrows():
            dom_id = str(row["domain_id"])
            docs_rep = int(row["documents_reporting"])
            turns = int(row["matching_turns"])
            prev = float(row["prevalence_pct"])
            digest = audit_digest(dom_id, docs_rep, total_docs, turns, prev, file_hashes)
            domains_out.append({
                "domain_id": dom_id,
                "domain_name": str(row["domain_name"]),
                "documents_reporting": docs_rep,
                "total_documents": total_docs,
                "matching_turns": turns,
                "prevalence_pct": prev,
                "audit_digest": digest,
            })
    return {
        "engine_version": "1.2-local-ai",
        "total_documents": total_docs,
        "group_by_source": bool(deterministic_results.get("group_by_source", False)),
        "file_hashes": file_hashes,
        "domains": domains_out,
    }


def _count_review_bucket(item_ids: Sequence[str], decisions: Mapping[str, Mapping[str, str]]) -> Dict[str, int]:
    kept = removed = edited = 0
    for iid in item_ids:
        dec = str(decisions.get(iid, {}).get("decision", "")).lower()
        if dec == "accepted":
            kept += 1
        elif dec == "edited":
            edited += 1
        elif dec == "rejected":
            removed += 1
    unreviewed = max(0, len(item_ids) - (kept + edited + removed))
    return {"kept": kept, "edited": edited, "removed": removed, "unreviewed": unreviewed}


def _review_summary(run: LocalAIRun) -> Dict[str, Any]:
    topic_ids = [a.assignment_id for a in run.topics_batch.accepted]
    cons_ids = [f.finding_id for f in (run.consensus_batch.accepted if run.consensus_batch else ())]
    pw_ids = [p.pathway_id for p in (run.pathways_batch.accepted if run.pathways_batch else ())]

    t_b = _count_review_bucket(topic_ids, run.review_decisions)
    c_b = _count_review_bucket(cons_ids, run.review_decisions)
    p_b = _count_review_bucket(pw_ids, run.review_decisions)

    reviewers = sorted({
        str(v.get("reviewer") or "").strip()
        for v in run.review_decisions.values()
        if str(v.get("reviewer") or "").strip()
    })
    timestamps = sorted(
        str(v.get("reviewed_at_utc") or "").strip()
        for v in run.review_decisions.values()
        if str(v.get("reviewed_at_utc") or "").strip()
    )

    kept_all = t_b["kept"] + c_b["kept"] + p_b["kept"]
    edited_all = t_b["edited"] + c_b["edited"] + p_b["edited"]
    removed_all = t_b["removed"] + c_b["removed"] + p_b["removed"]
    unrev_all = t_b["unreviewed"] + c_b["unreviewed"] + p_b["unreviewed"]
    return {
        "reviewed_total": kept_all + edited_all + removed_all,
        "kept": kept_all,
        "edited": edited_all,
        "removed": removed_all,
        "unreviewed": unrev_all,
        "per_feature": {
            "topics": t_b,
            "consensus": c_b,
            "pathways": p_b,
        },
        "reviewers": reviewers,
        "latest_reviewed_at_utc": timestamps[-1] if timestamps else "",
    }


def _safety_summary(run: LocalAIRun) -> Dict[str, Any]:
    per_feature: Dict[str, Optional[bool]] = {
        "topics": run.topics_batch.metadata.get("canary_passed"),
    }
    any_blocked = bool(run.topics_batch.metadata.get("blocked", False))
    for key, batch in (
        ("rescue", run.rescue_batch),
        ("consensus", run.consensus_batch),
        ("pathways", run.pathways_batch),
    ):
        if batch is not None:
            per_feature[key] = batch.metadata.get("canary_passed")
            if batch.metadata.get("blocked", False):
                any_blocked = True
    # Only True if topics canary passed AND no active feature failed or was left None when topics ran it
    checked_vals = [v for v in per_feature.values() if v is not None]
    all_passed = bool(checked_vals) and all(v is True for v in checked_vals) and (per_feature.get("topics") is True)
    return {
        "canary_passed": all_passed if checked_vals else None,
        "blocked": any_blocked,
        "per_feature": per_feature,
    }


def build_manifest_v2(
    deterministic_results: Mapping[str, Any],
    run: LocalAIRun,
    *,
    ai_sheet_hashes: Optional[Mapping[str, str]] = None,
    export_hashes: Optional[Mapping[str, str]] = None,
    existing_legacy_manifest: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Build additive Provenance Manifest v2 preserving all legacy AtlasEngine verification fields."""
    base = dict(existing_legacy_manifest) if existing_legacy_manifest is not None else _legacy_manifest_base(deterministic_results)

    accepted_counts = {
        "topics": len(run.topics_batch.accepted),
        "rescue": len(run.rescue_batch.accepted) if run.rescue_batch else 0,
        "consensus": len(run.consensus_batch.accepted) if run.consensus_batch else 0,
        "comparison_cells": len(run.comparison_matrix.cells) if run.comparison_matrix else 0,
        "pathways": len(run.pathways_batch.accepted) if run.pathways_batch else 0,
    }
    quarantined_counts = {
        "topics": len(run.topics_batch.quarantined),
        "rescue": len(run.rescue_batch.quarantined) if run.rescue_batch else 0,
        "consensus": len(run.consensus_batch.quarantined) if run.consensus_batch else 0,
        "pathways": len(run.pathways_batch.quarantined) if run.pathways_batch else 0,
    }

    cal_summary = None
    if run.calibration_report is not None:
        first_m = next(iter(run.calibration_report.per_label.values()), None)
        cal_summary = {
            "universe_size": run.calibration_report.universe_size,
            "n_paired": first_m.n_paired if first_m is not None else 0,
            "missing_ai": first_m.missing_ai if first_m is not None else 0,
            "abstained_ai": first_m.abstained_ai if first_m is not None else 0,
            "quarantined_ai": first_m.quarantined_ai if first_m is not None else 0,
            "overall_kappa": run.calibration_report.overall_kappa,
            "overall_kappa_reason": run.calibration_report.overall_kappa_reason,
            "macro_f1": run.calibration_report.macro_f1,
            "micro_f1": run.calibration_report.micro_f1,
            "disagreement_count": len(run.calibration_report.disagreements),
        }

    grouping_cfg = None
    if run.grouping is not None:
        grouping_cfg = {
            "group_column": run.grouping.group_column,
            "wave_column": run.grouping.wave_column,
            "file_group_map": dict(run.grouping.file_group_map),
            "file_wave_map": dict(run.grouping.file_wave_map),
        }

    downstream_hashes: Dict[str, Dict[str, Any]] = {}
    per_feature_gen: Dict[str, Any] = {}
    observed_num_ctx: set[int] = set()
    observed_num_predict: set[int] = set()

    def _collect_gen(feat_key: str, batch: Any) -> None:
        g = batch.metadata.get("generation_options") if isinstance(batch.metadata, Mapping) else None
        if isinstance(g, Mapping):
            per_feature_gen[feat_key] = dict(g)
            for v in g.get("num_ctx_values") or ():
                observed_num_ctx.add(int(v))
            for v in g.get("num_predict_values") or ():
                observed_num_predict.add(int(v))

    _collect_gen("topics", run.topics_batch)
    for feat_key, batch in (
        ("rescue", run.rescue_batch),
        ("consensus", run.consensus_batch),
        ("pathways", run.pathways_batch),
    ):
        if batch is not None:
            _collect_gen(feat_key, batch)
            downstream_hashes[feat_key] = {
                "prompt_sha256": str(batch.metadata.get("prompt_sha256") or ""),
                "request_hashes": list(batch.metadata.get("request_hashes") or ()),
                "response_hashes": list(batch.metadata.get("response_hashes") or ()),
            }

    base["local_ai"] = {
        "schema_version": MANIFEST_V2_SCHEMA_VERSION,
        "engine_revision": "1.2-local-ai",
        "run_id": run.run_id,
        "status": run.status,
        "snapshot_sha256": run.snapshot_sha256 or compute_snapshot_sha256(
            run.corpus,
            run.codebook,
            run.model,
            run.seed,
            run.temperature,
            grouping=run.grouping,
            endpoint_url=run.endpoint.canonical_url,
            deduplicate_public_comments=(run.duplicate_summary is not None),
        ),
        "segmentation_version": run.corpus.index.version,
        "prompt_version": str(run.topics_batch.metadata.get("prompt_version") or PROMPT_VERSION),
        "prompt_location": "atlas_ai_features.py",
        "prompt_sha256": str(run.topics_batch.metadata.get("prompt_sha256") or ""),
        "corpus_sha256": run.corpus.corpus_sha256,
        "codebook_sha256": run.codebook.canonical_sha256,
        "codebook_version": run.codebook.version,
        "framing_preset": run.codebook.framing.preset.value,
        "analysis_unit": run.corpus.analysis_unit,
        "grouping": grouping_cfg,
        "model": {
            "name": run.model.name,
            "digest": run.model.digest,
            "show_sha256": run.model.show_sha256,
            "parameter_size": run.model.parameter_size,
            "quantization_level": run.model.quantization_level,
            "family": run.model.family,
            "ollama_version": run.model.ollama_version,
            "is_local_verified": bool(run.model.is_local_verified),
        },
        "endpoint": {
            "canonical_url": run.endpoint.canonical_url,
            "is_loopback": bool(run.endpoint.is_loopback),
            "allow_internal": bool(run.endpoint.allow_internal),
            "network_check": "not_checked",
        },
        "generation": {
            "seed": int(run.seed),
            "temperature": float(run.temperature),
            "num_ctx_default": 4096,
            "num_predict_default": 512,
            "num_predict_consensus": 1024,
            "observed_num_ctx_values": sorted(observed_num_ctx) if observed_num_ctx else [4096],
            "observed_num_predict_values": sorted(observed_num_predict) if observed_num_predict else [512],
            "per_feature": per_feature_gen,
        },
        "safety": _safety_summary(run),
        "duplicate_summary": dict(run.duplicate_summary) if run.duplicate_summary is not None else None,
        "accepted_counts": accepted_counts,
        "quarantined_counts": quarantined_counts,
        "request_hashes": list(run.topics_batch.metadata.get("request_hashes") or ()),
        "response_hashes": list(run.topics_batch.metadata.get("response_hashes") or ()),
        "downstream_hashes": downstream_hashes,
        "review_summary": _review_summary(run),
        "review_decisions": {k: dict(v) for k, v in run.review_decisions.items()},
        "calibration_summary": cal_summary,
        "ai_sheet_hashes": dict(ai_sheet_hashes or {}),
        "export_hashes": dict(export_hashes or {}),
    }
    return base


def verify_manifest_v2(
    manifest: Mapping[str, Any],
    *,
    corpus: GroundedCorpus,
) -> Tuple[bool, List[str]]:
    """Validate Manifest v2 schema, corpus/source hashes, model digests, and path hygiene."""
    errors: List[str] = []
    if not isinstance(manifest, Mapping):
        return False, ["Manifest must be a mapping."]

    local_ai = manifest.get("local_ai")
    if not isinstance(local_ai, Mapping):
        return False, ["Manifest missing 'local_ai' section."]

    schema_ver = local_ai.get("schema_version")
    if schema_ver != MANIFEST_V2_SCHEMA_VERSION:
        errors.append(f"Unsupported local_ai schema_version: {schema_ver!r} (expected {MANIFEST_V2_SCHEMA_VERSION!r}).")

    # Legacy manifest check if legacy fields present
    if "domains" in manifest and "file_hashes" in manifest:
        leg_errs, _ = validate_manifest(dict(manifest))
        errors.extend(leg_errs)

    if local_ai.get("corpus_sha256") != corpus.corpus_sha256:
        errors.append("Manifest corpus_sha256 does not match grounded corpus.")

    man_files = manifest.get("file_hashes") or {}
    for src_id, expected_sha in corpus.file_hashes.items():
        if man_files.get(src_id) != expected_sha:
            errors.append(f"Source file hash mismatch for {src_id!r}.")

    model_info = local_ai.get("model")
    if not isinstance(model_info, Mapping):
        errors.append("Manifest local_ai.model missing.")
    else:
        for field_name in ("digest", "show_sha256"):
            val = str(model_info.get(field_name) or "")
            if not _HEX64_RE.fullmatch(val):
                errors.append(f"Manifest local_ai.model.{field_name} is not a valid 64-hex SHA-256.")
        if model_info.get("is_local_verified") is not True:
            errors.append("Manifest local_ai.model.is_local_verified must be True.")

    raw_str = json.dumps(dict(manifest), ensure_ascii=False)
    if _ABS_PATH_RE.search(raw_str):
        errors.append("Manifest leaks an absolute local filesystem path.")

    return (len(errors) == 0), errors

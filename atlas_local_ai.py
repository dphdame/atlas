"""High-level Local-AI orchestration & immutable hash-bound run snapshots for ATLAS."""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import shutil
import uuid
from typing import Any, Callable, Dict, FrozenSet, List, Literal, Mapping, Optional, Sequence

from atlas_calibration import build_universe_diffs, calibrate
from atlas_ai_features import (
    GroundedCorpus,
    build_comparison_matrix,
    build_grounded_corpus,
    code_topics,
    deduplicate_comments,
    extract_consensus,
    extract_reported_pathways,
    format_consensus_summary,
    rescue_uncoded,
)
from atlas_ai_provenance import LocalAIRun, compute_snapshot_sha256
from atlas_ai_types import (
    Annotation,
    AnnotationKey,
    Batch,
    CalibrationReport,
    CodebookV21,
    GroupingSpec,
    ModelIdentity,
    Quarantine,
)
from atlas_llm_client import (
    AtlasLLMClient,
    CloudModelRejectedError,
    DEFAULT_OLLAMA_ENDPOINT,
    EndpointPolicyError,
    LLMTransportError,
    ModelMutationError,
)


_MD_ESCAPE_RE = re.compile(r"([\\`*_\[\]()!<>#|~])")


def escape_untrusted_markdown(text: str) -> str:
    """Escape untrusted transcript/model text so Markdown links, images, or HTML never render."""
    cleaned = " ".join(str(text or "").splitlines()).strip()
    return _MD_ESCAPE_RE.sub(r"\\\1", cleaned)


def compute_ui_calibration(
    run: LocalAIRun,
    rows: Sequence[Mapping[str, Any]],
) -> CalibrationReport:
    """Calibrate human annotations against a LocalAIRun preserving missing/abstained/quarantined statuses."""
    failed_row_ids: set[str] = set()
    quarantined_row_prefixes: set[str] = set()
    for q in run.topics_batch.quarantined:
        if q.reason_code in ("inference_error", "malformed_assignments_list", "model_digest_mutated", "security_policy_error"):
            failed_row_ids.add(q.claim_id)
        elif ":t" in q.claim_id:
            quarantined_row_prefixes.add(q.claim_id.rsplit(":i", 1)[0])

    ai_lookup: Dict[tuple[str, int, str], str] = {
        (a.row_key.source_id, a.row_key.turn_id, a.domain_id): a.frame_label
        for a in run.topics_batch.accepted
    }
    if run.rescue_batch and not run.rescue_batch.metadata.get("blocked"):
        for a in run.rescue_batch.accepted:
            ai_lookup.setdefault((a.row_key.source_id, a.row_key.turn_id, a.domain_id), a.frame_label)

    human_labels_raw = {str(r.get("label") or "").strip() for r in rows if str(r.get("label") or "").strip()}
    binary_mode = bool(human_labels_raw) and (human_labels_raw <= {"present", "absent"})

    univ: List[AnnotationKey] = []
    h_anns: List[Annotation] = []
    a_anns: List[Annotation] = []
    seen_keys: set[AnnotationKey] = set()
    run_unavailable = run.status in ("blocked", "unavailable") or bool(run.topics_batch.metadata.get("blocked"))

    # Precompute unambiguous basename -> source_id map so analysts may write either
    # "uploads/survey.csv" or "survey.csv" when no two uploaded files share a basename.
    from pathlib import Path as _Path
    base_to_srcs: Dict[str, set[str]] = {}
    for rk in run.corpus.index.row_to_sentence_ids:
        base_to_srcs.setdefault(_Path(rk.source_id).name, set()).add(rk.source_id)
    unambiguous_base = {b: next(iter(ss)) for b, ss in base_to_srcs.items() if len(ss) == 1}

    for r in rows:
        src = str(r.get("source_id") or "").strip()
        try:
            tid = int(r["turn_id"])
        except (KeyError, TypeError, ValueError):
            continue
        dom_id = str(r.get("domain_id") or "").strip()
        h_lbl = str(r.get("label") or "").strip()
        if not dom_id or not h_lbl:
            continue
        rk_match = next(
            (
                rk
                for rk in run.corpus.index.row_to_sentence_ids
                if rk.source_id == src and rk.turn_id == tid
            ),
            None,
        )
        if rk_match is None:
            resolved_src = unambiguous_base.get(_Path(src).name)
            if resolved_src is not None:
                rk_match = next(
                    (
                        rk
                        for rk in run.corpus.index.row_to_sentence_ids
                        if rk.source_id == resolved_src and rk.turn_id == tid
                    ),
                    None,
                )
        if rk_match is None:
            continue
        ak = AnnotationKey(rk_match, dom_id)
        if ak in seen_keys:
            raise ValueError(f"Duplicate human calibration key: {ak!r}")
        seen_keys.add(ak)
        univ.append(ak)
        h_anns.append(Annotation(ak, h_lbl, status="present"))

        row_err_id = f"{rk_match.source_id}:{rk_match.turn_id}"
        row_q_prefix = f"{rk_match.source_id}:t{rk_match.turn_id}"
        ai_val = ai_lookup.get((rk_match.source_id, rk_match.turn_id, dom_id))
        if run_unavailable or row_err_id in failed_row_ids:
            a_anns.append(Annotation(ak, None, status="missing"))
        elif ai_val is not None:
            a_anns.append(Annotation(ak, "present" if binary_mode else ai_val, status="present"))
        elif row_q_prefix in quarantined_row_prefixes:
            a_anns.append(Annotation(ak, None, status="quarantined"))
        elif binary_mode:
            a_anns.append(Annotation(ak, "absent", status="present"))
        else:
            a_anns.append(Annotation(ak, None, status="abstained"))

    lbls = ["present", "absent"] if binary_mode else list(dict.fromkeys([f.label for f in run.codebook.framing.labels]))
    return calibrate(h_anns, a_anns, universe=univ, labels=lbls)


def run_local_ai_pipeline(
    turns: Sequence[Mapping[str, Any]],
    file_hashes: Mapping[str, str],
    codebook: CodebookV21,
    *,
    deterministic_results: Optional[Mapping[str, Any]] = None,
    model_name: str = "qwen2.5:14b",
    endpoint: str = DEFAULT_OLLAMA_ENDPOINT,
    analysis_unit: Literal["group", "individual"] = "individual",
    grouping: Optional[GroupingSpec] = None,
    seed: int = 20261122,
    temperature: float = 0.0,
    enable_rescue: bool = False,
    enable_consensus: bool = True,
    enable_comparison: bool = True,
    enable_pathways: bool = True,
    run_injection_canary: bool = True,
    deduplicate_public_comments: bool = False,
    client: Optional[AtlasLLMClient] = None,
    progress_cb: Optional[Callable[[str, int, int], None]] = None,
) -> LocalAIRun:
    """Execute explicit opt-in Local-AI pipeline and return an immutable hash-bound LocalAIRun."""
    effective_turns = list(turns)
    duplicate_summary: Optional[Mapping[str, Any]] = None
    if deduplicate_public_comments and effective_turns:
        all_roots = [r for d in codebook.domains for r in (*d.roots_en, *d.roots_es)]
        dedup_input = [{"id": str(i), "text": str(t.get("text") or "")} for i, t in enumerate(effective_turns)]
        dedup = deduplicate_comments(dedup_input, active_roots=all_roots)
        keep_indices = {int(item["id"]) for item in dedup["distinct_comments"]}
        effective_turns = [t for i, t in enumerate(effective_turns) if i in keep_indices]
        duplicate_summary = {
            "total_submitted": dedup["total_submitted"],
            "distinct_count": dedup["distinct_count"],
            "exact_duplicate_count": dedup["exact_duplicate_count"],
            "proposed_near_repeat_count": len(dedup["proposed_near_repeats"]),
        }

    corpus = build_grounded_corpus(effective_turns, file_hashes, analysis_unit=analysis_unit)
    llm_client = client if client is not None else AtlasLLMClient(endpoint)
    model: ModelIdentity = llm_client.inspect_model(model_name)

    def _cb(stage: str):
        if progress_cb is None:
            return None
        return lambda cur, tot: progress_cb(stage, cur, tot)

    snap_sha = compute_snapshot_sha256(
        corpus,
        codebook,
        model,
        seed,
        temperature,
        grouping=grouping,
        endpoint_url=llm_client.endpoint.canonical_url,
        deduplicate_public_comments=deduplicate_public_comments,
    )

    codable_row_keys = [
        rk
        for rk, sids in corpus.index.row_to_sentence_ids.items()
        if any(sid in corpus.index.codable_ids for sid in sids)
    ]
    all_universe_keys: FrozenSet[AnnotationKey] = frozenset(
        AnnotationKey(row_key=rk, domain_id=dom.id)
        for rk in codable_row_keys
        for dom in codebook.domains
    )

    try:
        topics_batch = code_topics(
            corpus,
            codebook,
            client=llm_client,
            model=model,
            seed=seed,
            temperature=temperature,
            run_injection_canary=run_injection_canary,
            progress_cb=_cb("topics"),
        )

        rescue_batch = None
        if enable_rescue and deterministic_results is not None and not topics_batch.metadata.get("blocked"):
            rescue_batch = rescue_uncoded(
                corpus,
                deterministic_results,
                codebook,
                client=llm_client,
                model=model,
                seed=seed,
                temperature=temperature,
                run_injection_canary=run_injection_canary,
                progress_cb=_cb("rescue"),
            )

        # Deduplicate (row_key, domain_id) so rescue never duplicates primary AI assignments or inflates counts
        seen_pairs: set[tuple[Any, str]] = {(a.row_key, a.domain_id) for a in topics_batch.accepted}
        dedup_rescue = []
        if rescue_batch and not rescue_batch.metadata.get("blocked"):
            for a in rescue_batch.accepted:
                pair = (a.row_key, a.domain_id)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    dedup_rescue.append(a)
        combined_assignments = tuple(topics_batch.accepted) + tuple(dedup_rescue)

        consensus_batch = None
        if enable_consensus and combined_assignments and not topics_batch.metadata.get("blocked"):
            consensus_batch = extract_consensus(
                corpus,
                combined_assignments,
                client=llm_client,
                model=model,
                seed=seed,
                temperature=temperature,
                run_injection_canary=run_injection_canary,
            )

        comparison_matrix = None
        if enable_comparison and grouping is not None and combined_assignments:
            comparison_matrix = build_comparison_matrix(
                corpus,
                combined_assignments,
                grouping,
                analysis_unit=analysis_unit,
                client=llm_client,
                model=model,
                seed=seed,
                temperature=temperature,
            )

        pathways_batch = None
        if enable_pathways and combined_assignments and not topics_batch.metadata.get("blocked"):
            pathways_batch = extract_reported_pathways(
                corpus,
                combined_assignments,
                client=llm_client,
                model=model,
                seed=seed,
                temperature=temperature,
                run_injection_canary=run_injection_canary,
            )

        # Final post-run model identity verification: catch any digest mutation that occurred during
        # any stage or malformed final response before any accepted results are returned!
        if hasattr(llm_client, "verify_model_unchanged"):
            llm_client.verify_model_unchanged(model)
    except (ModelMutationError, CloudModelRejectedError, EndpointPolicyError) as exc:
        reason = "model_digest_mutated" if isinstance(exc, ModelMutationError) else "security_policy_error"
        invalid_topics = Batch(
            accepted=(),
            quarantined=(Quarantine("pipeline", reason, "", str(exc)),),
            total_attempted=0,
            status="unavailable",
            metadata={"blocked": True, "canary_passed": False, "invalidated_reason": str(exc)},
        )
        diffs = ()
        if deterministic_results is not None:
            diffs = build_universe_diffs(
                corpus,
                codebook,
                deterministic_results,
                (),
                unavailable_keys=all_universe_keys,
            )
        return LocalAIRun(
            run_id=f"local_ai_{uuid.uuid4().hex[:10]}",
            corpus=corpus,
            codebook=codebook,
            model=model,
            endpoint=llm_client.endpoint,
            seed=seed,
            temperature=temperature,
            topics_batch=invalid_topics,
            rescue_batch=None,
            consensus_batch=None,
            comparison_matrix=None,
            pathways_batch=None,
            diffs=diffs,
            duplicate_summary=duplicate_summary,
            grouping=grouping,
            snapshot_sha256=snap_sha,
            status="unavailable",
        )

    # Identify row×domain keys where AI was unavailable (blocked, batch unavailable, or row-level inference failure)
    if topics_batch.metadata.get("blocked") or topics_batch.status == "unavailable":
        unavailable_keys = all_universe_keys
    else:
        failed_row_ids = {
            q.claim_id
            for q in topics_batch.quarantined
            if q.reason_code in ("inference_error", "malformed_assignments_list", "model_digest_mutated", "security_policy_error")
        }
        accepted_pair_set = {(a.row_key, a.domain_id) for a in combined_assignments}
        unavailable_keys = frozenset(
            AnnotationKey(row_key=rk, domain_id=dom.id)
            for rk in codable_row_keys
            if f"{rk.source_id}:{rk.turn_id}" in failed_row_ids
            for dom in codebook.domains
            if (rk, dom.id) not in accepted_pair_set
        )

    diffs = ()
    if deterministic_results is not None:
        diffs = build_universe_diffs(
            corpus,
            codebook,
            deterministic_results,
            combined_assignments,
            unavailable_keys=unavailable_keys,
        )

    all_batches = [b for b in (topics_batch, rescue_batch, consensus_batch, pathways_batch) if b is not None]
    any_blocked = any(bool(b.metadata.get("blocked")) for b in all_batches)
    if any_blocked:
        status = "blocked"
    elif topics_batch.status == "unavailable":
        status = "unavailable"
    elif any(b.status in ("partial", "unavailable") for b in all_batches):
        status = "partial"
    else:
        status = topics_batch.status

    return LocalAIRun(
        run_id=f"local_ai_{uuid.uuid4().hex[:10]}",
        corpus=corpus,
        codebook=codebook,
        model=model,
        endpoint=llm_client.endpoint,
        seed=seed,
        temperature=temperature,
        topics_batch=topics_batch,
        rescue_batch=rescue_batch,
        consensus_batch=consensus_batch,
        comparison_matrix=comparison_matrix,
        pathways_batch=pathways_batch,
        diffs=diffs,
        duplicate_summary=duplicate_summary,
        grouping=grouping,
        snapshot_sha256=snap_sha,
        status=status,
    )


# ------------------------------------------------------------------------------
# Plain-English Streamlit UI Tab ("AI Helper (On This Computer)")
# ------------------------------------------------------------------------------
_FRAMING_UI_CHOICES = {
    "For or against (Stance)": "stance",
    "What helped and what got in the way (Barriers vs. Facilitators)": "barriers_vs_facilitators",
    "Whether things got better or worse (compared with before)": "change_over_time",
    "Positive vs. negative experience (Experience Direction)": "experience_direction",
    "Make your own sorting rules (Custom)": "custom",
}

_DIFF_PLAIN_LABELS = {
    "both_positive": "Both matched",
    "ai_only": "AI helper only",
    "deterministic_only": "Word list only",
    "both_negative": "Neither matched",
    "ai_unavailable": "AI helper unavailable",
}

_STARTER_UI_CHOICES = {
    "Use active sidebar themes": None,
    "General Program or Service Evaluation": "config/local_ai_starters/program_service_evaluation.yaml",
    "Implementation Barriers & Facilitators": "config/local_ai_starters/implementation_barriers_facilitators.yaml",
    "Public Comments & Stakeholder Feedback": "config/local_ai_starters/public_comments_feedback.yaml",
    "User & Stakeholder Interviews": "config/local_ai_starters/user_stakeholder_interviews.yaml",
}


def render_local_ai_tab(
    *,
    repo_root: Any,
    deterministic_results: Optional[Mapping[str, Any]] = None,
    codebook_bytes: Optional[bytes] = None,
    group_mode: bool = False,
    deterministic_engine: Any = None,
    snapshot_fingerprint: str = "",
) -> None:
    """Render strictly opt-in Local-AI tab in Grade 6-7 plain English (zero auto-inference)."""
    import json
    import tempfile
    from dataclasses import replace
    from pathlib import Path
    import pandas as pd
    import streamlit as st

    import atlas_ai_codebook as cb_mod
    import atlas_ai_exports as exp_mod
    import atlas_calibration as cal_mod
    from atlas_ai_types import Annotation, AnnotationKey

    st.markdown("### AI Helper (Runs on This Computer)")
    st.caption(
        "The AI helper is optional. When you click Run, ATLAS sends text only to the local address on this "
        "computer and refuses any other AI address unless you turn on an internal server setting. "
        "ATLAS does not check your computer's internet or firewall settings. Every quote is copied "
        "word-for-word from your files by sentence number."
    )

    if deterministic_results is None or not deterministic_results.get("file_hashes"):
        st.info(
            "Load your files (or built-in sample) in the left sidebar and click **Run Analysis** first. "
            "Then return here to run the optional AI helper on your loaded text."
        )
        return

    # 1. Explicit opt-in connection check (zero network calls until clicked!)
    c_conn, c_model = st.columns([1, 2])
    with c_conn:
        if st.button("Check AI Helper on This Computer", key="local_ai_check_btn"):
            try:
                client = AtlasLLMClient(DEFAULT_OLLAMA_ENDPOINT, timeout_s=10.0)
                models = client.list_models()
                names = [str(m.get("name") or "") for m in models if m.get("name")]
                st.session_state["local_ai_models"] = names
                st.session_state["local_ai_conn_error"] = None
            except LLMTransportError:
                st.session_state["local_ai_models"] = []
                st.session_state["local_ai_conn_error"] = (
                    "The AI helper is not set up or running on this computer yet. "
                    "ATLAS still works completely without it. Start Ollama on this computer and click Check again."
                )

    conn_err = st.session_state.get("local_ai_conn_error")
    avail_models = st.session_state.get("local_ai_models") or []
    with c_model:
        if conn_err:
            st.warning(conn_err)
        elif avail_models:
            st.success(f"AI helper ready on this computer ({len(avail_models)} local model(s) found).")
        else:
            st.info("Click **Check AI Helper on This Computer** to detect local models before running.")

    if not avail_models:
        return

    model_choice = st.selectbox(
        "Choose a local AI model",
        options=avail_models,
        key="local_ai_model_select",
    )

    # 2. General-purpose theme library & sorting rules
    st.markdown("#### 1. Choose Plain-English Themes & How to Sort What People Said")
    col_lib, col_frame = st.columns(2)
    with col_lib:
        starter_label = st.selectbox(
            "Theme library for the AI helper",
            options=list(_STARTER_UI_CHOICES.keys()),
            key="local_ai_starter_select",
        )
        custom_yaml_upload = st.file_uploader(
            "Or upload a plain-English theme file (.yaml)",
            type=["yaml", "yml"],
            key="local_ai_yaml_upload",
        )
    with col_frame:
        frame_ui_label = st.selectbox(
            "How to sort what people said",
            options=list(_FRAMING_UI_CHOICES.keys()),
            key="local_ai_framing_select",
        )
        frame_key = _FRAMING_UI_CHOICES[frame_ui_label]
        custom_labels_raw = ""
        if frame_key == "custom":
            custom_labels_raw = st.text_area(
                "Make your own sorting rules (one per line: label | one-sentence rule)",
                value=(
                    "helped_most | The speaker names something that directly solved a problem for them.\n"
                    "needs_fix | The speaker names something that broke, stalled, or needs to be changed."
                ),
                key="local_ai_custom_framing_text",
            )

    # 3. Choose which of the 4 capabilities to run + optional group/period mapping
    st.markdown("#### 2. Choose What You Want the AI Helper to Check")
    o1, o2, o3, o4 = st.columns(4)
    with o1:
        opt_rescue = st.checkbox("Check uncoded lines too", value=False, key="local_ai_opt_rescue")
    with o2:
        opt_consensus = st.checkbox("Shared views & different views", value=True, key="local_ai_opt_consensus")
    with o3:
        opt_compare = st.checkbox("Compare groups or time periods", value=True, key="local_ai_opt_compare")
    with o4:
        opt_pathways = st.checkbox("What people said led to what", value=True, key="local_ai_opt_pathways")

    file_hashes = dict(deterministic_results.get("file_hashes") or {})
    source_names = sorted(file_hashes.keys())
    file_group_map: dict[str, str] = {}
    file_wave_map: dict[str, str] = {}
    if opt_compare and source_names:
        with st.expander("Assign each file to a group or time period (optional)", expanded=False):
            for sname in source_names:
                gc1, gc2 = st.columns(2)
                with gc1:
                    file_group_map[sname] = st.text_input(
                        f"Group label for {sname}",
                        value=Path(sname).stem,
                        key=f"local_ai_grp_{sname}",
                    ).strip()
                with gc2:
                    file_wave_map[sname] = st.text_input(
                        f"Time period for {sname}",
                        value="Wave 1",
                        key=f"local_ai_wave_{sname}",
                    ).strip()

    opt_dedup = st.checkbox(
        "Public comments mode: count exact form-letter copies once (reports distinct vs. submitted)",
        value=(starter_label == "Public Comments & Stakeholder Feedback"),
        key="local_ai_opt_dedup",
    )
    opt_canary = st.checkbox(
        "Run hidden safety test sentence for every AI step (required to include AI sections in the main report)",
        value=True,
        key="local_ai_opt_canary",
    )

    # Build full UI fingerprint binding sidebar state + all Local-AI settings (stale-run invalidation)
    custom_yaml_sha = (
        hashlib.sha256(custom_yaml_upload.getvalue()).hexdigest()
        if custom_yaml_upload is not None
        else ""
    )
    full_ui_fp = hashlib.sha256(
        json.dumps(
            {
                "sidebar_fp": snapshot_fingerprint,
                "group_mode": bool(group_mode),
                "model_choice": model_choice,
                "starter_label": starter_label,
                "custom_yaml_sha": custom_yaml_sha,
                "frame_key": frame_key,
                "custom_labels_raw": custom_labels_raw,
                "opt_rescue": bool(opt_rescue),
                "opt_consensus": bool(opt_consensus),
                "opt_compare": bool(opt_compare),
                "opt_pathways": bool(opt_pathways),
                "opt_dedup": bool(opt_dedup),
                "opt_canary": bool(opt_canary),
                "file_group_map": sorted(file_group_map.items()),
                "file_wave_map": sorted(file_wave_map.items()),
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()

    # Build turns list from deterministic tagged_turns_df
    tagged_df = deterministic_results.get("tagged_turns_df")
    turns_list = []
    if tagged_df is not None and len(tagged_df) > 0:
        for i, row in tagged_df.iterrows():
            src = str(row.get("source_id") or "")
            unit = str(row.get("unit_id") or src)
            ln = row.get("line_number")
            tid = int(ln) if (ln is not None and str(ln).strip().isdigit()) else int(i) + 1
            turns_list.append({
                "source_id": src,
                "unit_id": unit,
                "turn_id": tid,
                "speaker": str(row.get("speaker") or "Participant"),
                "text": str(row.get("text") or ""),
                "evidence_type": str(row.get("evidence_type") or "participant_turn"),
                "line_number": tid,
            })

    # Explicit Run button
    if st.button("Run AI Helper Analysis", type="primary", key="local_ai_run_btn"):
        try:
            used_separate_library = False
            if custom_yaml_upload is not None:
                cb_raw = custom_yaml_upload.getvalue()
                used_separate_library = True
            elif _STARTER_UI_CHOICES[starter_label] is not None:
                cb_raw = (Path(repo_root) / _STARTER_UI_CHOICES[starter_label]).read_bytes()
                used_separate_library = True
            elif codebook_bytes:
                cb_raw = codebook_bytes
            else:
                cb_raw = (Path(repo_root) / "config/local_ai_starters/program_service_evaluation.yaml").read_bytes()
                used_separate_library = True

            cb = cb_mod.load_codebook(cb_raw)
            if frame_key == "custom":
                parsed_custom = []
                for line in custom_labels_raw.splitlines():
                    if "|" in line:
                        l_id, l_def = line.split("|", 1)
                        parsed_custom.append({"label": l_id.strip(), "definition": l_def.strip()})
                framing = cb_mod.build_custom_framing(parsed_custom)
            else:
                framing = cb_mod.get_framing_preset(frame_key)
            cb = replace(cb, framing=framing)

            # Same-library guard (+ deduplicate before word-list counts when public-comments mode is ON!)
            aligned_det = deterministic_results
            det_turns_for_word_list = turns_list
            if opt_dedup and turns_list:
                all_roots = [r for d in cb.domains for r in (*d.roots_en, *d.roots_es)]
                dd = deduplicate_comments(
                    [{"id": str(i), "text": str(t.get("text") or "")} for i, t in enumerate(turns_list)],
                    active_roots=all_roots,
                )
                keep_idx = {int(item["id"]) for item in dd["distinct_comments"]}
                det_turns_for_word_list = [t for i, t in enumerate(turns_list) if i in keep_idx]

            if used_separate_library or opt_dedup:
                from atlas_engine import AtlasEngine
                tmp_cb_dir = Path(tempfile.mkdtemp(prefix="atlas_ai_cb_"))
                try:
                    tmp_cb_p = tmp_cb_dir / "active_ai_codebook.yaml"
                    tmp_cb_p.write_bytes(cb_raw)
                    aligned_eng = AtlasEngine(str(tmp_cb_p))
                    aligned_det = aligned_eng.process_turns(
                        det_turns_for_word_list,
                        file_hashes,
                        group_by_source=bool(group_mode),
                    )
                finally:
                    shutil.rmtree(tmp_cb_dir, ignore_errors=True)

            grouping = GroupingSpec(file_group_map=file_group_map, file_wave_map=file_wave_map) if opt_compare else None
            prog = st.progress(0.0, text="The AI helper is reading your files...")

            def _on_prog(stage: str, cur: int, tot: int) -> None:
                frac = min(1.0, cur / max(1, tot))
                prog.progress(frac, text=f"The AI helper is reading item {cur} of {tot} ({stage})...")

            run = run_local_ai_pipeline(
                turns_list,
                file_hashes,
                cb,
                deterministic_results=aligned_det,
                model_name=model_choice,
                analysis_unit="group" if group_mode else "individual",
                grouping=grouping,
                enable_rescue=opt_rescue,
                enable_consensus=opt_consensus,
                enable_comparison=opt_compare,
                enable_pathways=opt_pathways,
                run_injection_canary=opt_canary,
                deduplicate_public_comments=opt_dedup,
                progress_cb=_on_prog,
            )
            prog.empty()
            st.session_state["local_ai_run"] = run
            st.session_state["local_ai_aligned_det"] = aligned_det
            st.session_state["local_ai_active_cb_bytes"] = cb_raw
            st.session_state["local_ai_reviews"] = {}
            st.session_state["local_ai_calibration_report"] = None
            st.session_state["local_ai_calibration_run_id"] = None
            st.session_state["local_ai_export_cache"] = None
            st.session_state["local_ai_run_fp"] = full_ui_fp
            st.session_state["local_ai_run_error"] = None
        except Exception as exc:
            st.session_state["local_ai_run_error"] = (
                f"The AI helper could not finish ({exc}). Your word-list results remain safe and unchanged."
            )

    if st.session_state.get("local_ai_run_error"):
        st.error(st.session_state["local_ai_run_error"])

    run: Optional[LocalAIRun] = st.session_state.get("local_ai_run")
    if run is None:
        return

    if st.session_state.get("local_ai_run_fp") != full_ui_fp:
        st.warning("Your files or AI helper settings changed since this run. Click **Run AI Helper Analysis** to refresh.")
        return

    if run.status == "blocked":
        st.error(
            "Safety check did not pass for this batch, so AI suggestions are blocked and hidden from counts. "
            "Try another local model or clean the input files, then run again."
        )
        return

    if run.status == "unavailable":
        st.error(
            "The AI helper became unavailable or the local model changed during this run, so AI results were held back. "
            "Your word-list results remain safe and unchanged. Click **Run AI Helper Analysis** to retry."
        )
        return

    if run.status == "partial":
        st.warning(
            "Some AI helper steps could not finish for every line. Unfinished lines are marked unavailable rather than "
            "treated as negative. Check the Quote Check tab for details."
        )

    # Human review metadata (initials required before Keep/Remove counts enter main report)
    rev_state: dict[str, dict[str, str]] = st.session_state.setdefault("local_ai_reviews", {})
    reviewer_initials = st.text_input(
        "Reviewer initials (recorded with every Keep / Remove decision in the report appendix)",
        value=st.session_state.get("local_ai_reviewer_initials", ""),
        placeholder="e.g., VC",
        key="local_ai_reviewer_initials",
    ).strip()

    def _record_decision(item_id: str, choice_label: str, *, edited_frame: str = "") -> None:
        if choice_label == "Unreviewed":
            rev_state.pop(item_id, None)
            return
        dec_code = "edited" if (choice_label == "Keep" and edited_frame) else ("accepted" if choice_label == "Keep" else "rejected")
        prev = rev_state.get(item_id)
        # Preserve original reviewer initials and timestamp unless this item's actual decision or edited label changed!
        if prev is not None and prev.get("decision") == dec_code and prev.get("edited_frame", "") == edited_frame:
            return
        ts = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        entry = {
            "decision": dec_code,
            "reviewer": reviewer_initials or "Unassigned",
            "reviewed_at_utc": ts,
        }
        if edited_frame:
            entry["edited_frame"] = edited_frame
        rev_state[item_id] = entry

    unit_kind = "comment" if run.duplicate_summary is not None else run.corpus.analysis_unit
    frame_options = [lbl.label for lbl in run.codebook.framing.labels]

    sub1, sub2, sub3, sub4, sub5, sub6 = st.tabs([
        "Themes & Framing",
        "Shared & Different Views",
        "Compare Groups / Periods",
        "What Led to What",
        "Word List vs. AI & Check",
        "Quote Check & Downloads",
    ])

    with sub1:
        st.markdown("#### Review Each AI Theme & Sorting Suggestion")
        st.caption(
            "Check each suggestion against its exact quote from your file. Only items marked **Keep** appear in the "
            "Front Half of your Word report."
        )
        if not reviewer_initials:
            st.info("Enter your **Reviewer initials** above before marking items Keep or Remove.")
        if run.topics_batch.accepted:
            for a in run.topics_batch.accepted:
                cur_entry = rev_state.get(a.assignment_id) or {}
                cur_dec = cur_entry.get("decision", a.review_state)
                cur_idx = 1 if cur_dec in ("accepted", "edited") else (2 if cur_dec == "rejected" else 0)
                with st.container(border=True):
                    sids_str = ", ".join(f"S{s.sentence_id}" for s in a.evidence)
                    quote_str = " | ".join(s.text for s in a.evidence)
                    st.markdown(
                        f"**{escape_untrusted_markdown(a.domain_name)}** · Suggested label: `{escape_untrusted_markdown(a.frame_label)}` "
                        f"· `{escape_untrusted_markdown(a.row_key.source_id)}` (`{sids_str}`)"
                    )
                    st.markdown(f"> \"{escape_untrusted_markdown(quote_str)}\"")
                    if a.rationale:
                        st.caption(f"AI note: {escape_untrusted_markdown(a.rationale)}")
                    rc1, rc2 = st.columns([2, 1])
                    with rc1:
                        picked = st.radio(
                            f"Decision for {a.assignment_id}",
                            options=["Unreviewed", "Keep", "Remove"],
                            index=cur_idx,
                            horizontal=True,
                            disabled=(not reviewer_initials),
                            key=f"rev_topic_{run.run_id}_{a.assignment_id}",
                        )
                    with rc2:
                        fix_opts = ["(keep suggested label)"] + [f for f in frame_options if f != a.frame_label]
                        cur_ed = cur_entry.get("edited_frame", "")
                        fix_idx = fix_opts.index(cur_ed) if cur_ed in fix_opts else 0
                        fix_pick = st.selectbox(
                            f"Fix label for {a.assignment_id}",
                            options=fix_opts,
                            index=fix_idx,
                            disabled=(not reviewer_initials),
                            key=f"fix_topic_{run.run_id}_{a.assignment_id}",
                        )
                    if reviewer_initials:
                        _record_decision(
                            a.assignment_id,
                            picked,
                            edited_frame="" if fix_pick == "(keep suggested label)" else fix_pick,
                        )
        else:
            st.info("No theme suggestions matched the active plain-English definitions.")

    with sub2:
        st.markdown("#### Shared Views and Different Views")
        st.caption("Mark each finding **Keep** after checking the counts and quotes to include it in your Word report.")
        if run.consensus_batch and run.consensus_batch.accepted:
            for f in run.consensus_batch.accepted:
                cur_dec = (rev_state.get(f.finding_id) or {}).get("decision", "unreviewed")
                cur_idx = 1 if cur_dec in ("accepted", "edited") else (2 if cur_dec == "rejected" else 0)
                with st.container(border=True):
                    st.markdown(f"**{escape_untrusted_markdown(f.domain_name)}** — *{escape_untrusted_markdown(f.proposition)}*")
                    st.write(format_consensus_summary(f, unit_kind))
                    st.caption(
                        f"Distinct counts — Support: {f.observed_support} · Oppose: {f.observed_oppose} · "
                        f"Mixed: {f.observed_mixed} · Unclear: {f.observed_unknown}"
                    )
                    if f.minority_evidence:
                        for sp in f.minority_evidence:
                            st.markdown(
                                f"> Different view (`S{sp.sentence_id}`, {escape_untrusted_markdown(sp.row_key.source_id)}): "
                                f"\"{escape_untrusted_markdown(sp.text)}\""
                            )
                    picked_c = st.radio(
                        f"Decision for {f.finding_id}",
                        options=["Unreviewed", "Keep", "Remove"],
                        index=cur_idx,
                        horizontal=True,
                        disabled=(not reviewer_initials),
                        key=f"rev_cons_{run.run_id}_{f.finding_id}",
                    )
                    if reviewer_initials:
                        _record_decision(f.finding_id, picked_c)
        else:
            st.info("No shared/different-view results on this run.")

    with sub3:
        st.markdown("#### How Often Each Theme Came Up, by Group or Time Period")
        # Build preview from kept topics when available; suppress if fewer than 2 columns
        kept_topic_items = [
            a for a in run.topics_batch.accepted
            if str((rev_state.get(a.assignment_id) or {}).get("decision", "")).lower() in ("accepted", "edited")
        ]
        disp_mat = (
            build_comparison_matrix(run.corpus, kept_topic_items, run.grouping, analysis_unit=run.corpus.analysis_unit)
            if (kept_topic_items and run.grouping is not None)
            else run.comparison_matrix
        )
        if disp_mat and disp_mat.cells:
            n_cols = len(disp_mat.groups) * len(disp_mat.waves)
            if n_cols < 2:
                st.info(
                    "At least two groups or two time periods are needed to compare columns side by side. "
                    "Assign two or more groups/periods above and re-run."
                )
            else:
                st.caption(disp_mat.guardrail_note)
                if not kept_topic_items:
                    st.caption("Preview based on unreviewed suggestions — mark Themes **Keep** to include this table in the Word report.")
                m_rows = [
                    {
                        "Theme": c.domain_name,
                        "Group": c.group_label,
                        "Time Period": c.wave_label,
                        "Coverage": c.summary,
                        "Sorting Breakdown": ", ".join(f"{k}: {v}" for k, v in sorted(c.frame_counts.items())) or "—",
                    }
                    for c in disp_mat.cells
                ]
                st.dataframe(pd.DataFrame(m_rows), use_container_width=True, hide_index=True)
        else:
            st.info("Turn on **Compare groups or time periods** above and run to build the comparison table.")

    with sub4:
        st.markdown("#### Pathways Participants Described (Not Tested Causes)")
        st.caption(
            "Only links participants stated out loud in their own words. These are reported links, not proven causes. "
            "Mark each link **Keep** to include it in your Word report."
        )
        if run.pathways_batch and run.pathways_batch.accepted:
            for p in run.pathways_batch.accepted:
                cur_dec = (rev_state.get(p.pathway_id) or {}).get("decision", p.review_state)
                cur_idx = 1 if cur_dec in ("accepted", "edited") else (2 if cur_dec == "rejected" else 0)
                with st.container(border=True):
                    sids_str = ", ".join(f"S{s.sentence_id}" for s in p.attribution_evidence)
                    quote_str = " | ".join(s.text for s in p.attribution_evidence)
                    st.markdown(
                        f"**{escape_untrusted_markdown(p.cause)}** → **{escape_untrusted_markdown(p.effect)}** "
                        f"· Basis: `{escape_untrusted_markdown(p.attribution_label)}` (`{sids_str}`)"
                    )
                    st.markdown(f"> \"{escape_untrusted_markdown(quote_str)}\"")
                    picked_p = st.radio(
                        f"Decision for {p.pathway_id}",
                        options=["Unreviewed", "Keep", "Remove"],
                        index=cur_idx,
                        horizontal=True,
                        disabled=(not reviewer_initials),
                        key=f"rev_pw_{run.run_id}_{p.pathway_id}",
                    )
                    if reviewer_initials:
                        _record_decision(p.pathway_id, picked_p)
        else:
            st.info("No explicit participant-reported cause-and-effect links found in this corpus.")

    with sub5:
        st.markdown("#### Word List vs. AI Helper")
        st.caption("Where the word list and the AI helper agreed or disagreed on the same theme library. Check disagreements first.")
        if run.diffs:
            plain_counts: dict[str, int] = {}
            for d in run.diffs:
                lbl = _DIFF_PLAIN_LABELS.get(d.category, d.category)
                plain_counts[lbl] = plain_counts.get(lbl, 0) + 1
            st.markdown(" · ".join(f"**{k}:** {v}" for k, v in plain_counts.items()))
            d_rows = [
                {
                    "File": d.key.row_key.source_id,
                    "Theme": d.key.domain_id,
                    "Comparison": _DIFF_PLAIN_LABELS.get(d.category, d.category),
                    "AI Sorting Label": d.ai_frame or "—",
                    "AI Sentence #": ", ".join(f"S{s.sentence_id}" for s in d.ai_evidence) or "—",
                }
                for d in run.diffs
                if d.category != "both_negative"
            ]
            if d_rows:
                st.dataframe(pd.DataFrame(d_rows), use_container_width=True, hide_index=True)

        st.markdown("#### Quick Human Accuracy Check")
        cal_csv = st.file_uploader("Upload human-checked labels (.csv with source_id, turn_id, domain_id, label)", type=["csv"], key="local_ai_cal_csv")
        if cal_csv is not None:
            try:
                cdf = pd.read_csv(cal_csv)
                crep = compute_ui_calibration(run, cdf.to_dict("records"))
                st.session_state["local_ai_calibration_report"] = crep
                st.session_state["local_ai_calibration_run_id"] = run.run_id
                k_disp = f"{crep.overall_kappa:.3f}" if crep.overall_kappa is not None else f"N/A ({crep.overall_kappa_reason})"
                st.metric("Human vs. AI Agreement (Cohen's kappa)", k_disp)
                first_m = next(iter(crep.per_label.values()), None)
                if first_m is not None:
                    st.caption(
                        f"Paired rows: {first_m.n_paired} of {crep.universe_size} · "
                        f"AI missing: {first_m.missing_ai} · AI abstained: {first_m.abstained_ai} · "
                        f"AI quarantined: {first_m.quarantined_ai}"
                    )
                if crep.disagreements:
                    st.dataframe(pd.DataFrame(crep.disagreements), use_container_width=True, hide_index=True)
            except Exception as exc:
                st.warning(f"Could not read accuracy check file: {exc}")

    with sub6:
        st.markdown("#### Quote Check (Held-Back Items) & Downloads")
        q_all = list(run.topics_batch.quarantined)
        if run.rescue_batch:
            q_all.extend(run.rescue_batch.quarantined)
        if run.consensus_batch:
            q_all.extend(run.consensus_batch.quarantined)
        if run.pathways_batch:
            q_all.extend(run.pathways_batch.quarantined)
        st.write(f"Items held back by Quote Check (invalid sentence number or missing evidence): **{len(q_all)}**")
        if q_all:
            st.dataframe(
                pd.DataFrame([{"Item": q.claim_id, "Reason": q.reason_code, "Detail": q.detail} for q in q_all]),
                use_container_width=True,
                hide_index=True,
            )

        # Build downloads purely from frozen run snapshot & aligned theme library (zero inference calls!),
        # cached by (run_id, review decisions, calibration) and immediately cleaning up temp dirs.
        active_cal = (
            st.session_state.get("local_ai_calibration_report")
            if st.session_state.get("local_ai_calibration_run_id") == run.run_id
            else run.calibration_report
        )
        cal_fp = (
            f"{active_cal.universe_size}:{active_cal.overall_kappa}:{len(active_cal.disagreements)}"
            if active_cal is not None
            else "none"
        )
        export_cache_key = (run.run_id, json.dumps(rev_state, sort_keys=True), cal_fp)
        cached_exports = st.session_state.get("local_ai_export_cache")
        if not isinstance(cached_exports, dict) or cached_exports.get("key") != export_cache_key:
            reviewed_run = replace(run, review_decisions=dict(rev_state), calibration_report=active_cal)
            tmp_dir = Path(tempfile.mkdtemp(prefix="atlas_ai_dl_"))
            try:
                export_det = st.session_state.get("local_ai_aligned_det") or deterministic_results
                export_cb_bytes = st.session_state.get("local_ai_active_cb_bytes") or codebook_bytes
                det_eng = None
                if export_cb_bytes:
                    from atlas_engine import AtlasEngine
                    tmp_cb = tmp_dir / "_active_codebook.yaml"
                    tmp_cb.write_bytes(export_cb_bytes)
                    det_eng = AtlasEngine(str(tmp_cb))
                elif deterministic_engine is not None:
                    det_eng = deterministic_engine
                exported = exp_mod.export_local_ai(
                    export_det,
                    reviewed_run,
                    output_dir=tmp_dir,
                    deterministic_engine=det_eng,
                )
                cached_exports = {
                    "key": export_cache_key,
                    "docx": exported["word_report"].read_bytes(),
                    "xlsx": exported["workbook"].read_bytes(),
                    "json": exported["manifest"].read_bytes(),
                }
                st.session_state["local_ai_export_cache"] = cached_exports
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        dc1, dc2, dc3 = st.columns(3)
        with dc1:
            st.download_button(
                "Download Word Report (.docx)",
                data=cached_exports["docx"],
                file_name="atlas_local_ai_summary_report.docx",
                mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                key="local_ai_dl_docx",
            )
        with dc2:
            st.download_button(
                "Download Audited Excel (.xlsx)",
                data=cached_exports["xlsx"],
                file_name="actuarial_parameter_matrix.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="local_ai_dl_xlsx",
            )
        with dc3:
            st.download_button(
                "Download Audit Manifest (.json)",
                data=cached_exports["json"],
                file_name="provenance_manifest.json",
                mime="application/json",
                key="local_ai_dl_json",
            )

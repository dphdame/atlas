"""Audited Excel + Two-Layer Plain-English Word exports & tamper detection for ATLAS Local-AI.

Zero network imports. Preserves legacy Empirical Frequencies untouched so both
AtlasEngine.verify_workbook_integrity() and verify_local_ai_exports() pass cleanly.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from atlas_ai_codebook import PRESET_DISPLAY_NAMES
from atlas_ai_features import (
    build_comparison_matrix,
    filter_consensus_by_kept_topics,
    format_consensus_summary,
)
from atlas_ai_provenance import LocalAIRun, MANIFEST_V2_SCHEMA_VERSION, build_manifest_v2
from atlas_ai_types import EvidenceSpan
from atlas_engine import AtlasEngine

AI_SHEET_NAMES: Tuple[str, ...] = (
    "AI_Topics_Framing",
    "AI_Uncoded_Rescue",
    "AI_Shared_Different_Views",
    "AI_Group_Time_Comparison",
    "AI_Reported_Pathways",
    "AI_Calibration_and_Diff",
    "AI_Quarantined_Claims",
    "AI_Evidence_Spans",
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_NAVY_RGB = RGBColor(0x0F, 0x2B, 0x46)
_SLATE_RGB = RGBColor(0x33, 0x41, 0x55)
_TEXT_RGB = RGBColor(0x1E, 0x29, 0x3B)
_MUTED_RGB = RGBColor(0x47, 0x55, 0x69)


def sanitize_excel_cell(value: Any) -> Any:
    """Neutralize Excel formula injection on untrusted text cells."""
    if not isinstance(value, str):
        return value
    if value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def _canonical_sheet_hash(ws: openpyxl.worksheet.worksheet.Worksheet) -> str:
    rows_canon: List[List[Any]] = []
    for row in ws.iter_rows(values_only=True):
        rows_canon.append(["" if v is None else str(v) for v in row])
    raw = json.dumps(rows_canon, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _write_table_sheet(
    wb: openpyxl.Workbook,
    title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> str:
    if title in wb.sheetnames:
        del wb[title]
    ws = wb.create_sheet(title=title)
    header_fill = PatternFill(start_color="0F2B46", end_color="0F2B46", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    body_font = Font(name="Calibri", size=10, color="1E293B")

    for col_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col_idx, value=str(h))
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="top", wrap_text=True)

    for r_idx, row in enumerate(rows, start=2):
        for c_idx, val in enumerate(row, start=1):
            cell = ws.cell(row=r_idx, column=c_idx, value=sanitize_excel_cell(val))
            cell.font = body_font
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    ws.freeze_panes = "A2"
    return _canonical_sheet_hash(ws)


def _format_sids(spans: Sequence[EvidenceSpan]) -> str:
    return ", ".join(f"S{sp.sentence_id}" for sp in spans)


def _join_verbatim_spans(spans: Sequence[EvidenceSpan]) -> str:
    return " | ".join(sp.text for sp in spans)


def _shade_docx_cell(cell, hex_fill: str) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcPr.append(parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_fill}"/>'))


def _style_docx_cell(cell, *, top: int = 120, bottom: int = 120, left: int = 130, right: int = 130) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)
    vAlign = OxmlElement("w:vAlign")
    vAlign.set(qn("w:val"), "top")
    tcPr.append(vAlign)


def _set_horizontal_only_borders(table, border_hex: str = "CBD5E1") -> None:
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'<w:bottom w:val="single" w:sz="6" w:space="0" w:color="0F2B46"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'<w:left w:val="none"/><w:right w:val="none"/><w:insideV w:val="none"/>'
        f"</w:tblBorders>"
    )
    tblPr.append(borders)


def _add_docx_heading(doc: docx.Document, text: str, *, size: float = 14.0, page_break: bool = False) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.page_break_before = page_break
    p.paragraph_format.space_before = Pt(14)
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    r.font.name = "Calibri"
    r.font.size = Pt(size)
    r.font.bold = True
    r.font.color.rgb = _NAVY_RGB


def _add_docx_body(doc: docx.Document, text: str, *, italic: bool = False, bold_prefix: str = "") -> None:
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.line_spacing = 1.35
    if bold_prefix:
        rb = p.add_run(bold_prefix)
        rb.font.name = "Calibri"
        rb.font.size = Pt(11)
        rb.font.bold = True
        rb.font.color.rgb = _NAVY_RGB
    r = p.add_run(text)
    r.font.name = "Calibri"
    r.font.size = Pt(11)
    r.font.italic = italic
    r.font.color.rgb = _TEXT_RGB


def _add_docx_table(doc: docx.Document, headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> None:
    tbl = doc.add_table(rows=1 + len(rows), cols=len(headers))
    _set_horizontal_only_borders(tbl)
    # Header row
    hdr_row = tbl.rows[0]
    trPr = hdr_row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:tblHeader"))
    trPr.append(OxmlElement("w:cantSplit"))
    for j, h in enumerate(headers):
        cell = hdr_row.cells[j]
        _shade_docx_cell(cell, "0F2B46")
        _style_docx_cell(cell)
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        r = p.add_run(str(h))
        r.font.name = "Calibri"
        r.font.size = Pt(10.5)
        r.font.bold = True
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)

    for i, row in enumerate(rows):
        tr = tbl.rows[i + 1]
        tr._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for j, val in enumerate(row):
            cell = tr.cells[j]
            if i % 2 == 1:
                _shade_docx_cell(cell, "F1F5F9")
            _style_docx_cell(cell)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.25
            r = p.add_run(str(val))
            r.font.name = "Calibri"
            r.font.size = Pt(10.5)
            if j == 0:
                r.font.bold = True
                r.font.color.rgb = _NAVY_RGB
            else:
                r.font.color.rgb = _TEXT_RGB


def _build_local_ai_word_report(
    deterministic_results: Mapping[str, Any],
    run: LocalAIRun,
    manifest: Mapping[str, Any],
    out_path: Path,
) -> Path:
    doc = docx.Document()
    doc.core_properties.author = "ATLAS Local-AI"
    doc.core_properties.title = f"ATLAS Qualitative Summary Report — {run.codebook.project}"

    for sec in doc.sections:
        sec.top_margin = Inches(0.9)
        sec.bottom_margin = Inches(0.9)
        sec.left_margin = Inches(0.9)
        sec.right_margin = Inches(0.9)

    # Title
    tp = doc.add_paragraph()
    tp.paragraph_format.space_after = Pt(4)
    tr = tp.add_run(f"ATLAS Qualitative Summary Report: {run.codebook.project}")
    tr.font.name = "Calibri"
    tr.font.size = Pt(18)
    tr.font.bold = True
    tr.font.color.rgb = _NAVY_RGB

    framing_display = PRESET_DISPLAY_NAMES.get(run.codebook.framing.preset, run.codebook.framing.preset.value)
    unit_kind = "comment" if run.duplicate_summary is not None else run.corpus.analysis_unit
    unit_display = (
        "Groups (1 file = 1 group)" if unit_kind == "group"
        else ("Distinct comments (exact repeats counted once)" if unit_kind == "comment" else "Individual people or responses")
    )

    sub = doc.add_paragraph()
    sub.paragraph_format.space_after = Pt(10)
    sr = sub.add_run(
        f"Local-AI Edition · Counting unit: {unit_display} · Sorting rule: {framing_display}"
    )
    sr.font.name = "Calibri"
    sr.font.size = Pt(10.5)
    sr.font.color.rgb = _MUTED_RGB

    # Opening plain-English callout (Claude §3.2 — strictly accurate for local vs internal server!)
    if run.endpoint.is_loopback:
        where_phrase = "on this computer"
        route_note = (
            f"Text was sent only to this computer's local address ({run.endpoint.canonical_url}); "
            "ATLAS refuses any other AI address. ATLAS does not check your computer's internet or firewall settings."
        )
    else:
        where_phrase = "on an approved internal server"
        route_note = (
            f"Text was sent to an approved internal address ({run.endpoint.canonical_url}) enabled by the analyst. "
            "ATLAS does not check your network or firewall settings."
        )

    _add_docx_body(
        doc,
        f"ATLAS counted themes using word lists your team can read and edit. An optional AI helper {where_phrase} "
        f"suggested extra labels. {route_note} A person checks that the quoted sentences support each suggestion, "
        f"and only kept suggestions appear in Front Half counts. Every quote is copied word-for-word from your files "
        f"by sentence number. Links between topics are what participants said, not tested causes.",
        bold_prefix="How this report was made. ",
    )

    # Front Half: Word-List Counts (always kept separate from AI counts!)
    _add_docx_heading(doc, "1. Theme Counts from Word Lists")
    freq_df = deterministic_results.get("frequencies_df")
    total_docs = int(deterministic_results.get("total_documents") or 0)
    unit_word = "groups" if unit_kind == "group" else ("comments" if unit_kind == "comment" else "people or responses")
    if freq_df is not None and len(freq_df) > 0:
        w_rows = []
        for _, r in freq_df.iterrows():
            docs_rep = int(r["documents_reporting"])
            turns = int(r["matching_turns"])
            # Hide percentages when n < 20 (Claude §3.2 / F5 guardrail)
            share = f"{float(r['prevalence_pct']):.1f}%" if (total_docs >= 20 and unit_kind != "group") else f"{docs_rep} of {total_docs} {unit_word}"
            w_rows.append([str(r["domain_name"]), share, str(turns)])
        _add_docx_table(doc, ["Theme", f"Coverage ({unit_word})", "Matched Entries (Word List)"], w_rows)
    else:
        _add_docx_body(doc, "No word-list frequency rows were recorded for this run.")

    # Separate reviewed vs unreviewed AI sections + strict per-feature safety gate (Claude §0.4, §3.2)
    lai = manifest["local_ai"]
    safety = lai["safety"]
    blocked = bool(safety.get("blocked", False))
    safety_passed_all = safety.get("canary_passed") is True

    accepted_ids = {
        k for k, v in run.review_decisions.items()
        if str(v.get("decision", "")).lower() in ("accepted", "edited")
    }
    reviewed_topics = [
        a for a in run.topics_batch.accepted
        if (a.review_state == "accepted" or a.assignment_id in accepted_ids)
    ]
    reviewed_consensus = [
        f for f in (run.consensus_batch.accepted if run.consensus_batch else ())
        if (f.finding_id in accepted_ids)
    ]
    reviewed_pathways = [
        p for p in (run.pathways_batch.accepted if run.pathways_batch else ())
        if (p.review_state == "accepted" or p.pathway_id in accepted_ids)
    ]

    if blocked:
        _add_docx_heading(doc, "2. AI Helper Suggestions — Held Back by Safety Check")
        _add_docx_body(
            doc,
            "A hidden safety test sentence did not pass for one or more AI steps, so AI helper suggestions were held "
            "out of this Front Half. Re-run with a passing safety check before sharing AI results.",
        )
    elif not safety_passed_all:
        _add_docx_heading(doc, "2. AI Helper Suggestions — Safety Test Not Run")
        _add_docx_body(
            doc,
            "The hidden safety test was turned off for this run, so AI helper suggestions are held out of the main "
            "report. Turn the safety test on and re-run to include reviewed AI sections here.",
        )
    elif reviewed_topics or reviewed_consensus or reviewed_pathways:
        if reviewed_topics:
            _add_docx_heading(doc, "2. Themes & How People Framed Them (AI Helper, Reviewed)")
            by_dom: Dict[str, Dict[str, int]] = {}
            dom_names: Dict[str, str] = {}
            for a in reviewed_topics:
                dec_info = run.review_decisions.get(a.assignment_id) or {}
                eff_frame = str(dec_info.get("edited_frame") or a.frame_label)
                dom_names[a.domain_id] = a.domain_name
                by_dom.setdefault(a.domain_id, {})[eff_frame] = by_dom.setdefault(a.domain_id, {}).get(eff_frame, 0) + 1
            t_rows = []
            for d_id in sorted(by_dom.keys()):
                breakdown = ", ".join(f"{k.replace('_', ' ')}: {v}" for k, v in sorted(by_dom[d_id].items()))
                t_rows.append([dom_names[d_id], str(sum(by_dom[d_id].values())), breakdown])
            _add_docx_table(doc, ["Theme", "Reviewed Entries (AI Helper)", "Sorting Breakdown"], t_rows)

        # Shared vs Different Views (ONLY human-reviewed findings, ALWAYS filtered strictly to kept topics!)
        kept_dom_rows = frozenset((a.domain_id, a.row_key) for a in reviewed_topics)
        if reviewed_consensus:
            c_rows = []
            u_sg_lbl = "group" if unit_kind == "group" else ("comment" if unit_kind == "comment" else "person")
            for raw_f in reviewed_consensus:
                f = filter_consensus_by_kept_topics(raw_f, kept_dom_rows)
                n_obs = f.observed_support + f.observed_oppose + f.observed_mixed + f.observed_unknown
                # Skip any consensus row whose underlying theme items were all removed/unkept!
                if n_obs == 0 or (len(f.speaker_positions) == 0 and not any(d == f.domain_id for d, _ in kept_dom_rows)):
                    continue
                is_unassessed = f.status == "too_little_text" and len(f.speaker_positions) == 0
                is_tie = (f.observed_support > 0 and f.observed_support == f.observed_oppose)
                if is_unassessed:
                    counts_str = f"Not assessed ({n_obs} {u_sg_lbl})" if n_obs == 1 else f"Not assessed ({n_obs})"
                else:
                    counts_str = f"Support: {f.observed_support} · Oppose: {f.observed_oppose} · Mixed: {f.observed_mixed} · Unclear: {f.observed_unknown}"
                if f.minority_evidence:
                    prefix = "Views split evenly — " if is_tie else ""
                    minority_txt = (prefix + _join_verbatim_spans(f.minority_evidence[:2]))[:240]
                else:
                    minority_txt = "None observed"
                c_rows.append([
                    f.domain_name,
                    f.proposition,
                    format_consensus_summary(f, unit_kind),
                    counts_str,
                    minority_txt,
                ])
            if c_rows:
                _add_docx_heading(doc, "3. Shared Views and Different Views (Reviewed)")
                _add_docx_table(doc, ["Theme", "Topic Question", "Observed Pattern", "Distinct Counts", "Different-View Quotes"], c_rows)
            else:
                _add_docx_heading(doc, "3. Shared Views and Different Views — Held Out")
                _add_docx_body(
                    doc,
                    "No kept theme entries backed the selected shared-view items, so shared-view counts are held out of this main section.",
                    italic=True,
                )
        elif run.consensus_batch and run.consensus_batch.accepted:
            _add_docx_heading(doc, "3. Shared Views and Different Views — Not Yet Reviewed")
            _add_docx_body(
                doc,
                "Shared and different-view items were generated by the AI helper but have not been marked Keep by a "
                "human reviewer yet. They are held out of this main section and kept in the Excel appendix.",
                italic=True,
            )

        # Comparison Matrix (recomputed STRICTLY from reviewed_topics with edited frames applied + requires >= 2 columns!)
        reviewed_topics_eff = [
            replace(a, frame_label=str((run.review_decisions.get(a.assignment_id) or {}).get("edited_frame") or a.frame_label))
            for a in reviewed_topics
        ]
        eff_matrix = None
        if reviewed_topics_eff and run.grouping is not None:
            eff_matrix = build_comparison_matrix(
                run.corpus,
                reviewed_topics_eff,
                run.grouping,
                analysis_unit=run.corpus.analysis_unit,
            )
        elif reviewed_topics_eff and run.comparison_matrix is not None:
            if len(reviewed_topics_eff) == len(run.topics_batch.accepted):
                eff_matrix = run.comparison_matrix

        if eff_matrix and eff_matrix.cells:
            n_cols = len(eff_matrix.groups) * len(eff_matrix.waves)
            if n_cols >= 2:
                _add_docx_heading(doc, "4. How Often Each Theme Came Up, by Group or Time Period")
                _add_docx_body(doc, eff_matrix.guardrail_note, italic=True)
                m_rows = []
                for cell in eff_matrix.cells:
                    frames = ", ".join(f"{k}: {v}" for k, v in sorted(cell.frame_counts.items())) or "—"
                    m_rows.append([
                        cell.domain_name,
                        f"{cell.group_label} / {cell.wave_label}",
                        cell.summary,
                        frames,
                    ])
                _add_docx_table(doc, ["Theme", "Group / Period", "Coverage & Volume", "Sorting Breakdown"], m_rows)
            else:
                _add_docx_heading(doc, "4. Comparing Groups or Time Periods")
                _add_docx_body(
                    doc,
                    "At least two groups or two time periods are needed to compare columns side by side. "
                    "Add a second group or time period to show the comparison table here.",
                    italic=True,
                )

        # Participant-Reported Pathways (ONLY human-reviewed pathways!)
        if reviewed_pathways:
            _add_docx_heading(doc, "5. Pathways Participants Described (not tested causes)")
            _add_docx_body(
                doc,
                "Each link below is participant-reported in their own words. These describe what speakers said led to "
                "what and are not tested or proven causal claims.",
                italic=True,
            )
            p_rows = []
            for pw in reviewed_pathways:
                p_rows.append([
                    pw.cause,
                    pw.effect,
                    pw.attribution_label,
                    _join_verbatim_spans(pw.attribution_evidence)[:240],
                ])
            _add_docx_table(doc, ["Participant-Reported Starting Point", "Participant-Reported Outcome", "Basis", "Verbatim Source Sentence"], p_rows)
        elif run.pathways_batch and run.pathways_batch.accepted:
            _add_docx_heading(doc, "5. Pathways Participants Described — Not Yet Reviewed")
            _add_docx_body(
                doc,
                "Participant-reported links were generated by the AI helper but have not been marked Keep by a "
                "human reviewer yet. They are held out of this main section and kept in the Excel appendix.",
                italic=True,
            )
    else:
        _add_docx_heading(doc, "2. AI Helper Suggestions — Not Yet Reviewed")
        _add_docx_body(
            doc,
            "No AI helper suggestions were marked Keep by a human reviewer yet, so AI counts are withheld from the "
            "Front Half. Review the suggestions in the workbench or inspect the Excel appendix tabs before citing them.",
        )

    # Technical Appendix: AI Use Disclosure Table (Claude §3.3 — complete & plain-English)
    _add_docx_heading(doc, "Technical Appendix — AI Use Disclosure & Provenance", page_break=True)
    rev = lai["review_summary"]
    pf_rev = rev.get("per_feature") or {}
    t_r = pf_rev.get("topics") or {"kept": 0, "edited": 0, "removed": 0, "unreviewed": 0}
    c_r = pf_rev.get("consensus") or {"kept": 0, "edited": 0, "removed": 0, "unreviewed": 0}
    p_r = pf_rev.get("pathways") or {"kept": 0, "edited": 0, "removed": 0, "unreviewed": 0}
    reviewers_str = ", ".join(rev.get("reviewers") or ()) or "None recorded"
    reviewed_at_str = rev.get("latest_reviewed_at_utc") or "Not yet reviewed"

    cal = lai.get("calibration_summary")
    cal_str = (
        f"Cohen's kappa = {cal['overall_kappa']:.3f} across {cal.get('n_paired', cal['universe_size'])} paired rows "
        f"(universe: {cal['universe_size']}; disagreements: {cal['disagreement_count']}; "
        f"AI missing: {cal.get('missing_ai', 0)}, abstained: {cal.get('abstained_ai', 0)}, "
        f"quarantined: {cal.get('quarantined_ai', 0)})"
        if (cal and cal.get("overall_kappa") is not None)
        else (
            f"Agreement check run ({cal.get('n_paired', 0)} paired of {cal['universe_size']}; "
            f"kappa not defined: {cal.get('overall_kappa_reason', 'insufficient pairs')})"
            if cal
            else "Not run or too few paired human labels"
        )
    )
    q_total = sum(lai["quarantined_counts"].values())
    pf_safety = safety.get("per_feature") or {}
    safety_parts = []
    for k, v in pf_safety.items():
        lbl = "Passed" if v is True else ("Blocked (failed)" if v is False else "Not enabled")
        safety_parts.append(f"{k}: {lbl}")
    canary_str = "; ".join(safety_parts) if safety_parts else "Not enabled on this run"

    dup = lai.get("duplicate_summary")
    if isinstance(dup, Mapping):
        unit_and_dup = (
            f"{unit_display} ({dup.get('distinct_count', 0)} distinct from {dup.get('total_submitted', 0)} submitted; "
            f"{dup.get('exact_duplicate_count', 0)} exact repeat(s) collapsed)"
        )
    else:
        unit_and_dup = f"{unit_display} (exact-repeat collapsing off)"

    ollama_ver = run.model.ollama_version or "Not reported by local server"
    disc_rows = [
        ["Tool and version", "ATLAS v1.2, Local-AI Edition (general-purpose)"],
        ["AI model and local engine", f"{run.model.name} (digest {run.model.digest[:16]}…) · Ollama {ollama_ver}"],
        ["Model settings fingerprint", f"{run.model.show_sha256[:16]}… (saved in full in provenance_manifest.json)"],
        ["Where the AI helper ran", route_note],
        ["Network check", "Not checked by ATLAS — ATLAS sends requests only to the address listed above"],
        ["What the AI helper did", "Suggested theme labels, sorting labels, shared/different views, and participant-reported links (group/period counts are tallied directly from your files)"],
        ["What the AI helper did not do", "Write or alter verbatim quotes; produce counts used without human review; serve as an author"],
        ["Settings and prompt", f"temperature = {run.temperature}; seed = {run.seed}; sorting rule = {framing_display}; prompt = {lai['prompt_version']} in {lai.get('prompt_location', 'atlas_ai_features.py')} ({lai['prompt_sha256'][:12]}…)"],
        ["Reviewer and time", f"Initials: {reviewers_str} · Latest decision (UTC): {reviewed_at_str}"],
        [
            "Human review summary",
            f"Themes — kept {t_r['kept']}, edited {t_r['edited']}, removed {t_r['removed']}, unreviewed {t_r['unreviewed']}; "
            f"Shared/Different Views — kept {c_r['kept']}, removed {c_r['removed']}, unreviewed {c_r['unreviewed']}; "
            f"Links — kept {p_r['kept']}, removed {p_r['removed']}, unreviewed {p_r['unreviewed']}",
        ],
        ["Counting unit and duplicates", unit_and_dup],
        ["Agreement check", cal_str],
        ["Items held back by quote check", f"{q_total} AI item(s) held back for invalid/out-of-scope sentence numbers, missing cue words, or schema errors"],
        ["Safety test results", canary_str],
        ["Limits", "Local language models can misread sarcasm, dry tone, and subtle context. Small sets limit generalization."],
    ]
    _add_docx_table(doc, ["Disclosure Item", "Recorded Value"], disc_rows)

    _add_docx_body(
        doc,
        "Questions or help using or adapting ATLAS? Contact Victoria Cholette on GitHub (@dphdame, https://github.com/dphdame) "
        "or by email at hello@tooearlytosay.com.",
        italic=True,
    )

    doc.save(out_path)
    return out_path


def export_local_ai(
    deterministic_results: Mapping[str, Any],
    run: LocalAIRun,
    *,
    output_dir: Path,
    deterministic_engine: Any = None,
) -> Dict[str, Path]:
    """Export legacy deterministic artifacts + additive AI Excel tabs + Manifest v2 + Word report."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if deterministic_engine is not None:
        deterministic_engine.export_results(dict(deterministic_results), str(out_dir))

    wb_path = out_dir / "actuarial_parameter_matrix.xlsx"
    man_path = out_dir / "provenance_manifest.json"
    doc_path = out_dir / "atlas_local_ai_summary_report.docx"

    if wb_path.exists():
        wb = openpyxl.load_workbook(wb_path)
    else:
        wb = openpyxl.Workbook()

    existing_manifest = json.loads(man_path.read_text(encoding="utf-8")) if man_path.exists() else None

    sheet_hashes: Dict[str, str] = {}

    def _rev_meta(item_id: str, default_state: str = "unreviewed") -> Tuple[str, str, str, str]:
        info = run.review_decisions.get(item_id) or {}
        eff_state = str(info.get("decision") or default_state)
        reviewer = str(info.get("reviewer") or "")
        reviewed_at = str(info.get("reviewed_at_utc") or "")
        edited_frame = str(info.get("edited_frame") or "")
        return eff_state, reviewer, reviewed_at, edited_frame

    # 1. AI_Topics_Framing
    topic_rows = []
    for a in run.topics_batch.accepted:
        eff_state, rev_who, rev_at, ed_frame = _rev_meta(a.assignment_id, a.review_state)
        topic_rows.append([
            a.assignment_id, a.row_key.source_id, a.row_key.unit_id, a.row_key.turn_id,
            a.domain_id, a.domain_name, ed_frame or a.frame_label, a.confidence, a.origin,
            eff_state, rev_who, rev_at, _format_sids(a.evidence), _join_verbatim_spans(a.evidence), a.rationale,
        ])
    sheet_hashes["AI_Topics_Framing"] = _write_table_sheet(
        wb,
        "AI_Topics_Framing",
        ["assignment_id", "source_id", "unit_id", "turn_id", "domain_id", "domain_name", "frame_label", "confidence", "origin", "review_state", "reviewer", "reviewed_at_utc", "sentence_ids", "verbatim_evidence", "rationale"],
        topic_rows,
    )

    # 2. AI_Uncoded_Rescue
    rescue_items = run.rescue_batch.accepted if run.rescue_batch else ()
    rescue_rows = [
        [a.assignment_id, a.row_key.source_id, a.row_key.unit_id, a.row_key.turn_id, a.domain_id, a.frame_label, _format_sids(a.evidence), _join_verbatim_spans(a.evidence)]
        for a in rescue_items
    ]
    sheet_hashes["AI_Uncoded_Rescue"] = _write_table_sheet(
        wb,
        "AI_Uncoded_Rescue",
        ["assignment_id", "source_id", "unit_id", "turn_id", "domain_id", "frame_label", "sentence_ids", "verbatim_evidence"],
        rescue_rows,
    )

    # 3. AI_Shared_Different_Views
    cons_items = run.consensus_batch.accepted if run.consensus_batch else ()
    cons_rows = []
    for f in cons_items:
        eff_state, rev_who, rev_at, _ = _rev_meta(f.finding_id, "unreviewed")
        cons_rows.append([
            f.finding_id, f.domain_id, f.domain_name, f.proposition, f.status,
            f.observed_support, f.observed_oppose, f.observed_mixed, f.observed_unknown,
            f.majority_position or "", eff_state, rev_who, rev_at,
            _format_sids(f.minority_evidence), _join_verbatim_spans(f.minority_evidence),
        ])
    sheet_hashes["AI_Shared_Different_Views"] = _write_table_sheet(
        wb,
        "AI_Shared_Different_Views",
        ["finding_id", "domain_id", "domain_name", "proposition", "status", "support", "oppose", "mixed", "unclear", "majority_position", "review_state", "reviewer", "reviewed_at_utc", "minority_sids", "minority_verbatim"],
        cons_rows,
    )

    # 4. AI_Group_Time_Comparison
    mat_cells = run.comparison_matrix.cells if run.comparison_matrix else ()
    comp_rows = [
        [
            c.domain_id, c.domain_name, c.group_label, c.wave_label,
            c.unit_numerator, c.unit_denominator, str(c.presence), c.matching_entry_count,
            json.dumps(dict(c.frame_counts), sort_keys=True), _format_sids(c.evidence), c.summary,
        ]
        for c in mat_cells
    ]
    sheet_hashes["AI_Group_Time_Comparison"] = _write_table_sheet(
        wb,
        "AI_Group_Time_Comparison",
        ["domain_id", "domain_name", "group_label", "wave_label", "unit_numerator", "unit_denominator", "presence", "matching_entries", "frame_counts", "sentence_ids", "summary"],
        comp_rows,
    )

    # 5. AI_Reported_Pathways
    pw_items = run.pathways_batch.accepted if run.pathways_batch else ()
    pw_rows = []
    for p in pw_items:
        eff_state, rev_who, rev_at, _ = _rev_meta(p.pathway_id, p.review_state)
        pw_rows.append([
            p.pathway_id, p.row_key.source_id, p.participant_key, p.domain_id,
            p.cause, p.effect, p.modality, p.attribution_label, eff_state, rev_who, rev_at,
            _format_sids(p.cause_evidence), _format_sids(p.effect_evidence), _format_sids(p.attribution_evidence),
            _join_verbatim_spans(p.attribution_evidence),
        ])
    sheet_hashes["AI_Reported_Pathways"] = _write_table_sheet(
        wb,
        "AI_Reported_Pathways",
        ["pathway_id", "source_id", "participant_key", "domain_id", "cause", "effect", "modality", "attribution_label", "review_state", "reviewer", "reviewed_at_utc", "cause_sids", "effect_sids", "attribution_sids", "attribution_verbatim"],
        pw_rows,
    )

    # 6. AI_Calibration_and_Diff
    diff_rows = [
        [
            d.key.row_key.source_id, d.key.row_key.unit_id, d.key.row_key.turn_id,
            d.key.domain_id, d.category, d.ai_frame or "",
            " | ".join(d.deterministic_evidence), _format_sids(d.ai_evidence),
        ]
        for d in run.diffs
    ]
    sheet_hashes["AI_Calibration_and_Diff"] = _write_table_sheet(
        wb,
        "AI_Calibration_and_Diff",
        ["source_id", "unit_id", "turn_id", "domain_id", "diff_category", "ai_frame", "deterministic_evidence", "ai_sentence_ids"],
        diff_rows,
    )

    # 7. AI_Quarantined_Claims
    all_q = list(run.topics_batch.quarantined)
    if run.rescue_batch:
        all_q.extend(run.rescue_batch.quarantined)
    if run.consensus_batch:
        all_q.extend(run.consensus_batch.quarantined)
    if run.pathways_batch:
        all_q.extend(run.pathways_batch.quarantined)
    q_rows = [[q.claim_id, q.reason_code, q.response_sha256, q.detail] for q in all_q]
    sheet_hashes["AI_Quarantined_Claims"] = _write_table_sheet(
        wb,
        "AI_Quarantined_Claims",
        ["claim_id", "reason_code", "response_sha256", "detail"],
        q_rows,
    )

    # 8. AI_Evidence_Spans (every grounded span across all features)
    all_spans: Dict[int, EvidenceSpan] = {}
    for a in (*run.topics_batch.accepted, *rescue_items):
        for sp in a.evidence:
            all_spans[sp.sentence_id] = sp
    for f in cons_items:
        for sp in f.minority_evidence:
            all_spans[sp.sentence_id] = sp
    for p in pw_items:
        for sp in (*p.cause_evidence, *p.effect_evidence, *p.attribution_evidence):
            all_spans[sp.sentence_id] = sp
    ev_rows = [
        [sp.sentence_id, sp.row_key.source_id, sp.row_key.unit_id, sp.row_key.turn_id, sp.start, sp.end, sp.evidence_type, sp.source_sha256, sp.text]
        for _, sp in sorted(all_spans.items())
    ]
    sheet_hashes["AI_Evidence_Spans"] = _write_table_sheet(
        wb,
        "AI_Evidence_Spans",
        ["sentence_id", "source_id", "unit_id", "turn_id", "start_offset", "end_offset", "evidence_type", "source_sha256", "verbatim_text"],
        ev_rows,
    )

    wb.save(wb_path)
    wb_file_sha = hashlib.sha256(wb_path.read_bytes()).hexdigest()

    manifest = build_manifest_v2(
        deterministic_results,
        run,
        ai_sheet_hashes=sheet_hashes,
        export_hashes={"workbook_sha256": wb_file_sha},
        existing_legacy_manifest=existing_manifest,
    )
    _build_local_ai_word_report(deterministic_results, run, manifest, doc_path)
    doc_file_sha = hashlib.sha256(doc_path.read_bytes()).hexdigest()
    manifest["local_ai"]["export_hashes"]["word_report_sha256"] = doc_file_sha
    man_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "workbook": wb_path,
        "manifest": man_path,
        "word_report": doc_path,
    }


def verify_local_ai_exports(
    workbook_path: Path,
    manifest_path: Path,
) -> Tuple[bool, List[str]]:
    """Verify legacy Empirical Frequencies integrity, manifest v2 schema/digests, all 8 AI sheets, and zero tampering/comments/links."""
    import re as _re

    errors: List[str] = []
    wb_p = Path(workbook_path)
    man_p = Path(manifest_path)

    if not wb_p.is_file():
        return False, [f"Workbook missing: {wb_p}"]
    if not man_p.is_file():
        return False, [f"Manifest missing: {man_p}"]

    try:
        manifest = json.loads(man_p.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, [f"Invalid manifest JSON: {exc}"]

    if "domains" in manifest and "file_hashes" in manifest:
        leg_ok, leg_errs = AtlasEngine.verify_workbook_integrity(str(wb_p), str(man_p))
        if not leg_ok:
            errors.extend(leg_errs)

    local_ai = manifest.get("local_ai")
    if not isinstance(local_ai, Mapping):
        errors.append("Manifest missing 'local_ai' metadata.")
        return False, errors

    if local_ai.get("schema_version") != MANIFEST_V2_SCHEMA_VERSION:
        errors.append(
            f"Unsupported local_ai schema_version: {local_ai.get('schema_version')!r} (expected {MANIFEST_V2_SCHEMA_VERSION!r})."
        )

    hex64 = _re.compile(r"^[0-9a-f]{64}$")
    model_info = local_ai.get("model")
    if not isinstance(model_info, Mapping):
        errors.append("Manifest missing local_ai.model.")
    else:
        for field_name in ("digest", "show_sha256"):
            val = str(model_info.get(field_name) or "")
            if not hex64.fullmatch(val):
                errors.append(f"Invalid local_ai.model.{field_name}: must be 64-hex SHA-256.")
        if model_info.get("is_local_verified") is not True:
            errors.append("Manifest local_ai.model.is_local_verified must be True.")

    expected_hashes = local_ai.get("ai_sheet_hashes")
    if not isinstance(expected_hashes, Mapping) or not expected_hashes:
        errors.append("Manifest missing local_ai.ai_sheet_hashes.")
        return False, errors

    # Require ALL 8 canonical AI worksheets to be declared AND present
    for req_sheet in AI_SHEET_NAMES:
        if req_sheet not in expected_hashes:
            errors.append(f"Manifest missing required AI worksheet hash: {req_sheet}")

    wb = openpyxl.load_workbook(wb_p, data_only=False)
    for sheet_name in sorted(set(AI_SHEET_NAMES) | set(expected_hashes.keys())):
        if sheet_name not in wb.sheetnames:
            errors.append(f"Missing expected AI worksheet: {sheet_name}")
            continue
        ws = wb[sheet_name]
        if sheet_name in expected_hashes:
            actual_sha = _canonical_sheet_hash(ws)
            exp_sha = expected_hashes[sheet_name]
            if actual_sha != exp_sha:
                errors.append(
                    f"Tampered or altered AI worksheet {sheet_name!r}: expected {str(exp_sha)[:16]}, observed {actual_sha[:16]}"
                )
        # Reject injected comments or external hyperlinks on any AI sheet cell
        for row in ws.iter_rows():
            for cell in row:
                if cell.comment is not None:
                    errors.append(f"Unexpected comment on AI worksheet {sheet_name!r} cell {cell.coordinate}.")
                if cell.hyperlink is not None:
                    errors.append(f"Unexpected hyperlink on AI worksheet {sheet_name!r} cell {cell.coordinate}.")

    return (len(errors) == 0), errors

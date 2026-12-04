#!/usr/bin/env python3
"""
End-to-end Python-vs-Browser Parity & Live Chromium Verification for
ATLAS_Workbench.html (Zero-Install Browser Edition v1.2).
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import docx
import openpyxl
import yaml
from playwright.sync_api import sync_playwright

ATLAS_REPO = Path(__file__).resolve().parent.parent
STANDALONE_DIR = Path(__file__).resolve().parent
HTML_PATH = STANDALONE_DIR / "ATLAS_Workbench.html"
ASPX_PATH = STANDALONE_DIR / "ATLAS_Workbench.aspx"

sys.path.insert(0, str(ATLAS_REPO))
from atlas_engine import AtlasEngine, audit_false_alarm_risks  # noqa: E402
from universal_transcript_parser import UniversalTranscriptParser  # noqa: E402


def _py_run_sample(include_addons: bool = False, include_obs: bool = False) -> dict:
    core = yaml.safe_load((ATLAS_REPO / "config" / "gbi_focus_group_starter.yaml").read_text(encoding="utf-8"))
    domains = list(core["domains"])
    if include_addons:
        addons = yaml.safe_load((ATLAS_REPO / "config" / "optional_delivery_addons.yaml").read_text(encoding="utf-8"))
        domains.extend(addons["domains"])
    with tempfile.TemporaryDirectory() as tmp:
        cb = Path(tmp) / "cb.yaml"
        cb.write_text(yaml.safe_dump({"project": "Parity", "domains": domains}, sort_keys=False), encoding="utf-8")
        eng = AtlasEngine(str(cb))
        ev = ("key_point_paraphrase", "notable_quote_verbatim", "observation") if include_obs else ("key_point_paraphrase", "notable_quote_verbatim")
        samples = [
            str(ATLAS_REPO / "data" / "samples" / "software_test_gbi_group_treatment.docx"),
            str(ATLAS_REPO / "data" / "samples" / "software_test_gbi_group_control.docx"),
        ]
        res = eng.process_corpus(samples, root_dir=str(ATLAS_REPO), include_evidence_types=ev, group_by_source=True)
        audit = audit_false_alarm_risks(res["quotes_df"], eng.compiled_rules, typo_matches_df=res["typo_matches_df"])
        manifest = AtlasEngine.build_manifest(res)
        return {"res": res, "audit": audit, "manifest": manifest}


def _make_merged_guard_docx(path: Path) -> None:
    doc = docx.Document()
    doc.add_paragraph("SOFTWARE_TEST Merged Guard Notes")
    doc.add_paragraph("Question 1: Tell us about your experience.")
    tbl = doc.add_table(rows=6, cols=3)
    for idx, hdr in enumerate(("Key Points", "Notable Quotes", "Observations")):
        tbl.rows[0].cells[idx].text = hdr
    tbl.rows[1].cells[0].text = "P1: Rent went up this winter."
    tbl.rows[1].cells[2].text = "Spoke calmly."
    tbl.rows[1].cells[0].merge(tbl.rows[2].cells[0])
    tbl.rows[2].cells[2].text = "Facilitator: participant nodded during rent discussion."
    tbl.rows[3].cells[0].text = "Groceries cost more."
    tbl.rows[3].cells[1].text = '"We stretched every dollar for groceries."'
    tbl.rows[3].cells[1].merge(tbl.rows[4].cells[1])
    tbl.rows[4].cells[0].text = "Facilitator: echoed by another participant about rent."
    tbl.rows[5].cells[0].text = "Facilitator: Next question about transit."
    doc.save(str(path))


def _make_multisheet_survey_xlsx(path: Path) -> None:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Overview"
    ws1.append(["Metric", "Notes"])
    ws1.append(["Wave", "Q1"])

    ws2 = wb.create_sheet("Open_Ended")
    ws2.append(["Respondent_ID", "Open_Feedback", "Group"])
    ws2.append(["R01", "Our gorceries cost twice as much this month.", "Treatment"])
    ws2.append(["R01", "We went to the store and were kidding around.", "Treatment"])
    ws2.append(["R02", "Chldcare and educacoin expenses keep climbing.", "Control"])
    ws2.append(["R03", "", "Control"])
    ws2.append(["R04", "   ", "Control"])
    wb.save(str(path))


BUNDLE_NAME = "atlas_results_bundle.zip"


def _download_results_bundle(page, selector: str, dest: Path) -> Path:
    """Click a Download All Results (.zip) button, save the archive, and CRC-check it."""
    with page.expect_download() as dl:
        page.locator(selector).click()
    assert dl.value.suggested_filename == BUNDLE_NAME, dl.value.suggested_filename
    dl.value.save_as(str(dest))
    with zipfile.ZipFile(dest) as zf:
        assert zf.testzip() is None, f"{dest.name} failed its CRC check"
    return dest


def _bundle_member(bundle: Path, member: str) -> bytes:
    """Read one named member out of a results bundle, failing loudly when it is absent."""
    with zipfile.ZipFile(bundle) as zf:
        names = set(zf.namelist())
        assert member in names, f"{member} missing from {bundle.name} (has {sorted(names)})"
        return zf.read(member)


def run_parity_suite() -> None:
    assert HTML_PATH.is_file() and ASPX_PATH.is_file(), "Missing built standalone files"
    assert HTML_PATH.read_bytes() == ASPX_PATH.read_bytes(), ".html and .aspx must be byte-identical"

    # Zero decorative emojis check (allow only functional ✓, —, –, …, ×, −, ·, •)
    html_text = HTML_PATH.read_text(encoding="utf-8")
    emoji_pat = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u26FF\u2700-\u27BF]")
    found_emojis = [m.group(0) for m in emoji_pat.finditer(html_text) if m.group(0) != "✓"]
    assert not found_emojis, f"Found decorative emoji(s) in standalone HTML: {found_emojis}"
    print("[ok] Zero decorative emojis & byte-identical .html / .aspx")

    # External script/link check in raw HTML
    assert not re.search(r"<script[^>]+src=|<link[^>]+href=['\"]https?://", html_text, re.I), "External script/CSS link found!"
    print("[ok] Zero external script/CSS references in HTML source")

    assert "ATLAS_SAMPLE_FILES" not in html_text and 'id="btn-load-sample"' not in html_text, (
        "Browser Edition must ship with zero built-in sample documents"
    )
    print("[ok] Zero built-in sample documents embedded (upload-only intake)")

    if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH") and Path.home().joinpath("code/playwright-browsers").exists(): os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(Path.home() / "code/playwright-browsers")
    external_reqs: list[str] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    with tempfile.TemporaryDirectory() as tmp_str:
        tmp = Path(tmp_str)
        merged_docx = tmp / "merged_guards.docx"
        _make_merged_guard_docx(merged_docx)
        survey_xlsx = tmp / "survey_multi.xlsx"
        _make_multisheet_survey_xlsx(survey_xlsx)
        adv_yaml = tmp / "adv.yaml"
        adv_yaml.write_text(yaml.safe_dump({
            "project": "Adv Test",
            "domains": [{
                "id": "adv_xss",
                "name": "Costs <b>bold</b> <img src=x onerror=window.__xss=1>",
                "roots_en": ["rent", "paperwork"],
            }]
        }), encoding="utf-8")

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context(accept_downloads=True, viewport={"width": 1380, "height": 1100})
            context.on("request", lambda req: external_reqs.append(req.url) if not req.url.startswith(("file://", "blob:", "data:")) else None)
            page = context.new_page()
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))

            page.goto(HTML_PATH.as_uri(), wait_until="domcontentloaded")
            page.get_by_text("Ready to analyze.").wait_for(timeout=15000)
            print("[ok] Booted ATLAS_Workbench.html cleanly via file://")

            # -----------------------------------------------------------------
            # Test 1: Sample Focus-Group Notes — Core 10, Core 10 + Add-Ons 5, + Observations
            # -----------------------------------------------------------------
            # The page ships with zero built-in documents, so the sample fixtures are
            # uploaded explicitly through the normal file input.
            sample_treatment = ATLAS_REPO / "data" / "samples" / "software_test_gbi_group_treatment.docx"
            sample_control = ATLAS_REPO / "data" / "samples" / "software_test_gbi_group_control.docx"
            page.locator("#file-input").set_input_files([str(sample_treatment), str(sample_control)])
            page.locator(".ed-chip", has_text="software_test_gbi_group_treatment.docx").wait_for(timeout=15000)
            page.locator(".ed-chip", has_text="software_test_gbi_group_control.docx").wait_for(timeout=15000)
            page.locator("#btn-run").click()
            page.locator('[data-kpi="matches"]').wait_for(timeout=10000)

            for label, inc_addons, inc_obs in [
                ("Sample Core 10 (no obs)", False, False),
                ("Sample Core 10 + Add-Ons 5 (no obs)", True, False),
                ("Sample Core 10 + Add-Ons 5 (with obs)", True, True),
            ]:
                py = _py_run_sample(include_addons=inc_addons, include_obs=inc_obs)
                br = page.evaluate(f"""() => {{
                    const api = window.__ATLAS_API__;
                    api.state.selectedCore = new Set(ATLAS_CORE_THEMES.map(r => r.id));
                    api.state.selectedAddon = {('new Set(ATLAS_ADDON_THEMES.map(r => r.id))' if inc_addons else 'new Set()')};
                    api.state.includeObservations = {str(inc_obs).lower()};
                    api.executeAnalysis(false);
                    return {{
                        results: api.state.results,
                        manifest: api.buildProvenanceManifest(api.state.results, api.state.runMeta),
                    }};
                }}""")
                py_m = py["manifest"]
                br_m = br["manifest"]
                # The browser records each uploaded Word file under its file name, while the
                # Python reference walks the same fixtures at data/samples/<name>. Compare the
                # SHA-256 digests keyed by basename so every file's hash is still checked exactly.
                br_hashes = {Path(k).name: v for k, v in br_m["file_hashes"].items()}
                py_hashes = {Path(k).name: v for k, v in py_m["file_hashes"].items()}
                assert br_m["total_documents"] == py_m["total_documents"], f"{label}: total_documents mismatch"
                assert br_m["participant_turns_analyzed"] == py_m["participant_turns_analyzed"], f"{label}: entries mismatch {br_m['participant_turns_analyzed']} != {py_m['participant_turns_analyzed']}"
                assert br_hashes == py_hashes, f"{label}: SHA-256 file_hashes mismatch!"
                assert len(br["results"]["quotes"]) == len(py["res"]["quotes_df"]), f"{label}: quotes len mismatch"
                assert len(br["results"]["audit_rows"]) == len(py["audit"]), f"{label}: spotcheck len mismatch ({len(br['results']['audit_rows'])} vs {len(py['audit'])})"
                py_dom = {d["domain_id"]: d for d in py_m["domains"]}
                br_dom = {d["domain_id"]: d for d in br_m["domains"]}
                assert set(py_dom) == set(br_dom)
                for did, pd_row in py_dom.items():
                    bd_row = br_dom[did]
                    for k in ("documents_reporting", "total_documents", "prevalence_pct", "matching_turns", "audit_sha256"):
                        assert bd_row[k] == pd_row[k], f"{label} [{did}.{k}]: browser={bd_row[k]!r} != python={pd_row[k]!r}"
                print(f"[ok] 100% Python-vs-Browser parity: {label} (matches={len(br['results']['quotes'])}, spotcheck={len(br['results']['audit_rows'])}, SHA-256 exact)")

            # Capture live screenshots of Core 10 + Add-Ons 5 view for visual inspection!
            page.screenshot(path=str(STANDALONE_DIR / "preview_summary.png"), full_page=True)

            # Test clicking a ✓ tile jumps to filtered Coded Evidence + Question filter works!
            page.locator("td.tile.present").first.click()
            page.locator("#ev-theme").wait_for(timeout=5000)
            assert page.locator(".ed-evidence-row").count() > 0
            page.locator("#ev-theme").select_option("__all__")
            page.locator("#ev-file").select_option("__all__")
            q_opts = page.locator("#ev-question option").all_inner_texts()
            assert len(q_opts) >= 2 and q_opts[0] == "All questions", f"Expected Question filter options, got {q_opts}"
            first_q = q_opts[1]
            page.locator("#ev-question").select_option(first_q)
            q_provs = page.locator(".ed-evidence-row .ed-provenance").all_inner_texts()
            assert q_provs and all(first_q in p for p in q_provs), f"Question filter leaked rows: {q_provs}"
            print(f"[ok] Coded Evidence Question filter works ({first_q}: {len(q_provs)} rows verified)")

            # Test Spot-Check shows exact highlighted flagged sentences in context + filters!
            page.locator('[data-subtab="spotcheck"]').click()
            sc_examples = page.locator('[data-spotcheck-example="1"]')
            assert sc_examples.count() == 3, f"Expected 3 exact flagged sentences in Spot-Check, got {sc_examples.count()}"
            assert sc_examples.first.locator("mark").count() >= 1
            page.locator("#sc-filter-prio").select_option("Check in Context (Negation or Short Word)")
            assert sc_examples.count() > 0
            page.locator("#sc-filter-prio").select_option("__all__")
            print("[ok] Spot-Check renders exact highlighted flagged sentences in context with priority/theme filters")

            # Test Discover Unlisted Themes + Add Theme to Active Themes
            page.locator('[data-subtab="discover"]').click()
            page.locator("#btn-add-topic").wait_for(timeout=5000)
            before_n = page.evaluate("() => window.__ATLAS_API__.state.results.frequencies.length")
            page.locator("#btn-add-topic").click()
            after_n = page.evaluate("() => window.__ATLAS_API__.state.results.frequencies.length")
            assert after_n == before_n + 1, f"Expected theme count +1, got {before_n} -> {after_n}"
            page.locator("#btn-reset-edits").click()
            reset_n = page.evaluate("() => window.__ATLAS_API__.state.results.frequencies.length")
            assert reset_n == before_n
            print("[ok] Discover Unlisted Themes offline NMF + 1-click Add Theme + Reset works")

            # Tab 1 offers one primary button. Every export that used to sit beside it --
            # the .docx report, .xlsx workbook, tab CSV spec, and .svg chart -- now travels
            # inside the bundle. Download it once and verify each member with Python readers.
            page.locator('[data-subtab="summary"]').click()
            assert page.locator("#btn-dl-zip").inner_text().strip() == "Download All Results (.zip)"
            for removed_id in ("#btn-dl-docx", "#btn-dl-xlsx", "#btn-dl-csv", "#btn-dl-svg"):
                assert page.locator(removed_id).count() == 0, f"Tab 1 must not offer {removed_id} beside the bundle"
            tab1_bundle = _download_results_bundle(page, "#btn-dl-zip", tmp / "tab1_bundle.zip")
            dq_rows = list(csv.DictReader(io.StringIO(_bundle_member(tab1_bundle, "direct_quotes_inventory.csv").decode("utf-8-sig"))))
            assert len(dq_rows) == 6 and all(r["evidence_type"] == "notable_quote_verbatim" for r in dq_rows), dq_rows
            print("[ok] Tab 1 ships one 'Download All Results (.zip)'; its direct_quotes_inventory.csv member holds strictly notable_quote_verbatim rows (6/6)")

            svg_root = ET.fromstring(_bundle_member(tab1_bundle, "atlas_theme_chart.svg").decode("utf-8"))
            assert svg_root.tag.endswith("svg")
            assert any(el.tag.endswith("title") and (el.text or "").strip() for el in svg_root)
            assert any(el.tag.endswith("desc") and (el.text or "").strip() for el in svg_root)
            print("[ok] Bundle member 'atlas_theme_chart.svg' is a valid WCAG-accessible SVG with <title> and <desc>")

            docx_out = tmp / "br_report.docx"
            docx_out.write_bytes(_bundle_member(tab1_bundle, "atlas_summary_report.docx"))
            d_obj = docx.Document(str(docx_out))
            d_txt = "\n".join(p.text for p in d_obj.paragraphs) + "\n" + "\n".join(c.text for t in d_obj.tables for r in t.rows for c in r.cells)
            # The Browser Edition ships no built-in fixtures, so the report must NOT print the
            # practice-data notice; it still declares its corpus and section structure.
            assert "ATLAS Qualitative Summary Report" in d_txt and "1. Summary at a Glance" in d_txt and "Technical and Audit Appendix" in d_txt and "Appendix D. Skipped Questions and Session Headers" in d_txt
            assert "Practice Data Notice" not in d_txt, "Report claims built-in sample files that are no longer embedded"
            assert len(d_obj.inline_shapes) >= 1, "Expected embedded bar chart PNG in Browser Word report!"
            assert abs(d_obj.sections[0].left_margin.inches - 0.9) < 0.02
            assert "header_or_summary_table" not in d_txt, "Raw internal parser code leaked into report!"
            # Verify short group headers (Control, Treatment) & descending sort in Theme Counts Breakdown
            grid_tbl = next(t for t in d_obj.tables if [c.text.strip() for c in t.rows[0].cells][0] == "Theme" and "Groups" in [c.text.strip() for c in t.rows[0].cells])
            grid_hdrs = [c.text.strip() for c in grid_tbl.rows[0].cells]
            assert "Control" in grid_hdrs and "Treatment" in grid_hdrs, f"Expected short group headers, got {grid_hdrs}"
            sum_tbl = next(t for t in d_obj.tables if [c.text.strip() for c in t.rows[0].cells][:3] == ["Theme", "Focus Groups", "Theme Matches"])
            sum_counts = [int(r.cells[2].text.strip()) for r in sum_tbl.rows[1:]]
            assert sum_counts == sorted(sum_counts, reverse=True), f"Theme Counts Breakdown not sorted descending: {sum_counts}"
            print("[ok] Browser-generated two-layer Word Summary Report (.docx) verified: embedded PNG chart, 0.9in margins, short labels, descending sort, Technical Appendix")

            # Safari/Edge fallback: a visible direct link to the last download sits under the bar
            fallback_links = page.locator(".ed-dl-fallback a")
            assert fallback_links.count() >= 1, "Missing download fallback link under the download bar"
            assert page.locator(".ed-dl-fallback").first.is_visible(), "Download fallback link is hidden"
            fb_href = fallback_links.first.get_attribute("href")
            fb_name = fallback_links.first.get_attribute("download")
            assert fb_href.startswith("blob:") and fb_name == BUNDLE_NAME, (fb_href, fb_name)
            with page.expect_download() as dl_fallback:
                fallback_links.first.click()
            assert dl_fallback.value.suggested_filename == BUNDLE_NAME
            print(f"[ok] Visible one-tap fallback link renders and re-downloads ({fb_name})")

            # The blob URL is released after ~15s, so the fallback link must retire with it
            # instead of offering a Save link that can no longer work.
            page.wait_for_timeout(16000)
            assert page.evaluate("() => window.__ATLAS_API__.state.lastDownload") is None, "lastDownload not cleared after blob URL expiry"
            assert page.locator(".ed-dl-fallback a").count() == 0, "Stale Save link left after blob URL expiry"
            assert not page.locator(".ed-dl-fallback").first.is_visible(), "Stale download fallback still visible after expiry"
            print("[ok] Download fallback retires once its 15s blob URL expires (no dead Save link)")

            xlsx_out = tmp / "br_freq.xlsx"
            xlsx_out.write_bytes(_bundle_member(tab1_bundle, "atlas_theme_frequencies.xlsx"))
            wb_obj = openpyxl.load_workbook(str(xlsx_out))
            assert wb_obj.sheetnames == ["Empirical Frequencies", "Coded Evidence", "Methodology & Audit"], wb_obj.sheetnames
            print("[ok] Bundle member 'atlas_theme_frequencies.xlsx' opens cleanly in openpyxl with all 3 sheets")

            # 1-click "Download All Results (.zip)" bundle: click the primary button, save the
            # archive, and unpack it with Python's own zipfile so the container is verified by
            # an independent reader rather than by the same JS writer that produced it.
            with page.expect_download() as dl_zip:
                page.locator("#btn-dl-zip").click()
            assert dl_zip.value.suggested_filename == "atlas_results_bundle.zip", dl_zip.value.suggested_filename
            zip_out = tmp / "atlas_results_bundle.zip"
            dl_zip.value.save_as(str(zip_out))
            zip_state = page.evaluate("""() => {
                const res = window.__ATLAS_API__.state.results;
                return {
                    quotes: res.quotes.length,
                    direct: res.quotes.filter(q => q.evidence_type === "notable_quote_verbatim").length,
                };
            }""")
            with zipfile.ZipFile(zip_out) as zf:
                names = set(zf.namelist())
                required_members = {
                    "atlas_summary_report.docx",
                    "atlas_theme_frequencies.xlsx",
                    "coded_evidence_inventory.csv",
                    "atlas_theme_chart.svg",
                    "provenance_manifest.json",
                    "atlas_active_codebook.yaml",
                    "atlas_spot_check_report.csv",
                }
                missing = required_members - names
                assert not missing, f"Results bundle missing {sorted(missing)} (has {sorted(names)})"
                assert "direct_quotes_inventory.csv" in names, (
                    f"Bundle must carry the tab's own CSV spec filename, has {sorted(names)}"
                )
                assert zf.testzip() is None, "Results bundle failed its CRC check"
                for member in ("atlas_summary_report.docx", "atlas_theme_frequencies.xlsx"):
                    assert zipfile.is_zipfile(io.BytesIO(zf.read(member))), f"{member} is not a valid ZIP container"
                docx.Document(io.BytesIO(zf.read("atlas_summary_report.docx")))
                openpyxl.load_workbook(io.BytesIO(zf.read("atlas_theme_frequencies.xlsx")))
                bundled_manifest = json.loads(zf.read("provenance_manifest.json").decode("utf-8"))
                bundled_codebook = yaml.safe_load(zf.read("atlas_active_codebook.yaml").decode("utf-8"))
                bundled_rows = list(csv.DictReader(io.StringIO(zf.read("coded_evidence_inventory.csv").decode("utf-8-sig"))))
                direct_rows = list(csv.DictReader(io.StringIO(zf.read("direct_quotes_inventory.csv").decode("utf-8-sig"))))
                bundled_svg = ET.fromstring(zf.read("atlas_theme_chart.svg").decode("utf-8"))
                tab1_payloads = {name: zf.read(name) for name in
                                 ("coded_evidence_inventory.csv", "atlas_spot_check_report.csv", "atlas_theme_chart.svg")}
            assert bundled_svg.tag.endswith("svg"), bundled_svg.tag
            assert any(el.tag.endswith("title") and (el.text or "").strip() for el in bundled_svg)
            assert any(el.tag.endswith("desc") and (el.text or "").strip() for el in bundled_svg)
            assert bundled_manifest["total_documents"] == 2 and bundled_manifest["file_hashes"], bundled_manifest
            assert bundled_codebook["domains"], "Bundled active codebook exported no themes"
            assert len(bundled_rows) == zip_state["quotes"], f"Bundled coded evidence has {len(bundled_rows)} rows, page has {zip_state['quotes']}"
            assert len(direct_rows) == zip_state["direct"] == 6, direct_rows
            print(f"[ok] 'Download All Results (.zip)' bundle verified by Python zipfile: {len(names)} members ({sorted(names)}), valid embedded .docx/.xlsx/svg, {len(bundled_rows)} coded rows, {len(direct_rows)} direct quotes, parseable manifest + codebook")

            # The Exports tab has its own bundle button and must ship the SAME archive, chart
            # included, even though that tab never renders the chart into the DOM.
            page.locator('[data-tab="exports"]').click()
            page.locator("#btn-dl-zip-2").wait_for(timeout=5000)
            # The Analyst Downloads bar is the bundle plus the live-theme codebook. The
            # provenance manifest and spot-check report live inside the bundle, so their
            # separate buttons (and the whole Audit download bar) are gone.
            assert page.locator("#btn-dl-yaml-2").inner_text().strip() == "Save Active Themes (.yaml)"
            for removed_id in ("#btn-dl-docx-2", "#btn-dl-xlsx-2", "#btn-dl-csv-2", "#btn-dl-verbatim-2",
                               "#btn-dl-manifest", "#btn-dl-spotcheck-2"):
                assert page.locator(removed_id).count() == 0, f"Exports tab must not offer the redundant {removed_id}"
            zip2_out = _download_results_bundle(page, "#btn-dl-zip-2", tmp / "atlas_results_bundle_exports.zip")
            with zipfile.ZipFile(zip2_out) as zf2:
                names_tab2 = set(zf2.namelist())
                assert "atlas_theme_chart.svg" in names_tab2, f"Exports-tab bundle omitted the chart: {sorted(names_tab2)}"
                et2 = ET.fromstring(zf2.read("atlas_theme_chart.svg").decode("utf-8"))
                assert et2.tag.endswith("svg") and et2.get("id") == "atlas-main-chart-svg", et2.tag
                for member, payload in tab1_payloads.items():
                    assert zf2.read(member) == payload, f"{member} differs between the Themes-tab and Exports-tab bundles"
            assert names_tab2 == names, f"Tab 1 and Tab 2 bundles differ: {sorted(names_tab2 ^ names)}"
            with page.expect_download() as dl_yaml:
                page.locator("#btn-dl-yaml-2").click()
            assert dl_yaml.value.suggested_filename == "atlas_active_codebook.yaml", dl_yaml.value.suggested_filename
            yaml_out = tmp / "active_codebook.yaml"
            dl_yaml.value.save_as(str(yaml_out))
            live_codebook_ids = {d["id"] for d in yaml.safe_load(yaml_out.read_text(encoding="utf-8"))["domains"]}
            bundled_codebook_ids = {d["id"] for d in yaml.safe_load(_bundle_member(zip2_out, "atlas_active_codebook.yaml").decode("utf-8"))["domains"]}
            assert live_codebook_ids and live_codebook_ids == bundled_codebook_ids, (
                f"Live .yaml download diverged from the bundled codebook: {sorted(live_codebook_ids ^ bundled_codebook_ids)}"
            )
            page.locator('[data-tab="themes"]').click()
            page.locator("#btn-dl-zip").wait_for(timeout=5000)
            print(f"[ok] Exports-tab 'Download All Results (.zip)' ships the identical {len(names_tab2)}-member archive, chart SVG included, with the Themes tab never rendered; 'Save Active Themes (.yaml)' matches the bundled codebook ({len(live_codebook_ids)} themes)")

            # Editing theme selection after a run marks the page dirty but keeps the cached
            # results downloadable. The bundle's codebook must still describe the run it ships
            # with, so it is built from the rules pinned at run time, not from live settings.
            orig_selection = page.evaluate("""() => ({
                core: [...window.__ATLAS_API__.state.selectedCore],
                addon: [...window.__ATLAS_API__.state.selectedAddon],
            })""")
            page.evaluate("""() => {
                const s = window.__ATLAS_API__.state;
                s.selectedCore = new Set([...s.selectedCore].slice(0, 1));
                s.selectedAddon = new Set();
                window.__ATLAS_API__.renderAll();
            }""")
            with page.expect_download() as dl_zip_resel:
                page.locator("#btn-dl-zip").click()
            resel_out = tmp / "atlas_results_bundle_reselected.zip"
            dl_zip_resel.value.save_as(str(resel_out))
            with zipfile.ZipFile(resel_out) as zf_resel:
                resel_manifest = json.loads(zf_resel.read("provenance_manifest.json").decode("utf-8"))
                resel_codebook = yaml.safe_load(zf_resel.read("atlas_active_codebook.yaml").decode("utf-8"))
            run_ids = {d["domain_id"] for d in resel_manifest["domains"]}
            codebook_ids = {d["id"] for d in resel_codebook["domains"]}
            assert codebook_ids == run_ids, (
                f"Bundled codebook does not describe the bundled run: only-in-codebook={sorted(codebook_ids - run_ids)}, "
                f"only-in-run={sorted(run_ids - codebook_ids)}"
            )
            assert {d["name"] for d in resel_codebook["domains"]} == {d["domain_name"] for d in resel_manifest["domains"]}
            live_core = page.evaluate("() => [...window.__ATLAS_API__.state.selectedCore]")
            assert len(live_core) == 1 and len(run_ids) > 1, (
                f"Test did not actually diverge live settings ({len(live_core)} themes) from the run ({len(run_ids)} themes)"
            )
            page.evaluate("""(sel) => {
                const s = window.__ATLAS_API__.state;
                s.selectedCore = new Set(sel.core);
                s.selectedAddon = new Set(sel.addon);
                window.__ATLAS_API__.renderAll();
            }""", orig_selection)
            print(f"[ok] Theme selection narrowed to {len(live_core)} after the run, yet the bundled codebook still lists all {len(codebook_ids)} themes the bundled report and frequencies contain")

            # Changing an analysis setting after a download retires the previous export link,
            # so it can never save a report from the state the analyst already moved on from.
            page.locator("#chk-spelling").check()
            assert page.locator(".ed-dl-fallback a").count() == 0, "Stale export link survived a settings change"
            assert not page.locator(".ed-dl-fallback").first.is_visible(), "Stale export fallback still visible after a settings change"
            page.locator("#chk-spelling").uncheck()
            print("[ok] Download fallback retires as soon as analysis settings change")

            # -----------------------------------------------------------------
            # Test 2: Vertically Merged Continuation-Cell Structural-Row Guards
            # -----------------------------------------------------------------
            # Downloading, then swapping the input files, must retire the previous export link.
            page.locator('[data-subtab="summary"]').click()
            _download_results_bundle(page, "#btn-dl-zip", tmp / "pre_upload_bundle.zip")
            assert page.locator(".ed-dl-fallback a").count() == 1, "Expected a fallback link before the input change"
            page.locator("#file-input").set_input_files(str(merged_docx))
            page.locator(".ed-chip", has_text="merged_guards.docx").wait_for(timeout=15000)
            assert page.locator(".ed-dl-fallback a").count() == 0, "Stale export link survived a file upload"
            print("[ok] Download fallback retires when the input files change")
            page.locator("#chk-obs").check()
            page.locator("#btn-run").click()
            py_parser = UniversalTranscriptParser(include_evidence_types=("key_point_paraphrase", "notable_quote_verbatim", "observation"))
            py_turns = py_parser.parse_file(str(merged_docx))
            br_turns = page.evaluate("() => window.__ATLAS_API__.state.results.tagged_turns")
            assert [t["text"] for t in br_turns] == [t["text"] for t in py_turns], (
                f"Merged-cell guard mismatch!\nBR: {[t['text'] for t in br_turns]}\nPY: {[t['text'] for t in py_turns]}"
            )
            print("[ok] 100% Python-vs-Browser parity on vertically merged continuation-cell structural guards")

            # -----------------------------------------------------------------
            # Test 3: Multi-Sheet Excel Survey + Blank Rows + Repeated IDs + Spelling Tolerance + Spot-Check Exclude
            # -----------------------------------------------------------------
            page.locator("#file-input").set_input_files(str(survey_xlsx))
            page.locator("#sel-sheet").select_option("Open_Ended")
            page.locator("#sel-id-col").select_option("Respondent_ID")
            page.locator("#chk-spelling").check()
            page.locator("#btn-run").click()
            body_text = page.locator("body").inner_text()
            assert "3 written answers scanned (2 rows left this question blank)" in body_text, "Missing exact blank-row summary!"
            assert "response rate" not in body_text.lower() or "rather than a study response rate" in body_text.lower()

            # Compare Python AtlasEngine on exact same multi-sheet Excel (per_row + spelling_tolerance=True)
            py_eng = AtlasEngine(str(ATLAS_REPO / "config" / "gbi_focus_group_starter.yaml"))
            py_ex = py_eng.process_corpus(
                [str(survey_xlsx)],
                tabular_options={"text_col": "Open_Feedback", "id_col": "Respondent_ID", "sheet_name": "Open_Ended", "duplicate_id_policy": "per_row"},
                group_by_source=False,
                spelling_tolerance=True,
            )
            br_ex = page.evaluate("""() => {
                const api = window.__ATLAS_API__;
                api.state.selectedCore = new Set(ATLAS_CORE_THEMES.map(r => r.id));
                api.state.selectedAddon = new Set();
                api.executeAnalysis(false);
                return api.state.results;
            }""")
            assert br_ex["total_documents"] == py_ex["total_documents"] == 3
            assert len(br_ex["quotes"]) == len(py_ex["quotes_df"]) == 3, (len(br_ex["quotes"]), len(py_ex["quotes_df"]))
            assert sorted(t["matched_span"].lower() for t in br_ex["typo_matches"]) == ["chldcare", "educacoin", "gorceries"]
            assert sorted(py_ex["typo_matches_df"]["matched_span"].str.lower().tolist()) == ["chldcare", "educacoin", "gorceries"]
            assert br_ex["quotes"][0].get("respondent_id") == "R01"
            # The tab's own CSV spec ("Download Verbatim Entries (.csv)") has no separate
            # button any more; it ships inside the bundle under its spec filename.
            assert page.locator("#btn-dl-csv").count() == 0, "Tab 1 must not offer a standalone CSV button"
            ex_bundle = _download_results_bundle(page, "#btn-dl-zip", tmp / "excel_bundle.zip")
            ex_rows = list(csv.DictReader(io.StringIO(_bundle_member(ex_bundle, "verbatim_entries_inventory.csv").decode("utf-8-sig"))))
            assert len(ex_rows) == 3 and all(r["evidence_type"] == "verbatim_turn" for r in ex_rows), ex_rows
            print("[ok] 100% Python-vs-Browser parity on multi-sheet Excel + DL=1 spelling tolerance + bundle member 'verbatim_entries_inventory.csv' row parity")

            # Verify exported .xlsx preserves Respondent ID under per_row
            ex_xlsx_out = tmp / "ex_per_row.xlsx"
            ex_xlsx_out.write_bytes(_bundle_member(ex_bundle, "atlas_theme_frequencies.xlsx"))
            wb_ex = openpyxl.load_workbook(str(ex_xlsx_out))
            ev_sheet = wb_ex["Verbatim Quotes"]
            hdrs = [ev_sheet.cell(1, c).value for c in range(1, ev_sheet.max_column + 1)]
            assert "Respondent ID" in hdrs, hdrs
            print("[ok] Browser-exported .xlsx preserves Respondent ID column under per_row")

            # Spot-Check 1-click exclude on spelling match ('gorceries') removes it cleanly
            page.locator('[data-subtab="spotcheck"]').click()
            page.locator("#sc-domain").select_option("food_groceries_basic_needs")
            page.locator('[data-excl-word="gorceries"]').check()
            page.locator("#btn-apply-spotcheck").click()
            after_excl = page.evaluate("() => window.__ATLAS_API__.state.results.quotes.length")
            assert after_excl == 2, f"Expected 2 matches after excluding gorceries, got {after_excl}"
            print("[ok] Spot-Check 1-click exclusion removes flagged spelling match and recodes instantly")

            # Switch to combine repeated IDs -> N drops from 3 to 2 unique respondents
            page.locator('input[name="dup-policy"][value="combine"]').check()
            page.locator("#btn-run").click()
            comb_n = page.evaluate("() => window.__ATLAS_API__.state.results.total_documents")
            assert comb_n == 2, f"Expected 2 unique respondents under combine, got {comb_n}"
            print("[ok] Repeated Respondent IDs combine mode reduces N from 3 rows to 2 unique respondents")

            # -----------------------------------------------------------------
            # Test 4: Clear -> Run Guardrail & Adversarial XSS Escaping
            # -----------------------------------------------------------------
            page.evaluate("""() => {
                const api = window.__ATLAS_API__;
                api.state.selectedCore = new Set();
                api.state.selectedAddon = new Set();
                api.executeAnalysis(false);
            }""")
            assert "Select at least one theme" in page.locator('[role="alert"]').inner_text()
            print("[ok] Clear -> Run guardrail blocks 0-theme run cleanly")

            page.locator("summary", has_text="Upload Custom Themes").click()
            page.locator("#yaml-input").set_input_files(str(adv_yaml))
            page.locator("#drawer-custom summary", has_text="adv.yaml").wait_for(timeout=5000)
            page.locator("#btn-run").click()
            page.locator('[data-kpi="matches"]').wait_for(timeout=10000)
            xss_fired = page.evaluate("() => Boolean(window.__xss)")
            assert not xss_fired, "XSS FIRED on adversarial theme name!"
            loaded_adv_names = page.evaluate("() => window.__ATLAS_API__.state.results.frequencies.map(f => f.domain_name)")
            assert loaded_adv_names == ["Costs <b>bold</b> <img src=x onerror=window.__xss=1>"], loaded_adv_names
            print("[ok] PyYAML custom theme file parsed cleanly & adversarial HTML/XSS theme name safely escaped (0 script execution)")

            # -----------------------------------------------------------------
            # Test 5: Large-Corpus Pagination (> 200 Coded Evidence & > 150 Spot-Check Flags)
            # -----------------------------------------------------------------
            large_csv = tmp / "large_corpus_220.csv"
            with open(large_csv, "w", encoding="utf-8", newline="") as fh:
                w = csv.writer(fh)
                w.writerow(["Respondent_ID", "Response"])
                for idx in range(1, 221):
                    w.writerow([f"R{idx:03d}", f"Entry {idx:03d}: We stopped by the carpet shop today."])

            page.locator("summary", has_text="Upload Custom Themes").click()
            page.locator("#btn-clear-yaml").click()
            page.locator("summary", has_text="Core Evaluation Themes").click()
            page.locator("#btn-core-all").click()
            page.locator("#file-input").set_input_files(str(large_csv))
            page.locator("#sel-text-col").select_option("Response")
            page.locator("#sel-id-col").select_option("Respondent_ID")
            page.locator("#chk-spelling").uncheck()
            page.locator("#btn-run").click()
            page.locator('[data-kpi="matches"]').wait_for(timeout=10000)

            # 5a. Coded Evidence pagination (> 200 rows)
            page.locator('[data-subtab="evidence"]').click()
            assert page.locator(".ed-evidence-row").count() == 50, "Expected 50 rows on Evidence page 1"
            assert "Showing 1–50 of 220 coded matches (Page 1 of 5)" in page.locator('[data-pager="ev-top"]').inner_text()
            assert page.locator("#ev-prev").is_disabled()
            assert "Entry 001:" in page.locator(".ed-evidence-row").first.inner_text()

            for _ in range(4):
                page.locator("#ev-next").click()
            assert page.locator(".ed-evidence-row").count() == 20, "Expected 20 rows on Evidence page 5"
            assert "Showing 201–220 of 220 coded matches (Page 5 of 5)" in page.locator('[data-pager="ev-top"]').inner_text()
            assert page.locator("#ev-next").is_disabled()
            assert "Entry 220:" in page.locator(".ed-evidence-row").last.inner_text()

            page.locator("#ev-prev").click()
            assert "Showing 151–200 of 220 coded matches (Page 4 of 5)" in page.locator('[data-pager="ev-top"]').inner_text()

            # Filtering reaches row 220 immediately and hides pager when <= 50 matches
            page.locator("#ev-search").fill("Entry 220")
            assert page.locator(".ed-evidence-row").count() == 1
            assert "Entry 220:" in page.locator(".ed-evidence-row").first.inner_text()
            assert page.locator('[data-pager="ev-top"]').count() == 0

            # Clear filter and test Show all (220) + Back to pages
            page.locator("#ev-search").fill("")
            page.locator("#ev-show-all").click()
            assert page.locator(".ed-evidence-row").count() == 220, "Expected all 220 rows when Show all is active"
            assert "Showing all 220 coded matches" in page.locator('[data-pager="ev-top"]').inner_text()
            assert "Entry 220:" in page.locator(".ed-evidence-row").last.inner_text()
            page.locator("#ev-show-all").click()
            assert page.locator(".ed-evidence-row").count() == 50
            print("[ok] Large-corpus Coded Evidence pagination (220 > 200): Next/Prev to row 220, search, and Show all verified")

            # 5b. Spot-Check Flagged Sentences pagination (> 150 rows)
            page.locator('[data-subtab="spotcheck"]').click()
            sc_rows = page.locator('[data-spotcheck-example="1"]')
            assert sc_rows.count() == 50, f"Expected 50 Spot-Check rows on page 1, got {sc_rows.count()}"
            assert "Showing 1–50 of 220 flagged sentences (Page 1 of 5)" in page.locator('[data-pager="sc-top"]').inner_text()
            assert page.locator("#sc-prev").is_disabled()

            for _ in range(4):
                page.locator("#sc-next").click()
            assert sc_rows.count() == 20, f"Expected 20 Spot-Check rows on page 5, got {sc_rows.count()}"
            assert "Showing 201–220 of 220 flagged sentences (Page 5 of 5)" in page.locator('[data-pager="sc-top"]').inner_text()
            assert page.locator("#sc-next").is_disabled()
            assert "Entry 220:" in sc_rows.last.inner_text()
            assert sc_rows.last.locator("mark").inner_text().lower() == "car"

            page.locator("#sc-show-all").click()
            assert sc_rows.count() == 220, f"Expected all 220 Spot-Check rows on Show all, got {sc_rows.count()}"
            assert "Showing all 220 flagged sentences" in page.locator('[data-pager="sc-top"]').inner_text()
            assert "Entry 220:" in sc_rows.last.inner_text()
            page.locator("#sc-show-all").click()
            assert sc_rows.count() == 50
            print("[ok] Large-corpus Spot-Check pagination (220 > 150): Next/Prev to row 220 with <mark>, and Show all verified")

            # 5c. Printable Word summary discloses preview caps while Excel keeps all 220 rows
            page.locator('[data-subtab="summary"]').click()
            lg_bundle = _download_results_bundle(page, "#btn-dl-zip", tmp / "large_bundle.zip")
            lg_docx = tmp / "large_summary.docx"
            lg_docx.write_bytes(_bundle_member(lg_bundle, "atlas_summary_report.docx"))
            lg_doc = docx.Document(str(lg_docx))
            lg_txt = "\n".join(p.text for p in lg_doc.paragraphs)
            assert "Showing the first 25 of 220 matches" in lg_txt
            assert "Showing the first 50 of 220 flagged matches" in lg_txt

            lg_xlsx = tmp / "large_freq.xlsx"
            lg_xlsx.write_bytes(_bundle_member(lg_bundle, "atlas_theme_frequencies.xlsx"))
            lg_wb = openpyxl.load_workbook(str(lg_xlsx))
            assert lg_wb["Verbatim Quotes"].max_row == 221, f"Expected 1 header + 220 rows in Excel, got {lg_wb['Verbatim Quotes'].max_row}"
            print("[ok] Large-corpus exports verified: printable Word discloses preview cap; Excel exports all 220 rows")

            # -----------------------------------------------------------------
            # Test 6: Codex Round-1 Regression Guards (Run preserves edits,
            #         collision-free labels after normalization, chart >= 11pt)
            # -----------------------------------------------------------------
            # 6a. Verify embedded chart PNG in Word report is 1360px wide with un-squashed aspect ratio (32px = 11.01pt >= 10.5pt)
            import re as _re
            from PIL import Image
            with zipfile.ZipFile(lg_docx) as zf:
                chart_bytes = zf.read("word/media/chart1.png")
                doc_xml_txt = zf.read("word/document.xml").decode("utf-8")
            with Image.open(io.BytesIO(chart_bytes)) as cim:
                cw, ch = cim.size
            assert cw == 1360 and ch >= 180, f"Unexpected report chart dimensions: {cw}x{ch}"
            ext_m = _re.search(r'<wp:extent cx="(\d+)" cy="(\d+)"/>', doc_xml_txt)
            assert ext_m, "Missing wp:extent for report chart"
            cx_emu, cy_emu = int(ext_m.group(1)), int(ext_m.group(2))
            disp_w_in = cx_emu / 914400.0
            disp_h_in = cy_emu / 914400.0
            assert abs(disp_w_in - 6.5) < 0.01, f"Expected 6.5in chart width, got {disp_w_in:.3f}in"
            assert abs((disp_h_in / disp_w_in) - (ch / cw)) < 0.02, f"Chart aspect ratio squashed: {disp_h_in/disp_w_in:.4f} vs {ch/cw:.4f}"
            eff_pt = 32.0 * 72.0 / (cw / disp_w_in)
            assert eff_pt >= 10.5, f"Effective chart label font {eff_pt:.2f}pt < 10.5pt floor"
            print(f"[ok] Embedded report chart PNG verified ({cw}x{ch}px -> {disp_w_in:.2f}x{disp_h_in:.2f} in, 32px text = {eff_pt:.2f}pt >= 10.5pt)")

            # 6b. friendlyGroupLabels, 3-way duplicate theme disambiguation, and long chart label suffix preservation
            lbl_map = page.evaluate('() => friendlyGroupLabels(["room_one.docx", "room__one.docx"])')
            assert len(set(lbl_map.values())) == 2, f"friendlyGroupLabels collided: {lbl_map}"
            dup_map = page.evaluate('() => Object.fromEntries(disambiguateThemeLabels([["a","Costs"],["b","Costs"],["c","Costs (a)"]]))')
            assert len(set(dup_map.values())) == 3, f"3-way theme collision: {dup_map}"
            short_lbls = page.evaluate('() => shortenChartLabels([{domain_id:"a",label:"Housing affordability and stability (a)"},{domain_id:"b",label:"Housing affordability and stability (b)"}], 34)')
            assert len(set(short_lbls)) == 2 and short_lbls[0].endswith("(a)") and short_lbls[1].endswith("(b)"), f"Long chart labels collided: {short_lbls}"
            print(f"[ok] Labels collision-free: groups={lbl_map}, 3-way={dup_map}, chart={short_lbls}")

            # 6c. Spot-Check exclusion MUST survive ordinary Run Analysis click & reset on explicit Reset
            page.locator('[data-subtab="spotcheck"]').click()
            page.locator('input[data-excl-word="carpet"]').check()
            page.locator("#btn-apply-spotcheck").click()
            assert page.locator('[data-kpi="matches"]').inner_text().strip() == "0"
            page.locator("#btn-run").click()
            assert page.locator('[data-kpi="matches"]').inner_text().strip() == "0", "Run Analysis wiped Spot-Check exclusion!"
            page.locator("#btn-reset-edits").click()
            assert page.locator('[data-kpi="matches"]').inner_text().strip() == "220", "Reset did not restore base themes!"
            print("[ok] Ordinary Run Analysis preserves Spot-Check exclusions; Reset in-app edits restores cleanly")

            # 6d. A run that is replaced while the archive is being built must never be saved
            # half-stale: the bundle is withheld and the analyst is told to re-run. Simulated by
            # clearing the active run from inside the first awaited builder.
            page.locator('[data-subtab="summary"]').click()
            page.locator("#btn-dl-zip").wait_for(timeout=5000)
            assert page.evaluate("() => typeof window.buildSummaryReportDocx") == "function", (
                "Cannot arm the mid-build consistency probe: report builder is not a global"
            )
            page.evaluate("""() => {
                window.__origDocx = window.buildSummaryReportDocx;
                window.buildSummaryReportDocx = async (...args) => {
                    const blob = await window.__origDocx(...args);
                    window.__ATLAS_API__.state.results = null;  // a new run/clear lands mid-build
                    return blob;
                };
            }""")
            page.locator("#btn-dl-zip").click()
            page.wait_for_function(
                "() => /Analysis changed while the results bundle/.test(document.body.innerText)",
                timeout=30000,
            )
            last_dl = page.evaluate("() => window.__ATLAS_API__.state.lastDownload")
            assert not (last_dl and last_dl.get("filename") == "atlas_results_bundle.zip"), (
                "Stale bundle was saved despite the run changing mid-build"
            )
            assert page.locator("#btn-dl-zip").count() == 0, (
                "Download bar still offers the bundle after the active run was cleared"
            )
            print("[ok] A run replaced mid-build withholds the results bundle and surfaces 'Analysis changed while the results bundle was being generated.'")

            browser.close()

    assert not external_reqs, f"Unexpected external network requests: {external_reqs}"
    assert not console_errors, f"Console errors: {console_errors}"
    assert not page_errors, f"Uncaught page errors: {page_errors}"
    print("\nALL STANDALONE PARITY & CHROMIUM CHECKS PASSED (0 external requests, 0 console/page errors)")


if __name__ == "__main__":
    run_parity_suite()

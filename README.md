# ATLAS

**Turn interviews, focus groups, and open-ended survey answers into counts that point back to the words behind them.**

ATLAS reads transcripts and response tables, groups the text by theme, and reports how many people or focus groups mentioned each theme, with the matching quote attached to every count. Analysis runs on the local machine.

The companion article walks through the reasoning behind the tool: [From Spoken Words to Countable Data: Meet ATLAS](https://tooearlytosay.com/research/methodology/from-spoken-words-to-countable-data-meet-atlas/) on [Too Early To Say](https://tooearlytosay.com).

---

## Two Editions

This branch, `non_ai`, is the rule-based edition. Theme matching follows the words defined in a codebook, with no AI model, no accounts, and no API keys. Each match points to the exact quote that produced it.

A separate [`local_ai` branch](https://github.com/dphdame/atlas/tree/local_ai) adds optional routing to a local model. That branch covers its routing rules and evaluation limits in the [ATLAS Local AI Guide](https://github.com/dphdame/atlas/blob/local_ai/docs/ATLAS_Local_AI_Guide.md).

> **SOFTWARE_TEST notice.** Every count, quote, and chart in this README and in `docs/` comes from the fixtures in `data/samples/`. The examples demonstrate software mechanics and are not research findings.

## What ATLAS Does

A study produces text: a recorded interview typed into a transcript, a focus group's notes saved as a Word table, or a spreadsheet of written survey answers. ATLAS reads those files into speaker-attributed turns, so each block of text keeps its speaker, its source file, and its line number. It then applies a codebook, which is a list of themes and the words that signal each one. A theme's count is the number of analytical units that mentioned the theme at least once. The unit follows the data layout: one transcript counts once, Group Mode counts one unit per focus group, and a survey counts the unit chosen in the sidebar, which is each answer row or each respondent ID when repeated IDs combine under one respondent. Because every match keeps its quote and its location, any count in the export can be opened and read against the source.

![Flow diagram of the ATLAS pipeline from transcript and table inputs through UniversalTranscriptParser, then atlas_discover topic discovery alongside AtlasEngine codebook matching, to exports checked by verify_workbook_integrity](docs/figures/atlas_pipeline_architecture.png)

## Ways to Run ATLAS

### In Your Web Browser (no installation)

Open the live workbench at [https://dphdame.github.io/atlas/](https://dphdame.github.io/atlas/), or download `standalone/ATLAS_Workbench.html` from SharePoint or the local repository and open it in Chrome or Edge. The workbench starts with an empty file list and holds the uploaded files and the analysis in browser memory. The ATLAS page makes no network requests during a run. The hosting site that delivers the page, and any browser extensions, sit outside the tool's control.

### As a Desktop App (Windows or Mac)

* **macOS:** double-click `run.command`.
* **Windows:** double-click `run.bat`.

The launcher checks for Python 3.10 or newer, creates a `.venv` folder, installs `requirements.txt` when the environment is missing or the requirements changed, then opens the workbench at `http://localhost:8501`.

## How Analysis Works

![SOFTWARE_TEST walkthrough of the ATLAS workbench showing the sidebar corpus and codebook selectors, four Tab 1 KPI cards for the survey sample, the prevalence, quote and topic panels, and the Tab 2 export files](docs/figures/atlas_dashboard_ui_walkthrough.png)

1. **Add the files.** Drop in a standard `.docx`, `.vtt`, `.srt`, `.txt`, `.md`, `.csv`, or `.xlsx` file. Three-column focus-group notes switch on **Group Mode**, which treats `1 file = 1 group` and counts **Focus Groups**. For a spreadsheet, the sidebar asks which Excel tab to read and which open-ended answer column to code, and it reports how many written answers it scanned and how many rows left the question blank.
2. **Choose the themes.** **Core Evaluation Themes** arrive pre-checked and cover social policy outcomes such as housing, food, employment, and health care. **Optional Add-On Themes** cover program delivery and policy friction. A custom `.yaml` codebook can replace the set or join it, and the active set saves as a `.yaml` file for the next run.
3. **Click Run Analysis.** The analysis follows the inputs committed at the click, so the report matches the file list and theme set shown on screen. A run produces counts per analytical unit, the matching quotes, and the audit files that record them.
4. **Review the results and download them.** Four tools sit beside the counts:
   * **Quotable Verbatim Only** filters the quote panel to verbatim speech, keeping paraphrased notes out of the quotable set.
   * **Spot-Check Matches** lists matches that need a second look, such as partial words, nearby negations, and short roots, and offers to exclude a word from a theme or switch that theme to exact whole-word matching.
   * **Discover Unlisted Themes** uses **TF-IDF + NMF** to surface topics the active themes missed, with an LDA option in the method settings, and adds a topic to the active themes in one click.
   * **Download All Results (.zip)** bundles the run: `atlas_summary_report.docx`, an Excel workbook of theme frequencies, `coded_evidence_inventory.csv`, the theme chart as an SVG, the spot-check CSV, the active codebook as YAML, and a provenance manifest. The desktop app offers the report, workbook, and quote files as separate download buttons.

## How a Match Becomes a Count

A codebook entry can carry a root word, a context fence, and an exclusion fence. The root is what ATLAS looks for, such as `childcare`. The context fence is a related word that has to appear in the same answer for the root to count, which keeps a passing mention from inflating a theme. The exclusion fence names a disqualifying word. With the default setting, one exclusion term anywhere in the answer removes the theme from that answer. Adding an optional `exclude_window` narrows the veto to matches within a set number of words of the exclusion term. Roots match case-insensitively at the start of a word, and accented and unaccented spellings count as the same word. Each match records its start and end position in the original text, so the highlighted span in the quote panel is the span the count used.

![SOFTWARE_TEST context-fence diagram listing PFL_GAP roots and fence words, then two survey rows where a matched root counts only when a fence word appears in the same turn](docs/figures/atlas_codebook_context_fence.png)

## Checking a Count

Every quote row carries its source file, line number, speaker, verbatim text, match position, and the file's SHA-256 fingerprint. Each prevalence cell in the exported workbook carries an audit stamp comment computed from the theme's counts and the source fingerprints. A verification pass recomputes prevalence from the manifest and compares every cell of the frequency sheet, so an edited count or comment shows up as a mismatch. That check covers the frequency sheet and the manifest. Quote rows and source file hashes sit outside it, and the recorded hash identifies the source file for a manual quote check against the file on disk.

![Four-step SOFTWARE_TEST audit bridge diagram tracing a highlighted verbatim survey quote with file SHA-256 to its coded frequency row, Excel cell audit-stamp comment, and verify_workbook_integrity PASS check](docs/figures/atlas_audit_bridge.png)

## SOFTWARE_TEST Walkthrough: Survey Sample

The table below is engine output for `data/samples/software_test_survey.csv` read with `pfl_case_study_codebook.yaml`. The file holds 7 data rows. The blank R004 answer is skipped, which leaves N = 6 analytical units and 6 participant turns.

| Theme ID | Theme | Units reporting | N | Prevalence (%) | Binomial SE | Matching turns |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `PFL_GAP` | Job Protection & Leave Duration Gap | 1 | 6 | 16.7 | 0.152 | 1 |
| `PFL_REPLACE` | Replacement Worker & Cross-Training Overhead | 0 | 6 | 0.0 | 0.000 | 0 |
| `PFL_WAGE` | Wage Replacement Sufficiency & Low-Wage Take-Up | 0 | 6 | 0.0 | 0.000 | 0 |
| `PFL_PORTAL` | Administrative Portal & Certification Delays | 0 | 6 | 0.0 | 0.000 | 0 |
| `PFL_STIGMA` | Workplace Stigma & Informal Retaliation | 0 | 6 | 0.0 | 0.000 | 0 |

![SOFTWARE_TEST horizontal bar chart of domain prevalence for each pfl_case_study_codebook.yaml domain on the survey sample, with each bar labeled by units reporting, percent and binomial standard error](docs/figures/atlas_labor_market_distribution.png)

The binomial standard error is √(p(1 − p)/N) with a normal-approximation 95% confidence interval. Group Mode hides the interval behind a statistical guardrail, because a handful of focus groups carries too little information for that interval to mean much.

## Privacy and Network Behavior

Analysis runs with no network request. The browser edition and the desktop app differ in where the files and the results live.

* **Browser edition.** The ATLAS page is a static file with no server component that receives the uploaded files, and it holds the files and the analysis in browser memory. Retention inside the browser follows the browser's own settings and its extensions, which sit outside ATLAS.
* **Desktop app.** The launcher starts a local Streamlit server bound to `localhost`, which answers on the loopback interface of that machine and stays unreachable from other devices on a shared network. Usage statistics are switched off at launch. The app reads the selected files plus `config/`, `data/samples/`, and `docs/` inside the ATLAS folder, and renders no remote images, fonts, or scripts.
* **Outside ATLAS.** Cloud sync folders, backup software, and browser extensions sit outside the tool's control, so sensitive transcripts belong in a folder that stays off cloud storage.

## Guides

* [GBI Analyst Quick-Start Guide](docs/ATLAS_GBI_Analyst_Quick_Start.md): a one-page workflow for coding multi-group focus-group `.docx` notes in Group Mode.
* [User Guide](docs/ATLAS_User_Guide.md): installing, loading data, every screen, and every export.
* [Methodology & Reference Manual](docs/ATLAS_Methodology_and_Reference_Manual.md): matching rules, analytical units, discovery, provenance, and the full walkthrough.
* [Practitioner Field Guide](docs/ATLAS_Practitioner_Field_Guide_Program_Evaluation.md): writing evaluation findings and building codebooks.

<details>
<summary>For Developers & Technical Reviewers (Command Line, Python API, & Test Suite)</summary>

### Command line

```bash
git clone -b non_ai https://github.com/dphdame/atlas.git
cd atlas
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py --server.address=localhost --browser.gatherUsageStats=false
```

Installing dependencies needs a network connection. Analysis runs offline.

### Python API

```python
from atlas_engine import AtlasEngine
from atlas_discover import discover_topics

engine = AtlasEngine("config/pfl_case_study_codebook.yaml")
results = engine.process_corpus(
    ["data/samples/software_test_survey.csv"],
    root_dir=".",
    tabular_options={"text_col": "response", "id_col": "respondent_id", "speaker_col": "role"},
)
results["frequencies_df"]          # one row per theme
results["quotes_df"]               # one row per matched participant turn and theme
topics = discover_topics(results["tagged_turns_df"].to_dict("records"), n_topics=3, method="nmf")
engine.export_results(results, "outputs/")

ok, problems = AtlasEngine.verify_workbook_integrity(
    "outputs/actuarial_parameter_matrix.xlsx", "outputs/provenance_manifest.json")
```

`discover_topics` accepts `method="nmf"` for TF-IDF + NMF or `method="lda"` for LDA.

### Test suite

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/anti_shortcut_gate.py --repo . --slice 4
.venv/bin/python scripts/smoke_test.py --max-stage 5
```

The smoke test copies the repository to a temporary folder and runs each stage under an offline guard that blocks any socket call and logs the attempt, which fails the run.

</details>

---

## Citation

```bibtex
@software{cholette2026atlas,
  title  = {ATLAS: Automated Text-to-Ledger Actuarial Synthesis},
  author = {Cholette, Victoria E.},
  year   = {2026},
  url    = {https://github.com/dphdame/atlas}
}
```

## License

Distributed under the MIT License. See [LICENSE](LICENSE).

## Questions or Help Adapting ATLAS

Contact Victoria Cholette on GitHub ([@dphdame](https://github.com/dphdame)) or by email at [hello@tooearlytosay.com](mailto:hello@tooearlytosay.com).

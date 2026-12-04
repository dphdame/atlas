# ATLAS
### Automated Text-to-Ledger Actuarial Synthesis — local qualitative coding, topic discovery, and auditable frequency exports for transcripts and survey tables.

**Python 3.10+ · MIT License · local processing · SHA-256 source provenance**

**Companion article:** [From Spoken Words to Countable Data: Meet ATLAS](https://tooearlytosay.com/research/methodology/from-spoken-words-to-countable-data-meet-atlas/) on [Too Early To Say](https://tooearlytosay.com).

---

## Overview

ATLAS (Automated Text-to-Ledger Actuarial Synthesis) turns interview transcripts, focus-group
recordings exported as text, and open-ended survey tables into counts that can be checked line by line:

* **Parse** `.docx` (including 3-column focus-group notes tables), `.vtt`, `.srt`, `.txt`, `.md`
  transcripts and `.csv` / `.xlsx` response tables into speaker-attributed turns (`universal_transcript_parser.py`).
* **Discover** emergent topics with TF-IDF + NMF (default) or LDA and show each topic's TF-IDF medoid, a real
  participant turn or coded notes entry (`atlas_discover.py`).
* **Code** every participant turn against a YAML codebook with root terms (prefix or exact-word `match_mode`),
  context fences and exclusion fences, and report prevalence over individual units or focus groups (`atlas_engine.py`).
* **Export** an `.xlsx` parameter matrix whose prevalence cells carry an `ATLAS VERIFICATION AUDIT STAMP`
  comment, a `provenance_manifest.json`, and a verbatim quote inventory, then re-verify the workbook
  against the manifest (`AtlasEngine.verify_workbook_integrity`).

### Two editions

The `local_ai` branch (this one) keeps the deterministic workbench and adds an opt-in
**AI Helper (On This Computer)** tab. The helper talks to a free AI program on your own computer through
[Ollama](https://ollama.com/), at `127.0.0.1:11434` by default, and offers four general-purpose analyses
across interviews, focus groups, open-ended surveys, public comments and program evaluations:

1. **Plain-English themes and framing.** Describe each theme in a plain-English sentence. Choose how ATLAS
   sorts what people said: **Stance** (supportive, critical, mixed, neutral), **Barriers vs. Facilitators**,
   **Change Over Time** (improved, worsened, unchanged, no comparison), **Experience Direction** (positive,
   negative, mixed, neutral), or **Your Own Labels**.
2. **Shared views and different views.** See what most speakers agreed on, plus minority or opposing views
   with exact quotes. When fewer than four distinct speakers or groups stated a position, ATLAS labels the
   set as small and reports counts of distinct positions. For public comments, ATLAS can count exact
   form-letter repeats once and report distinct and submitted totals.
3. **Group and period comparisons.** Compare theme coverage and sorting breakdowns across sites, roles,
   regions, or baseline and follow-up, using spreadsheet columns or file labels. Python computes every
   count; the AI supplies labels and text.
4. **Participant-reported pathways.** Pull out cause-and-effect links participants stated in their own words
   ("because", "led to", "prevented", "as a result"). Every link carries the label **participant-reported**.

Every AI quote is grounded by sentence number. ATLAS numbers each sentence (`[S1]..[Sk]`) before the model
reads it, then copies the exact characters from your file. A claim with a wrong sentence number, a
facilitator prompt, or missing evidence moves to **Quote Check (Held-Back Items)**, outside the report. A
hidden safety test checks that the local model ignores fake instructions inside untrusted text. Each AI
suggestion starts as **Unreviewed**; you enter reviewer initials and mark **Keep** or **Remove** beside
its exact quote with a UTC timestamp, and only kept items enter the Front Half of the Word report.
**Word List vs. AI & Check** computes Cohen's kappa against a small hand-coded CSV, with per-label
precision, recall, F1 and a disagreement table. Exports cover a Word report, an 8-tab Excel workbook,
and an audit manifest.

The `non_ai` branch provides the zero-install Browser Edition without Ollama. Setup and workflow details
for the helper live in the [ATLAS Local-AI Guide](docs/ATLAS_Local_AI_Guide.md).

### Evidence boundary

> **About the numbers in this repository.** Every count, quote and figure in this README and in the
> deterministic guides comes from the built-in `SOFTWARE_TEST` fixtures in `data/samples/`. They
> demonstrate software mechanics only and are not empirical research findings. Authentic public-corpus
> results (CFPB, n = 225, and California DHCS, n = 32) and their statistical and measurement limits are
> reported in the [ATLAS Local-AI Guide](docs/ATLAS_Local_AI_Guide.md). Those figures come from recorded
> qualification runs of `scripts/run_local_ai_qualification.py`; the result files and the external
> corpora are not bundled in this repository.

![Flow diagram of the ATLAS pipeline from transcript and table inputs through UniversalTranscriptParser, then atlas_discover topic discovery alongside AtlasEngine codebook matching, to exports checked by verify_workbook_integrity](docs/figures/atlas_pipeline_architecture.png)

---

## Ways to Run ATLAS

### Local-AI Desktop App (this edition)
1. Install [Ollama](https://ollama.com/) and pull a local model once:
   ```bash
   ollama pull qwen2.5:14b
   ```
   On a computer with 16 GB RAM, `qwen2.5:7b` is a lighter alternative.
2. **macOS / Linux:** double-click `run_local_ai.command` (or run `./run_local_ai.command`).
3. **Windows:** double-click `run_local_ai.bat`.

The launcher finds Python 3.10+, creates `.venv`, installs `requirements.txt` when the environment is
missing or the requirements changed (tracked by `.venv/.atlas_deps.sha256`), checks the core imports,
sets `OLLAMA_NO_CLOUD=1` and `OLLAMA_HOST=127.0.0.1:11434` for its own session, binds the workbench to
`localhost`, and opens it at `http://localhost:8501`. `./run_local_ai.command --check-only` provisions
and verifies the environment, reports whether Ollama is installed, and exits 0.

### Browser Edition (zero install, non-AI work)
Open `standalone/ATLAS_Workbench.html` (or `standalone/ATLAS_Workbench.aspx`) offline in Microsoft Edge
or Google Chrome, or use the hosted copy at **[https://dphdame.github.io/atlas/](https://dphdame.github.io/atlas/)**.
Everything runs in browser memory, so uploaded files stay inside the tab, with zero Python install and
zero external network calls. This edition matches the Python engine's word-list rules, merged-cell guards,
spelling check, and SHA-256 provenance digests. The AI Helper tab belongs to the desktop app in this branch.

---

## How Analysis Works

**Inputs.** Load `.docx`, `.vtt`, `.srt`, `.txt`, `.md` transcripts or `.csv` / `.xlsx` response tables.
For a workbook with several sheets, use **Choose Excel tab**. ATLAS detects the **Open-ended question
column to code** (skipping `id` and `*_id` columns), reports `X written answers scanned (Y rows left this
question blank)`, and offers a choice for repeated Respondent IDs (`per_row` or `combine`).

**Group Mode.** Set **Data Type** to **Group / summarized notes** when each file is one group
(`1 file = 1 group`). This is auto-selected for 3-column focus-group notes. Group Mode reports **Focus
Groups** in place of **Analytical Units**, adds the **Group × Theme Grid**, and holds back participant
prevalence percentages and Binomial intervals. **Individual transcripts / survey responses** counts each
respondent as one analytical unit.

**Core Evaluation Themes.** Ten pre-checked GBI and social-policy outcome themes from
`config/gbi_focus_group_starter.yaml`.

**Optional Add-On Themes.** Five non-overlapping program delivery and policy-friction themes from
`config/optional_delivery_addons.yaml`. You can also upload a custom `.yaml` (Replace or Combine) and
save the active theme set.

**Run Analysis.** One click runs coding, discovery, report generation and export checks. Sidebar edits
are held until you click it.

**Quotable Verbatim Only.** A checkbox on **Coded Evidence** that limits the quote list to exact
verbatim text.

**Spot-Check Matches.** Flags partial-word matches, spelling-tolerance rescues, nearby negations and
short unfenced stems; flagged matches stay counted until excluded. Exports `atlas_spot_check_report.csv`
and offers **Exclude Selected Words from Theme** and **Switch Theme to Exact Whole-Word Matching**.

**Discover Unlisted Themes.** Offline **TF-IDF + NMF** (default) or **LDA**, with coverage badges, a
**Most representative example** per topic, and **Add Theme to Active Themes**.

**Exports.** Analyst downloads include `atlas_summary_report.docx`, `actuarial_parameter_matrix.xlsx`,
`verbatim_quotes_inventory.csv` and `coded_evidence_inventory.csv` for structured notes. Audit files
include `provenance_manifest.json`, `atlas_active_codebook.yaml`, an optional
`atlas_typo_matches_inventory.csv`, and SHA-256 digests. In Individual Mode the report gives per-theme
units reporting, N, prevalence, `p`, Binomial SE = √(p(1 − p)/N), and a normal-approximation 95%
confidence interval chart.

**AI Helper (On This Computer).** Run Analysis on your files first, then open this tab. Click **Check
AI Helper on This Computer** to list local models. Pick a plain-English starter library from
`config/local_ai_starters/` (Program & Service Evaluation, Implementation Barriers & Facilitators,
Public Comments & Feedback, or User & Stakeholder Interviews), or keep your uploaded `.yaml`. Choose a
sorting preset, tick the analyses you want, label each file's group and time period, and click
**Run AI Helper Analysis**. Results appear under **Themes & Framing**, **Shared & Different Views**,
**Compare Groups / Periods**, **What Led to What**, **Word List vs. AI & Check**, and
**Quote Check & Downloads**.

![SOFTWARE_TEST walkthrough of the ATLAS workbench showing the sidebar corpus and codebook selectors, four Tab 1 KPI cards for the survey sample, the prevalence, quote and topic panels, and the Tab 2 export files](docs/figures/atlas_dashboard_ui_walkthrough.png)

AI Helper downloads:
* `atlas_local_ai_summary_report.docx` — plain-English Front Half plus an AI Use Disclosure appendix.
* `actuarial_parameter_matrix.xlsx` — the legacy word-list tabs plus 8 `AI_*` sheets:
  `AI_Topics_Framing`, `AI_Uncoded_Rescue`, `AI_Shared_Different_Views`, `AI_Group_Time_Comparison`,
  `AI_Reported_Pathways`, `AI_Calibration_and_Diff`, `AI_Quarantined_Claims`, `AI_Evidence_Spans`.
* `provenance_manifest.json` — SHA-256 fingerprints of your source files, model, prompt and every
  Excel sheet.

### SOFTWARE_TEST walkthrough: survey sample × `pfl_case_study_codebook.yaml`

Output of `AtlasEngine` on `data/samples/software_test_survey.csv` (`text_col="response"`,
`id_col="respondent_id"`, `speaker_col="role"`). The file has 7 data rows; the blank R004 response is
skipped, so N = 6 analytical units and 6 participant turns.

| Domain ID | Domain | Units reporting | N | Prevalence (%) | Binomial SE | Matching turns |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `PFL_GAP` | Job Protection & Leave Duration Gap | 1 | 6 | 16.7 | 0.152 | 1 |
| `PFL_REPLACE` | Replacement Worker & Cross-Training Overhead | 0 | 6 | 0.0 | 0.000 | 0 |
| `PFL_WAGE` | Wage Replacement Sufficiency & Low-Wage Take-Up | 0 | 6 | 0.0 | 0.000 | 0 |
| `PFL_PORTAL` | Administrative Portal & Certification Delays | 0 | 6 | 0.0 | 0.000 | 0 |
| `PFL_STIGMA` | Workplace Stigma & Informal Retaliation | 0 | 6 | 0.0 | 0.000 | 0 |

![SOFTWARE_TEST horizontal bar chart of domain prevalence for each pfl_case_study_codebook.yaml domain on the survey sample, with each bar labeled by units reporting, percent and binomial standard error](docs/figures/atlas_labor_market_distribution.png)

---

## How Coding Works

* **Roots.** Each domain lists root terms (`roots_en`, `roots_es`, or `keywords`). A root matches
  case-insensitively at the start of a word, so `childcare` also matches `childcares`.
* **Accent-insensitive matching with exact spans.** Text and terms are folded by removing Unicode
  combining marks after per-character NFD decomposition, so NFC `é` and NFD `e` + U+0301 both match `e`.
  Characters without a canonical decomposition (`ﬁ`, `ß`) keep their form. Each match maps back to
  `match_char_start` / `match_char_end` in the original, unmodified turn text.
* **Context fences.** With `context_fences` set, a root counts when a fence term occurs in the same
  turn; with `context_window: N` as well, the fence must sit within N tokens of the root. A
  `context_window` without fences has no effect.
* **Exclusion fences.** With `exclude_fences` and no `exclude_window`, any exclusion term in a turn
  vetoes the domain for that turn; with `exclude_window: N`, only roots within N tokens of an exclusion
  term are vetoed.
* **Facilitators.** Facilitator turns stay outside coding. They are named speakers given in
  `facilitator_names`, or, when none are given, a named speaker who asked more than half of at least
  three questions in a transcript. Speakerless lines matching an `interviewer_prompt_patterns` regex
  are excluded too.

![SOFTWARE_TEST context-fence diagram listing PFL_GAP roots and fence words, then two survey rows where a matched root counts only when a fence word appears in the same turn](docs/figures/atlas_codebook_context_fence.png)

### `source_id` and `unit_id`
* `source_id` identifies a file: its POSIX path relative to `root_dir` (for example
  `data/samples/software_test_survey.csv`), or its absolute path when no root is given.
* `unit_id` identifies an analytical unit: the `source_id` for a transcript, and
  `<source_id>::<id>` for a table row with an id column (`<source_id>#row_<line>` when that id cell is
  blank, `<source_id>::row_<line>` when no id column is set).
* Prevalence = distinct `unit_id`s with at least one matching participant turn ÷ all analytical units.

### Provenance and verification
Each quote row carries `source_id`, `unit_id`, `line_number`, `speaker`, `timestamp`, the verbatim
`text`, `match_char_start`, `match_char_end`, `match_text` and the source file's `source_sha256`. Each
prevalence cell in the exported workbook carries an audit-stamp comment with a digest computed from the
domain's counts and every source file's SHA-256. `verify_workbook_integrity` recomputes prevalence,
digests and statements from the manifest and checks every cell of the frequency sheet against them, so
an edited count, comment or statement is reported. The check covers the frequency sheet; compare
`source_sha256` with the files on disk to check the source files.

![Four-step SOFTWARE_TEST audit bridge diagram tracing a highlighted verbatim survey quote with file SHA-256 to its coded frequency row, Excel cell audit-stamp comment, and verify_workbook_integrity PASS check](docs/figures/atlas_audit_bridge.png)

---

## Privacy and Network Behavior

* **Deterministic workflow.** Parsing, coding, discovery and export run on your machine, and the
  deterministic workflow makes zero network calls. `app.py`, `atlas_engine.py`, `atlas_discover.py` and
  `universal_transcript_parser.py` import none of `subprocess`, `urllib`, `requests`, `httpx` or
  `aiohttp` (checked by `scripts/anti_shortcut_gate.py`). The app reads only the selected or uploaded
  files plus `config/`, `data/samples/` and `docs/` inside the ATLAS folder, and renders no remote
  images, fonts or scripts. `scripts/smoke_test.py` runs the unit tests, pipeline and app checks under
  an offline guard that blocks and logs any socket use; a logged call fails the run.
* **Streamlit.** The workbench is a local Streamlit web server. `run_local_ai.command` and
  `run_local_ai.bat` start it with `--server.address=localhost` and
  `--browser.gatherUsageStats=false`, so it binds to your machine's loopback interface (unreachable
  from other devices on a shared Wi-Fi or office network) and keeps usage statistics off. The offline
  guard is a test harness and stays inactive during a normal launch.
* **Local-AI client routing.** `atlas_llm_client.py` allows loopback `127.0.0.1`, `localhost` and `::1`
  by default, and an RFC1918/ULA internal host when `ATLAS_ALLOW_INTERNAL_ENDPOINT=1` is set. It pins the
  resolved IPs, bypasses proxies, refuses redirects, rejects cloud-backed model metadata on
  `/api/tags` and `/api/show`, and checks model digest stability.
* **Launcher session.** `run_local_ai.command` and `run_local_ai.bat` set `OLLAMA_NO_CLOUD=1` and
  `OLLAMA_HOST=127.0.0.1:11434` for their own session and bind Streamlit to `localhost`. ATLAS cannot
  inspect or change an already-running Ollama daemon's environment. To enforce `OLLAMA_NO_CLOUD=1`
  inside Ollama itself, restart it with
  `OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve` on macOS/Linux, or set both as system
  environment variables and restart Ollama on Windows.
* **Observation boundary.** Live test suites recorded 0 observed established non-loopback connections
  across 7,486 continuous 1-second `lsof` polls and 0 external browser requests. 1-second polling
  cannot prove the absence of a sub-second transient connection between samples.
* **Outside ATLAS.** Operating-system services, backup or sync software, and the browser itself are
  outside ATLAS; keep sensitive transcripts in folders that are not synced to cloud storage.

---

## Guides

* [ATLAS Local-AI Guide](docs/ATLAS_Local_AI_Guide.md): setup and workflow for the optional
  on-computer AI helper, covering the four analyses, quote protection, calibration and audited exports,
  with the public-corpus results and their limits.
* [GBI Analyst Quick-Start Guide](docs/ATLAS_GBI_Analyst_Quick_Start.md): 1-page offline workflow
  for coding multi-group focus-group `.docx` notes in Group Mode.
* [User Guide](docs/ATLAS_User_Guide.md): installing, loading data, reading every screen, exports.
* [Methodology & Reference Manual](docs/ATLAS_Methodology_and_Reference_Manual.md): matching rules,
  units, discovery, provenance and a full `SOFTWARE_TEST` walkthrough.
* [Practitioner Field Guide](docs/ATLAS_Practitioner_Field_Guide_Program_Evaluation.md): writing
  evaluation findings and building codebooks.

Figures in `docs/figures/` are regenerated from live engine output with
`.venv/bin/python scripts/generate_docs_figures.py`; `--tables` prints the walkthrough tables used in
these documents.

---

<details>
<summary>For Developers & Technical Reviewers (Command Line, Python API, & Test Suite)</summary>

### Command line
```bash
git clone -b local_ai https://github.com/dphdame/atlas.git
cd atlas
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/streamlit run app.py --server.address=localhost --browser.gatherUsageStats=false
```

For the AI Helper, start Ollama and pull the model once:

```bash
ollama pull qwen2.5:14b
```

Installing dependencies needs a network connection; analysis does not.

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
results["frequencies_df"]          # one row per domain
results["quotes_df"]               # one row per matched participant turn and domain
topics = discover_topics(results["tagged_turns_df"].to_dict("records"), n_topics=3)["topics"]
# Topic discovery uses TF-IDF + NMF by default; pass method="lda" for LDA.
engine.export_results(results, "outputs/")   # CSV, Parquet, .xlsx and provenance_manifest.json
ok, problems = AtlasEngine.verify_workbook_integrity(
    "outputs/actuarial_parameter_matrix.xlsx", "outputs/provenance_manifest.json")
```

### Test suite
```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/anti_shortcut_gate.py --repo . --slice 4
.venv/bin/python scripts/smoke_test.py --max-stage 5
```

The smoke test copies the repository to a temporary folder and runs each stage there with the offline
guard (`scripts/offline_guard/sitecustomize.py`, `ATLAS_OFFLINE_GUARD=1`), which blocks and logs any
network call; a logged call fails the run.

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

If you have questions or need help using or adapting ATLAS (Local-AI or deterministic edition) for your
project, contact **Victoria Cholette** on GitHub ([@dphdame](https://github.com/dphdame)) or by email at
[hello@tooearlytosay.com](mailto:hello@tooearlytosay.com).

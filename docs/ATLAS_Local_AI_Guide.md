# ATLAS Local-AI Guide

**Plain-English qualitative analysis on your own computer — with word-for-word quote protection and local-only AI routing.**

---

## 1. What the Local-AI Edition Adds

The core ATLAS workbench codes your files with word lists that you can read and edit yourself. The **Local-AI Edition** adds an optional **AI Helper (On This Computer)** tab that uses a free AI program running locally on your computer (via Ollama) to help with four general-purpose tasks across any qualitative project — interviews, focus groups, open-ended surveys, public comments, or program evaluations:

1. **Plain-English Themes & How People Framed Them**
   Describe each theme in a plain-English sentence (no long keyword list required). Choose how you want ATLAS to sort what people said — **Stance** (supportive, critical, mixed, neutral), **Barriers vs. Facilitators**, **Change Over Time** (improved, worsened, unchanged, no comparison), **Experience Direction** (positive, negative, mixed, neutral), or **Your Own Labels** — and optionally check lines that the word list missed.
2. **Shared Views and Different Views**
   For each theme, see what most speakers agreed on and pull out minority or opposing viewpoints with exact quotes. When fewer than four distinct speakers or groups stated a position, ATLAS labels it a small set instead of claiming a "majority" or "consensus." For public comments, ATLAS can also count exact form-letter repeats once and report distinct vs. submitted totals.
3. **How Often Each Theme Came Up, by Group or Time Period**
   Compare theme coverage and sorting breakdowns across two or more groups (such as sites, roles, or regions) or time periods (such as baseline vs. follow-up) using spreadsheet columns or simple file labels. ATLAS calculates every count directly from your files, never asking the AI to do math.
4. **What People Said Led to What**
   Pull out cause-and-effect links that participants explicitly stated in their own words (using phrases like *"because"*, *"led to"*, *"prevented"*, or *"as a result"*). Every link is labeled **participant-reported**, not a proven cause.

---

## 2. How ATLAS Protects Your Files and Quotes

* **Runs on your computer's local address:** By default, ATLAS sends text only to your computer's local AI address (`http://127.0.0.1:11434`). It refuses cloud AI addresses and rejects cloud-backed Ollama models before sending any file text. *(ATLAS does not check your computer's Wi-Fi or firewall settings; see the Technical Appendix for full routing details.)*
* **No silent changes to your word-list counts:** Your word-list (non-AI) tabs, counts, and Excel `Empirical Frequencies` sheet stay untouched. If you never click **Run AI Helper Analysis**, ATLAS makes zero AI calls. When you pick a different plain-English theme starter for the AI helper, ATLAS runs the word-list table on that same theme library so one report never mixes two unrelated theme sets.
* **Exact word-for-word quotes:** ATLAS numbers every sentence (`[S1]`, `[S2]`, …) before the AI reads it. The AI returns only sentence numbers. ATLAS then copies the exact characters straight from your original file. Any AI answer with a wrong sentence number, a facilitator prompt, or missing evidence is moved to **Quote Check (Held-Back Items)** so it never enters your report.
* **Hidden safety test sentence:** Before including AI results in the main report, ATLAS runs hidden safety test sentences across every AI step to check that the local model ignores fake instructions inside untrusted text. If any safety check fails — or if you switch the safety check off — AI sections are held out of the Front Half of your Word report.
* **Real item-by-item human review:** Every AI theme label, shared-view summary, and reported link starts as **Unreviewed**. Enter your reviewer initials and mark each checked item **Keep** or **Remove** right beside its exact quote (with a recorded UTC timestamp). Only kept items appear in the Front Half of your Word report.

---

## 3. Quick Start (5 Minutes)

### Step 1: Install a local AI model once
1. Install [Ollama](https://ollama.com/) on your computer.
2. Open Terminal (macOS/Linux) or PowerShell (Windows) and download a local model once:
   ```bash
   ollama pull qwen2.5:14b
   ```
   *(On computers with 16 GB RAM, `qwen2.5:7b` is a lighter alternative.)*

### Step 2: Launch ATLAS Local-AI
* **macOS / Linux:** Double-click `run_local_ai.command` (or run `./run_local_ai.command` in Terminal).
* **Windows:** Double-click `run_local_ai.bat`.

The launcher checks that local Ollama is running on `127.0.0.1:11434`, sets `OLLAMA_NO_CLOUD=1`, binds the workbench strictly to `localhost`, and opens ATLAS in your browser.

### Step 3: Run your project
1. Upload your files in the left sidebar (`.docx`, `.vtt`, `.srt`, `.txt`, `.md`, `.csv`, or `.xlsx`) and pick your **Data Type** (**Individual** vs. **Group / summarized notes**).
2. Click **Run Analysis** in the sidebar to run the standard word-list coding first.
3. Open the **AI Helper (On This Computer)** tab:
   * Pick a plain-English starter theme set from `config/local_ai_starters/` (Program & Service Evaluation, Implementation Barriers & Facilitators, Public Comments & Feedback, or User & Stakeholder Interviews) — or keep your uploaded `.yaml` codebook.
   * Choose how to sort what people said (**Stance**, **Barriers vs. Facilitators**, **Change Over Time**, **Experience Direction**, or **Custom**).
   * Check which of the four analyses you want to run, optionally label each file's group and time period, and click **Run AI Helper Analysis**.
4. Inspect the tabs (**Themes & Framing**, **Shared & Different Views**, **Compare Groups / Periods**, **What Led to What**, **Word List vs. AI & Check**, and **Quote Check & Downloads**).
5. Mark the suggestions you want to **Keep**, then download:
   * **Word Report (`.docx`)** — plain-English Front Half + AI Use Disclosure appendix
   * **Excel Workbook (`.xlsx`)** — legacy word-list tabs plus 8 separate `AI_*` sheets
   * **Audit Manifest (`.json`)** — SHA-256 fingerprints of your source files, model, prompt, and every Excel sheet

---

## 4. Writing Plain-English Codebooks (YAML `v2.1`)

Older ATLAS codebooks (`version: "1.0"` through `"2.0"`) continue to work with zero changes. For Local-AI projects, you can write a `version: "2.1"` codebook where keyword lists are optional and each theme is defined in plain English:

```yaml
project: "Community Transit Feedback"
version: "2.1"
default_framing: "barriers_vs_facilitators"
domains:
  - id: "evening_service"
    name: "Evening Service Reliability"
    description: "Comments about late-day bus or train schedules, wait times, missed connections, or shift commutes."
    include_when:
      - "Speaker describes arriving late, skipping stops, or relying on evening transit"
    exclude_when:
      - "Speaker mentions unrelated traffic or personal errands"
```

Four ready-to-edit domain-neutral starters live in `config/local_ai_starters/`:
* `program_service_evaluation.yaml`
* `implementation_barriers_facilitators.yaml`
* `public_comments_feedback.yaml`
* `user_stakeholder_interviews.yaml`

---

## 5. Checking AI Agreement Against Your Own Labels

Inside **Word List vs. AI & Check**, you can upload a small `.csv` of rows you coded yourself (`source_id`, `turn_id`, `domain_id`, `label`). ATLAS computes exact **Cohen's kappa** (`\kappa`), per-label precision/recall/F1, and a line-by-line disagreement table so you can see where your judgment and the local AI match or diverge.

---

## 6. Technical Appendix (Architecture, Security & Provenance)

### Module Layout
* `atlas_ai_types.py`: Frozen dataclasses and strict enums (`CodebookV21`, `FramingConfig`, `TopicAssignment`, `ConsensusFinding`, `ComparisonMatrix`, `ReportedPathway`, `CalibrationReport`, `Batch`). Zero network imports.
* `atlas_llm_client.py`: Sole Local-AI HTTP module. Enforces strict loopback allowlist (`127.0.0.1`, `localhost`, `::1`; optional RFC1918/ULA internal host ONLY when `ATLAS_ALLOW_INTERNAL_ENDPOINT=1` is explicitly set), resolved-IP connection pinning (defeats DNS rebinding), proxy bypass, redirect rejection, pre-inference cloud-model rejection on `/api/tags` and `/api/show`, dual model identity capture (`/api/tags` digest + `/api/show` canonical SHA-256), and post-inference digest mutation checks.
* `atlas_grounding.py`: Deterministic sentence segmentation (`atlas-sentences-v1`), corpus-wide `[S1]..[Sk]` indexing, strict exact-integer `ground_claim()` (rejecting booleans, floats, strings, duplicates, out-of-scope IDs, non-codable facilitator IDs, and forbidden model quote keys), and untrusted-data delimiter neutralization.
* `atlas_ai_codebook.py`: Backward-compatible YAML `v1.0`–`v2.1` loader with operational framing anchors and custom-framing validation (reserving `unclear`).
* `atlas_ai_features.py`: Implements all four Local-AI capabilities with shared anti-sycophancy system prompt, dynamic injection canary blocking, deterministic chunking for large consensus sets, source-scoped participant deduplication, exact Python count derivation, English/Spanish explicit causal cue checks, and banned causal-proof phrasing guards.
* `atlas_calibration.py`: Exact Cohen's $\kappa$, per-label P/R/F1, confusion matrix, and deterministic-vs.-AI diff across the full `(row_key, domain_id)` universe.
* `atlas_ai_provenance.py` & `atlas_ai_exports.py`: Additive Provenance Manifest v2, formula-injection-sanitized 8-tab `AI_*` Excel sheets (preserving legacy `Empirical Frequencies` untouched), two-layer Word report, and `verify_local_ai_exports()` tamper verification.
* `atlas_local_ai.py`: Pipeline runner (`run_local_ai_pipeline`) and Streamlit tab UI (`render_local_ai_tab`).

### Important Boundaries
* **No overclaiming:** Local language models can miss sarcasm, dry humor, or domain nuance. Treat AI suggestions as first-pass coding aids that a human analyst reviews before publication.
* **Group Mode vs. Individual Mode:** Group Mode (`1 file = 1 group`) suppresses participant prevalence percentages and binomial confidence intervals; Individual Mode counts distinct respondents without assuming repeated waves are paired longitudinal panels.
* **Synthetic test labels:** Any fixture marked `SOFTWARE_TEST` in `data/samples/` tests software mechanics only and never represents empirical research findings.

---

## Questions or Help Adapting ATLAS

Contact **Victoria Cholette** on GitHub ([@dphdame](https://github.com/dphdame)) or by email at [hello@tooearlytosay.com](mailto:hello@tooearlytosay.com).

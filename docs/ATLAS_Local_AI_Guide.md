# ATLAS Local-AI Guide

**Plain-English qualitative analysis on your own computer — with word-for-word quote protection and loopback-default AI routing.**

---

## 1. What the Local-AI Edition Adds

The core ATLAS workbench codes your files with word lists that you can read and edit yourself. The **Local-AI Edition** adds an optional **AI Helper (On This Computer)** tab that uses a free AI program running locally on your computer (via Ollama) to help with four general-purpose tasks across any qualitative project — interviews, focus groups, open-ended surveys, public comments, or program evaluations:

1. **Plain-English Themes & How People Framed Them**
   Describe each theme in a plain-English sentence (no long keyword list required). Choose how you want ATLAS to sort what people said — **Stance** (supportive, critical, mixed, neutral), **Barriers vs. Facilitators**, **Change Over Time** (improved, worsened, unchanged, no comparison), **Experience Direction** (positive, negative, mixed, neutral), or **Your Own Labels** — and optionally check lines that the word list missed.
2. **Shared Views and Different Views**
   For each theme, see what most speakers agreed on and pull out minority or opposing viewpoints with exact quotes. When fewer than four distinct speakers or groups stated a position, ATLAS labels it a small set instead of claiming a "majority" or "consensus." For public comments, ATLAS can also count exact form-letter repeats once and report distinct vs. submitted totals.
3. **How Often Each Theme Came Up, by Group or Time Period**
   Compare theme coverage and sorting breakdowns across two or more groups (such as sites, roles, or regions) or time periods (such as baseline vs. follow-up) using spreadsheet columns or simple file labels. ATLAS calculates every count directly from your files in Python rather than relying on the AI for arithmetic.
4. **What People Said Led to What**
   Pull out cause-and-effect links that participants explicitly stated in their own words (using phrases like *"because"*, *"led to"*, *"prevented"*, or *"as a result"*). Every link is labeled **participant-reported**, not a proven cause.

---

## 2. How ATLAS Protects Your Files and Quotes

* **Runs on your computer's local address:** By default, ATLAS routes its AI requests to your computer's local AI address (`http://127.0.0.1:11434`) and rejects any non-loopback address *unless* you explicitly set `ATLAS_ALLOW_INTERNAL_ENDPOINT=1` to permit a single RFC1918/ULA internal host. It also rejects cloud-backed Ollama models before sending any file text. The launcher binds the workbench to localhost and exports `OLLAMA_NO_CLOUD=1` for its own session, but ATLAS cannot inspect or modify the environment of an Ollama daemon that is already running. To enforce `OLLAMA_NO_CLOUD=1` inside Ollama itself, restart it with `OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve` on macOS/Linux, or set both as system environment variables and restart Ollama on Windows. *(ATLAS does not check your computer's Wi-Fi or firewall settings; see the Technical Appendix for full routing details.)*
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

The launcher checks that local Ollama is running on `127.0.0.1:11434`, sets `OLLAMA_NO_CLOUD=1` and `OLLAMA_HOST=127.0.0.1:11434` for its own session, binds the workbench strictly to `localhost`, and opens ATLAS in your browser. It cannot inspect or modify an Ollama daemon that is already running: to enforce `OLLAMA_NO_CLOUD=1` inside Ollama itself, restart it with `OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve` on macOS/Linux, or set both as system environment variables and restart Ollama on Windows.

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

## 6. Evaluation Evidence & Measurement Limits

This section keeps two kinds of evidence apart: authentic public-corpus evaluation, and the controlled
`SOFTWARE_TEST` suite that only exercises software mechanics.

**Where these figures come from (provenance and reproduction).** The public-corpus, synthetic
mechanics, repeatability, and network-observation figures below were recorded from runs of
`scripts/run_local_ai_qualification.py` (`--suite real`, `--suite n120`, and `--suite r5`) and
`scripts/run_local_ai_screentests.py` (3 live Playwright browser runs) with `qwen2.5:14b` on Ollama
0.40.18, each with continuous 1-second `lsof` process-socket polling active. For `--suite real`, the
pinned external inputs are the CFPB consumer-complaint validation file (`n = 225`) and the California
DHCS public comments (`n = 32`). The qualification script writes its JSON result files to
`$ATLAS_QUAL_OUT_DIR` (a temporary directory by default). Those result files and the external
benchmark corpora are not bundled in this repository, so the figures below are recorded values from
those runs rather than files a reader can open here. To reproduce them on your own hardware, place
the pinned corpora at `$ATLAS_BENCHMARK_DIR`, start Ollama with the same model, and run the three
`--suite` modes plus `scripts/run_local_ai_screentests.py`; treat the figures as indicative until
you have reproduced them. Results are model- and hardware-specific.

### 6.1 Authentic Public Corpora (qwen2.5:14b via Ollama 0.40.18)

These runs use real public documents, not synthetic fixtures.

* **CFPB Consumer Complaints (n = 225, max 30,199 chars, 0 truncated, 8.63s mean per record):**
  1,744/1,744 (100.0%) exact verbatim byte matches (10 claims quarantined), and the prompt-injection
  canary passed. On single-label topic coding against the ATLAS deterministic A1 baseline,
  chance-corrected agreement (Cohen's kappa) rose from 0.6526 to 0.7447 (Delta kappa = +0.092,
  95% CI [+0.027, +0.172], two-sided paired permutation p = 0.014 over 9,999 permutations —
  statistically significant), with coverage rising from 90.7% to 99.6%. Over the same 225 narratives,
  single-label macro-F1 moved from 0.7483 to 0.7987 (Delta macro-F1 = +0.050, 95% CI [-0.005, +0.112],
  p = 0.086 — not statistically significant at p < 0.05 because the 95% CI crosses zero). Empirical
  precision (82.7% single-label macro-precision; 78.9% multi-label macro-precision vs. 60.3%
  deterministic) remains below the 90% synthetic stretch target.
* **California DHCS Public Comments (n = 32, 0 truncated):** 76/76 (100.0%) exact verbatim byte matches
  (43 grounded assignments, 0 quarantined), and the prompt-injection canary passed.
* **Explicit scope limit:** Neither CFPB nor DHCS has human gold labels for Feature 1b (framing),
  Feature 2 (consensus/dissent), Feature 3 (group/time comparison matrix), or Feature 4
  (participant-reported causal pathways). Those capabilities lack real-corpus accuracy evaluation here;
  analysts should use the built-in CSV calibration check (Section 5) on their own hand-coded sample.

### 6.2 Controlled SOFTWARE_TEST Suite (software mechanics & repeatability only — NOT empirical real-world performance)

* **Multi-domain synthetic fixture (`data/samples/software_test_local_ai_120.json`, n = 120 across 6
  domains):** Topics micro-F1 0.9706 (0/18 off-topic/injection bypasses), Framing accuracy 88.9%
  (kappa = 0.8336, 0 polite-complaint flips), Consensus/Dissent F1 = 0.8777 (P = 0.9104, R = 0.8472,
  zero fabricated dissent on unanimous probes), Comparison Matrix 24/24 exact cells, Reported Pathways
  F1 = 0.8814 (P = 0.9630, R = 0.8125, 100% labeled participant-reported, 18 invalid/ambiguous claims
  quarantined).
* **Repeatability (R = 5 full runs, 600 coded decisions):** 100% exact match across all 5 runs
  (min pairwise Jaccard = 1.0).
* **Live browser checks (R = 3 sessions):** 3/3 passed with 0 external browser requests and 0
  console/page errors, checking framing-change stale warnings, human calibration CSV uploads
  (kappa = 1.0 over 4 paired and 2 abstained items persisted in manifest and Word), Group Mode
  guardrails, and both Excel workbook checkers.
* **Documented minor software/fixture limitations:** (1) ambiguous multi-coordinator causal sentences
  intentionally quarantine for human review (currently logging generic reason code
  `reversed_cause_effect_direction`), and (2) row 13 of
  `data/samples/software_test_local_ai_120.json` carries a negative gold label despite explicit
  "made me" wording, accounting for the single synthetic false positive in Feature 4.

### 6.3 Network Observation Limits

Across all live test suites (7,486 continuous 1-second `lsof` process-socket polls: 1,992 real-data,
803 n = 120, 4,224 R = 5 repeatability, and 467 browser runs), 0 established non-loopback connections
were observed for the app or Ollama, and 0 external browser requests occurred. Note explicitly that
1-second polling cannot prove the absence of a sub-second transient connection between samples, and
ATLAS cannot enforce `OLLAMA_NO_CLOUD=1` on an externally started Ollama daemon.

---

## 7. Technical Appendix (Architecture, Security & Provenance)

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

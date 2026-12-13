# Campaign Budget & Creative Planning Agent

Submission solution for **HackerRank Orchestrate December 2026 ("Are the Campaigns Working?")**.

> **Important**: `output.csv`, `evaluation/evaluation.md`, and `evaluation/usage_report.md` are **not pre-included** in this archive. They must be generated locally by running `python3 main.py` against the supplied `dataset/`.

---

## Setup & Installation

From the repository root (containing `dataset/`), extract or place these files in `code/` (or any directory alongside `dataset/`), install the dependency, and set your Gemini API key:

```bash
pip install -r code/requirements.txt
export GEMINI_API_KEY="your-api-key-here"
```

- On Windows PowerShell: `$env:GEMINI_API_KEY="your-api-key-here"`
- Never print or commit `GEMINI_API_KEY`.
- If `GEMINI_API_KEY` is not set (or `google-genai` is unavailable), the agent automatically runs in deterministic fallback mode and writes `evaluation/usage_report.md` reporting `0` model calls without inventing token usage.

### Dataset Path Resolution

`data_loader.py` resolves `dataset/` in the following order:
1. `--dataset-dir <path>` CLI flag passed to `main.py` or `validate_output.py`
2. `DATASET_DIR` environment variable
3. Repo-relative discovery (`./dataset`, `../dataset`, `../../dataset`)

By default, `main.py` writes `output.csv` to the parent directory of `dataset/` (the repository root).

---

## Run & Reproduce `output.csv`

Single command from the repository root (assuming this folder is at `code/`):

```bash
python3 code/main.py
```

Or from inside the extracted folder (with `dataset/` at `../dataset`):

```bash
python3 main.py --dataset-dir ../dataset --output ../output.csv
```

Running `main.py` executes the full pipeline across all 500 rows of `dataset/marketing_requests.csv` and produces:
- `../output.csv` (at the repository root, UTF-8, LF line endings)
- `logs/raw_traces/<case_id>.json` (one raw trace JSON per case)
- `logs/log.txt` (run tool/decision summary)
- `evaluation/evaluation.md` (one verdict per scored `case_id`)
- `evaluation/usage_report.md` (real API calls, input/output tokens, and estimated USD cost)

### Validate `output.csv`

```bash
python3 validate_output.py --dataset-dir ../dataset --output ../output.csv
```

---

## How Comparisons Are Used in Decisions

1. **Completed A/B Tests (`ab_tests.sqlite`)**: Filtered by `reported_on <= as_of`. Deliveries per `arm_id` are joined to `delivery_report.sqlite`, `outcome_reports.sqlite`, and `secondary_reports.sqlite` (using the latest settled snapshot `<= as_of`) to compare primary cost/outcomes and secondary pass/fail rates side by side in `comparisons_json`.
2. **Statistical Ad Comparisons (`compare_ads` in `tools.py`)**: Evaluates rate metrics (CTR, conversion, secondary rates) via a two-proportion z-test and cost-per-outcome differences via a 1,000-iteration seeded bootstrap confidence interval (`seed = 42`), flagging small samples.
3. **Proposed Tests (`propose_test` in `tools.py` + `planner.py`)**: Identifies higher-CTA later scenes from `video_segment_metrics.sqlite` (per delivery, `reported_on <= as_of`) or hypothesis copy edits, calculates minimum sample size, checks test cost (2 × media floor + one-time setup fee) against `unallocated_budget_usd` (`fits_budget`), and checks delivery + review timing against stated deadlines (`fits_deadline`).

---

## How the Evaluator Checks Decisions

`evaluator.py` reviews every case independently across four dimensions and writes `evaluation/evaluation.md`:
1. **Evidence**: Confirms required tools (`get_client_brief`, `query_performance`) were logged in `logs/raw_traces/<case_id>.json` and all cited records respect `delivery_date <= as_of` and `reported_on <= as_of`.
2. **Claims**: Reconciles `decision_metrics_json` spend and `meets_limit` booleans against SQLite, verifies cited video segment and A/B test IDs, and verifies `fits_budget` arithmetic on proposed tests.
3. **Constraints**: Runs `guardrails.validate_plan` to check budget conservation (`allocated + unallocated == budget_usd`), scope eligibility (`eligible == 1`), `case_scopes` caps, effective `ad_limits`, shared ad caps, indivisible block rules, and zero spend on pending/failing placements.
4. **Agreement (when `sample_output.csv` exists)**: Checks `allocations_json` and `unallocated_budget_usd` agreement when run with `--dataset sample`.

---

## Model Cost and Nondeterminism

- **API & Token Cost**: When `GEMINI_API_KEY` is set, `planner.py` calls `gemini-4-hydrogen` via `google-genai` for grounded structured synthesis and `tools.py` calls `gemini-4-hydrogen` VLM once per unseen creative asset (cached in `logs/creative_cache.json`). Exact calls, input/output tokens, and estimated USD cost (`$0.15/1M` input, `$0.60/1M` output reference rates) are taken directly from `response.usage_metadata` and written to `evaluation/usage_report.md`.
- **Nondeterminism**: Both `tools.py` and `planner.py` fix `seed = 42` (`FIXED_SEED`), and all budget math, cutoff filtering, spend caps, and allocation ranking execute deterministically in plain Python. Minor wording differences in `rationale` or `creative_recommendations_json` can still occur across live Gemini API runs, while allocations, unallocated amounts, and metric values remain invariant.

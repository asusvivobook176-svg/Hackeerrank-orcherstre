# Campaign Budget & Creative Planning Agent (`code/`)

A Python and Gemini (`google-genai`) agent + independent evaluator for **"Are the Campaigns Working?"** across 30 client campaigns, 37 worked sample cases, and 500 scored marketing requests.

---

## Directory Layout

- `data_loader.py` — Loads and validates `dataset/marketing_requests.csv`, `dataset/sample_marketing_requests.csv`, `dataset/sample_output.csv`, `dataset/campaign_briefs/*.md`, 8 SQLite databases, and media paths under `dataset/media/` (including newline-separated carousel paths).
- `tools.py` — Deterministic analysis and evidence-retrieval toolkit (`FIXED_SEED = 42`):
  - `get_client_brief(client_id)`
  - `query_performance(ad_id, metrics, date_range, ...)` with sample sizes and `as_of` cutoff/settlement filtering
  - `inspect_creative(ad_version_id)` with video segment engagement telemetry and optional Gemini VLM (`gemini-4-hydrogen`) inspection cached to `logs/creative_cache.json`
  - `compare_ads(a, b, metric)` using a two-proportion z-test for rate metrics and a 1,000-iteration seeded bootstrap CI for cost/outcome ratios with small-sample flagging
  - `propose_test(ad_set)` calculating minimum sample size, test cost vs. remaining budget, and video-segment opening hypotheses
- `guardrails.py` — Deterministic verifier (`validate_plan`) checking budget arithmetic, scope eligibility, dual spend caps (`case_scopes` + `ad_limits`), confirmed primary/secondary metrics, `net_value > 0`, retrieved-ID citation integrity, and test-budget feasibility.
- `planner.py` — `CampaignPlanner`: gathers evidence via `CampaignToolbox`, solves allocation deterministically (sorted by lowest `cost_per_outcome` or highest marginal ROI `primary_value / spend_usd`), synthesizes creative recommendations and rationale (via `google-genai` when `GEMINI_API_KEY` is configured, or deterministic synthesis otherwise), and enforces a guardrail validation/repair loop. Logs to `logs/log.txt` and `logs/raw_traces/<case_id>.json`.
- `evaluator.py` — Independent whole-agent evaluator checking Evidence (`required_tools_called`, `cutoff_compliance`), Claims (`stats_and_sample_size_reconciliation`, `creative_and_comparison_grounding`), Constraints (`budget_guardrails_and_unsupported_spend`), and Sample Agreement (`sample_output.csv`).
- `run.py` / `main.py` — Runs the full 500-case scored pipeline (`dataset/marketing_requests.csv`), generating root `output.csv`, `evaluation/evaluation.md`, `evaluation/eval_report.json`, and `evaluation/usage_report.md`.
- `validate_output.py` — Validates `output.csv` against `dataset/output.csv`, `dataset/output_json.md`, `dataset/marketing_requests.csv`, and budget arithmetic.
- `requirements.txt` — Optional external dependency (`google-genai>=1.0.0`). Core deterministic mode runs with Python 3.11+ stdlib only.

---

## Setup

From the repository root:

```bash
# Optional: install Gemini SDK if running with live LLM/VLM synthesis
pip install -r code/requirements.txt
export GEMINI_API_KEY="your-api-key-here"
```

If `google-genai` or `GEMINI_API_KEY` is absent, the pipeline runs cleanly in deterministic local mode (`0` API calls, `$0.00` token cost) using Python 3.11+ standard library modules (`sqlite3`, `csv`, `json`, `math`, `random`).

---

## How to Run & Reproduce

### 1. Reproduce `output.csv`, `evaluation.md`, and `usage_report.md` (500 Scored Cases)

Run either command from the repository root:

```bash
python3 code/run.py
# or
python3 code/main.py
```

This generates:
- `output.csv` (repository root, 500 data rows)
- `code/evaluation/evaluation.md` (500 per-case verdicts)
- `code/evaluation/eval_report.json`
- `code/evaluation/usage_report.md`
- `code/logs/log.txt` and `code/logs/raw_traces/<case_id>.json`

### 2. Validate `output.csv` Against the Contract

```bash
python3 code/validate_output.py
```

### 3. Run the Sample Evaluator (37 Worked Cases vs. `sample_output.csv`)

```bash
python3 code/evaluator.py
```

### 4. Package `code.zip` for Submission

```bash
(cd code && zip -r ../code.zip . -x '__pycache__/*' '*/__pycache__/*' '.venv/*' '*/.venv/*')
```

---

## How Comparisons Are Used

1. **Completed A/B Tests (`ab_tests.sqlite`)**: Filtered strictly by `reported_on <= as_of`. Deliveries in each `arm_id` are joined to `delivery_report.sqlite`, `outcome_reports.sqlite`, and `secondary_reports.sqlite` (respecting `settles_on <= as_of`) so both primary cost/outcomes and secondary pass/fail rates are reported side by side.
2. **Ad-Hoc Statistical Comparisons (`compare_ads`)**: Pairs of ads are compared via a two-proportion z-test (for CTR / conversion / secondary rates) and a seeded (`seed=42`) 1,000-resample bootstrap confidence interval (for cost-per-outcome differences), flagging small samples (`n < 30` or `< 10` outcomes).
3. **Proposed Tests (`propose_test`)**: When a request asks what to test next, the agent checks `video_segment_metrics.sqlite` (per delivery, sorted by `segment_start_ms`, `reported_on <= as_of`) for higher-CTA later scenes to promote as an opening test, computes minimum sample size, and checks `estimated_cost_usd <= available_for_test_usd` (`unallocated_budget_usd`) without deducting test cost from rollout unallocated budget.

---

## How the Evaluator Reviews Decisions

`code/evaluator.py` scores every case independently of the planner across four dimensions:
1. **Evidence**: Verifies required tools (`get_client_brief`, `query_performance`) appear in the raw trace and every cited `source_id` respects `delivery_date <= as_of` and `reported_on <= as_of`.
2. **Claims / Reasoning**: Reconciles `decision_metrics_json` spend and secondary limit booleans directly against SQLite, verifies cited video segment / A/B test IDs exist before `as_of`, and checks `fits_budget` math on proposed tests.
3. **Constraints / Decision**: Runs `guardrails.validate_plan` to confirm zero spend on ineligible scopes, zero spend on pending/failing placements, adherence to both `case_scopes.max_spend_usd` and effective `ad_limits.max_spend_usd`, and exact budget conservation (`allocated + unallocated == budget_usd`).
4. **Agreement (Sample Dataset)**: Compares normalized `allocations_json` and `unallocated_budget_usd` against `dataset/sample_output.csv` (achieving `37/37` / `100.0%` agreement).

---

## Reproducibility, Costs, and Nondeterminism

- **Deterministic Mode (`0` API calls)**: Uses fixed `FIXED_SEED = 42` for bootstrap sampling and deterministic sorting/tie-breaking (`ad_id`, `scope_id`). Re-running `python3 code/run.py` produces byte-for-byte identical decisions and metrics (`~$0.00`, `~1.1s` total runtime across 500 cases).
- **Live Gemini Mode (`GEMINI_API_KEY` set)**: Sets `seed=42` in `types.GenerateContentConfig` and caches VLM responses in `code/logs/creative_cache.json`. Minor phrasing variations in `rationale` or `creative_recommendations_json` can still occur across API runs, while allocations, spend caps, and metrics remain locked by `guardrails.py`. Token counts and estimated USD costs are recorded per run in `code/evaluation/usage_report.md`.

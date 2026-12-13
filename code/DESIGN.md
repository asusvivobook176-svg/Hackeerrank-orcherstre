# System Design & Engineering Notes (`DESIGN.md`)

## 1. Architecture & Approach

The system separates **deterministic computation & verification** from **LLM reasoning & multimodal synthesis**:

```text
dataset/* (CSVs, Markdown briefs, 8 SQLite DBs, media/)
        │
        ▼
  data_loader.py  ──► Normalized in-memory DatasetStore (indexed by case_id, scope_id, ad_id, delivery_id)
        │
        ▼
    tools.py      ──► Deterministic tools (get_client_brief, query_performance,
        │             inspect_creative + disk VLM cache, compare_ads, propose_test)
        ▼
   planner.py     ──► Evidence bundle + deterministic marginal-ROI allocation solver
        │             + optional Gemini (gemini-4-hydrogen) structured synthesis
        ▼
  guardrails.py   ──► Deterministic policy/math checker (retry loop on violations)
        │
        ▼
   evaluator.py   ──► Independent post-hoc verification -> eval_report.json & evaluation.md
```

### Key Design Principles
1. **Never trust an LLM with budget arithmetic or date cutoffs**: Every `as_of` filter (`delivery_date <= as_of`, `reported_on <= as_of`, `settles_on <= as_of`), unit conversion, spend cap (`min(scope.max_spend_usd, ad_limit.max_spend_usd)`), and allocation sum is computed in Python.
2. **Marginal ROI prioritization**: For `max_confirmed_outcomes` and `net_value` objectives, eligible passing placements are ranked by `primary_value / spend_usd` descending (with `primary_value` as tie-breaker) rather than raw volume alone. For `cost_per_outcome`, placements are ranked by `spend_usd / outcomes` ascending. Validated on `case_12` and all 37 worked sample cases (`100%` agreement).
3. **Graceful execution with explicit provenance**: Every run logs whether each case used `gemini-4-hydrogen` or `deterministic_fallback` inside `code/logs/raw_traces/<case_id>.json` and `code/evaluation/usage_report.md`, without fabricating token counts or hiding fallback behavior.

---

## 2. Trade-Offs

| Decision | Chosen Approach | Alternative Considered | Rationale |
| --- | --- | --- | --- |
| **Allocation solver** | Greedy ranking by objective efficiency (`1/CPO` or `primary_value / spend_usd`) subject to scope and ad caps | Integer Linear Programming (`scipy.optimize.milp` / PuLP) | Zero external dependencies, exact match across all 37 sample plans, sub-millisecond per-case execution, and easy to explain line-by-line. |
| **LLM synthesis boundary** | Deterministic allocations + metrics; Gemini synthesizes creative framing, recommendations, and rationale, validated by `guardrails.py` | End-to-end tool-calling agent generating numbers directly in JSON | Eliminates arithmetic hallucinations, guarantees budget reconciliation across all 500 cases, and keeps token usage bounded. |
| **Creative VLM caching** | Cache `inspect_creative` VLM outputs by `ad_version_id` in `code/logs/creative_cache.json` | Re-run VLM per case (`500` requests × multiple ads) | The 221 ads repeat across 500 cases; caching cuts VLM calls by >10x and keeps repeat runs deterministic and low-cost. |
| **Zero external DB/package requirement** | Python 3.11 stdlib (`sqlite3`, `csv`, `math`, `random`) + optional `google-genai` | Requiring `pandas`, `numpy`, `scipy`, `litellm` | Runs reliably in minimal container environments (`pip` not required) while staying modular and typed. |

---

## 3. Why Each Guardrail in `guardrails.py` Exists

1. **Budget Conservation (`sum(allocations) + unallocated == budget_usd`, `unallocated >= 0`)**: Prevents silent over-spending or dropped budget when caps block full deployment. Test budgets (`estimated_cost_usd`) are intentionally excluded from `unallocated_budget_usd` per `problem_statement.md` and compared separately via `fits_budget`.
2. **Scope Eligibility & Campaign-Only Filtering (`eligible == 1`, `ad_source == "campaign"`)**: Blocks accidental spend on ineligible placements (which often contain attractive trap metrics, e.g. `case_02`) or peer/competitor benchmark ads (`ad_source == "peer"`).
3. **Dual Spend Cap Enforcement (`case_scopes.max_spend_usd` and effective `ad_limits.max_spend_usd`)**: Ensures cumulative scope allocations never exceed market caps and individual ad allocations respect time-effective ad limits (`effective_on <= as_of` and `reported_on <= as_of`).
4. **Confirmed Primary & Secondary Gatekeeping**: Prohibits funding any placement whose primary outcome or secondary guardrail rate is `pending`, `unavailable`, fails the operator/limit (`<=` or `>=`), or yields `net_value <= 0`. Unsupported spend must remain unallocated.
5. **Citation Integrity (`source_id in retrieved_evidence_ids`)**: Stops fabricated or unretrieved IDs from appearing in `evidence_refs_json` when LLM synthesis is active.
6. **Proposed Test Budget Sanity (`fits_budget == (available_for_test_usd >= estimated_cost_usd)`)**: Prevents contradictory feasibility flags when advising clients on follow-up tests.

---

## 4. What I Would Improve With More Time

1. **Full Multimodal Video Segment Verification**: Extract keyframes around `video_segment_metrics` timestamp boundaries (e.g., `00:00–00:03` vs. `00:03–00:05`) via `ffmpeg` and pass segmented clips/frames to Gemini VLM so proposed opening edits describe exact visual elements seen in those seconds even when text copy doesn't mention them.
2. **Uncertainty-Aware Portfolio Optimization**: Incorporate small-sample confidence intervals (Wilson score intervals for secondary rates and bootstrap CIs for CPO) directly into allocation weights or warning flags when sample sizes are below `n = 15`.
3. **Richer `what_would_change_this` Counterfactuals**: Automatically compute the exact settlement date (`settles_on`) and break-even secondary failure count or outcome delta required for a currently pending/ineligible ad to overtake the funded winner.
4. **Cross-Campaign Peer Benchmarking**: Expand `compare_ads` to surface comparable `ad_source == "peer"` creative patterns automatically whenever a campaign has zero winning variants or asks for a net-new creative brief.

---

## 5. How AI Tools Were Used

- **Runtime AI Integration (`google-genai`, `gemini-4-hydrogen`)**:
  - `tools.py` (`inspect_creative`): Uses `gemini-4-hydrogen` multimodal understanding (`types.Part.from_bytes`) on ad images/videos to extract `hook`, `cta`, `text_overlay`, `product_visibility`, and `tone`, persisted to `code/logs/creative_cache.json`.
  - `planner.py` (`_call_gemini_synthesis`): Uses `gemini-4-hydrogen` with `response_mime_type="application/json"` and `seed=42` to synthesize natural-language rationale, creative recommendations, and "what would change this" explanations grounded strictly in retrieved evidence IDs, paired with automatic retry when `guardrails.validate_plan` reports any violation.
- **Engineering Workflow**:
  - Used an AI coding assistant iteratively across 6 structured milestones (dataset audit -> tools -> planner/guardrails -> evaluator -> full 500-case execution & schema validation -> documentation), verifying every module with runnable Python checks against `dataset/sample_output.csv` and `dataset/marketing_requests.csv`.

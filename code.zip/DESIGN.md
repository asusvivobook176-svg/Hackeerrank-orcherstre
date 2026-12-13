# System Design & Engineering Notes (`DESIGN.md`)

## 1. Approach

The agent separates **deterministic calculation & policy enforcement** from **LLM creative synthesis**:

- `data_loader.py` loads the CSV requests, 30 campaign Markdown briefs, and 8 SQLite databases into indexed Python structures and validates media paths.
- `tools.py` provides five evidence tools (`get_client_brief`, `query_performance`, `inspect_creative`, `compare_ads`, `propose_test`) with strict `as_of` cutoff/settlement filtering, latest-snapshot selection (`reported_on <= as_of`), fixed `seed = 42` bootstrap resampling, and disk-cached Gemini VLM inspection.
- `planner.py` gathers evidence, solves budget allocation deterministically (ranking eligible passing placements by lowest `cost_per_outcome`, highest `primary_value / spend_usd`, or highest projected block return), parses shared caps / reservation finance terms / test timing rules, and calls Gemini (`gemini-4-hydrogen` via `google-genai`) to synthesize creative recommendations, comparisons, and rationale grounded only in retrieved IDs.
- `guardrails.py` deterministically validates every candidate plan and feeds violations back into the planner retry loop before finalizing.
- `evaluator.py` independently audits traces, SQLite metric reconciliation, creative/comparison grounding, and budget/secondary limits, writing `evaluation/evaluation.md` and `evaluation/usage_report.md`.

---

## 2. Trade-Offs

| Decision | Chosen Design | Trade-Off / Alternative | Why |
| --- | --- | --- | --- |
| **Deterministic math + LLM synthesis split** | Allocations & metrics in Python; Gemini handles creative reasoning & rationale | Pure tool-calling LLM generating numbers directly | Prevents arithmetic errors and cutoff leaks while retaining LLM reasoning on creative assets and phrasing. |
| **Greedy efficiency ranking** | Sort passing placements by `1/CPO` or `primary_value / spend_usd` | Full MILP solver (`scipy`) | Zero extra solver dependencies, exact match on worked sample plans, and fast execution across 500 cases. |
| **Per-ad VLM disk cache** | Cache `inspect_creative` output in `logs/creative_cache.json` | Re-run VLM on every case | Ads repeat across 500 requests; caching reduces multimodal API calls and cost by an order of magnitude. |
| **Explicit deterministic fallback** | Run deterministically if `GEMINI_API_KEY` is unset | Fail hard without key | Enables offline unit testing and guarantees `usage_report.md` truthfully logs `0` model calls instead of failing or fabricating tokens. |

---

## 3. Why Each Guardrail in `guardrails.py` Exists

1. **Budget Conservation (`sum(allocations) + unallocated == budget_usd`, `unallocated >= 0`)**: Prevents overspending or silently dropping unallocated balance when caps block full spend.
2. **Scope Eligibility & Campaign-Only Check (`eligible == 1`, `ad_source == "campaign"`)**: Blocks spending on ineligible placements or peer/competitor benchmark ads.
3. **Dual Spend Caps (`case_scopes.max_spend_usd`, effective `ad_limits.max_spend_usd`, and shared caps)**: Respects both market-level ceilings, dated per-ad clearances (`effective_on <= as_of and reported_on <= as_of`), and multi-ad shared caps.
4. **Indivisible Block Integrity**: Ensures full-budget reservation requests allocate at most one complete block at its exact signed quote rather than splitting partial funds.
5. **Confirmed Primary & Secondary Gatekeeping**: Requires confirmed passing secondary guardrails (`<=` or `>=`), non-pending outcomes, and positive `net_value` before committing any dollar.
6. **Citation Integrity (`source_id in retrieved_evidence_ids`)**: Blocks LLM synthesis from citing unretrieved or fabricated record IDs.
7. **Test Budget Consistency (`fits_budget`)**: Ensures `available_for_test_usd >= estimated_cost_usd` matches `fits_budget` mathematically.

---

## 4. What to Improve With More Time

1. **Timestamp-Level Video Frame Extraction**: Extract keyframes corresponding directly to `video_segment_metrics` timestamp bounds (`segment_start_ms` to `segment_end_ms`) for VLM inspection so proposed opening edits describe exact visual scenes per second.
2. **Uncertainty-Weighted Allocation**: Incorporate Wilson confidence bounds on small-sample secondary rates (`n < 15`) when ranking borderline candidates.
3. **Automated Counterfactual Thresholds**: Compute the exact unit/outcome delta or settlement date needed for pending/ineligible variants to overturn the funded plan inside `what_would_change_this`.

---

## 5. How AI Tools Were Used

- **Runtime AI (`google-genai`, `gemini-4-hydrogen`)**: Used in `tools.py` (`inspect_creative`) for multimodal image/video creative inspection (`hook`, `cta`, `text_overlay`, `product_visibility`, `tone`) and in `planner.py` (`_call_gemini_synthesis`) for structured JSON creative/rationale synthesis and guardrail-guided repair, reading the API key solely from `GEMINI_API_KEY`.
- **Development Assistance**: Used an AI coding assistant to structure modules, inspect dataset edge cases across SQLite schemas, and build deterministic verification and evaluation checks.

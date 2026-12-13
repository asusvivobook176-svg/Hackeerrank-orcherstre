"""
evaluator.py
------------
Independent whole-agent evaluation pipeline.
Checks every case across four dimensions:
1. Evidence: required tool calls present in trace + cutoff compliance (<= as_of) + valid citations.
2. Claims / Reasoning: decision_metrics_json reconciles to SQLite counts; creative & comparison
   claims (A/B tests, video segments, test budget feasibility) match retrieved records.
3. Constraints / Decision: budget reconciliation, scope eligibility, scope & ad-limit caps,
   shared caps, secondary guardrails, and no spend on pending/unsupported placements.
4. Agreement: when expected outputs exist (sample_output.csv), scores decision field agreement;
   otherwise scores only the rule-based checks.

Writes:
- evaluation/evaluation.md (one verdict per case)
- evaluation/usage_report.md (real model call counts, tokens, cost, and latency)
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from data_loader import DatasetStore, MarketingRequest, load_dataset
from guardrails import validate_plan
from planner import CampaignPlanner, DEFAULT_PLANNER_MODEL, RAW_TRACES_DIR


EVAL_DIR = Path(__file__).resolve().parent / "evaluation"

GEMINI_INPUT_PRICE_PER_1M = 0.15
GEMINI_OUTPUT_PRICE_PER_1M = 0.60


def _round2(val: float) -> float:
    return round(val, 2)


def _norm_allocs(allocs: List[Dict[str, Any]]) -> List[tuple]:
    return sorted(
        (
            a["ad_variant_id"],
            (a.get("scope") or {}).get("scope_id", ""),
            round(float(a["allocation_usd"]), 2),
        )
        for a in allocs
    )


def evaluate_case(
    req: MarketingRequest,
    plan: Dict[str, Any],
    store: DatasetStore,
    trace_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Evaluate a single agent plan across Evidence, Claims, Constraints, and Agreement."""
    checks: List[Dict[str, Any]] = []
    scopes = store.scopes_by_case.get(req.case_id, [])
    scope_ids = {s["scope_id"] for s in scopes}

    # 1. EVIDENCE: Required tool calls in trace
    tpath = trace_path or (RAW_TRACES_DIR / f"{req.case_id}.json")
    trace_tools: List[str] = []
    if tpath.exists():
        try:
            tdata = json.loads(tpath.read_text(encoding="utf-8"))
            trace_tools = [tc.get("tool", "") for tc in tdata.get("tool_calls", [])]
        except json.JSONDecodeError:
            trace_tools = []
    has_brief_tool = "get_client_brief" in trace_tools
    has_perf_tool = "query_performance" in trace_tools or not any(
        store.deliveries_by_scope.get(sid) for sid in scope_ids
    )
    checks.append(
        {
            "dimension": "evidence",
            "name": "required_tools_called",
            "passed": has_brief_tool and has_perf_tool,
            "detail": f"Trace tools logged: {sorted(set(trace_tools))}" if trace_tools else "Trace file missing.",
        }
    )

    # 2. EVIDENCE: Cutoff compliance (<= as_of)
    cutoff_violation = None
    for ref in plan.get("evidence_refs_json") or []:
        sid = ref.get("source_id", "")
        if sid in store.deliveries_by_id:
            d = store.deliveries_by_id[sid]
            if d["delivery_date"] > req.as_of:
                cutoff_violation = f"{sid} delivery_date={d['delivery_date']} > as_of={req.as_of}"
                break
        elif sid in store.ab_tests_by_comparison:
            rows = store.ab_tests_by_comparison[sid]
            if all(r["reported_on"] > req.as_of for r in rows):
                cutoff_violation = f"{sid} reported after {req.as_of}"
                break
    checks.append(
        {
            "dimension": "evidence",
            "name": "cutoff_compliance",
            "passed": cutoff_violation is None,
            "detail": cutoff_violation or f"All cited records respect cutoff {req.as_of}.",
        }
    )

    # 3. CLAIMS: Performance stats & sample sizes match SQLite
    metric_mismatch = None
    for dm in plan.get("decision_metrics_json") or []:
        ad_id = dm["ad_variant_id"]
        sid = (dm.get("scope") or {}).get("scope_id", "")
        delivs = [
            d
            for d in store.deliveries_by_scope.get(sid, [])
            if d["ad_id"] == ad_id and d["delivery_date"] <= req.as_of
        ]
        expected_spend = _round2(sum(float(d["spend_usd"]) for d in delivs))
        if abs(float(dm.get("spend_usd", -1)) - expected_spend) > 0.01:
            metric_mismatch = f"({ad_id}, {sid}) spend {dm.get('spend_usd')} != SQLite ${expected_spend}"
            break
        sec = dm.get("secondary") or {}
        if sec.get("status") == "confirmed" and sec.get("value") is not None:
            expected_pass = (
                float(sec["value"]) <= float(sec["limit"])
                if sec.get("operator") == "<="
                else float(sec["value"]) >= float(sec["limit"])
            )
            if sec.get("meets_limit") != expected_pass:
                metric_mismatch = f"({ad_id}, {sid}) meets_limit={sec.get('meets_limit')} mismatches {sec['value']} {sec['operator']} {sec['limit']}"
                break

    checks.append(
        {
            "dimension": "claims",
            "name": "stats_and_sample_size_reconciliation",
            "passed": metric_mismatch is None,
            "detail": metric_mismatch or f"Reconciled {len(plan.get('decision_metrics_json') or [])} metric rows against SQLite.",
        }
    )

    # 4. CLAIMS: Creative & comparison claims match retrieved records
    claim_error = None
    for cr in plan.get("creative_recommendations_json") or []:
        src = cr.get("source_id")
        if src and src.startswith("video-segment_"):
            found_seg = any(
                s["segment_report_id"] == src
                for seg_list in store.video_segments_by_delivery.values()
                for s in seg_list
                if s["reported_on"] <= req.as_of
            )
            if not found_seg:
                claim_error = f"Creative recommendation cites missing or future segment '{src}'."
                break
    for comp in plan.get("comparisons_json") or []:
        if comp.get("status") == "analyzed":
            cid = comp.get("comparison_id")
            if cid not in store.ab_tests_by_comparison:
                claim_error = f"Analyzed comparison '{cid}' not found in ab_tests.sqlite."
                break
        elif comp.get("status") == "proposed" and "estimated_cost_usd" in comp and "available_for_test_usd" in comp:
            fits = float(comp["available_for_test_usd"]) >= float(comp["estimated_cost_usd"])
            if comp.get("fits_budget") != fits:
                claim_error = f"Proposed comparison fits_budget={comp.get('fits_budget')} mismatches math."
                break

    checks.append(
        {
            "dimension": "claims",
            "name": "creative_and_comparison_grounding",
            "passed": claim_error is None,
            "detail": claim_error or "Creative recommendations and A/B comparisons grounded in dataset records.",
        }
    )

    # 5. CONSTRAINTS: Budget, guardrails, and unsupported spend
    valid_ids = {req.case_id} | scope_ids
    for sid in scope_ids:
        for lim in store.ad_limits_by_scope.get(sid, []):
            valid_ids.add(lim["limit_id"])
        for d in store.deliveries_by_scope.get(sid, []):
            if d["delivery_date"] <= req.as_of:
                valid_ids.add(d["delivery_id"])
                valid_ids.add(d["ad_id"])
                for o in store.outcomes_by_delivery.get(d["delivery_id"], []):
                    if o["reported_on"] <= req.as_of:
                        valid_ids.add(o["report_id"])
                for s in store.secondary_by_delivery.get(d["delivery_id"], []):
                    if s["reported_on"] <= req.as_of:
                        valid_ids.add(s["report_id"])
                for ab in store.ab_tests_by_delivery.get(d["delivery_id"], []):
                    if ab["reported_on"] <= req.as_of:
                        valid_ids.add(ab["comparison_id"])
                for vs in store.video_segments_by_delivery.get(d["delivery_id"], []):
                    if vs["reported_on"] <= req.as_of:
                        valid_ids.add(vs["segment_report_id"])

    g_res = validate_plan(
        req=req,
        plan=plan,
        store=store,
        retrieved_evidence_ids=valid_ids,
        expected_metrics=plan.get("decision_metrics_json") or [],
    )
    checks.append(
        {
            "dimension": "constraints",
            "name": "budget_guardrails_and_unsupported_spend",
            "passed": g_res.passed,
            "detail": "; ".join(g_res.errors) if g_res.errors else "Budget reconciled; all funded placements eligible, capped, and passing guardrails.",
        }
    )

    rule_passed = sum(1 for c in checks if c["passed"])
    rule_score = round((rule_passed / len(checks)) * 100.0, 2)

    # 6. AGREEMENT: Score against expected sample_output.csv when available
    agreement: Optional[Dict[str, Any]] = None
    expected = store.sample_outputs_by_case.get(req.case_id)
    if expected:
        alloc_match = _norm_allocs(plan.get("allocations_json") or []) == _norm_allocs(
            expected.get("allocations_json") or []
        )
        unalloc_match = (
            abs(float(plan.get("unallocated_budget_usd", 0.0)) - float(expected.get("unallocated_budget_usd", 0.0)))
            < 0.01
        )
        agreement = {
            "has_expected_output": True,
            "allocations_match": alloc_match,
            "unallocated_match": unalloc_match,
            "decision_agreed": alloc_match and unalloc_match,
        }
        checks.append(
            {
                "dimension": "agreement",
                "name": "expected_decision_agreement",
                "passed": alloc_match and unalloc_match,
                "detail": (
                    "Exact match on allocations_json and unallocated_budget_usd."
                    if (alloc_match and unalloc_match)
                    else f"Differs from sample_output.csv (expected unalloc={expected.get('unallocated_budget_usd')})."
                ),
            }
        )

    total_passed = sum(1 for c in checks if c["passed"])
    overall_score = round((total_passed / len(checks)) * 100.0, 2)
    verdict = "PASS" if total_passed == len(checks) else ("WARN" if rule_passed == len(checks) - 1 else "FAIL")

    return {
        "case_id": req.case_id,
        "campaign_id": req.campaign_id,
        "objective": req.objective,
        "verdict": verdict,
        "rule_score_pct": rule_score,
        "overall_score_pct": overall_score,
        "checks": checks,
        "agreement": agreement,
    }


def write_evaluation_reports(
    dataset_kind: str,
    case_results: List[Dict[str, Any]],
    planner_usage: Dict[str, Any],
    vlm_usage: Dict[str, Any],
    elapsed_ms: float,
    eval_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Write evaluation/evaluation.md and evaluation/usage_report.md from actual run metrics."""
    target_dir = eval_dir or EVAL_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    run_ts = datetime.now(timezone.utc).isoformat()

    total = len(case_results)
    passed = sum(1 for c in case_results if c["verdict"] == "PASS")
    warned = sum(1 for c in case_results if c["verdict"] == "WARN")
    failed = sum(1 for c in case_results if c["verdict"] == "FAIL")
    avg_rule_score = round(sum(c["rule_score_pct"] for c in case_results) / max(1, total), 2)
    avg_overall_score = round(sum(c["overall_score_pct"] for c in case_results) / max(1, total), 2)

    agreed_cases = [c for c in case_results if c["agreement"] is not None]
    agreement_rate = (
        round(
            sum(1 for c in agreed_cases if c["agreement"]["decision_agreed"]) / len(agreed_cases) * 100.0,
            2,
        )
        if agreed_cases
        else None
    )

    md_lines = [
        "# Whole-Agent Evaluation Report",
        "",
        f"- **Dataset**: `{dataset_kind}` ({total} cases)",
        f"- **Generated At**: {run_ts}",
        f"- **Verdicts**: {passed} PASS · {warned} WARN · {failed} FAIL",
        f"- **Aggregate Rule Score**: {avg_rule_score}%",
        f"- **Aggregate Overall Score**: {avg_overall_score}%",
    ]
    if agreement_rate is not None:
        md_lines.append(f"- **Sample Decision Agreement (`sample_output.csv`)**: {agreement_rate}%")
    md_lines.extend(
        [
            "",
            "| Case ID | Campaign | Objective | Verdict | Rule Score | Overall Score | Checks |",
            "| --- | --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for c in case_results:
        chk_str = " · ".join(
            f"{x['name']}={'PASS' if x['passed'] else 'FAIL'}" for x in c["checks"]
        )
        md_lines.append(
            f"| {c['case_id']} | {c['campaign_id']} | {c['objective']} | {c['verdict']} | "
            f"{c['rule_score_pct']}% | {c['overall_score_pct']}% | {chk_str} |"
        )
    (target_dir / "evaluation.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    p_calls = int(planner_usage.get("calls", 0))
    p_in = int(planner_usage.get("input_tokens", 0))
    p_out = int(planner_usage.get("output_tokens", 0))
    p_tot = p_in + p_out
    p_cost = (p_in / 1_000_000.0) * GEMINI_INPUT_PRICE_PER_1M + (p_out / 1_000_000.0) * GEMINI_OUTPUT_PRICE_PER_1M

    v_calls = int(vlm_usage.get("calls", 0))
    v_in = int(vlm_usage.get("input_tokens", 0))
    v_out = int(vlm_usage.get("output_tokens", 0))
    v_tot = v_in + v_out
    v_cost = (v_in / 1_000_000.0) * GEMINI_INPUT_PRICE_PER_1M + (v_out / 1_000_000.0) * GEMINI_OUTPUT_PRICE_PER_1M

    total_calls = p_calls + v_calls
    total_in = p_in + v_in
    total_out = p_out + v_out
    tot_tok = total_in + total_out
    avg_tok = round(tot_tok / max(1, total), 2)
    avg_in = round(total_in / max(1, total), 2)
    avg_out = round(total_out / max(1, total), 2)
    est_cost = p_cost + v_cost
    cost_per_req = est_cost / max(1, total)

    provider_desc = (
        "Google Gemini (`google-genai`)"
        if total_calls > 0
        else "None (deterministic mode; GEMINI_API_KEY not set or google-genai unavailable)"
    )
    model_name = DEFAULT_PLANNER_MODEL if total_calls > 0 else "none"

    usage_md = [
        "# Token Usage and Cost Report",
        "",
        f"- **Run Timestamp**: {run_ts}",
        f"- **Requests Processed**: {total}",
        f"- **Model Providers Used**: {provider_desc}",
        f"- **Model Name(s)**: {model_name}",
        f"- **Model Calls**: {total_calls}",
        f"- **Input Tokens**: {total_in:,} ({avg_in:.2f} per request)",
        f"- **Output Tokens**: {total_out:,} ({avg_out:.2f} per request)",
        f"- **Total Tokens**: {tot_tok:,} ({avg_tok:.2f} per request)",
        f"- **Estimated Total Cost**: ${est_cost:.4f} USD (${cost_per_req:.6f} per request)",
        f"- **Runtime Latency**: {elapsed_ms:.1f} ms total ({elapsed_ms / max(1, total):.2f} ms/request)",
        "",
        "## Per-Model Breakdown",
        "",
        "| Component | Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Avg Tokens/Req | Est. Cost (USD) |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        f"| Planner Synthesis | {planner_usage.get('provider', 'deterministic-local')} | {planner_usage.get('model', 'none') if p_calls > 0 else 'none'} | {p_calls} | {p_in:,} | {p_out:,} | {p_tot:,} | {p_tot / max(1, total):.2f} | ${p_cost:.4f} |",
        f"| VLM Creative Inspection | {vlm_usage.get('provider', 'google-genai')} | {vlm_usage.get('model', DEFAULT_PLANNER_MODEL) if v_calls > 0 else 'none'} | {v_calls} | {v_in:,} | {v_out:,} | {v_tot:,} | {v_tot / max(1, total):.2f} | ${v_cost:.4f} |",
        f"| **Overall Total** | — | — | **{total_calls}** | **{total_in:,}** | **{total_out:,}** | **{tot_tok:,}** | **{avg_tok:.2f}** | **${est_cost:.4f}** |",
    ]
    (target_dir / "usage_report.md").write_text("\n".join(usage_md) + "\n", encoding="utf-8")

    return {
        "dataset": dataset_kind,
        "total_cases": total,
        "passed": passed,
        "warned": warned,
        "failed": failed,
        "aggregate_rule_score_pct": avg_rule_score,
        "aggregate_overall_score_pct": avg_overall_score,
        "sample_decision_agreement_pct": agreement_rate,
        "model_calls": total_calls,
        "input_tokens": total_in,
        "output_tokens": total_out,
        "estimated_cost_usd": round(est_cost, 6),
    }


def evaluate_dataset(
    dataset_kind: str = "sample",
    dataset_dir: Optional[Path | str] = None,
    use_llm: bool = True,
    write_files: bool = True,
) -> Dict[str, Any]:
    """Run planner + evaluator over 'sample' or 'scored' requests and write reports."""
    import time

    t0 = time.perf_counter()
    ds = load_dataset(dataset_dir)
    planner = CampaignPlanner(store=ds, use_llm=use_llm)
    requests = ds.sample_requests if dataset_kind == "sample" else ds.scored_requests

    case_results: List[Dict[str, Any]] = []
    plans: List[Dict[str, Any]] = []
    for req in requests:
        planned = planner.plan_case(req)
        plan = planned["plan"]
        plans.append(plan)
        case_results.append(evaluate_case(req, plan, ds, Path(planned["trace_path"])))

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    summary = (
        write_evaluation_reports(
            dataset_kind=dataset_kind,
            case_results=case_results,
            planner_usage=planner.usage_stats,
            vlm_usage=planner.toolbox.vlm_usage_stats,
            elapsed_ms=elapsed_ms,
        )
        if write_files
        else {"total_cases": len(case_results)}
    )
    return {"summary": summary, "plans": plans, "cases": case_results}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Evaluate agent on sample or scored dataset.")
    parser.add_argument("--dataset", choices=["sample", "scored"], default="sample")
    parser.add_argument("--dataset-dir", default=None, help="Path to dataset/ directory.")
    args = parser.parse_args()
    out = evaluate_dataset(dataset_kind=args.dataset, dataset_dir=args.dataset_dir, use_llm=True, write_files=True)
    print(json.dumps(out["summary"], indent=2, ensure_ascii=False))

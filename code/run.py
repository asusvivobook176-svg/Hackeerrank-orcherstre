"""
run.py
------
End-to-end runner for the full 500 scored marketing requests in dataset/marketing_requests.csv.

Outputs generated:
1. /output.csv                        - Required submission CSV at repository root (500 rows)
2. /code/evaluation/eval_report.json  - Machine-readable whole-agent evaluation across all 500 cases
3. /code/evaluation/evaluation.md     - Markdown verdict table with one verdict per scored case_id
4. /code/evaluation/usage_report.md   - Token usage, model breakdown, cost, and latency report
5. /code/logs/log.txt                 - Full run log of tool calls, guardrail checks, and allocations
6. /code/logs/raw_traces/<case_id>.json - Per-case raw execution trace
"""

from __future__ import annotations

import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

try:
    from .data_loader import load_dataset
    from .evaluator import EVAL_DIR, evaluate_case
    from .planner import DEFAULT_PLANNER_MODEL, LOGS_DIR, CampaignPlanner
except ImportError:
    from data_loader import load_dataset
    from evaluator import EVAL_DIR, evaluate_case
    from planner import DEFAULT_PLANNER_MODEL, LOGS_DIR, CampaignPlanner


REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_CSV_PATH = REPO_ROOT / "output.csv"

CSV_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]

# Reference pricing per 1M tokens (USD) when Gemini API is active
GEMINI_INPUT_PRICE_PER_1M = 0.15
GEMINI_OUTPUT_PRICE_PER_1M = 0.60


def _compact_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _format_num(val: Any) -> Any:
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return val


def run_full_pipeline(use_llm: bool = True) -> Dict[str, Any]:
    t0 = time.perf_counter()
    run_ts = datetime.now(timezone.utc).isoformat()

    # Initialize fresh log for this full scored run
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_file = LOGS_DIR / "log.txt"
    log_file.write_text(
        f"=== FULL SCORED RUN START ({run_ts}) ===\n",
        encoding="utf-8",
    )

    store = load_dataset()
    planner = CampaignPlanner(store=store, use_llm=use_llm)

    csv_rows: List[Dict[str, Any]] = []
    case_evals: List[Dict[str, Any]] = []

    for req in store.scored_requests:
        planned = planner.plan_case(req)
        plan = planned["plan"]
        ev = evaluate_case(req, plan, store, Path(planned["trace_path"]))
        case_evals.append(ev)

        rationale_text = (plan.get("rationale") or "").strip()
        what_change = (plan.get("what_would_change_this") or "").strip()
        if what_change and what_change not in rationale_text:
            rationale_text = f"{rationale_text} What would change this: {what_change}".strip()

        csv_rows.append(
            {
                "case_id": req.case_id,
                "allocations_json": _compact_json(plan.get("allocations_json") or []),
                "unallocated_budget_usd": _format_num(plan.get("unallocated_budget_usd", 0)),
                "decision_metrics_json": _compact_json(plan.get("decision_metrics_json") or []),
                "creative_recommendations_json": _compact_json(
                    plan.get("creative_recommendations_json") or []
                ),
                "comparisons_json": _compact_json(plan.get("comparisons_json") or []),
                "evidence_refs_json": _compact_json(plan.get("evidence_refs_json") or []),
                "rationale": rationale_text,
            }
        )

    # 1. Write /output.csv with strict LF line endings
    with OUTPUT_CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in csv_rows:
            writer.writerow(row)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    total = len(case_evals)
    passed = sum(1 for c in case_evals if c["verdict"] == "PASS")
    warned = sum(1 for c in case_evals if c["verdict"] == "WARN")
    failed = sum(1 for c in case_evals if c["verdict"] == "FAIL")
    avg_rule_score = round(sum(c["rule_score_pct"] for c in case_evals) / max(1, total), 2)
    avg_overall_score = round(sum(c["overall_score_pct"] for c in case_evals) / max(1, total), 2)

    u_plan = planner.usage_stats
    u_vlm = planner.toolbox.vlm_usage_stats
    total_calls = int(u_plan.get("calls", 0)) + int(u_vlm.get("calls", 0))
    total_in = int(u_plan.get("input_tokens", 0)) + int(u_vlm.get("input_tokens", 0))
    total_out = int(u_plan.get("output_tokens", 0)) + int(u_vlm.get("output_tokens", 0))
    combined_usage = {
        "planner": u_plan,
        "vlm": u_vlm,
        "calls": total_calls,
        "input_tokens": total_in,
        "output_tokens": total_out,
    }

    # 2. Write /code/evaluation/eval_report.json and /code/evaluation/evaluation.md
    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "dataset": "scored",
        "generated_at": run_ts,
        "total_cases": total,
        "passed": passed,
        "warned": warned,
        "failed": failed,
        "aggregate_rule_score_pct": avg_rule_score,
        "aggregate_overall_score_pct": avg_overall_score,
        "sample_decision_agreement_pct": None,
        "usage_stats": combined_usage,
        "runtime_ms": round(elapsed_ms, 2),
        "cases": case_evals,
    }
    (EVAL_DIR / "eval_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    md_lines = [
        "# Whole-Agent Evaluation Report (Scored Run)",
        "",
        f"- **Dataset**: `scored` (`dataset/marketing_requests.csv`, {total} cases)",
        f"- **Generated At**: {run_ts}",
        f"- **Verdicts**: {passed} PASS · {warned} WARN · {failed} FAIL",
        f"- **Aggregate Rule Score**: {avg_rule_score}%",
        f"- **Aggregate Overall Score**: {avg_overall_score}%",
        f"- **Output CSV**: `output.csv` ({len(csv_rows)} rows)",
        "",
        "| Case ID | Campaign | Objective | Verdict | Rule Score | Overall Score | Checks |",
        "| --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for c in case_evals:
        chk_str = " · ".join(
            f"{x['name']}={'PASS' if x['passed'] else 'FAIL'}" for x in c["checks"]
        )
        md_lines.append(
            f"| {c['case_id']} | {c['campaign_id']} | {c['objective']} | {c['verdict']} | "
            f"{c['rule_score_pct']}% | {c['overall_score_pct']}% | {chk_str} |"
        )
    (EVAL_DIR / "evaluation.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    # 3. Write /code/evaluation/usage_report.md
    tot_tok = total_in + total_out
    avg_tok = round(tot_tok / max(1, total), 2)
    avg_in = round(total_in / max(1, total), 2)
    avg_out = round(total_out / max(1, total), 2)
    est_cost = (total_in / 1_000_000.0) * GEMINI_INPUT_PRICE_PER_1M + (
        total_out / 1_000_000.0
    ) * GEMINI_OUTPUT_PRICE_PER_1M
    cost_per_req = est_cost / max(1, total)

    provider_desc = (
        "Google Gemini (`google-genai`)"
        if total_calls > 0
        else "None invoked in this run (deterministic Python fallback; `GEMINI_API_KEY` / `google-genai` not active)"
    )
    model_name = DEFAULT_PLANNER_MODEL if total_calls > 0 else f"none (configured: `{DEFAULT_PLANNER_MODEL}`)"

    p_calls = int(u_plan.get("calls", 0))
    p_in = int(u_plan.get("input_tokens", 0))
    p_out = int(u_plan.get("output_tokens", 0))
    p_tot = p_in + p_out
    p_cost = (p_in / 1_000_000.0) * GEMINI_INPUT_PRICE_PER_1M + (p_out / 1_000_000.0) * GEMINI_OUTPUT_PRICE_PER_1M

    v_calls = int(u_vlm.get("calls", 0))
    v_in = int(u_vlm.get("input_tokens", 0))
    v_out = int(u_vlm.get("output_tokens", 0))
    v_tot = v_in + v_out
    v_cost = (v_in / 1_000_000.0) * GEMINI_INPUT_PRICE_PER_1M + (v_out / 1_000_000.0) * GEMINI_OUTPUT_PRICE_PER_1M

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
        f"| Planner Synthesis | {u_plan.get('provider', 'deterministic-local')} | {u_plan.get('model', 'none')} | {p_calls} | {p_in:,} | {p_out:,} | {p_tot:,} | {p_tot / max(1, total):.2f} | ${p_cost:.4f} |",
        f"| VLM Creative Inspection | {u_vlm.get('provider', 'google-genai')} | {u_vlm.get('model', DEFAULT_PLANNER_MODEL) if v_calls > 0 else 'none (cached/fallback)'} | {v_calls} | {v_in:,} | {v_out:,} | {v_tot:,} | {v_tot / max(1, total):.2f} | ${v_cost:.4f} |",
        f"| **Overall Total** | — | — | **{total_calls}** | **{total_in:,}** | **{total_out:,}** | **{tot_tok:,}** | **{avg_tok:.2f}** | **${est_cost:.4f}** |",
    ]
    (EVAL_DIR / "usage_report.md").write_text("\n".join(usage_md) + "\n", encoding="utf-8")

    return {
        "output_csv": str(OUTPUT_CSV_PATH),
        "total_cases": total,
        "passed": passed,
        "warned": warned,
        "failed": failed,
        "aggregate_rule_score_pct": avg_rule_score,
        "runtime_ms": round(elapsed_ms, 2),
        "usage_stats": combined_usage,
    }


if __name__ == "__main__":
    summary = run_full_pipeline(use_llm=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False))

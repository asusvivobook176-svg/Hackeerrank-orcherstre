"""
main.py
-------
Main entry point for the HackerRank Orchestrate December-26 solution.
Reads dataset/ files from --dataset-dir / DATASET_DIR / repo-relative dataset/,
runs the agent on every row in dataset/marketing_requests.csv, writes output.csv at
the repository root with LF line endings, records per-case traces in logs/raw_traces/,
and writes evaluation/evaluation.md and evaluation/usage_report.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from data_loader import load_dataset
from evaluator import evaluate_case, write_evaluation_reports
from planner import CampaignPlanner, LOGS_DIR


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


def _compact_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _format_num(val: Any) -> Any:
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return val


def run_full_pipeline(
    dataset_dir: Optional[Path | str] = None,
    output_csv: Optional[Path | str] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    run_ts = datetime.now(timezone.utc).isoformat()

    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    (LOGS_DIR / "log.txt").write_text(
        f"=== SCORED RUN START ({run_ts}) ===\n",
        encoding="utf-8",
    )

    store = load_dataset(dataset_dir)
    out_path = (
        Path(output_csv).expanduser().resolve()
        if output_csv
        else (store.dataset_dir.parent / "output.csv")
    )

    planner = CampaignPlanner(store=store, use_llm=use_llm)
    csv_rows: List[Dict[str, Any]] = []
    case_evals: List[Dict[str, Any]] = []

    for req in store.scored_requests:
        planned = planner.plan_case(req)
        plan = planned["plan"]
        case_evals.append(evaluate_case(req, plan, store, Path(planned["trace_path"])))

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

    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in csv_rows:
            writer.writerow(row)

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    eval_summary = write_evaluation_reports(
        dataset_kind="scored",
        case_results=case_evals,
        planner_usage=planner.usage_stats,
        vlm_usage=planner.toolbox.vlm_usage_stats,
        elapsed_ms=elapsed_ms,
    )
    eval_summary["output_csv"] = str(out_path)
    return eval_summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run full campaign planning and evaluation pipeline.")
    parser.add_argument("--dataset-dir", default=None, help="Path to dataset/ directory.")
    parser.add_argument("--output", default=None, help="Path to write output.csv (default: repo root).")
    args = parser.parse_args()
    summary = run_full_pipeline(dataset_dir=args.dataset_dir, output_csv=args.output, use_llm=True)
    print(json.dumps(summary, indent=2, ensure_ascii=False))

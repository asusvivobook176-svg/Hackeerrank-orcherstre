"""
validate_output.py
------------------
Validates the generated /output.csv against dataset/output.csv, dataset/output_json.md,
dataset/marketing_requests.csv, and problem_statement.md requirements.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List

try:
    from .data_loader import load_dataset
except ImportError:
    from data_loader import load_dataset


REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_CSV = REPO_ROOT / "output.csv"
HEADER_TEMPLATE = REPO_ROOT / "dataset" / "output.csv"
EVAL_MD = REPO_ROOT / "code" / "evaluation" / "evaluation.md"
USAGE_MD = REPO_ROOT / "code" / "evaluation" / "usage_report.md"

JSON_COLUMNS = [
    "allocations_json",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
]


def validate_submission() -> Dict[str, Any]:
    errors: List[str] = []
    store = load_dataset()
    expected_ids = [r.case_id for r in store.scored_requests]
    req_by_id = {r.case_id: r for r in store.scored_requests}

    if not OUTPUT_CSV.exists():
        return {"valid": False, "errors": [f"Missing {OUTPUT_CSV}"]}

    raw_bytes = OUTPUT_CSV.read_bytes()
    has_lf_only = b"\r\n" not in raw_bytes
    if not has_lf_only:
        errors.append("output.csv uses CRLF line endings; submission requires LF only.")

    with HEADER_TEMPLATE.open("r", encoding="utf-8", newline="") as f:
        template_header = next(csv.reader(f))

    with OUTPUT_CSV.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        actual_header = reader.fieldnames or []
        if actual_header != template_header:
            errors.append(f"Header mismatch: {actual_header} != {template_header}")
        rows = list(reader)

    if len(rows) != len(expected_ids):
        errors.append(f"Row count mismatch: {len(rows)} != {len(expected_ids)}")

    seen_ids: List[str] = []
    total_allocated = 0.0
    total_unallocated = 0.0
    total_budget = 0.0
    creative_rec_rows = 0
    comparison_rows = 0
    zero_alloc_rows = 0

    for idx, row in enumerate(rows, start=1):
        cid = row.get("case_id", "")
        seen_ids.append(cid)
        if cid not in req_by_id:
            errors.append(f"Row {idx}: unknown case_id '{cid}'")
            continue

        req = req_by_id[cid]
        total_budget += req.budget_usd

        # Check unallocated_budget_usd numeric & non-negative
        try:
            unalloc = float(row["unallocated_budget_usd"])
            if unalloc < -0.01:
                errors.append(f"{cid}: negative unallocated_budget_usd={unalloc}")
            total_unallocated += unalloc
        except (TypeError, ValueError):
            errors.append(f"{cid}: invalid unallocated_budget_usd '{row.get('unallocated_budget_usd')}'")
            unalloc = 0.0

        # Check all JSON array columns parse cleanly as lists of dicts
        parsed_cols: Dict[str, List[Any]] = {}
        for col in JSON_COLUMNS:
            raw = row.get(col, "")
            try:
                val = json.loads(raw)
                if not isinstance(val, list):
                    errors.append(f"{cid}.{col}: expected JSON array, got {type(val).__name__}")
                    val = []
                elif not all(isinstance(item, dict) for item in val):
                    errors.append(f"{cid}.{col}: all array elements must be JSON objects")
                parsed_cols[col] = val
            except json.JSONDecodeError as exc:
                errors.append(f"{cid}.{col}: invalid JSON ({exc})")
                parsed_cols[col] = []

        allocs = parsed_cols.get("allocations_json", [])
        if not allocs:
            zero_alloc_rows += 1
        alloc_sum = sum(float(a.get("allocation_usd", 0.0)) for a in allocs)
        total_allocated += alloc_sum
        if abs((alloc_sum + unalloc) - req.budget_usd) > 0.02:
            errors.append(
                f"{cid}: allocated ({alloc_sum}) + unallocated ({unalloc}) != budget ({req.budget_usd})"
            )

        for a in allocs:
            if not isinstance(a.get("scope"), dict) or "scope_id" not in a["scope"]:
                errors.append(f"{cid}.allocations_json: missing scope.scope_id in {a}")
            if "ad_variant_id" not in a:
                errors.append(f"{cid}.allocations_json: missing ad_variant_id in {a}")

        if not (row.get("rationale") or "").strip():
            errors.append(f"{cid}: rationale is empty")

        if parsed_cols.get("creative_recommendations_json"):
            creative_rec_rows += 1
        if parsed_cols.get("comparisons_json"):
            comparison_rows += 1

    if seen_ids != expected_ids:
        missing = sorted(set(expected_ids) - set(seen_ids))
        extra = sorted(set(expected_ids) - set(seen_ids))
        if missing or extra:
            errors.append(f"Case ID coverage mismatch: missing={missing[:5]}, extra={extra[:5]}")
        else:
            errors.append("Case ID ordering differs from marketing_requests.csv")

    if not EVAL_MD.exists():
        errors.append(f"Missing {EVAL_MD}")
    if not USAGE_MD.exists():
        errors.append(f"Missing {USAGE_MD}")

    return {
        "valid": len(errors) == 0,
        "error_count": len(errors),
        "errors_sample": errors[:10],
        "rows_validated": len(rows),
        "header_matches": actual_header == template_header,
        "lf_line_endings_only": has_lf_only,
        "case_id_exact_sequence_match": seen_ids == expected_ids,
        "total_budget_usd": round(total_budget, 2),
        "total_allocated_usd": round(total_allocated, 2),
        "total_unallocated_usd": round(total_unallocated, 2),
        "zero_allocation_rows": zero_alloc_rows,
        "rows_with_creative_recommendations": creative_rec_rows,
        "rows_with_comparisons": comparison_rows,
    }


if __name__ == "__main__":
    result = validate_submission()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not result["valid"]:
        raise SystemExit(1)

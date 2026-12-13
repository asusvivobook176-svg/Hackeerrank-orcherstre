"""
validate_output.py
------------------
Checks output.csv against:
- exact 8-column header matching dataset/output.csv & problem_statement.md
- 500 unique case_ids matching dataset/marketing_requests.csv
- 8 CSV fields per row
- valid compact single-line JSON arrays in each _json column
- UTF-8 encoding and LF-only line endings (no CRLF)
- allocations sum + unallocated_budget_usd == budget_usd (and <= budget_usd)
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from data_loader import load_dataset, resolve_dataset_dir


EXPECTED_HEADER = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]

JSON_COLUMNS = [
    "allocations_json",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
]


def validate_submission(
    dataset_dir: Optional[Path | str] = None,
    output_csv: Optional[Path | str] = None,
) -> Dict[str, Any]:
    ds_dir = resolve_dataset_dir(dataset_dir)
    out_path = Path(output_csv).expanduser().resolve() if output_csv else (ds_dir.parent / "output.csv")

    errors: List[str] = []
    store = load_dataset(ds_dir)
    expected_ids = [r.case_id for r in store.scored_requests]
    req_by_id = {r.case_id: r for r in store.scored_requests}

    if not out_path.exists():
        return {"valid": False, "output_csv": str(out_path), "errors": [f"Missing {out_path}"]}

    raw_bytes = out_path.read_bytes()
    try:
        raw_bytes.decode("utf-8")
        utf8_ok = True
    except UnicodeDecodeError:
        utf8_ok = False
        errors.append("output.csv is not valid UTF-8.")

    has_lf_only = b"\r\n" not in raw_bytes
    if not has_lf_only:
        errors.append("output.csv uses CRLF line endings; submission requires LF only.")

    with out_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        actual_header = next(reader, [])
        raw_rows = list(reader)

    if actual_header != EXPECTED_HEADER:
        errors.append(f"Header mismatch: {actual_header} != {EXPECTED_HEADER}")

    if len(raw_rows) != len(expected_ids):
        errors.append(f"Row count mismatch: {len(raw_rows)} != {len(expected_ids)}")

    seen_ids: List[str] = []
    total_allocated = 0.0
    total_unallocated = 0.0
    total_budget = 0.0
    creative_rec_rows = 0
    comparison_rows = 0

    col_idx = {name: i for i, name in enumerate(EXPECTED_HEADER)}

    for row_num, raw_row in enumerate(raw_rows, start=2):
        if len(raw_row) != 8:
            errors.append(f"Line {row_num}: expected 8 CSV fields, got {len(raw_row)}")
            continue

        cid = raw_row[col_idx["case_id"]].strip()
        seen_ids.append(cid)
        if cid not in req_by_id:
            errors.append(f"Line {row_num}: unknown case_id '{cid}'")
            continue

        req = req_by_id[cid]
        total_budget += req.budget_usd

        try:
            unalloc = float(raw_row[col_idx["unallocated_budget_usd"]])
            if unalloc < -0.01:
                errors.append(f"{cid}: negative unallocated_budget_usd={unalloc}")
            total_unallocated += unalloc
        except (TypeError, ValueError):
            errors.append(f"{cid}: invalid unallocated_budget_usd '{raw_row[col_idx['unallocated_budget_usd']]}'")
            unalloc = 0.0

        parsed_cols: Dict[str, List[Any]] = {}
        for col in JSON_COLUMNS:
            cell = raw_row[col_idx[col]]
            if "\n" in cell or "\r" in cell:
                errors.append(f"{cid}.{col}: JSON cell must be single-line")
            try:
                val = json.loads(cell)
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
        alloc_sum = sum(float(a.get("allocation_usd", 0.0)) for a in allocs)
        total_allocated += alloc_sum
        if alloc_sum > req.budget_usd + 0.02:
            errors.append(f"{cid}: allocation sum ({alloc_sum}) > budget ({req.budget_usd})")
        if abs((alloc_sum + unalloc) - req.budget_usd) > 0.02:
            errors.append(
                f"{cid}: allocated ({alloc_sum}) + unallocated ({unalloc}) != budget ({req.budget_usd})"
            )

        if not raw_row[col_idx["rationale"]].strip():
            errors.append(f"{cid}: rationale is empty")

        if parsed_cols.get("creative_recommendations_json"):
            creative_rec_rows += 1
        if parsed_cols.get("comparisons_json"):
            comparison_rows += 1

    if len(set(seen_ids)) != len(seen_ids):
        errors.append("Duplicate case_ids detected in output.csv")
    if set(seen_ids) != set(expected_ids):
        missing = sorted(set(expected_ids) - set(seen_ids))
        extra = sorted(set(seen_ids) - set(expected_ids))
        errors.append(f"Case ID coverage mismatch: missing={missing[:5]}, extra={extra[:5]}")

    return {
        "valid": len(errors) == 0,
        "output_csv": str(out_path),
        "error_count": len(errors),
        "errors_sample": errors[:10],
        "rows_validated": len(raw_rows),
        "header_matches": actual_header == EXPECTED_HEADER,
        "utf8_valid": utf8_ok,
        "lf_line_endings_only": has_lf_only,
        "unique_case_ids_match": len(set(seen_ids)) == len(expected_ids) and set(seen_ids) == set(expected_ids),
        "total_budget_usd": round(total_budget, 2),
        "total_allocated_usd": round(total_allocated, 2),
        "total_unallocated_usd": round(total_unallocated, 2),
        "rows_with_creative_recommendations": creative_rec_rows,
        "rows_with_comparisons": comparison_rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Validate generated output.csv against submission contract.")
    parser.add_argument("--dataset-dir", default=None, help="Path to dataset/ directory.")
    parser.add_argument("--output", default=None, help="Path to generated output.csv.")
    args = parser.parse_args()
    result = validate_submission(args.dataset_dir, args.output)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not result["valid"]:
        raise SystemExit(1)

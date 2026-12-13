"""
guardrails.py
-------------
Deterministic policy and math verification for campaign plans.
Never delegates budget math, eligibility, or limit checks to an LLM.

Checks enforced:
1. Total allocation <= budget_usd and (sum(allocations) + unallocated_budget_usd == budget_usd).
2. No spend on ineligible scopes (eligible != 1) or paused/zero-cap ads/scopes.
3. Each allocation respects both scope.max_spend_usd and effective ad_limits (<= as_of).
4. Each funded (ad_variant_id, scope_id) has a confirmed secondary metric passing client limits,
   a confirmed positive/valid primary metric, and no pending settlement.
5. Every cited source_id in evidence_refs_json exists in the retrieved evidence IDs for this case.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Set

try:
    from .data_loader import DatasetStore, MarketingRequest
except ImportError:
    from data_loader import DatasetStore, MarketingRequest


@dataclass
class GuardrailResult:
    passed: bool
    errors: List[str]
    warnings: List[str]


def _round2(val: float) -> float:
    return round(val, 2)


def validate_plan(
    req: MarketingRequest,
    plan: Dict[str, Any],
    store: DatasetStore,
    retrieved_evidence_ids: Set[str],
    expected_metrics: List[Dict[str, Any]],
) -> GuardrailResult:
    """Validate a candidate plan against deterministic budget, eligibility, limit, and citation rules."""
    errors: List[str] = []
    warnings: List[str] = []

    allocations = plan.get("allocations_json") or []
    unallocated = float(plan.get("unallocated_budget_usd", 0.0))

    # 1. Budget arithmetic
    if unallocated < -0.01:
        errors.append(f"unallocated_budget_usd cannot be negative ({unallocated}).")

    alloc_sum = _round2(sum(float(a.get("allocation_usd", 0.0)) for a in allocations))
    if alloc_sum > req.budget_usd + 0.01:
        errors.append(
            f"Total allocation ${alloc_sum} exceeds request budget ${req.budget_usd}."
        )
    if abs(_round2(alloc_sum + unallocated) - _round2(req.budget_usd)) > 0.01:
        errors.append(
            f"Budget mismatch: allocated (${alloc_sum}) + unallocated (${unallocated}) != budget (${req.budget_usd})."
        )

    # Index scopes & computed metrics
    scopes = {s["scope_id"]: s for s in store.scopes_by_case.get(req.case_id, [])}
    metrics_by_key = {
        (m["ad_variant_id"], m["scope"]["scope_id"]): m for m in expected_metrics
    }

    # 2. Scope eligibility, caps, ad_limits, and secondary metric guardrails
    scope_totals: Dict[str, float] = {}
    for alloc in allocations:
        ad_id = alloc.get("ad_variant_id", "")
        scope_id = (alloc.get("scope") or {}).get("scope_id", "")
        amount = float(alloc.get("allocation_usd", 0.0))

        if amount <= 0:
            errors.append(f"Allocation for {ad_id} in {scope_id} must be > 0 (got {amount}).")
            continue

        ad = store.ads_by_id.get(ad_id)
        if not ad:
            errors.append(f"Unknown ad_variant_id '{ad_id}'.")
            continue
        if ad.get("ad_source") != "campaign":
            errors.append(f"Cannot fund peer benchmark ad '{ad_id}' (ad_source={ad.get('ad_source')}).")

        sc = scopes.get(scope_id)
        if not sc:
            errors.append(f"Scope '{scope_id}' does not belong to {req.case_id}.")
            continue
        if sc.get("eligible") != 1:
            errors.append(f"Funded ineligible scope '{scope_id}' (eligible={sc.get('eligible')}).")

        scope_totals[scope_id] = _round2(scope_totals.get(scope_id, 0.0) + amount)
        if sc.get("max_spend_usd") is not None and scope_totals[scope_id] > float(sc["max_spend_usd"]) + 0.01:
            errors.append(
                f"Scope '{scope_id}' total ${scope_totals[scope_id]} exceeds scope cap ${sc['max_spend_usd']}."
            )

        # Effective ad_limits check
        active_limits = [
            lim
            for lim in store.ad_limits_by_scope.get(scope_id, [])
            if lim["ad_id"] == ad_id
            and lim["effective_on"] <= req.as_of
            and lim["reported_on"] <= req.as_of
        ]
        if active_limits:
            active_limits.sort(key=lambda x: x["effective_on"], reverse=True)
            cap = active_limits[0].get("max_spend_usd")
            if cap is not None and amount > float(cap) + 0.01:
                errors.append(
                    f"Allocation ${amount} for {ad_id} in {scope_id} exceeds ad limit ${cap} ({active_limits[0]['limit_id']})."
                )

        # Performance & guardrail verification
        m = metrics_by_key.get((ad_id, scope_id))
        if not m:
            errors.append(
                f"No performance evidence by cutoff {req.as_of} for funded placement ({ad_id}, {scope_id})."
            )
            continue
        if m["primary"]["status"] != "confirmed" or m["primary"]["value"] is None:
            errors.append(
                f"Primary metric for ({ad_id}, {scope_id}) is {m['primary']['status']} at cutoff {req.as_of}; cannot fund."
            )
        if req.objective == "net_value" and (m["primary"]["value"] or 0.0) <= 0:
            errors.append(
                f"Placement ({ad_id}, {scope_id}) has non-positive net_value (${m['primary']['value']})."
            )
        sec = m["secondary"]
        if sec["status"] != "confirmed" or sec["meets_limit"] is not True:
            errors.append(
                f"Secondary guardrail failed or pending for ({ad_id}, {scope_id}): "
                f"status={sec['status']}, value={sec['value']}%, limit={sec['operator']} {sec['limit']}%."
            )

    # 3. Evidence citation integrity
    refs = plan.get("evidence_refs_json") or []
    if not refs:
        errors.append("evidence_refs_json must cite at least one retrieved record.")
    for ref in refs:
        sid = ref.get("source_id", "")
        if sid not in retrieved_evidence_ids:
            errors.append(
                f"Cited source_id '{sid}' was not in retrieved evidence for {req.case_id}."
            )

    # 4. Comparison feasibility sanity check
    for comp in plan.get("comparisons_json") or []:
        if comp.get("status") == "proposed" and "estimated_cost_usd" in comp and "available_for_test_usd" in comp:
            expected_fits = float(comp["available_for_test_usd"]) >= float(comp["estimated_cost_usd"])
            if comp.get("fits_budget") != expected_fits:
                errors.append(
                    f"Proposed comparison fits_budget={comp.get('fits_budget')} mismatches "
                    f"available=${comp['available_for_test_usd']} vs cost=${comp['estimated_cost_usd']}."
                )

    return GuardrailResult(passed=len(errors) == 0, errors=errors, warnings=warnings)

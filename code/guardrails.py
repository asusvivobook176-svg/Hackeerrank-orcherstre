"""
guardrails.py
-------------
Deterministic policy and math verification for campaign plans.
Never delegates budget math, eligibility, or limit checks to an LLM.

Checks enforced:
1. Total allocation <= budget_usd and (sum(allocations) + unallocated_budget_usd == budget_usd).
2. No spend on ineligible scopes (eligible != 1) or paused/zero-cap ads/scopes.
3. Each allocation respects scope.max_spend_usd, effective ad_limits (<= as_of),
   and any effective shared caps across multiple ads stated in the request.
4. Indivisible / single-block bookings allocate at most one complete block at its quoted price.
5. Each funded (ad_variant_id, scope_id) has a confirmed secondary metric passing client limits,
   a confirmed (or reservation-projected) valid primary metric, and no pending settlement.
6. Every cited source_id in evidence_refs_json exists in the retrieved evidence IDs for this case.
7. Proposed comparison feasibility flags (fits_budget) match exact math.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple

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


def extract_effective_shared_caps(question: str, as_of: str) -> List[Tuple[Set[str], float]]:
    """
    Parse shared-cap clauses in the request prose, e.g.:
    'The shared cap covers ad_135 and ad_136 together. The shared cap published and
    effective on 2026-09-29 was $133. The shared cap published and effective on 2026-10-05 is $110.'
    Returns [(ad_set, effective_cap_usd), ...].
    """
    if "shared cap" not in question.lower():
        return []
    m_ads = re.search(r"shared cap covers\s+([a-z0-9_,\s]+?)\s+together", question, re.I)
    if not m_ads:
        return []
    ad_ids = set(re.findall(r"ad_\d+", m_ads.group(1)))
    if not ad_ids:
        return []

    dated: List[Tuple[str, float]] = []
    for m_cap in re.finditer(
        r"shared cap published and effective on\s+(\d{4}-\d{2}-\d{2})\s+(?:was|is)\s+\$(\d+(?:\.\d+)?)",
        question,
        re.I,
    ):
        eff_date = m_cap.group(1)
        cap_val = float(m_cap.group(2))
        if eff_date <= as_of:
            dated.append((eff_date, cap_val))

    if dated:
        dated.sort(key=lambda x: x[0], reverse=True)
        return [(ad_ids, dated[0][1])]

    # Fallback: undated shared cap
    m_plain = re.search(r"shared cap[^.$]*\$(\d+(?:\.\d+)?)", question, re.I)
    if m_plain:
        return [(ad_ids, float(m_plain.group(1)))]
    return []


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

    # Single-block / indivisible reservation constraint
    if re.search(
        r"book at most one complete block|use at most one|no partial blocks|full-budget alternatives",
        req.question,
        re.I,
    ):
        if len(allocations) > 1:
            errors.append(
                f"Request allows at most one complete block/reservation, got {len(allocations)} allocations."
            )

    # Index scopes & computed metrics
    scopes = {s["scope_id"]: s for s in store.scopes_by_case.get(req.case_id, [])}
    metrics_by_key = {
        (m["ad_variant_id"], m["scope"]["scope_id"]): m for m in expected_metrics
    }

    # 2. Scope eligibility, caps, ad_limits, and secondary metric guardrails
    scope_totals: Dict[str, float] = {}
    ad_totals: Dict[str, float] = {}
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

        ad_totals[ad_id] = _round2(ad_totals.get(ad_id, 0.0) + amount)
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
            active_limits.sort(key=lambda x: (x["effective_on"], x["reported_on"], x["limit_id"]), reverse=True)
            cap = active_limits[0].get("max_spend_usd")
            if cap is not None and amount > float(cap) + 0.01:
                errors.append(
                    f"Allocation ${amount} for {ad_id} in {scope_id} exceeds ad limit ${cap} ({active_limits[0]['limit_id']})."
                )
            reason = active_limits[0].get("reason") or ""
            if cap is not None and re.search(r"indivisible|no partial placement|full \$\d+", reason, re.I):
                if abs(amount - float(cap)) > 0.01:
                    errors.append(
                        f"Indivisible block allocation ${amount} for {ad_id} in {scope_id} must equal full quote ${cap}."
                    )

        # Performance & guardrail verification
        m = metrics_by_key.get((ad_id, scope_id))
        if not m:
            errors.append(
                f"No performance evidence by cutoff {req.as_of} for funded placement ({ad_id}, {scope_id})."
            )
            continue
        if m["primary"]["status"] not in ("confirmed", "projected") or m["primary"]["value"] is None:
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

    # Shared cap checks across multiple ads
    for ad_set, cap_usd in extract_effective_shared_caps(req.question, req.as_of):
        combined = _round2(sum(ad_totals.get(a, 0.0) for a in ad_set))
        if combined > cap_usd + 0.01:
            errors.append(
                f"Combined allocation ${combined} across {sorted(ad_set)} exceeds shared cap ${cap_usd}."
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

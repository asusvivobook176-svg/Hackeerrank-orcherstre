"""
planner.py
----------
Campaign budget & creative planning agent.
- Deterministic Python tools + math compute placement performance, eligibility,
  spend caps, A/B arm stats, video segment rates, and optimal allocation splits.
- Gemini API (via google-genai SDK) handles creative synthesis, comparison framing,
  and "what would change this" rationale when GEMINI_API_KEY + google-genai are available.
- Deterministic guardrails.validate_plan() verifies every candidate plan; on failure,
  sends errors back to the planner to repair before emitting final JSON.
- Logs all tool calls, prompts, guardrail checks, and raw traces to code/logs/.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from .data_loader import DatasetStore, MarketingRequest, load_dataset
    from .guardrails import GuardrailResult, validate_plan
    from .tools import CampaignToolbox, FIXED_SEED
except ImportError:
    from data_loader import DatasetStore, MarketingRequest, load_dataset
    from guardrails import GuardrailResult, validate_plan
    from tools import CampaignToolbox, FIXED_SEED


DEFAULT_PLANNER_MODEL = "gemini-4-hydrogen"
LOGS_DIR = Path(__file__).resolve().parent / "logs"
RAW_TRACES_DIR = LOGS_DIR / "raw_traces"


def _round2(val: float) -> float:
    return round(val, 2)


def _format_ms(ms: int) -> str:
    sec = ms / 1000.0
    mins = int(sec // 60)
    rem = sec % 60
    if rem.is_integer():
        return f"{mins:02d}:{int(rem):02d}"
    return f"{mins:02d}:{rem:04.1f}"


def _extract_per_ad_unit_values(question: str) -> Dict[str, float]:
    """Extract per-ad unit values stated in prose for net_value cases lacking CSV outcome_value_usd."""
    values: Dict[str, float] = {}
    for m in re.finditer(r"\$(\d+(?:\.\d+)?)\s+(?:per\s+[\w\s]+?\s+)?for\s+(ad_\d+)", question, re.I):
        values[m.group(2)] = float(m.group(1))
    return values


def _extract_test_cost(question: str) -> Optional[float]:
    per_arm = re.search(
        r"\$(\d+(?:\.\d+)?)\s*(?:of\s+media\s+)?(?:for\s+each\s+arm|per\s+arm|-per-arm)",
        question,
        re.I,
    )
    if per_arm:
        return _round2(float(per_arm.group(1)) * 2.0)
    two_arm = re.search(r"two-arm[\w\s-]*\$(\d+(?:\.\d+)?)", question, re.I)
    if two_arm:
        return _round2(float(two_arm.group(1)))
    return None


class CampaignPlanner:
    """Combines deterministic tool retrieval + budget optimization with Gemini LLM synthesis."""

    def __init__(
        self,
        store: Optional[DatasetStore] = None,
        toolbox: Optional[CampaignToolbox] = None,
        use_llm: bool = True,
        seed: int = FIXED_SEED,
        logs_dir: Optional[Path] = None,
    ) -> None:
        self.store = store or load_dataset()
        self.toolbox = toolbox or CampaignToolbox(store=self.store, seed=seed)
        self.use_llm = use_llm
        self.seed = seed
        self.logs_dir = logs_dir or LOGS_DIR
        self.raw_traces_dir = self.logs_dir / "raw_traces"
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.raw_traces_dir.mkdir(parents=True, exist_ok=True)

        # Cumulative token/cost accounting for usage_report.md
        self.usage_stats: Dict[str, Any] = {
            "provider": "google-genai" if self._llm_available() else "deterministic-local",
            "model": DEFAULT_PLANNER_MODEL if self._llm_available() else "none",
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def _llm_available(self) -> bool:
        if not self.use_llm or not os.environ.get("GEMINI_API_KEY"):
            return False
        try:
            import google.genai  # noqa: F401
            return True
        except ImportError:
            return False

    def _append_log(self, line: str) -> None:
        log_file = self.logs_dir / "log.txt"
        with log_file.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    # ------------------------------------------------------------------
    # Deterministic Evidence Gathering & Budget Allocation
    # ------------------------------------------------------------------
    def _gather_case_bundle(self, req: MarketingRequest) -> Dict[str, Any]:
        tool_calls: List[Dict[str, Any]] = []
        retrieved_ids: Set[str] = {req.case_id}

        brief = self.toolbox.get_client_brief(req.campaign_id)
        tool_calls.append({"tool": "get_client_brief", "args": {"client_id": req.campaign_id}})

        scopes = self.store.scopes_by_case.get(req.case_id, [])
        per_ad_values = _extract_per_ad_unit_values(req.question)

        evidence_refs: List[Dict[str, str]] = [
            {
                "source_id": req.case_id,
                "detail": (
                    f"{req.objective} objective, budget ${req.budget_usd:g}, "
                    f"guardrail {req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct:g}%, "
                    f"cutoff {req.as_of}."
                ),
            }
        ]

        candidates: List[Dict[str, Any]] = []
        decision_metrics: List[Dict[str, Any]] = []
        case_deliveries: List[Dict[str, Any]] = []
        creative_profiles: Dict[str, Any] = {}

        for sc in scopes:
            sid = sc["scope_id"]
            retrieved_ids.add(sid)
            evidence_refs.append(
                {
                    "source_id": sid,
                    "detail": (
                        f"{'Eligible' if sc['eligible'] == 1 else 'Ineligible'} placement in "
                        f"{sc['region']} ({sc['platform']}, {sc['os']})"
                        + (f". Spend cap ${sc['max_spend_usd']:g}." if sc["max_spend_usd"] is not None else ".")
                    ),
                }
            )

            delivs = [
                d
                for d in self.store.deliveries_by_scope.get(sid, [])
                if d["delivery_date"] <= req.as_of
            ]
            ads_in_scope = sorted({d["ad_id"] for d in delivs})

            for ad_id in ads_in_scope:
                ad_obj = self.store.ads_by_id.get(ad_id)
                if not ad_obj or ad_obj.get("ad_source") != "campaign":
                    continue
                retrieved_ids.add(ad_id)

                if ad_id not in creative_profiles:
                    creative_profiles[ad_id] = self.toolbox.inspect_creative(
                        ad_id, use_vlm=self._llm_available(), as_of=req.as_of
                    )
                    tool_calls.append(
                        {"tool": "inspect_creative", "args": {"ad_version_id": ad_id, "as_of": req.as_of}}
                    )

                perf = self.toolbox.query_performance(
                    ad_id,
                    scope_id=sid,
                    as_of=req.as_of,
                    success_event=req.success_event,
                    secondary_metric=req.secondary_metric,
                )
                tool_calls.append(
                    {
                        "tool": "query_performance",
                        "args": {"ad_id": ad_id, "scope_id": sid, "as_of": req.as_of},
                    }
                )
                for eid in perf["evidence_ids"]:
                    retrieved_ids.add(eid)

                ad_delivs = [d for d in delivs if d["ad_id"] == ad_id]
                case_deliveries.extend(ad_delivs)
                for d in ad_delivs:
                    evidence_refs.append(
                        {
                            "source_id": d["delivery_id"],
                            "detail": (
                                f"{ad_id} ran in {sc['region']} on {d['delivery_date']} "
                                f"(${d['spend_usd']:g} spent, {d['impressions']:,} impressions, {d['clicks']} clicks)."
                            ),
                        }
                    )

                m = perf["metrics"]
                spend_usd = float(m["spend_usd"])
                outcomes = m["qualifying_outcomes"]
                out_status = m["outcome_status"]

                primary_val: Optional[float] = None
                primary_unit = "USD"
                primary_status = out_status
                if req.objective == "cost_per_outcome":
                    primary_unit = "USD"
                    if outcomes is not None:
                        if outcomes > 0:
                            primary_val = _round2(spend_usd / outcomes)
                        else:
                            primary_status = "unavailable"
                elif req.objective == "max_confirmed_outcomes":
                    primary_unit = "count"
                    primary_val = outcomes
                elif req.objective == "net_value":
                    primary_unit = "USD"
                    if outcomes is not None:
                        unit_val = per_ad_values.get(ad_id)
                        if unit_val is None:
                            unit_val = (req.outcome_value_usd or 0.0) - (req.incentive_cost_usd or 0.0)
                        primary_val = _round2(outcomes * unit_val - spend_usd)

                sec_val = m["secondary_rate_pct"]
                sec_status = m["secondary_status"]
                meets_limit: Optional[bool] = None
                if sec_status == "confirmed" and sec_val is not None:
                    meets_limit = (
                        sec_val <= req.secondary_limit_pct
                        if req.secondary_operator == "<="
                        else sec_val >= req.secondary_limit_pct
                    )

                # Effective ad_limits
                active_limits = [
                    lim
                    for lim in self.store.ad_limits_by_scope.get(sid, [])
                    if lim["ad_id"] == ad_id
                    and lim["effective_on"] <= req.as_of
                    and lim["reported_on"] <= req.as_of
                ]
                active_limits.sort(key=lambda x: x["effective_on"], reverse=True)
                ad_limit = active_limits[0] if active_limits else None
                if ad_limit:
                    retrieved_ids.add(ad_limit["limit_id"])
                    evidence_refs.append(
                        {
                            "source_id": ad_limit["limit_id"],
                            "detail": f"{ad_id} in {sid} capped at ${ad_limit['max_spend_usd']}. {ad_limit['reason']}",
                        }
                    )

                # Outcome & secondary evidence refs
                for eid in perf["evidence_ids"]:
                    if eid.startswith("outcome-report_"):
                        evidence_refs.append(
                            {
                                "source_id": eid,
                                "detail": f"{sc['region']} qualifying outcome report for {ad_id} ({outcomes if outcomes is not None else 'pending'}).",
                            }
                        )
                    elif eid.startswith("secondary-report_"):
                        if sec_status == "confirmed":
                            evidence_refs.append(
                                {
                                    "source_id": eid,
                                    "detail": f"{req.secondary_metric} was {m['secondary_numerator']} of {m['secondary_denominator']} ({sec_val}%).",
                                }
                            )
                        else:
                            evidence_refs.append(
                                {
                                    "source_id": eid,
                                    "detail": f"{req.secondary_metric} is pending ({', '.join(perf['pending_settlement_dates']) or 'awaiting settlement'}).",
                                }
                            )

                dm = {
                    "ad_variant_id": ad_id,
                    "scope": {"scope_id": sid},
                    "spend_usd": spend_usd,
                    "qualifying_outcomes": outcomes,
                    "primary": {
                        "name": req.objective,
                        "value": primary_val,
                        "unit": primary_unit,
                        "status": primary_status,
                    },
                    "secondary": {
                        "name": req.secondary_metric,
                        "value": sec_val,
                        "unit": "percent",
                        "numerator": m["secondary_numerator"],
                        "denominator": m["secondary_denominator"],
                        "status": sec_status,
                        "operator": req.secondary_operator,
                        "limit": req.secondary_limit_pct,
                        "meets_limit": meets_limit,
                    },
                }
                decision_metrics.append(dm)

                eff_cap = sc["max_spend_usd"]
                if ad_limit and ad_limit["max_spend_usd"] is not None:
                    eff_cap = (
                        float(ad_limit["max_spend_usd"])
                        if eff_cap is None
                        else min(float(eff_cap), float(ad_limit["max_spend_usd"]))
                    )

                candidates.append(
                    {
                        "ad_id": ad_id,
                        "scope": sc,
                        "spend_usd": spend_usd,
                        "primary_val": primary_val,
                        "primary_status": primary_status,
                        "sec_val": sec_val,
                        "sec_status": sec_status,
                        "meets_limit": meets_limit,
                        "scope_max": sc["max_spend_usd"],
                        "ad_cap": ad_limit["max_spend_usd"] if ad_limit else None,
                        "effective_cap": eff_cap,
                    }
                )

        # Deterministic allocation solver
        eligible_passing = [
            c
            for c in candidates
            if c["scope"]["eligible"] == 1
            and c["primary_status"] == "confirmed"
            and c["primary_val"] is not None
            and c["sec_status"] == "confirmed"
            and c["meets_limit"] is True
            and (c["effective_cap"] is None or float(c["effective_cap"]) > 0)
            and (req.objective != "net_value" or float(c["primary_val"]) > 0)
        ]

        if req.objective == "cost_per_outcome":
            eligible_passing.sort(key=lambda c: float(c["primary_val"]))
        else:
            eligible_passing.sort(
                key=lambda c: (
                    float(c["primary_val"]) / c["spend_usd"] if c["spend_usd"] > 0 else 0.0,
                    float(c["primary_val"]),
                ),
                reverse=True,
            )

        allocations: List[Dict[str, Any]] = []
        remaining = _round2(req.budget_usd)
        scope_spent: Dict[str, float] = {}

        for c in eligible_passing:
            if remaining <= 0:
                break
            sid = c["scope"]["scope_id"]
            already = scope_spent.get(sid, 0.0)
            s_max = float(c["scope_max"]) if c["scope_max"] is not None else float("inf")
            if already >= s_max:
                continue
            scope_room = remaining if s_max == float("inf") else _round2(s_max - already)
            ad_cap = float(c["ad_cap"]) if c["ad_cap"] is not None else float("inf")
            alloc_amt = _round2(min(remaining, scope_room, ad_cap))
            if alloc_amt <= 0:
                continue
            allocations.append(
                {
                    "ad_variant_id": c["ad_id"],
                    "scope": {"scope_id": sid},
                    "allocation_usd": int(alloc_amt) if alloc_amt.is_integer() else alloc_amt,
                }
            )
            remaining = _round2(remaining - alloc_amt)
            scope_spent[sid] = _round2(already + alloc_amt)

        unallocated = _round2(max(0.0, remaining))
        if unallocated.is_integer():
            unallocated = int(unallocated)

        # Analyzed A/B tests visible by as_of
        analyzed_comparisons: List[Dict[str, Any]] = []
        seen_comp: Set[str] = set()
        for d in case_deliveries:
            for row in self.store.ab_tests_by_delivery.get(d["delivery_id"], []):
                if row["reported_on"] > req.as_of or row["comparison_id"] in seen_comp:
                    continue
                comp_id = row["comparison_id"]
                seen_comp.add(comp_id)
                retrieved_ids.add(comp_id)

                comp_rows = [
                    r
                    for r in self.store.ab_tests_by_comparison.get(comp_id, [])
                    if r["reported_on"] <= req.as_of
                ]
                arm_ids = sorted({r["arm_id"] for r in comp_rows})
                arm_findings: List[str] = []
                for arm_id in arm_ids:
                    arm_delivs = [
                        self.store.deliveries_by_id[r["delivery_id"]]
                        for r in comp_rows
                        if r["arm_id"] == arm_id and r["delivery_id"] in self.store.deliveries_by_id
                    ]
                    arm_spend = sum(float(x["spend_usd"]) for x in arm_delivs)
                    arm_out = 0
                    arm_out_ok = True
                    arm_sn = 0
                    arm_sd = 0
                    arm_sec_ok = True
                    for x in arm_delivs:
                        outs = [
                            o
                            for o in self.store.outcomes_by_delivery.get(x["delivery_id"], [])
                            if o["reported_on"] <= req.as_of
                            and (o["event"] == req.success_event or o["stage"] == "outcome")
                        ]
                        if not outs or outs[0]["count"] is None or (outs[0].get("settles_on") and outs[0]["settles_on"] > req.as_of):
                            arm_out_ok = False
                        else:
                            arm_out += int(outs[0]["count"])

                        secs = [
                            s
                            for s in self.store.secondary_by_delivery.get(x["delivery_id"], [])
                            if s["reported_on"] <= req.as_of and s["metric"] == req.secondary_metric
                        ]
                        if (
                            not secs
                            or secs[0]["numerator"] is None
                            or secs[0]["denominator"] is None
                            or (secs[0].get("settles_on") and secs[0]["settles_on"] > req.as_of)
                        ):
                            arm_sec_ok = False
                        else:
                            arm_sn += int(secs[0]["numerator"])
                            arm_sd += int(secs[0]["denominator"])

                    cpo_str = f"${_round2(arm_spend / arm_out):g}" if arm_out_ok and arm_out > 0 else "pending"
                    sec_str = f"{_round2((arm_sn / arm_sd) * 100.0):g}% ({arm_sn}/{arm_sd})" if arm_sec_ok and arm_sd > 0 else "pending"
                    arm_findings.append(
                        f"{arm_id}: ${_round2(arm_spend):g} spend, {arm_out if arm_out_ok else 'pending'} outcomes ({cpo_str}), {req.secondary_metric} {sec_str}"
                    )

                analyzed_comparisons.append(
                    {
                        "status": "analyzed",
                        "comparison_id": comp_id,
                        "arms": arm_ids,
                        "varied": [row["changed_element"]],
                        "held_fixed": [row["held_fixed"]],
                        "finding": "; ".join(arm_findings),
                    }
                )
                evidence_refs.append(
                    {
                        "source_id": comp_id,
                        "detail": f"Completed A/B test ({' vs '.join(arm_ids)}) reported {row['reported_on']}: {row['changed_element']}",
                    }
                )

        # Video segment opportunities & proposed test
        creative_recs: List[Dict[str, Any]] = []
        proposed_comparisons: List[Dict[str, Any]] = []
        wants_test = bool(
            re.search(
                r"test|experiment|opening|video|copy|edit|timestamp|segment|creative|propose|sketch",
                req.question,
                re.I,
            )
        )
        if wants_test:
            test_cost = _extract_test_cost(req.question)
            case_ad_ids = sorted({d["ad_id"] for d in case_deliveries})
            prop = self.toolbox.propose_test(
                case_ad_ids or [a["ad_variant_id"] for a in allocations],
                test_budget_per_arm_usd=(test_cost / 2.0) if test_cost is not None else None,
                as_of=req.as_of,
            )
            tool_calls.append({"tool": "propose_test", "args": {"ad_set": case_ad_ids, "as_of": req.as_of}})

            # Prefer video segment edit if found in case deliveries
            seg_added = False
            for d in case_deliveries:
                segs = sorted(
                    [
                        s
                        for s in self.store.video_segments_by_delivery.get(d["delivery_id"], [])
                        if s["reported_on"] <= req.as_of
                    ],
                    key=lambda x: x["segment_start_ms"],
                )
                if len(segs) >= 2:
                    opening = segs[0]
                    open_rate = (opening["cta_clicks"] / opening["playbacks_at_start"] * 100.0) if opening["playbacks_at_start"] > 0 else 0.0
                    later = [s for s in segs[1:] if s["segment_start_ms"] > opening["segment_start_ms"]]
                    if later:
                        best = max(
                            later,
                            key=lambda s: (s["cta_clicks"] / s["playbacks_at_start"] * 100.0) if s["playbacks_at_start"] > 0 else 0.0,
                        )
                        best_rate = (best["cta_clicks"] / best["playbacks_at_start"] * 100.0) if best["playbacks_at_start"] > 0 else 0.0
                        if best_rate > open_rate:
                            seg_added = True
                            ref_win = f"{_format_ms(best['segment_start_ms'])}–{_format_ms(best['segment_end_ms'])}"
                            retrieved_ids.add(best["segment_report_id"])
                            creative_recs.append(
                                {
                                    "ad_variant_id": d["ad_id"],
                                    "element": "video opening",
                                    "reference": ref_win,
                                    "proposed_change": (
                                        f"Open with the {ref_win} segment ({_round2(best_rate)}% CTA rate, "
                                        f"{best['cta_clicks']}/{best['playbacks_at_start']} starts vs {_round2(open_rate)}% opening)."
                                    ),
                                    "source_id": best["segment_report_id"],
                                }
                            )
                            evidence_refs.append(
                                {
                                    "source_id": best["segment_report_id"],
                                    "detail": (
                                        f"Segment {ref_win} of {d['ad_id']} ({d['delivery_id']}) logged "
                                        f"{best['cta_clicks']} CTA clicks on {best['playbacks_at_start']} starts."
                                    ),
                                }
                            )
                            comp_entry: Dict[str, Any] = {
                                "status": "proposed",
                                "comparison_id": None,
                                "arms": [f"Current {d['ad_id']} opening", f"{d['ad_id']} opening at {ref_win}"],
                                "varied": ["opening scene"],
                                "held_fixed": ["copy", "CTA", "offer", "audience", "placement"],
                                "decision_rule": (
                                    f"Switch if the edit improves {req.objective} and keeps "
                                    f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct:g}% after both arms settle."
                                ),
                            }
                            if test_cost is not None:
                                comp_entry["estimated_cost_usd"] = test_cost
                                comp_entry["available_for_test_usd"] = unallocated
                                comp_entry["fits_budget"] = float(unallocated) >= test_cost
                            proposed_comparisons.append(comp_entry)
                            break

            if not seg_added and prop.get("proposed") and re.search(r"propose|sketch|controlled test|future test|experiment", req.question, re.I):
                lead_ad = allocations[0]["ad_variant_id"] if allocations else (case_ad_ids[0] if case_ad_ids else None)
                if lead_ad:
                    creative_recs.append(
                        {
                            "ad_variant_id": lead_ad,
                            "element": "primary copy",
                            "reference": (self.store.ads_by_id[lead_ad].get("ad_copy") or "")[:90],
                            "proposed_change": f"Test a sharper value/verification hook in {lead_ad} copy while holding media and CTA fixed.",
                            "source_id": lead_ad,
                        }
                    )
                    comp_entry = {
                        "status": "proposed",
                        "comparison_id": None,
                        "arms": prop["arms"],
                        "varied": prop["varied"],
                        "held_fixed": prop["held_fixed"],
                        "decision_rule": prop["success_criterion"],
                    }
                    if test_cost is not None:
                        comp_entry["estimated_cost_usd"] = test_cost
                        comp_entry["available_for_test_usd"] = unallocated
                        comp_entry["fits_budget"] = float(unallocated) >= test_cost
                    proposed_comparisons.append(comp_entry)

        # Deduplicate evidence_refs preserving order
        dedup_refs: List[Dict[str, str]] = []
        seen_refs: Set[str] = set()
        for r in evidence_refs:
            if r["source_id"] not in seen_refs:
                seen_refs.add(r["source_id"])
                dedup_refs.append(r)

        return {
            "brief": brief,
            "tool_calls": tool_calls,
            "retrieved_evidence_ids": retrieved_ids,
            "allocations_json": allocations,
            "unallocated_budget_usd": unallocated,
            "decision_metrics_json": decision_metrics,
            "creative_recommendations_json": creative_recs,
            "comparisons_json": analyzed_comparisons + proposed_comparisons,
            "evidence_refs_json": dedup_refs,
            "candidates": candidates,
        }

    # ------------------------------------------------------------------
    # Rationale & Synthesis (Gemini LLM when available, deterministic fallback otherwise)
    # ------------------------------------------------------------------
    def _build_deterministic_synthesis(
        self, req: MarketingRequest, bundle: Dict[str, Any]
    ) -> Dict[str, Any]:
        allocations = bundle["allocations_json"]
        unalloc = bundle["unallocated_budget_usd"]
        cands = bundle["candidates"]

        parts: List[str] = []
        if not allocations:
            if req.budget_usd == 0:
                parts.append("Rollout budget is $0; hold spend and run the proposed test.")
            else:
                parts.append(
                    f"No eligible placement met both confirmed {req.objective} and "
                    f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct:g}% by {req.as_of}; "
                    f"leave ${req.budget_usd:g} unallocated."
                )
        else:
            funded_desc = ", ".join(
                f"{a['ad_variant_id']} in {self.store.scopes_by_id[a['scope']['scope_id']]['region']} (${a['allocation_usd']:g})"
                for a in allocations
            )
            parts.append(f"Fund {funded_desc}.")
            failed = [
                c
                for c in cands
                if c["scope"]["eligible"] == 1
                and c["sec_status"] == "confirmed"
                and c["meets_limit"] is False
            ]
            if failed:
                f0 = failed[0]
                parts.append(
                    f"{f0['ad_id']} in {f0['scope']['region']} failed {req.secondary_metric} at {f0['sec_val']}%."
                )
            pending = [
                c
                for c in cands
                if c["scope"]["eligible"] == 1
                and (c["primary_status"] == "pending" or c["sec_status"] == "pending")
            ]
            if pending:
                p0 = pending[0]
                parts.append(
                    f"{p0['ad_id']} in {p0['scope']['region']} remains pending at cutoff {req.as_of}."
                )
            if float(unalloc) > 0:
                parts.append(f"Leave ${unalloc} unallocated due to spend caps or pending evidence.")

        what_would_change = (
            "Pending reports settling within the secondary limit at a better primary metric, "
            "or a proposed A/B test outperforming the active rollout variant."
        )

        return {
            "case_id": req.case_id,
            "allocations_json": allocations,
            "unallocated_budget_usd": unalloc,
            "decision_metrics_json": bundle["decision_metrics_json"],
            "creative_recommendations_json": bundle["creative_recommendations_json"],
            "comparisons_json": bundle["comparisons_json"],
            "evidence_refs_json": bundle["evidence_refs_json"],
            "rationale": " ".join(parts),
            "what_would_change_this": what_would_change,
        }

    def _call_gemini_synthesis(
        self,
        req: MarketingRequest,
        bundle: Dict[str, Any],
        guardrail_feedback: Optional[List[str]] = None,
    ) -> Tuple[Optional[Dict[str, Any]], Dict[str, Any]]:
        """Invoke Gemini (google-genai) for structured creative synthesis, explanation, and repair."""
        from google import genai  # type: ignore
        from google.genai import types  # type: ignore

        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
        baseline = self._build_deterministic_synthesis(req, bundle)
        payload = {
            "request": {
                "case_id": req.case_id,
                "question": req.question,
                "as_of": req.as_of,
                "budget_usd": req.budget_usd,
                "objective": req.objective,
                "secondary_metric": f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct}%",
            },
            "verified_allocations": bundle["allocations_json"],
            "verified_unallocated_usd": bundle["unallocated_budget_usd"],
            "decision_metrics": bundle["decision_metrics_json"],
            "creative_recommendations": bundle["creative_recommendations_json"],
            "comparisons": bundle["comparisons_json"],
            "valid_evidence_ids": sorted(bundle["retrieved_evidence_ids"]),
            "guardrail_errors_to_fix": guardrail_feedback or [],
        }

        prompt = (
            "You are a senior performance marketing strategist. Using ONLY the verified numbers and "
            "valid_evidence_ids below, return a JSON object with keys: "
            "rationale (2-4 concise sentences), what_would_change_this (1-2 sentences), "
            "creative_recommendations_json (array), comparisons_json (array), and evidence_refs_json (array of {source_id, detail}). "
            "Preserve verified_allocations and verified_unallocated_usd exactly. "
            "Only cite IDs present in valid_evidence_ids.\n\n"
            + json.dumps(payload, ensure_ascii=False)
        )

        resp = client.models.generate_content(
            model=DEFAULT_PLANNER_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                seed=self.seed,
            ),
        )
        usage = getattr(resp, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
        out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
        self.usage_stats["calls"] += 1
        self.usage_stats["input_tokens"] += in_tok
        self.usage_stats["output_tokens"] += out_tok

        parsed = json.loads(resp.text or "{}")
        merged = dict(baseline)
        for k in ("rationale", "what_would_change_this", "creative_recommendations_json", "comparisons_json", "evidence_refs_json"):
            if k in parsed and parsed[k] is not None:
                merged[k] = parsed[k]
        return merged, {"model": DEFAULT_PLANNER_MODEL, "input_tokens": in_tok, "output_tokens": out_tok}

    def plan_case(self, req: MarketingRequest, max_retries: int = 2) -> Dict[str, Any]:
        """Run full tool-augmented planning + deterministic guardrail validation & retry loop."""
        bundle = self._gather_case_bundle(req)
        llm_active = self._llm_available()
        trace: Dict[str, Any] = {
            "case_id": req.case_id,
            "campaign_id": req.campaign_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "synthesis_mode": DEFAULT_PLANNER_MODEL if llm_active else "deterministic_fallback",
            "tool_calls": bundle["tool_calls"],
            "attempts": [],
        }

        feedback: Optional[List[str]] = None
        plan: Dict[str, Any] = {}
        guardrail_res: GuardrailResult = GuardrailResult(passed=False, errors=[], warnings=[])

        for attempt in range(max_retries + 1):
            if llm_active:
                try:
                    cand_plan, model_meta = self._call_gemini_synthesis(req, bundle, feedback)
                    plan = cand_plan or self._build_deterministic_synthesis(req, bundle)
                except Exception as exc:
                    trace["llm_error"] = f"{type(exc).__name__}: {exc}"
                    plan = self._build_deterministic_synthesis(req, bundle)
                    model_meta = {"fallback": True}
            else:
                plan = self._build_deterministic_synthesis(req, bundle)
                model_meta = {"mode": "deterministic_fallback", "note": "GEMINI_API_KEY/google-genai unavailable"}

            guardrail_res = validate_plan(
                req=req,
                plan=plan,
                store=self.store,
                retrieved_evidence_ids=bundle["retrieved_evidence_ids"],
                expected_metrics=bundle["decision_metrics_json"],
            )
            trace["attempts"].append(
                {
                    "attempt": attempt + 1,
                    "model_meta": model_meta,
                    "guardrail_passed": guardrail_res.passed,
                    "guardrail_errors": guardrail_res.errors,
                }
            )
            if guardrail_res.passed:
                break
            feedback = guardrail_res.errors
            if not llm_active:
                # Deterministic fallback already enforces exact math; no LLM retry needed
                break

        trace["final_plan"] = plan
        (self.raw_traces_dir / f"{req.case_id}.json").write_text(
            json.dumps(trace, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        self._append_log(
            f"[{trace['timestamp']}] case={req.case_id} mode={trace['synthesis_mode']} "
            f"tools={len(bundle['tool_calls'])} guardrail_passed={guardrail_res.passed} "
            f"allocations={json.dumps(plan['allocations_json'])}"
        )
        return {
            "plan": plan,
            "guardrails": {"passed": guardrail_res.passed, "errors": guardrail_res.errors},
            "trace_path": str(self.raw_traces_dir / f"{req.case_id}.json"),
            "synthesis_mode": trace["synthesis_mode"],
        }


if __name__ == "__main__":
    planner = CampaignPlanner()
    sample_ids = ["case_01", "case_02", "case_12"]
    req_map = {r.case_id: r for r in planner.store.sample_requests}
    outputs = []
    for cid in sample_ids:
        res = planner.plan_case(req_map[cid])
        outputs.append(res)
    print(json.dumps(outputs, indent=2, ensure_ascii=False))

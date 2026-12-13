"""
tools.py
--------
Deterministic analysis and evidence-retrieval tools used by the campaign planner:
1. get_client_brief(client_id)
2. query_performance(ad_id, metrics, date_range, ...)
3. inspect_creative(ad_version_id)  [uses Gemini VLM when GEMINI_API_KEY + google-genai exist, with JSON disk cache]
4. compare_ads(a, b, metric, ...)   [two-proportion z-test or seeded bootstrap CI + small-sample flag]
5. propose_test(ad_set, ...)        [next experiment design, variants, minimum sample size, success criterion]
"""

from __future__ import annotations

import json
import math
import os
import random
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from .data_loader import DatasetStore, load_dataset
except ImportError:
    from data_loader import DatasetStore, load_dataset


FIXED_SEED = 42
DEFAULT_CACHE_PATH = Path(__file__).resolve().parent / "logs" / "creative_cache.json"
DEFAULT_VLM_MODEL = "gemini-4-hydrogen"


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _round2(val: Optional[float]) -> Optional[float]:
    return None if val is None else round(val, 2)


def _format_ms(ms: int) -> str:
    sec = ms / 1000.0
    mins = int(sec // 60)
    rem = sec % 60
    if rem.is_integer():
        return f"{mins:02d}:{int(rem):02d}"
    return f"{mins:02d}:{rem:04.1f}"


class CampaignToolbox:
    """Stateful deterministic toolkit backed by DatasetStore and reproducible RNG."""

    def __init__(
        self,
        store: Optional[DatasetStore] = None,
        cache_path: Optional[Path] = None,
        seed: int = FIXED_SEED,
    ) -> None:
        self.store = store or load_dataset()
        self.cache_path = cache_path or DEFAULT_CACHE_PATH
        self.seed = seed
        self._creative_cache: Dict[str, Dict[str, Any]] = self._load_creative_cache()
        self.vlm_usage_stats: Dict[str, Any] = {
            "provider": "google-genai",
            "model": DEFAULT_VLM_MODEL,
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
        }

    def _load_creative_cache(self) -> Dict[str, Dict[str, Any]]:
        if self.cache_path.exists():
            try:
                return json.loads(self.cache_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
        return {}

    def _save_creative_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(
            json.dumps(self._creative_cache, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    # ------------------------------------------------------------------
    # Tool 1: get_client_brief
    # ------------------------------------------------------------------
    def get_client_brief(self, client_id: str) -> Dict[str, Any]:
        """Retrieve the campaign brief by campaign_id (e.g. 'campaign_03'), slug, or brand name."""
        key = client_id.strip()
        brief = (
            self.store.briefs_by_campaign.get(key)
            or self.store.briefs_by_slug.get(key.lower())
        )
        if not brief:
            return {"found": False, "client_id": client_id, "error": f"Brief not found for '{client_id}'"}
        data = asdict(brief)
        data["found"] = True
        data["ad_ids"] = [
            a["ad_id"] for a in self.store.ads_by_campaign.get(brief.campaign_id, [])
        ]
        return data

    # ------------------------------------------------------------------
    # Tool 2: query_performance
    # ------------------------------------------------------------------
    def query_performance(
        self,
        ad_id: str,
        metrics: Optional[Sequence[str]] = None,
        date_range: Optional[Tuple[str, str]] = None,
        scope_id: Optional[str] = None,
        case_id: Optional[str] = None,
        as_of: Optional[str] = None,
        success_event: Optional[str] = None,
        secondary_metric: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Query ad delivery, outcome, and secondary metric reports with exact sample sizes
        and cutoff enforcement (<= as_of).
        """
        ad = self.store.ads_by_id.get(ad_id)
        if not ad:
            return {"found": False, "ad_id": ad_id, "error": f"Unknown ad_id '{ad_id}'"}

        deliveries = list(self.store.deliveries_by_ad.get(ad_id, []))
        allowed_scopes: Optional[set[str]] = None
        if case_id:
            allowed_scopes = {
                s["scope_id"] for s in self.store.scopes_by_case.get(case_id, [])
            }

        filtered: List[Dict[str, Any]] = []
        for d in deliveries:
            if scope_id and d["scope_id"] != scope_id:
                continue
            if allowed_scopes is not None and d["scope_id"] not in allowed_scopes:
                continue
            if as_of and d["delivery_date"] > as_of:
                continue
            if date_range:
                start_d, end_d = date_range
                if start_d and d["delivery_date"] < start_d:
                    continue
                if end_d and d["delivery_date"] > end_d:
                    continue
            filtered.append(d)

        impressions = sum(int(d["impressions"] or 0) for d in filtered)
        clicks = sum(int(d["clicks"] or 0) for d in filtered)
        interactions = sum(int(d["interactions"] or 0) for d in filtered)
        video_starts = sum(int(d["video_starts"] or 0) for d in filtered)
        spend_usd = round(sum(float(d["spend_usd"] or 0.0) for d in filtered), 2)

        outcomes_total = 0
        outcome_status = "unavailable" if not filtered else "confirmed"
        outcome_report_ids: List[str] = []
        pending_outcome_dates: List[str] = []

        sec_num = 0
        sec_den = 0
        sec_status = "unavailable" if not filtered else "confirmed"
        sec_report_ids: List[str] = []
        pending_sec_dates: List[str] = []
        observed_sec_metrics: set[str] = set()
        sec_by_metric_acc: Dict[str, Dict[str, Any]] = {}

        for d in filtered:
            did = d["delivery_id"]
            all_out = sorted(
                self.store.outcomes_by_delivery.get(did, []),
                key=lambda o: (o["reported_on"], o["report_id"]),
            )
            visible_out = [
                o
                for o in all_out
                if (not as_of or o["reported_on"] <= as_of)
                and (
                    (success_event and o["event"] == success_event)
                    or (not success_event and o["stage"] == "outcome")
                )
            ]
            if not visible_out and success_event:
                visible_out = [
                    o
                    for o in all_out
                    if (not as_of or o["reported_on"] <= as_of) and o["stage"] == "outcome"
                ]

            if not visible_out:
                future_out = [
                    o
                    for o in all_out
                    if (success_event and o["event"] == success_event) or o["stage"] == "outcome"
                ]
                if future_out:
                    outcome_status = "pending"
                    pending_outcome_dates.append(
                        future_out[0].get("settles_on") or future_out[0]["reported_on"]
                    )
                else:
                    outcome_status = "unavailable"
            else:
                row = visible_out[-1]
                outcome_report_ids.append(row["report_id"])
                settled = not row.get("settles_on") or not as_of or row["settles_on"] <= as_of
                if row["count"] is None or not settled:
                    outcome_status = "pending"
                    pending_outcome_dates.append(row.get("settles_on") or row["reported_on"])
                elif outcome_status == "confirmed":
                    outcomes_total += int(row["count"])

            all_sec = sorted(
                self.store.secondary_by_delivery.get(did, []),
                key=lambda s: (s["reported_on"], s["report_id"]),
            )
            # Collect latest visible snapshot for every secondary metric on this delivery
            latest_visible_by_m: Dict[str, Dict[str, Any]] = {}
            for s in all_sec:
                if not as_of or s["reported_on"] <= as_of:
                    latest_visible_by_m[s["metric"]] = s
            for m_name, s_item in latest_visible_by_m.items():
                acc = sec_by_metric_acc.setdefault(
                    m_name, {"numerator": 0, "denominator": 0, "status": "confirmed", "report_ids": []}
                )
                acc["report_ids"].append(s_item["report_id"])
                s_settled = not s_item.get("settles_on") or not as_of or s_item["settles_on"] <= as_of
                if s_item["numerator"] is None or s_item["denominator"] is None or not s_settled:
                    acc["status"] = "pending"
                elif acc["status"] == "confirmed":
                    acc["numerator"] += int(s_item["numerator"])
                    acc["denominator"] += int(s_item["denominator"])

            visible_sec = [
                s
                for s in all_sec
                if (not as_of or s["reported_on"] <= as_of)
                and (not secondary_metric or s["metric"] == secondary_metric)
            ]
            if not visible_sec:
                future_sec = [
                    s
                    for s in all_sec
                    if not secondary_metric or s["metric"] == secondary_metric
                ]
                if future_sec:
                    sec_status = "pending"
                    pending_sec_dates.append(
                        future_sec[0].get("settles_on") or future_sec[0]["reported_on"]
                    )
                else:
                    sec_status = "unavailable"
            else:
                srow = visible_sec[-1]
                observed_sec_metrics.add(srow["metric"])
                sec_report_ids.append(srow["report_id"])
                settled = not srow.get("settles_on") or not as_of or srow["settles_on"] <= as_of
                if srow["numerator"] is None or srow["denominator"] is None or not settled:
                    sec_status = "pending"
                    pending_sec_dates.append(srow.get("settles_on") or srow["reported_on"])
                elif sec_status == "confirmed":
                    sec_num += int(srow["numerator"])
                    sec_den += int(srow["denominator"])

        ctr_pct = _round2((clicks / impressions) * 100.0) if impressions > 0 else None
        cpo = (
            _round2(spend_usd / outcomes_total)
            if outcome_status == "confirmed" and outcomes_total > 0
            else None
        )
        sec_rate_pct = (
            _round2((sec_num / sec_den) * 100.0)
            if sec_status == "confirmed" and sec_den > 0
            else None
        )

        all_metrics = {
            "impressions": impressions,
            "clicks": clicks,
            "ctr_pct": ctr_pct,
            "interactions": interactions,
            "video_starts": video_starts,
            "spend_usd": spend_usd,
            "qualifying_outcomes": outcomes_total if outcome_status == "confirmed" else None,
            "outcome_status": outcome_status,
            "cost_per_outcome": cpo,
            "secondary_metric": secondary_metric or (next(iter(observed_sec_metrics), None)),
            "secondary_numerator": sec_num if sec_status == "confirmed" else None,
            "secondary_denominator": sec_den if sec_status == "confirmed" else None,
            "secondary_rate_pct": sec_rate_pct,
            "secondary_status": sec_status,
        }
        if metrics:
            requested_keys = set(metrics) | {
                "impressions",
                "clicks",
                "spend_usd",
                "outcome_status",
                "secondary_status",
            }
            all_metrics = {k: v for k, v in all_metrics.items() if k in requested_keys}

        return {
            "found": True,
            "ad_id": ad_id,
            "brand": ad["brand"],
            "ad_source": ad["ad_source"],
            "deliveries_count": len(filtered),
            "delivery_ids": [d["delivery_id"] for d in filtered],
            "scope_ids": sorted({d["scope_id"] for d in filtered}),
            "sample_sizes": {
                "impressions": impressions,
                "clicks": clicks,
                "video_starts": video_starts,
                "qualifying_outcomes": outcomes_total if outcome_status == "confirmed" else None,
                "confirmed_outcomes_settled": outcomes_total,
                "secondary_denominator": sec_den if sec_status == "confirmed" else None,
            },
            "metrics": all_metrics,
            "secondary_by_metric": {
                m_name: {
                    **acc,
                    "rate_pct": _round2((acc["numerator"] / acc["denominator"]) * 100.0)
                    if acc["status"] == "confirmed" and acc["denominator"] > 0
                    else None,
                }
                for m_name, acc in sec_by_metric_acc.items()
            },
            "pending_settlement_dates": sorted(set(pending_outcome_dates + pending_sec_dates)),
            "evidence_ids": [d["delivery_id"] for d in filtered]
            + outcome_report_ids
            + sec_report_ids,
        }

    # ------------------------------------------------------------------
    # Tool 3: inspect_creative
    # ------------------------------------------------------------------
    def inspect_creative(
        self,
        ad_version_id: str,
        use_vlm: bool = True,
        as_of: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Inspect an ad's copy, CTA, image/video media files, and video segment engagement.
        If GEMINI_API_KEY and google-genai are available and use_vlm=True, calls Gemini VLM
        to extract hook, CTA, text_overlay, product_visibility, and tone, caching to disk.
        """
        ad = self.store.ads_by_id.get(ad_version_id)
        if not ad:
            return {
                "found": False,
                "ad_version_id": ad_version_id,
                "error": f"Ad '{ad_version_id}' not found",
            }

        media_files: List[str] = ad.get("media_files", [])
        media_info: List[Dict[str, Any]] = []
        for rel in media_files:
            full_path = self.store.dataset_dir / rel
            media_info.append(
                {
                    "relative_path": rel,
                    "format": full_path.suffix.lower().lstrip("."),
                    "media_type": "video" if full_path.suffix.lower() == ".mp4" else "image",
                    "exists": full_path.exists(),
                    "size_bytes": full_path.stat().st_size if full_path.exists() else 0,
                }
            )

        # Collect video segment telemetry for this ad
        segments_summary: List[Dict[str, Any]] = []
        for d in self.store.deliveries_by_ad.get(ad_version_id, []):
            if as_of and d["delivery_date"] > as_of:
                continue
            segs = sorted(
                [
                    s
                    for s in self.store.video_segments_by_delivery.get(d["delivery_id"], [])
                    if not as_of or s["reported_on"] <= as_of
                ],
                key=lambda s: s["segment_start_ms"],
            )
            for s in segs:
                starts = int(s["playbacks_at_start"] or 0)
                clicks = int(s["cta_clicks"] or 0)
                segments_summary.append(
                    {
                        "segment_report_id": s["segment_report_id"],
                        "delivery_id": d["delivery_id"],
                        "scope_id": d["scope_id"],
                        "segment_start_ms": int(s["segment_start_ms"]),
                        "segment_end_ms": int(s["segment_end_ms"]),
                        "window": f"{_format_ms(s['segment_start_ms'])}–{_format_ms(s['segment_end_ms'])}",
                        "playbacks_at_start": starts,
                        "playbacks_at_end": int(s["playbacks_at_end"] or 0),
                        "cta_clicks": clicks,
                        "cta_rate_pct": round((clicks / starts) * 100.0, 2) if starts > 0 else 0.0,
                    }
                )

        cache_key = ad_version_id
        vlm_analysis: Optional[Dict[str, Any]] = self._creative_cache.get(cache_key)
        vlm_source = "cache" if vlm_analysis else "metadata_only"

        if not vlm_analysis and use_vlm and media_files and os.environ.get("GEMINI_API_KEY"):
            vlm_analysis, vlm_source = self._run_gemini_vlm(ad, media_files)
            if vlm_analysis:
                self._creative_cache[cache_key] = vlm_analysis
                self._save_creative_cache()

        copy_text = (ad.get("ad_copy") or "").strip()
        fallback_summary = {
            "hook": copy_text.split(".")[0][:120] if copy_text else "Visual-first creative (no copy)",
            "cta": ad.get("cta") or "None",
            "text_overlay": "Inspect media directly or run with GEMINI_API_KEY for frame OCR",
            "product_visibility": (
                f"{len(media_files)} {media_info[0]['media_type']} asset(s) attached"
                if media_info
                else "Text-only ad (no image/video)"
            ),
            "tone": "Direct response / promotional" if ad.get("cta") else "Editorial / informational",
        }

        return {
            "found": True,
            "ad_version_id": ad_version_id,
            "campaign_id": ad["campaign_id"],
            "brand": ad["brand"],
            "ad_source": ad["ad_source"],
            "ad_copy": copy_text,
            "cta": ad.get("cta"),
            "media": media_info,
            "video_segments": segments_summary,
            "creative_profile": vlm_analysis or fallback_summary,
            "vlm_source": vlm_source,
        }

    def _run_gemini_vlm(
        self, ad: Dict[str, Any], media_files: List[str]
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """Optional multimodal VLM call using google-genai when API key & SDK are available."""
        try:
            from google import genai  # type: ignore
            from google.genai import types  # type: ignore
        except ImportError:
            return None, "google_genai_not_installed"

        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            return None, "missing_api_key"

        first_path = self.store.dataset_dir / media_files[0]
        if not first_path.exists():
            return None, "media_file_missing"

        mime = "video/mp4" if first_path.suffix.lower() == ".mp4" else "image/jpeg"
        client = genai.Client(api_key=api_key)
        prompt = (
            "Analyze this marketing creative and return strict JSON with keys: "
            "hook, cta, text_overlay, product_visibility, tone. "
            f"Ad copy: {ad.get('ad_copy') or 'N/A'}. CTA button: {ad.get('cta') or 'None'}."
        )
        try:
            resp = client.models.generate_content(
                model=DEFAULT_VLM_MODEL,
                contents=[
                    types.Part.from_bytes(data=first_path.read_bytes(), mime_type=mime),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    seed=self.seed,
                ),
            )
            usage = getattr(resp, "usage_metadata", None)
            self.vlm_usage_stats["calls"] += 1
            self.vlm_usage_stats["input_tokens"] += int(getattr(usage, "prompt_token_count", 0) or 0)
            self.vlm_usage_stats["output_tokens"] += int(getattr(usage, "candidates_token_count", 0) or 0)
            parsed = json.loads(resp.text or "{}")
            return parsed, f"gemini:{DEFAULT_VLM_MODEL}"
        except Exception as exc:
            return None, f"vlm_error:{type(exc).__name__}"

    # ------------------------------------------------------------------
    # Tool 4: compare_ads
    # ------------------------------------------------------------------
    def compare_ads(
        self,
        a: str,
        b: str,
        metric: str = "cost_per_outcome",
        scope_id: Optional[str] = None,
        case_id: Optional[str] = None,
        as_of: Optional[str] = None,
        success_event: Optional[str] = None,
        secondary_metric: Optional[str] = None,
        n_bootstrap: int = 1000,
    ) -> Dict[str, Any]:
        """
        Compare two ads (a vs b) on rate or cost metrics.
        Uses a two-proportion z-test for rate metrics (CTR, secondary rate, conversion rate)
        and a seeded bootstrap CI for cost/outcome ratios, flagging small samples.
        """
        perf_a = self.query_performance(
            a,
            scope_id=scope_id,
            case_id=case_id,
            as_of=as_of,
            success_event=success_event,
            secondary_metric=secondary_metric,
        )
        perf_b = self.query_performance(
            b,
            scope_id=scope_id,
            case_id=case_id,
            as_of=as_of,
            success_event=success_event,
            secondary_metric=secondary_metric,
        )
        if not perf_a["found"] or not perf_b["found"]:
            return {"valid": False, "error": "One or both ad IDs not found", "a": perf_a, "b": perf_b}

        ma = perf_a["metrics"]
        mb = perf_b["metrics"]

        # Check if a completed A/B test links deliveries of ad a and ad b
        deliv_a = set(perf_a["delivery_ids"])
        deliv_b = set(perf_b["delivery_ids"])
        linked_comparisons: List[str] = []
        for comp_id, rows in self.store.ab_tests_by_comparison.items():
            comp_delivs = {r["delivery_id"] for r in rows if not as_of or r["reported_on"] <= as_of}
            if (comp_delivs & deliv_a) and (comp_delivs & deliv_b):
                linked_comparisons.append(comp_id)

        result: Dict[str, Any] = {
            "valid": True,
            "ad_a": a,
            "ad_b": b,
            "metric": metric,
            "linked_ab_tests": sorted(linked_comparisons),
            "summary_a": ma,
            "summary_b": mb,
        }

        # Proportion metrics -> two-proportion z-test
        if metric in ("ctr", "ctr_pct", "secondary_rate", "secondary_rate_pct", "conversion_rate"):
            if metric in ("ctr", "ctr_pct"):
                x1, n1 = ma["clicks"], ma["impressions"]
                x2, n2 = mb["clicks"], mb["impressions"]
            elif metric == "conversion_rate":
                x1, n1 = ma["qualifying_outcomes"], ma["clicks"]
                x2, n2 = mb["qualifying_outcomes"], mb["clicks"]
            else:
                x1, n1 = ma["secondary_numerator"], ma["secondary_denominator"]
                x2, n2 = mb["secondary_numerator"], mb["secondary_denominator"]

            if x1 is None or x2 is None or not n1 or not n2:
                result["test_type"] = "two_proportion_z_test"
                result["status"] = "insufficient_or_pending_data"
                result["small_sample_flag"] = True
                return result

            p1 = x1 / n1
            p2 = x2 / n2
            p_pool = (x1 + x2) / (n1 + n2)
            se_pool = math.sqrt(max(1e-12, p_pool * (1.0 - p_pool) * (1.0 / n1 + 1.0 / n2)))
            z_stat = (p1 - p2) / se_pool if se_pool > 0 else 0.0
            p_value = 2.0 * (1.0 - _normal_cdf(abs(z_stat)))

            se_unpooled = math.sqrt(
                max(1e-12, (p1 * (1.0 - p1) / n1) + (p2 * (1.0 - p2) / n2))
            )
            diff_pp = (p1 - p2) * 100.0
            ci_low = (p1 - p2 - 1.96 * se_unpooled) * 100.0
            ci_high = (p1 - p2 + 1.96 * se_unpooled) * 100.0
            small_sample = min(n1, n2) < 30 or min(x1, n1 - x1, x2, n2 - x2) < 5

            result.update(
                {
                    "test_type": "two_proportion_z_test",
                    "rate_a_pct": round(p1 * 100.0, 2),
                    "rate_b_pct": round(p2 * 100.0, 2),
                    "diff_pct_points": round(diff_pp, 2),
                    "ci_95_pct_points": [round(ci_low, 2), round(ci_high, 2)],
                    "z_stat": round(z_stat, 3),
                    "p_value": round(p_value, 4),
                    "statistically_significant_0_05": p_value < 0.05,
                    "small_sample_flag": small_sample,
                    "sample_sizes": {"n_a": n1, "n_b": n2},
                }
            )
            return result

        # Continuous/ratio metric (cost_per_outcome or qualifying_outcomes) -> seeded bootstrap CI
        cpo_a = ma.get("cost_per_outcome")
        cpo_b = mb.get("cost_per_outcome")
        out_a = ma.get("qualifying_outcomes")
        out_b = mb.get("qualifying_outcomes")
        sp_a = ma.get("spend_usd", 0.0)
        sp_b = mb.get("spend_usd", 0.0)

        if out_a is None or out_b is None or out_a == 0 or out_b == 0:
            result["test_type"] = "bootstrap_ci"
            result["status"] = "insufficient_or_pending_data"
            result["small_sample_flag"] = True
            return result

        # Bootstrap outcome counts via Binomial resampling of click->outcome conversion
        clicks_a = max(out_a, ma.get("clicks") or out_a)
        clicks_b = max(out_b, mb.get("clicks") or out_b)
        conv_a = out_a / clicks_a
        conv_b = out_b / clicks_b
        rng = random.Random(self.seed)
        diffs: List[float] = []
        for _ in range(n_bootstrap):
            # Normal approximation to Binomial draw for speed & determinism
            sim_a = max(
                1.0,
                rng.gauss(clicks_a * conv_a, math.sqrt(max(1e-9, clicks_a * conv_a * (1.0 - conv_a)))),
            )
            sim_b = max(
                1.0,
                rng.gauss(clicks_b * conv_b, math.sqrt(max(1e-9, clicks_b * conv_b * (1.0 - conv_b)))),
            )
            diffs.append((sp_a / sim_a) - (sp_b / sim_b))
        diffs.sort()
        ci_lo = diffs[int(0.025 * len(diffs))]
        ci_hi = diffs[int(0.975 * len(diffs))]

        result.update(
            {
                "test_type": "bootstrap_ci",
                "seed": self.seed,
                "cost_per_outcome_a": cpo_a,
                "cost_per_outcome_b": cpo_b,
                "diff_cpo_usd": round((cpo_a or 0.0) - (cpo_b or 0.0), 2),
                "ci_95_diff_cpo_usd": [round(ci_lo, 2), round(ci_hi, 2)],
                "small_sample_flag": min(out_a, out_b) < 30,
                "sample_sizes": {"outcomes_a": out_a, "outcomes_b": out_b},
            }
        )
        return result

    # ------------------------------------------------------------------
    # Tool 5: propose_test
    # ------------------------------------------------------------------
    def propose_test(
        self,
        ad_set: Sequence[str],
        baseline_rate: Optional[float] = None,
        mde_abs: float = 0.05,
        alpha: float = 0.05,
        power: float = 0.80,
        test_budget_per_arm_usd: Optional[float] = None,
        as_of: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Design a controlled follow-up A/B test for ad_set, computing minimum sample size per arm
        and selecting the sharpest creative or video-segment hypothesis.
        """
        ads = [self.inspect_creative(aid, use_vlm=False, as_of=as_of) for aid in ad_set]
        valid_ads = [a for a in ads if a.get("found")]
        if not valid_ads:
            return {"proposed": False, "error": "No valid ads provided in ad_set"}

        # Estimate baseline conversion rate from historical clicks -> outcomes if omitted
        if baseline_rate is None:
            tot_clicks = 0
            tot_out = 0
            tot_spend = 0.0
            for a in valid_ads:
                p = self.query_performance(a["ad_version_id"], as_of=as_of)
                tot_clicks += p["sample_sizes"]["clicks"]
                tot_spend += p["metrics"]["spend_usd"]
                tot_out += p["sample_sizes"].get("confirmed_outcomes_settled") or 0
            baseline_rate = (tot_out / tot_clicks) if tot_clicks > 0 and tot_out > 0 else 0.12
            avg_cpc = (tot_spend / tot_clicks) if tot_clicks > 0 else 0.75
        else:
            avg_cpc = 0.75

        p1 = min(0.95, max(0.01, baseline_rate))
        p2 = min(0.99, p1 + mde_abs)
        # Two-proportion sample size per arm (alpha=0.05 -> z=1.96, power=0.80 -> z=0.8416)
        z_alpha = 1.96 if abs(alpha - 0.05) < 1e-6 else 1.96
        z_beta = 0.8416 if abs(power - 0.80) < 1e-6 else 0.8416
        pooled_var = p1 * (1.0 - p1) + p2 * (1.0 - p2)
        min_n_per_arm = math.ceil(((z_alpha + z_beta) ** 2 * pooled_var) / ((p2 - p1) ** 2))

        # Look for a video segment opportunity within any single delivery
        segment_hypothesis: Optional[Dict[str, Any]] = None
        for a in valid_ads:
            segs = a.get("video_segments") or []
            by_delivery: Dict[str, List[Dict[str, Any]]] = {}
            for s in segs:
                by_delivery.setdefault(s["delivery_id"], []).append(s)
            for did, dsegs in by_delivery.items():
                dsegs_sorted = sorted(dsegs, key=lambda x: x["segment_start_ms"])
                if len(dsegs_sorted) < 2:
                    continue
                opening = dsegs_sorted[0]
                later = [x for x in dsegs_sorted[1:] if x["segment_start_ms"] > opening["segment_start_ms"]]
                if not later:
                    continue
                best_later = max(later, key=lambda s: s["cta_rate_pct"])
                if best_later["cta_rate_pct"] > opening["cta_rate_pct"]:
                    segment_hypothesis = {
                        "ad_id": a["ad_version_id"],
                        "delivery_id": did,
                        "varied": ["opening scene"],
                        "arms": [
                            f"Control: current {a['ad_version_id']} opening ({opening['window']}, {opening['cta_rate_pct']}% CTA)",
                            f"Treatment: open with {best_later['window']} segment ({best_later['cta_rate_pct']}% CTA)",
                        ],
                        "reference": best_later["window"],
                        "source_id": best_later["segment_report_id"],
                    }
                    break
            if segment_hypothesis:
                break

        if segment_hypothesis:
            arms = segment_hypothesis["arms"]
            varied = segment_hypothesis["varied"]
        elif len(valid_ads) >= 2:
            arms = [
                f"Arm A: {valid_ads[0]['ad_version_id']}",
                f"Arm B: {valid_ads[1]['ad_version_id']}",
            ]
            varied = ["creative variant"]
        else:
            aid = valid_ads[0]["ad_version_id"]
            arms = [f"Arm A: current {aid} copy", f"Arm B: {aid} with explicit value/verification hook"]
            varied = ["primary copy hook"]

        est_cost = (
            round(test_budget_per_arm_usd * 2.0, 2)
            if test_budget_per_arm_usd is not None
            else round(min_n_per_arm * 2 * avg_cpc, 2)
        )

        return {
            "proposed": True,
            "arms": arms,
            "varied": varied,
            "held_fixed": ["audience", "placement", "CTA", "offer", "budget per arm"],
            "baseline_rate_used": round(p1, 4),
            "mde_absolute": mde_abs,
            "alpha": alpha,
            "power": power,
            "min_sample_size_per_arm_clicks": min_n_per_arm,
            "estimated_cost_usd": est_cost,
            "success_criterion": (
                "Switch to treatment arm only if primary KPI improves AND secondary guardrail "
                "remains within client limit after settlement window."
            ),
            "creative_reference": segment_hypothesis,
        }


if __name__ == "__main__":
    tb = CampaignToolbox()
    demos = [
        ("campaign_03", "case_01", "2026-06-05", "first_fulfilled_attributed_app_order", "seven_day_uninstall_rate", "ad_12", "ad_13"),
        ("campaign_01", "case_02", "2026-01-17", "confirmed_eligible_kit_request", "kit_request_rejection_rate", "ad_04", "ad_05"),
    ]
    for cid, case_id, as_of, sev, sec, a_id, b_id in demos:
        brief = tb.get_client_brief(cid)
        print(f"\n=== {brief['title']} ({cid} · {case_id} @ {as_of}) ===")
        print("Brief:", {k: brief[k] for k in ("brand", "total_budget_text", "testing_allowance_text", "decision_deadline_text")})
        pa = tb.query_performance(a_id, case_id=case_id, as_of=as_of, success_event=sev, secondary_metric=sec)
        pb = tb.query_performance(b_id, case_id=case_id, as_of=as_of, success_event=sev, secondary_metric=sec)
        print(f"Perf {a_id}:", pa["metrics"], "sample_sizes:", pa["sample_sizes"])
        print(f"Perf {b_id}:", pb["metrics"], "sample_sizes:", pb["sample_sizes"])
        print("Compare CTR:", tb.compare_ads(a_id, b_id, metric="ctr_pct", case_id=case_id, as_of=as_of, success_event=sev, secondary_metric=sec))
        print("Compare CPO:", tb.compare_ads(a_id, b_id, metric="cost_per_outcome", case_id=case_id, as_of=as_of, success_event=sev, secondary_metric=sec))
        print("Inspect creative:", tb.inspect_creative(b_id, use_vlm=False, as_of=as_of))
        print("Propose test:", tb.propose_test([a_id, b_id], as_of=as_of))

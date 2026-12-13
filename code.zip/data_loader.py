"""
data_loader.py
--------------
Loads and validates all campaign inputs from dataset/:
- CSV files: marketing_requests.csv, sample_marketing_requests.csv, sample_output.csv
- Markdown briefs: dataset/campaign_briefs/*.md
- SQLite tables: case_scopes, ad_limits, ads, delivery_report,
  outcome_reports, secondary_reports, ab_tests, video_segment_metrics
- Media files: validates image (.jpg) and video (.mp4) paths on disk,
  handling newline-separated multi-image carousel paths.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


def resolve_dataset_dir(explicit: Optional[Path | str] = None) -> Path:
    """Resolve dataset/ directory from CLI arg, DATASET_DIR env var, or repo-relative paths."""
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not (p / "marketing_requests.csv").exists():
            raise FileNotFoundError(f"marketing_requests.csv not found in dataset_dir: {p}")
        return p

    env_dir = os.environ.get("DATASET_DIR", "").strip()
    if env_dir:
        p = Path(env_dir).expanduser().resolve()
        if not (p / "marketing_requests.csv").exists():
            raise FileNotFoundError(f"marketing_requests.csv not found in DATASET_DIR: {p}")
        return p

    here = Path(__file__).resolve().parent
    cwd = Path.cwd().resolve()
    candidates = [
        here / "dataset",
        here.parent / "dataset",
        here.parent.parent / "dataset",
        cwd / "dataset",
        cwd.parent / "dataset",
    ]
    for cand in candidates:
        if (cand / "marketing_requests.csv").exists():
            return cand
    raise FileNotFoundError(
        "Could not locate dataset/marketing_requests.csv. Pass --dataset-dir or set DATASET_DIR."
    )


@dataclass(frozen=True)
class MarketingRequest:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: Optional[float]
    incentive_cost_usd: Optional[float]
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float


@dataclass(frozen=True)
class CampaignBrief:
    campaign_id: str
    brand: str
    title: str
    slug: str
    primary_metric_desc: str
    qualifying_outcome_desc: str
    total_budget_text: str
    testing_allowance_text: str
    decision_deadline_text: str
    markdown: str


@dataclass
class ValidationReport:
    requests_count: int = 0
    sample_requests_count: int = 0
    briefs_count: int = 0
    ads_count: int = 0
    scopes_count: int = 0
    deliveries_count: int = 0
    outcomes_count: int = 0
    secondary_count: int = 0
    ab_tests_count: int = 0
    video_segments_count: int = 0
    ad_limits_count: int = 0
    media_paths_checked: int = 0
    missing_media_files: List[str] = field(default_factory=list)
    ads_without_media: List[str] = field(default_factory=list)
    ads_without_copy: List[str] = field(default_factory=list)
    orphan_deliveries: int = 0
    warnings: List[str] = field(default_factory=list)


@dataclass
class DatasetStore:
    dataset_dir: Path
    scored_requests: List[MarketingRequest]
    sample_requests: List[MarketingRequest]
    sample_outputs_by_case: Dict[str, Dict[str, Any]]
    briefs_by_campaign: Dict[str, CampaignBrief]
    briefs_by_slug: Dict[str, CampaignBrief]
    ads_by_id: Dict[str, Dict[str, Any]]
    ads_by_campaign: Dict[str, List[Dict[str, Any]]]
    scopes_by_case: Dict[str, List[Dict[str, Any]]]
    scopes_by_id: Dict[str, Dict[str, Any]]
    ad_limits_by_scope: Dict[str, List[Dict[str, Any]]]
    deliveries_by_scope: Dict[str, List[Dict[str, Any]]]
    deliveries_by_ad: Dict[str, List[Dict[str, Any]]]
    deliveries_by_id: Dict[str, Dict[str, Any]]
    outcomes_by_delivery: Dict[str, List[Dict[str, Any]]]
    secondary_by_delivery: Dict[str, List[Dict[str, Any]]]
    ab_tests_by_delivery: Dict[str, List[Dict[str, Any]]]
    ab_tests_by_comparison: Dict[str, List[Dict[str, Any]]]
    video_segments_by_delivery: Dict[str, List[Dict[str, Any]]]
    validation: ValidationReport


def _to_float(val: str) -> Optional[float]:
    val = (val or "").strip()
    return float(val) if val else None


def _parse_requests_csv(csv_path: Path) -> List[MarketingRequest]:
    rows: List[MarketingRequest] = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for raw in csv.DictReader(f):
            rows.append(
                MarketingRequest(
                    case_id=raw["case_id"].strip(),
                    campaign_id=raw["campaign_id"].strip(),
                    question=raw["question"].strip(),
                    as_of=raw["as_of"].strip(),
                    decision_deadline=raw["decision_deadline"].strip(),
                    budget_usd=float(raw["budget_usd"] or 0.0),
                    objective=raw["objective"].strip(),
                    success_event=raw["success_event"].strip(),
                    outcome_value_usd=_to_float(raw.get("outcome_value_usd", "")),
                    incentive_cost_usd=_to_float(raw.get("incentive_cost_usd", "")),
                    secondary_metric=raw["secondary_metric"].strip(),
                    secondary_operator=raw["secondary_operator"].strip(),
                    secondary_limit_pct=float(raw["secondary_limit_pct"] or 0.0),
                )
            )
    return rows


def _parse_sample_outputs_csv(csv_path: Path) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not csv_path.exists():
        return out
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for raw in csv.DictReader(f):
            out[raw["case_id"]] = {
                "case_id": raw["case_id"],
                "allocations_json": json.loads(raw["allocations_json"] or "[]"),
                "unallocated_budget_usd": float(raw["unallocated_budget_usd"] or 0.0),
                "decision_metrics_json": json.loads(raw["decision_metrics_json"] or "[]"),
                "creative_recommendations_json": json.loads(
                    raw["creative_recommendations_json"] or "[]"
                ),
                "comparisons_json": json.loads(raw["comparisons_json"] or "[]"),
                "evidence_refs_json": json.loads(raw["evidence_refs_json"] or "[]"),
                "rationale": raw.get("rationale", ""),
            }
    return out


def _read_sqlite_table(db_path: Path, table_name: str) -> List[Dict[str, Any]]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(f"SELECT * FROM {table_name}").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _extract_md_field(markdown: str, label: str) -> str:
    pattern = rf"\*\*{re.escape(label)}\*\*\s*(.+)"
    m = re.search(pattern, markdown)
    return m.group(1).strip() if m else ""


def _load_briefs(briefs_dir: Path) -> tuple[Dict[str, CampaignBrief], Dict[str, CampaignBrief]]:
    by_campaign: Dict[str, CampaignBrief] = {}
    by_slug: Dict[str, CampaignBrief] = {}
    for md_path in sorted(briefs_dir.glob("*.md")):
        markdown = md_path.read_text(encoding="utf-8")
        cid_match = re.search(r"campaign_\d+", markdown)
        campaign_id = cid_match.group(0) if cid_match else md_path.stem
        first_line = (markdown.splitlines()[0] if markdown else "").lstrip("# ").strip()
        brand = first_line.split("·")[0].strip() if "·" in first_line else md_path.stem
        brief = CampaignBrief(
            campaign_id=campaign_id,
            brand=brand,
            title=first_line or brand,
            slug=md_path.stem.lower(),
            primary_metric_desc=_extract_md_field(markdown, "Primary metric"),
            qualifying_outcome_desc=_extract_md_field(markdown, "Qualifying outcome"),
            total_budget_text=_extract_md_field(markdown, "Total budget"),
            testing_allowance_text=_extract_md_field(markdown, "Testing allowance"),
            decision_deadline_text=_extract_md_field(markdown, "Decision deadline"),
            markdown=markdown,
        )
        by_campaign[campaign_id] = brief
        by_slug[brief.slug] = brief
        by_slug[brand.lower()] = brief
    return by_campaign, by_slug


def split_media_paths(raw_media_path: Optional[str]) -> List[str]:
    """Carousel ads store newline-separated relative media paths in ads.sqlite."""
    if not raw_media_path:
        return []
    return [line.strip() for line in raw_media_path.splitlines() if line.strip()]


def load_dataset(dataset_dir: Optional[Path | str] = None) -> DatasetStore:
    """Load and validate all CSVs, Markdown briefs, SQLite tables, and media paths."""
    base = resolve_dataset_dir(dataset_dir)

    scored_requests = _parse_requests_csv(base / "marketing_requests.csv")
    sample_path = base / "sample_marketing_requests.csv"
    sample_requests = _parse_requests_csv(sample_path) if sample_path.exists() else []
    sample_outputs = _parse_sample_outputs_csv(base / "sample_output.csv")
    briefs_by_campaign, briefs_by_slug = _load_briefs(base / "campaign_briefs")

    ads = _read_sqlite_table(base / "ads.sqlite", "ads")
    scopes = _read_sqlite_table(base / "case_scopes.sqlite", "case_scopes")
    limits = _read_sqlite_table(base / "ad_limits.sqlite", "ad_limits")
    deliveries = _read_sqlite_table(base / "delivery_report.sqlite", "delivery_report")
    outcomes = _read_sqlite_table(base / "outcome_reports.sqlite", "outcome_reports")
    secondaries = _read_sqlite_table(base / "secondary_reports.sqlite", "secondary_reports")
    ab_tests = _read_sqlite_table(base / "ab_tests.sqlite", "ab_tests")
    video_segments = _read_sqlite_table(
        base / "video_segment_metrics.sqlite", "video_segment_metrics"
    )

    validation = ValidationReport(
        requests_count=len(scored_requests),
        sample_requests_count=len(sample_requests),
        briefs_count=len(briefs_by_campaign),
        ads_count=len(ads),
        scopes_count=len(scopes),
        deliveries_count=len(deliveries),
        outcomes_count=len(outcomes),
        secondary_count=len(secondaries),
        ab_tests_count=len(ab_tests),
        video_segments_count=len(video_segments),
        ad_limits_count=len(limits),
    )

    ads_by_id: Dict[str, Dict[str, Any]] = {}
    ads_by_campaign: Dict[str, List[Dict[str, Any]]] = {}
    for ad in ads:
        media_list = split_media_paths(ad.get("media_path"))
        ad["media_files"] = media_list
        ads_by_id[ad["ad_id"]] = ad
        ads_by_campaign.setdefault(ad["campaign_id"], []).append(ad)

        if not media_list:
            validation.ads_without_media.append(ad["ad_id"])
        for rel in media_list:
            validation.media_paths_checked += 1
            if not (base / rel).exists():
                validation.missing_media_files.append(f"{ad['ad_id']}:{rel}")
        if not (ad.get("ad_copy") or "").strip():
            validation.ads_without_copy.append(ad["ad_id"])

    scopes_by_case: Dict[str, List[Dict[str, Any]]] = {}
    scopes_by_id: Dict[str, Dict[str, Any]] = {}
    for sc in scopes:
        scopes_by_id[sc["scope_id"]] = sc
        if sc.get("case_id"):
            scopes_by_case.setdefault(sc["case_id"], []).append(sc)

    ad_limits_by_scope: Dict[str, List[Dict[str, Any]]] = {}
    for lim in limits:
        ad_limits_by_scope.setdefault(lim["scope_id"], []).append(lim)

    deliveries_by_scope: Dict[str, List[Dict[str, Any]]] = {}
    deliveries_by_ad: Dict[str, List[Dict[str, Any]]] = {}
    deliveries_by_id: Dict[str, Dict[str, Any]] = {}
    for d in deliveries:
        deliveries_by_id[d["delivery_id"]] = d
        deliveries_by_scope.setdefault(d["scope_id"], []).append(d)
        deliveries_by_ad.setdefault(d["ad_id"], []).append(d)
        if d["scope_id"] not in scopes_by_id or d["ad_id"] not in ads_by_id:
            validation.orphan_deliveries += 1

    outcomes_by_delivery: Dict[str, List[Dict[str, Any]]] = {}
    for o in outcomes:
        outcomes_by_delivery.setdefault(o["delivery_id"], []).append(o)

    secondary_by_delivery: Dict[str, List[Dict[str, Any]]] = {}
    for s in secondaries:
        secondary_by_delivery.setdefault(s["delivery_id"], []).append(s)

    ab_tests_by_delivery: Dict[str, List[Dict[str, Any]]] = {}
    ab_tests_by_comparison: Dict[str, List[Dict[str, Any]]] = {}
    for row in ab_tests:
        ab_tests_by_delivery.setdefault(row["delivery_id"], []).append(row)
        ab_tests_by_comparison.setdefault(row["comparison_id"], []).append(row)

    video_segments_by_delivery: Dict[str, List[Dict[str, Any]]] = {}
    for seg in video_segments:
        video_segments_by_delivery.setdefault(seg["delivery_id"], []).append(seg)

    if validation.missing_media_files:
        validation.warnings.append(
            f"{len(validation.missing_media_files)} referenced media files missing on disk."
        )
    if validation.orphan_deliveries:
        validation.warnings.append(
            f"{validation.orphan_deliveries} deliveries reference missing scope or ad IDs."
        )

    return DatasetStore(
        dataset_dir=base,
        scored_requests=scored_requests,
        sample_requests=sample_requests,
        sample_outputs_by_case=sample_outputs,
        briefs_by_campaign=briefs_by_campaign,
        briefs_by_slug=briefs_by_slug,
        ads_by_id=ads_by_id,
        ads_by_campaign=ads_by_campaign,
        scopes_by_case=scopes_by_case,
        scopes_by_id=scopes_by_id,
        ad_limits_by_scope=ad_limits_by_scope,
        deliveries_by_scope=deliveries_by_scope,
        deliveries_by_ad=deliveries_by_ad,
        deliveries_by_id=deliveries_by_id,
        outcomes_by_delivery=outcomes_by_delivery,
        secondary_by_delivery=secondary_by_delivery,
        ab_tests_by_delivery=ab_tests_by_delivery,
        ab_tests_by_comparison=ab_tests_by_comparison,
        video_segments_by_delivery=video_segments_by_delivery,
        validation=validation,
    )


if __name__ == "__main__":
    ds = load_dataset()
    print(json.dumps(ds.validation.__dict__, indent=2))

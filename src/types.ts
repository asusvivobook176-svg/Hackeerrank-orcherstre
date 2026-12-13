export type DatasetKind = 'sample' | 'scored';

export interface OverviewData {
  campaigns_count: number;
  ads_count: number;
  sample_count: number;
  scored_count: number;
  deliveries_count: number;
  sample_summary: {
    passed: number;
    warned: number;
    failed: number;
    exact_matches: number;
  };
  scored_summary: {
    passed: number;
    warned: number;
    failed: number;
    total_budget_usd: number;
    total_allocated_usd: number;
    total_unallocated_usd: number;
  };
  output_csv_exists: boolean;
}

export interface CaseListItem {
  case_id: string;
  campaign_id: string;
  brand: string;
  as_of: string;
  decision_deadline: string;
  budget_usd: number;
  objective: 'cost_per_outcome' | 'max_confirmed_outcomes' | 'net_value';
  secondary_metric: string;
  secondary_operator: '<=' | '>=';
  secondary_limit_pct: number;
  question_preview: string;
}

export interface AdRecord {
  ad_id: string;
  campaign_id: string;
  ad_copy: string;
  cta: string | null;
  media_path: string | null;
  ad_source: string;
  brand: string;
}

export interface CampaignItem {
  campaign_id: string;
  brand: string;
  title: string;
  slug: string;
  markdown: string;
  campaign_ads_count: number;
  peer_ads_count: number;
  scored_cases_count: number;
  sample_cases_count: number;
  ads: AdRecord[];
}

export interface AllocationItem {
  ad_variant_id: string;
  scope: { scope_id: string };
  allocation_usd: number;
}

export interface DecisionMetricItem {
  ad_variant_id: string;
  scope: { scope_id: string };
  spend_usd: number;
  qualifying_outcomes: number | null;
  primary: {
    name: string;
    value: number | null;
    unit: string;
    status: string;
  };
  secondary: {
    name: string;
    value: number | null;
    unit: string;
    numerator?: number | null;
    denominator?: number | null;
    status: string;
    operator: string;
    limit: number;
    meets_limit: boolean | null;
  };
}

export interface CreativeRecommendationItem {
  ad_variant_id: string | null;
  element: string;
  reference?: string;
  proposed_change: string;
  reason?: string;
  source_id?: string;
}

export interface ComparisonItem {
  status: 'analyzed' | 'proposed';
  comparison_id: string | null;
  arms: string[];
  varied: string[];
  held_fixed: string[];
  finding?: string;
  decision_rule?: string;
  estimated_cost_usd?: number;
  available_for_test_usd?: number;
  fits_budget?: boolean;
  fits_deadline?: boolean;
}

export interface EvidenceRefItem {
  source_id: string;
  detail: string;
}

export interface AgentPlan {
  case_id: string;
  allocations_json: AllocationItem[];
  unallocated_budget_usd: number;
  decision_metrics_json: DecisionMetricItem[];
  creative_recommendations_json: CreativeRecommendationItem[];
  comparisons_json: ComparisonItem[];
  evidence_refs_json: EvidenceRefItem[];
  rationale: string;
}

export interface CaseEvaluation {
  case_id: string;
  verdict: 'PASS' | 'WARN' | 'FAIL';
  score: number;
  checks: Array<{
    dimension: 'evidence' | 'reasoning' | 'decision';
    name: string;
    passed: boolean;
    detail: string;
  }>;
  reference_comparison?: {
    has_reference: boolean;
    allocation_exact_match: boolean;
    unallocated_diff_usd: number;
    reference_allocations: AllocationItem[];
    reference_unallocated_usd: number;
    reference_rationale: string;
  };
}

export interface VideoSegmentMetric {
  segment_report_id: string;
  delivery_id: string;
  segment_start_ms: number;
  segment_end_ms: number;
  playbacks_at_start: number;
  playbacks_at_end: number;
  cta_clicks: number;
  reported_on: string;
}

export interface ScopeDetail {
  scope_id: string;
  case_id: string;
  country: string;
  region: string;
  audience: string;
  platform: string;
  channel: string;
  device: string;
  os: string;
  language: string;
  age_band: string;
  eligible: number;
  max_spend_usd: number | null;
  limits: Array<{
    limit_id: string;
    ad_id: string;
    max_spend_usd: number | null;
    effective_on: string;
    reported_on: string;
    reason: string;
  }>;
  deliveries: Array<{
    delivery_id: string;
    delivery_date: string;
    impressions: number;
    clicks: number;
    interactions: number | null;
    video_starts: number | null;
    spend_usd: number;
    ad_id: string;
    ad: AdRecord | null;
    video_segments: VideoSegmentMetric[];
    outcomes: Array<{
      report_id: string;
      event: string;
      stage: string;
      count: number | null;
      reported_on: string;
      settles_on: string | null;
    }>;
    secondary_reports: Array<{
      report_id: string;
      metric: string;
      numerator: number | null;
      denominator: number | null;
      window_days: number | null;
      reported_on: string;
      settles_on: string | null;
    }>;
  }>;
}

export interface CaseDetailResponse {
  request: {
    case_id: string;
    campaign_id: string;
    question: string;
    as_of: string;
    decision_deadline: string;
    budget_usd: number;
    objective: string;
    success_event: string;
    outcome_value_usd: number | null;
    incentive_cost_usd: number | null;
    secondary_metric: string;
    secondary_operator: string;
    secondary_limit_pct: number;
  };
  brief: CampaignItem | null;
  plan: AgentPlan;
  evaluation: CaseEvaluation;
  scopes: ScopeDetail[];
  campaign_ads: AdRecord[];
  reference_plan: AgentPlan | null;
}

export interface BatchSummary {
  dataset: DatasetKind;
  total_cases: number;
  passed: number;
  warned: number;
  failed: number;
  total_budget_usd: number;
  total_allocated_usd: number;
  total_unallocated_usd: number;
  sample_exact_matches?: number;
  duration_ms: number;
  generated_at: string;
  output_csv_written: boolean;
  evaluations: Array<{
    case_id: string;
    campaign_id: string;
    objective: string;
    budget_usd: number;
    allocated_usd: number;
    unallocated_budget_usd: number;
    verdict: 'PASS' | 'WARN' | 'FAIL';
    score: number;
    reference_match: boolean | null;
    summary: string;
  }>;
}

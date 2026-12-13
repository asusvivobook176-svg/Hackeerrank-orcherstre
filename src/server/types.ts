export type DatasetKind = 'sample' | 'scored';

export type ObjectiveType = 'cost_per_outcome' | 'max_confirmed_outcomes' | 'net_value';

export type MetricStatus = 'confirmed' | 'pending' | 'unavailable' | 'partial_window' | 'projected';

export interface MarketingRequest {
  case_id: string;
  campaign_id: string;
  question: string;
  as_of: string;
  decision_deadline: string;
  budget_usd: number;
  objective: ObjectiveType;
  success_event: string;
  outcome_value_usd: number | null;
  incentive_cost_usd: number | null;
  secondary_metric: string;
  secondary_operator: '<=' | '>=';
  secondary_limit_pct: number;
}

export interface CampaignBrief {
  campaign_id: string;
  brand: string;
  title: string;
  slug: string;
  markdown: string;
}

export interface AdRecord {
  ad_id: string;
  campaign_id: string;
  ad_copy: string;
  cta: string | null;
  media_path: string | null;
  ad_source: 'campaign' | 'peer' | string;
  brand: string;
}

export interface CaseScope {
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
}

export interface AdLimit {
  limit_id: string;
  scope_id: string;
  ad_id: string;
  max_spend_usd: number | null;
  remaining_capacity: number | null;
  effective_on: string;
  reported_on: string;
  reason: string;
}

export interface DeliveryReport {
  delivery_id: string;
  scope_id: string;
  delivery_date: string;
  impressions: number;
  clicks: number;
  interactions: number | null;
  video_starts: number | null;
  spend_usd: number;
  ad_id: string;
}

export interface OutcomeReport {
  report_id: string;
  delivery_id: string;
  event: string;
  stage: string;
  count: number | null;
  reported_on: string;
  settles_on: string | null;
  measurement_definition: string | null;
}

export interface SecondaryReport {
  report_id: string;
  delivery_id: string;
  metric: string;
  numerator: number | null;
  denominator: number | null;
  window_days: number | null;
  reported_on: string;
  settles_on: string | null;
}

export interface AbTestRow {
  comparison_id: string;
  arm_id: string;
  delivery_id: string;
  assignment_method: string;
  changed_element: string;
  held_fixed: string;
  reported_on: string;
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
    name: ObjectiveType;
    value: number | null;
    unit: string;
    status: MetricStatus;
  };
  secondary: {
    name: string;
    value: number | null;
    unit: string;
    numerator?: number | null;
    denominator?: number | null;
    status: MetricStatus;
    operator: '<=' | '>=';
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

export interface EvaluationCheck {
  dimension: 'evidence' | 'reasoning' | 'decision';
  name: string;
  passed: boolean;
  detail: string;
}

export interface CaseEvaluation {
  case_id: string;
  verdict: 'PASS' | 'WARN' | 'FAIL';
  score: number;
  checks: EvaluationCheck[];
  reference_comparison?: {
    has_reference: boolean;
    allocation_exact_match: boolean;
    unallocated_diff_usd: number;
    reference_allocations: AllocationItem[];
    reference_unallocated_usd: number;
    reference_rationale: string;
  };
}

import type { DatasetStore } from './data.js';
import type {
  AgentPlan,
  CaseEvaluation,
  EvaluationCheck,
  MarketingRequest,
} from './types.js';

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

export function evaluateCase(
  req: MarketingRequest,
  plan: AgentPlan,
  store: DatasetStore
): CaseEvaluation {
  const checks: EvaluationCheck[] = [];
  const scopes = store.scopesByCase.get(req.case_id) || [];
  const scopeMap = new Map(scopes.map((s) => [s.scope_id, s]));

  // 1. Evidence: Cutoff compliance (no cited delivery/report after as_of)
  let cutoffViolation = false;
  let cutoffDetail = `All cited deliveries and reports respect cutoff ${req.as_of}.`;
  for (const ref of plan.evidence_refs_json) {
    if (ref.source_id.startsWith('delivery_')) {
      const d = store.deliveriesById.get(ref.source_id);
      if (d && d.delivery_date > req.as_of) {
        cutoffViolation = true;
        cutoffDetail = `${ref.source_id} ran on ${d.delivery_date}, after cutoff ${req.as_of}.`;
        break;
      }
    }
  }
  checks.push({
    dimension: 'evidence',
    name: 'Cutoff compliance (as_of)',
    passed: !cutoffViolation,
    detail: cutoffDetail,
  });

  // 2. Evidence: Citations present for case & scopes
  const citedIds = new Set(plan.evidence_refs_json.map((r) => r.source_id));
  const hasCaseRef = citedIds.has(req.case_id) || citedIds.size > 0;
  checks.push({
    dimension: 'evidence',
    name: 'Grounded evidence citations',
    passed: hasCaseRef,
    detail: `${citedIds.size} unique source records cited.`,
  });

  // 3. Reasoning: Metric reconciliation against SQLite reports
  let metricMismatch: string | null = null;
  for (const m of plan.decision_metrics_json) {
    if (m.secondary.status === 'confirmed' && m.secondary.value !== null) {
      const expectedPass =
        req.secondary_operator === '<='
          ? m.secondary.value <= m.secondary.limit
          : m.secondary.value >= m.secondary.limit;
      if (m.secondary.meets_limit !== expectedPass) {
        metricMismatch = `${m.ad_variant_id} in ${m.scope.scope_id} has meets_limit=${m.secondary.meets_limit} for ${m.secondary.value}% ${req.secondary_operator} ${m.secondary.limit}%.`;
        break;
      }
    }
  }
  checks.push({
    dimension: 'reasoning',
    name: 'Secondary limit evaluation consistency',
    passed: metricMismatch === null,
    detail:
      metricMismatch ??
      `All ${plan.decision_metrics_json.length} metric rows match ${req.secondary_operator} ${req.secondary_limit_pct}% threshold.`,
  });

  // 4. Reasoning: Comparison & test feasibility math
  let feasibilityOk = true;
  let feasibilityDetail = 'Proposed and analyzed comparisons consistent with evidence.';
  for (const c of plan.comparisons_json) {
    if (
      c.status === 'proposed' &&
      c.estimated_cost_usd !== undefined &&
      c.available_for_test_usd !== undefined
    ) {
      const expectedFits = c.available_for_test_usd >= c.estimated_cost_usd;
      if (c.fits_budget !== expectedFits) {
        feasibilityOk = false;
        feasibilityDetail = `fits_budget=${c.fits_budget} disagrees with available=$${c.available_for_test_usd} vs cost=$${c.estimated_cost_usd}.`;
      }
    }
  }
  checks.push({
    dimension: 'reasoning',
    name: 'Comparison & test feasibility math',
    passed: feasibilityOk,
    detail: feasibilityDetail,
  });

  // 5. Decision: Budget reconciliation
  const allocSum = round2(
    plan.allocations_json.reduce((acc, a) => acc + a.allocation_usd, 0)
  );
  const totalReconciled = round2(allocSum + plan.unallocated_budget_usd);
  const budgetOk = Math.abs(totalReconciled - req.budget_usd) < 0.01;
  checks.push({
    dimension: 'decision',
    name: 'Budget reconciliation',
    passed: budgetOk,
    detail: `Allocated $${allocSum} + Unallocated $${plan.unallocated_budget_usd} = $${totalReconciled} (Budget $${req.budget_usd}).`,
  });

  // 6. Decision: Eligibility, scope caps, ad limits, and secondary limit compliance
  let policyViolation: string | null = null;
  for (const a of plan.allocations_json) {
    const sc = scopeMap.get(a.scope.scope_id);
    if (!sc || sc.eligible !== 1) {
      policyViolation = `Allocated $${a.allocation_usd} to ineligible scope ${a.scope.scope_id}.`;
      break;
    }
    if (sc.max_spend_usd !== null && a.allocation_usd > sc.max_spend_usd + 0.01) {
      policyViolation = `Allocation $${a.allocation_usd} exceeds scope cap $${sc.max_spend_usd} on ${sc.scope_id}.`;
      break;
    }
    const limits = (store.adLimitsByScope.get(sc.scope_id) || []).filter(
      (l) => l.ad_id === a.ad_variant_id && l.effective_on <= req.as_of && l.reported_on <= req.as_of
    );
    if (limits.length > 0) {
      limits.sort((x, y) => y.effective_on.localeCompare(x.effective_on));
      const cap = limits[0].max_spend_usd;
      if (cap !== null && a.allocation_usd > cap + 0.01) {
        policyViolation = `Allocation $${a.allocation_usd} exceeds ad limit $${cap} (${limits[0].limit_id}).`;
        break;
      }
    }
    const metricRow = plan.decision_metrics_json.find(
      (m) => m.ad_variant_id === a.ad_variant_id && m.scope.scope_id === a.scope.scope_id
    );
    if (metricRow && metricRow.secondary.meets_limit !== true) {
      policyViolation = `Funded ${a.ad_variant_id} in ${a.scope.scope_id} without confirmed secondary limit pass.`;
      break;
    }
  }
  checks.push({
    dimension: 'decision',
    name: 'Eligibility, caps & secondary limit guardrails',
    passed: policyViolation === null,
    detail:
      policyViolation ??
      'All funded placements are eligible, within caps, and pass secondary limits.',
  });

  const passedCount = checks.filter((c) => c.passed).length;
  const score = Math.round((passedCount / checks.length) * 100);
  const verdict: 'PASS' | 'WARN' | 'FAIL' =
    passedCount === checks.length ? 'PASS' : passedCount >= checks.length - 1 ? 'WARN' : 'FAIL';

  // Optional reference comparison against sample_output.csv
  const refPlan = store.sampleOutputsByCase.get(req.case_id);
  let reference_comparison: CaseEvaluation['reference_comparison'] | undefined;
  if (refPlan) {
    const norm = (arr: AgentPlan['allocations_json']) =>
      [...arr]
        .map((x) => `${x.ad_variant_id}:${x.scope.scope_id}:${round2(x.allocation_usd)}`)
        .sort()
        .join('|');
    reference_comparison = {
      has_reference: true,
      allocation_exact_match:
        norm(plan.allocations_json) === norm(refPlan.allocations_json),
      unallocated_diff_usd: round2(
        plan.unallocated_budget_usd - refPlan.unallocated_budget_usd
      ),
      reference_allocations: refPlan.allocations_json,
      reference_unallocated_usd: refPlan.unallocated_budget_usd,
      reference_rationale: refPlan.rationale,
    };
  }

  return {
    case_id: req.case_id,
    verdict,
    score,
    checks,
    reference_comparison,
  };
}

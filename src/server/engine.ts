import type { DatasetStore } from './data.js';
import type {
  AdLimit,
  AgentPlan,
  AllocationItem,
  CaseScope,
  ComparisonItem,
  CreativeRecommendationItem,
  DecisionMetricItem,
  DeliveryReport,
  EvidenceRefItem,
  MarketingRequest,
  MetricStatus,
} from './types.js';

function round2(n: number): number {
  return Math.round(n * 100) / 100;
}

function formatTimestampMs(ms: number): string {
  const totalSec = ms / 1000;
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  const secStr = Number.isInteger(secs)
    ? String(secs).padStart(2, '0')
    : secs.toFixed(1).padStart(4, '0');
  return `${String(mins).padStart(2, '0')}:${secStr}`;
}

function parsePerAdValuesFromQuestion(question: string): Map<string, number> {
  const map = new Map<string, number>();
  // Match patterns like "$22 per qualifying unit for ad_09 and $25 for ad_11"
  const regex = /\$(\d+(?:\.\d+)?)\s+(?:per\s+[\w\s]+?\s+)?for\s+(ad_\d+)/gi;
  let m: RegExpExecArray | null;
  while ((m = regex.exec(question)) !== null) {
    map.set(m[2], Number(m[1]));
  }
  return map;
}

function parseTestCostFromQuestion(question: string): number | null {
  const perArm = question.match(/\$(\d+(?:\.\d+)?)\s*(?:of\s+media\s+)?(?:for\s+each\s+arm|per\s+arm|-per-arm)/i);
  if (perArm) return round2(Number(perArm[1]) * 2);
  const twoArmTotal = question.match(/two-arm[\w\s-]*\$(\d+(?:\.\d+)?)/i);
  if (twoArmTotal) return round2(Number(twoArmTotal[1]));
  return null;
}

interface CandidatePerf {
  ad_id: string;
  scope: CaseScope;
  deliveries: DeliveryReport[];
  spend_usd: number;
  qualifying_outcomes: number | null;
  outcome_status: MetricStatus;
  outcome_report_ids: string[];
  pending_outcome_note: string | null;
  sec_numerator: number | null;
  sec_denominator: number | null;
  sec_value: number | null;
  sec_status: MetricStatus;
  sec_meets_limit: boolean | null;
  sec_report_ids: string[];
  pending_sec_note: string | null;
  primary_value: number | null;
  primary_unit: string;
  primary_status: MetricStatus;
  ad_limit: AdLimit | null;
  effective_cap_usd: number | null;
}

function getEffectiveAdLimit(
  limits: AdLimit[],
  adId: string,
  asOf: string
): AdLimit | null {
  const active = limits.filter(
    (l) => l.ad_id === adId && l.effective_on <= asOf && l.reported_on <= asOf
  );
  if (active.length === 0) return null;
  active.sort((a, b) => b.effective_on.localeCompare(a.effective_on));
  return active[0];
}

export function analyzeCase(req: MarketingRequest, store: DatasetStore): AgentPlan {
  const scopes = store.scopesByCase.get(req.case_id) || [];
  const perAdValues = parsePerAdValuesFromQuestion(req.question);
  const evidenceRefs: EvidenceRefItem[] = [
    {
      source_id: req.case_id,
      detail: `${req.objective} objective, budget $${req.budget_usd}, secondary ${req.secondary_metric} ${req.secondary_operator} ${req.secondary_limit_pct}%, cutoff ${req.as_of}.`,
    },
  ];

  const candidates: CandidatePerf[] = [];
  const allCaseDeliveries: DeliveryReport[] = [];

  for (const scope of scopes) {
    const scopeDeliveries = (store.deliveriesByScope.get(scope.scope_id) || []).filter(
      (d) => d.delivery_date <= req.as_of
    );
    const scopeLimits = store.adLimitsByScope.get(scope.scope_id) || [];

    evidenceRefs.push({
      source_id: scope.scope_id,
      detail: `${scope.eligible === 1 ? 'Eligible' : 'Ineligible'} placement in ${scope.region} (${scope.platform}, ${scope.os})${
        scope.max_spend_usd !== null ? `. Spend cap $${scope.max_spend_usd}.` : '.'
      }`,
    });

    // Group deliveries by ad_id within this scope
    const byAd = new Map<string, DeliveryReport[]>();
    for (const d of scopeDeliveries) {
      allCaseDeliveries.push(d);
      const list = byAd.get(d.ad_id) || [];
      list.push(d);
      byAd.set(d.ad_id, list);
    }

    for (const [adId, delivs] of byAd.entries()) {
      const ad = store.adsById.get(adId);
      if (ad && ad.ad_source !== 'campaign') continue;

      const spend_usd = round2(delivs.reduce((acc, d) => acc + d.spend_usd, 0));
      let totalOutcomes = 0;
      let anyOutcomePending = false;
      let anyOutcomeMissing = false;
      const outcome_report_ids: string[] = [];
      let pending_outcome_note: string | null = null;

      let secNum = 0;
      let secDen = 0;
      let anySecPending = false;
      let anySecMissing = false;
      const sec_report_ids: string[] = [];
      let pending_sec_note: string | null = null;

      for (const d of delivs) {
        evidenceRefs.push({
          source_id: d.delivery_id,
          detail: `${adId} ran in ${scope.region} on ${d.delivery_date} ($${d.spend_usd} spent, ${d.impressions.toLocaleString()} impressions, ${d.clicks} clicks).`,
        });

        const allOutcomes = store.outcomesByDelivery.get(d.delivery_id) || [];
        const visibleOutcomes = allOutcomes.filter(
          (o) =>
            o.reported_on <= req.as_of &&
            (o.event === req.success_event || o.stage === 'outcome')
        );
        // Prefer exact event match
        const exactOutcome =
          visibleOutcomes.find((o) => o.event === req.success_event) ||
          visibleOutcomes[0];

        if (!exactOutcome) {
          const futureOutcome = allOutcomes.find(
            (o) => o.event === req.success_event || o.stage === 'outcome'
          );
          if (futureOutcome) {
            anyOutcomePending = true;
            pending_outcome_note = `Expected ${futureOutcome.settles_on || futureOutcome.reported_on}`;
          } else {
            anyOutcomeMissing = true;
          }
        } else {
          outcome_report_ids.push(exactOutcome.report_id);
          const settled = !exactOutcome.settles_on || exactOutcome.settles_on <= req.as_of;
          if (exactOutcome.count === null || !settled) {
            anyOutcomePending = true;
            pending_outcome_note = `Expected ${exactOutcome.settles_on || exactOutcome.reported_on}`;
          } else {
            totalOutcomes += exactOutcome.count;
          }
        }

        const allSec = store.secondaryByDelivery.get(d.delivery_id) || [];
        const visibleSec = allSec.filter(
          (s) => s.reported_on <= req.as_of && s.metric === req.secondary_metric
        );
        const secRow = visibleSec[0];
        if (!secRow) {
          const futureSec = allSec.find((s) => s.metric === req.secondary_metric);
          if (futureSec) {
            anySecPending = true;
            pending_sec_note = `Expected ${futureSec.settles_on || futureSec.reported_on}`;
          } else {
            anySecMissing = true;
          }
        } else {
          sec_report_ids.push(secRow.report_id);
          const settled = !secRow.settles_on || secRow.settles_on <= req.as_of;
          if (
            secRow.numerator === null ||
            secRow.denominator === null ||
            !settled
          ) {
            anySecPending = true;
            pending_sec_note = `Expected ${secRow.settles_on || secRow.reported_on}`;
          } else {
            secNum += secRow.numerator;
            secDen += secRow.denominator;
          }
        }
      }

      const outcome_status: MetricStatus = anyOutcomePending
        ? 'pending'
        : anyOutcomeMissing
          ? 'unavailable'
          : 'confirmed';
      const qualifying_outcomes = outcome_status === 'confirmed' ? totalOutcomes : null;

      let sec_status: MetricStatus = anySecPending
        ? 'pending'
        : anySecMissing || secDen === 0
          ? 'unavailable'
          : 'confirmed';
      let sec_value: number | null = null;
      let sec_meets_limit: boolean | null = null;

      if (sec_status === 'confirmed' && secDen > 0) {
        sec_value = round2((secNum / secDen) * 100);
        sec_meets_limit =
          req.secondary_operator === '<='
            ? sec_value <= req.secondary_limit_pct
            : sec_value >= req.secondary_limit_pct;
      }

      let primary_value: number | null = null;
      let primary_unit = 'USD';
      let primary_status: MetricStatus = outcome_status;

      if (req.objective === 'cost_per_outcome') {
        primary_unit = 'USD';
        if (qualifying_outcomes !== null) {
          if (qualifying_outcomes > 0) {
            primary_value = round2(spend_usd / qualifying_outcomes);
          } else {
            primary_value = null;
            primary_status = 'unavailable';
          }
        }
      } else if (req.objective === 'max_confirmed_outcomes') {
        primary_unit = 'count';
        if (qualifying_outcomes !== null) {
          primary_value = qualifying_outcomes;
        }
      } else if (req.objective === 'net_value') {
        primary_unit = 'USD';
        if (qualifying_outcomes !== null) {
          const unitVal =
            perAdValues.get(adId) ??
            (req.outcome_value_usd ?? 0) - (req.incentive_cost_usd ?? 0);
          primary_value = round2(qualifying_outcomes * unitVal - spend_usd);
        }
      }

      const ad_limit = getEffectiveAdLimit(scopeLimits, adId, req.as_of);
      if (ad_limit) {
        evidenceRefs.push({
          source_id: ad_limit.limit_id,
          detail: `${adId} in ${scope.scope_id} capped at $${ad_limit.max_spend_usd ?? 0}. ${ad_limit.reason}`,
        });
      }

      for (const rid of outcome_report_ids) {
        evidenceRefs.push({
          source_id: rid,
          detail: `${scope.region} qualifying outcome report for ${adId} (${qualifying_outcomes ?? 'pending'}).`,
        });
      }
      for (const sid of sec_report_ids) {
        evidenceRefs.push({
          source_id: sid,
          detail:
            sec_status === 'confirmed'
              ? `${req.secondary_metric} was ${secNum} of ${secDen} (${sec_value}%).`
              : `${req.secondary_metric} is pending (${pending_sec_note || 'awaiting settlement'}).`,
        });
      }

      let effective_cap_usd: number | null = scope.max_spend_usd;
      if (ad_limit && ad_limit.max_spend_usd !== null) {
        effective_cap_usd =
          effective_cap_usd === null
            ? ad_limit.max_spend_usd
            : Math.min(effective_cap_usd, ad_limit.max_spend_usd);
      }

      candidates.push({
        ad_id: adId,
        scope,
        deliveries: delivs,
        spend_usd,
        qualifying_outcomes,
        outcome_status,
        outcome_report_ids,
        pending_outcome_note,
        sec_numerator: sec_status === 'confirmed' ? secNum : null,
        sec_denominator: sec_status === 'confirmed' ? secDen : null,
        sec_value,
        sec_status,
        sec_meets_limit,
        sec_report_ids,
        pending_sec_note,
        primary_value,
        primary_unit,
        primary_status,
        ad_limit,
        effective_cap_usd,
      });
    }
  }

  // Sort candidates for decision_metrics_json & allocation
  const eligiblePassing = candidates.filter(
    (c) =>
      c.scope.eligible === 1 &&
      c.primary_status === 'confirmed' &&
      c.primary_value !== null &&
      c.sec_status === 'confirmed' &&
      c.sec_meets_limit === true &&
      (c.effective_cap_usd === null || c.effective_cap_usd > 0) &&
      (req.objective !== 'net_value' || c.primary_value > 0)
  );

  eligiblePassing.sort((a, b) => {
    if (req.objective === 'cost_per_outcome') {
      return (a.primary_value ?? Infinity) - (b.primary_value ?? Infinity);
    }
    const aPerDollar = a.spend_usd > 0 ? (a.primary_value ?? 0) / a.spend_usd : 0;
    const bPerDollar = b.spend_usd > 0 ? (b.primary_value ?? 0) / b.spend_usd : 0;
    if (Math.abs(bPerDollar - aPerDollar) > 1e-6) {
      return bPerDollar - aPerDollar;
    }
    return (b.primary_value ?? -Infinity) - (a.primary_value ?? -Infinity);
  });

  // Allocate one best winning ad per eligible scope (and track scope remaining room)
  const allocations: AllocationItem[] = [];
  let remainingBudget = round2(req.budget_usd);
  const scopeSpent = new Map<string, number>();

  for (const cand of eligiblePassing) {
    if (remainingBudget <= 0) break;
    const scopeId = cand.scope.scope_id;
    const alreadyInScope = scopeSpent.get(scopeId) || 0;
    const scopeMax = cand.scope.max_spend_usd;
    if (scopeMax !== null && alreadyInScope >= scopeMax) continue;

    // Usually 1 winning ad per scope unless an ad_limit leaves scope room
    const scopeRoom =
      scopeMax === null ? remainingBudget : round2(scopeMax - alreadyInScope);
    const adCap =
      cand.ad_limit && cand.ad_limit.max_spend_usd !== null
        ? cand.ad_limit.max_spend_usd
        : Infinity;

    const alloc = round2(Math.min(remainingBudget, scopeRoom, adCap));
    if (alloc <= 0) continue;

    allocations.push({
      ad_variant_id: cand.ad_id,
      scope: { scope_id: scopeId },
      allocation_usd: Number.isInteger(alloc) ? alloc : alloc,
    });
    remainingBudget = round2(remainingBudget - alloc);
    scopeSpent.set(scopeId, round2(alreadyInScope + alloc));
  }

  const unallocated_budget_usd = round2(Math.max(0, remainingBudget));

  const decision_metrics_json: DecisionMetricItem[] = candidates.map((c) => ({
    ad_variant_id: c.ad_id,
    scope: { scope_id: c.scope.scope_id },
    spend_usd: c.spend_usd,
    qualifying_outcomes: c.qualifying_outcomes,
    primary: {
      name: req.objective,
      value: c.primary_value,
      unit: c.primary_unit,
      status: c.primary_status,
    },
    secondary: {
      name: req.secondary_metric,
      value: c.sec_value,
      unit: 'percent',
      numerator: c.sec_numerator,
      denominator: c.sec_denominator,
      status: c.sec_status,
      operator: req.secondary_operator,
      limit: req.secondary_limit_pct,
      meets_limit: c.sec_meets_limit,
    },
  }));

  // Analyzed A/B comparisons visible by as_of
  const comparisons: ComparisonItem[] = [];
  const seenComparisons = new Set<string>();
  const caseDeliveryIds = new Set(allCaseDeliveries.map((d) => d.delivery_id));

  for (const d of allCaseDeliveries) {
    const abRows = (store.abTestsByDelivery.get(d.delivery_id) || []).filter(
      (r) => r.reported_on <= req.as_of
    );
    for (const row of abRows) {
      if (seenComparisons.has(row.comparison_id)) continue;
      seenComparisons.add(row.comparison_id);

      const allCompRows = (store.abTestsByComparison.get(row.comparison_id) || []).filter(
        (r) => r.reported_on <= req.as_of
      );
      const armIds = Array.from(new Set(allCompRows.map((r) => r.arm_id))).sort();
      const armSummaries: string[] = [];

      for (const armId of armIds) {
        const armDeliveries = allCompRows
          .filter((r) => r.arm_id === armId)
          .map((r) => store.deliveriesById.get(r.delivery_id))
          .filter((x): x is DeliveryReport => Boolean(x));

        let armSpend = 0;
        let armOutcomes = 0;
        let armOutSettled = true;
        let armSecNum = 0;
        let armSecDen = 0;
        let armSecSettled = true;

        for (const adl of armDeliveries) {
          armSpend += adl.spend_usd;
          const o = (store.outcomesByDelivery.get(adl.delivery_id) || []).find(
            (x) =>
              x.reported_on <= req.as_of &&
              (x.event === req.success_event || x.stage === 'outcome')
          );
          if (!o || o.count === null || (o.settles_on && o.settles_on > req.as_of)) {
            armOutSettled = false;
          } else {
            armOutcomes += o.count;
          }
          const s = (store.secondaryByDelivery.get(adl.delivery_id) || []).find(
            (x) => x.reported_on <= req.as_of && x.metric === req.secondary_metric
          );
          if (
            !s ||
            s.numerator === null ||
            s.denominator === null ||
            (s.settles_on && s.settles_on > req.as_of)
          ) {
            armSecSettled = false;
          } else {
            armSecNum += s.numerator;
            armSecDen += s.denominator;
          }
        }

        const cpo =
          armOutSettled && armOutcomes > 0 ? `$${round2(armSpend / armOutcomes)}` : 'pending';
        const secRate =
          armSecSettled && armSecDen > 0
            ? `${round2((armSecNum / armSecDen) * 100)}% (${armSecNum}/${armSecDen})`
            : 'pending';
        const secPass =
          armSecSettled && armSecDen > 0
            ? (req.secondary_operator === '<='
                ? (armSecNum / armSecDen) * 100 <= req.secondary_limit_pct
                : (armSecNum / armSecDen) * 100 >= req.secondary_limit_pct)
              ? 'meets limit'
              : 'misses limit'
            : 'pending';

        armSummaries.push(
          `${armId}: $${round2(armSpend)} spend, ${armOutSettled ? armOutcomes : 'pending'} outcomes (${cpo}), ${req.secondary_metric} ${secRate} (${secPass})`
        );
      }

      comparisons.push({
        status: 'analyzed',
        comparison_id: row.comparison_id,
        arms: armIds,
        varied: [row.changed_element],
        held_fixed: [row.held_fixed],
        finding: armSummaries.join('; '),
      });

      evidenceRefs.push({
        source_id: row.comparison_id,
        detail: `Completed A/B test (${armIds.join(' vs ')}) reported ${row.reported_on}: ${row.changed_element}`,
      });
    }
  }

  // Video segment inspection & creative recommendations
  const creative_recommendations_json: CreativeRecommendationItem[] = [];
  const wantsCreativeOrTest =
    /test|experiment|opening|video|copy|edit|timestamp|segment|creative|compare|propose|sketch/i.test(
      req.question
    );

  if (wantsCreativeOrTest) {
    let bestSegFound = false;
    for (const d of allCaseDeliveries) {
      if (!caseDeliveryIds.has(d.delivery_id)) continue;
      const segs = (store.videoSegmentsByDelivery.get(d.delivery_id) || [])
        .filter((s) => s.reported_on <= req.as_of)
        .sort((a, b) => a.segment_start_ms - b.segment_start_ms);
      if (segs.length >= 2) {
        const opening = segs[0];
        const openRate =
          opening.playbacks_at_start > 0
            ? (opening.cta_clicks / opening.playbacks_at_start) * 100
            : 0;
        let topLater = segs[1];
        let topRate =
          topLater.playbacks_at_start > 0
            ? (topLater.cta_clicks / topLater.playbacks_at_start) * 100
            : 0;
        for (const s of segs.slice(1)) {
          const r = s.playbacks_at_start > 0 ? (s.cta_clicks / s.playbacks_at_start) * 100 : 0;
          if (r > topRate) {
            topLater = s;
            topRate = r;
          }
        }
        if (topRate > openRate) {
          bestSegFound = true;
          const refRange = `${formatTimestampMs(topLater.segment_start_ms)}–${formatTimestampMs(topLater.segment_end_ms)}`;
          creative_recommendations_json.push({
            ad_variant_id: d.ad_id,
            element: 'video opening',
            reference: refRange,
            proposed_change: `Lead with the ${refRange} segment where CTA rate reached ${round2(topRate)}% (${topLater.cta_clicks}/${topLater.playbacks_at_start} starts) vs ${round2(openRate)}% in the current opening.`,
            reason: `Stronger mid-video CTA engagement in ${d.delivery_id} while holding copy, offer, and audience fixed.`,
            source_id: topLater.segment_report_id,
          });
          evidenceRefs.push({
            source_id: topLater.segment_report_id,
            detail: `Segment ${refRange} of ${d.ad_id} (${d.delivery_id}) logged ${topLater.cta_clicks} CTA clicks on ${topLater.playbacks_at_start} playbacks (${round2(topRate)}%).`,
          });

          const testCost = parseTestCostFromQuestion(req.question);
          const proposed: ComparisonItem = {
            status: 'proposed',
            comparison_id: null,
            arms: [`Current ${d.ad_id} opening`, `${d.ad_id} opening with ${refRange} segment`],
            varied: ['video opening scene'],
            held_fixed: ['copy', 'CTA', 'offer', 'audience', 'placement'],
            decision_rule: `Switch if the edited opening improves ${req.objective} and keeps ${req.secondary_metric} ${req.secondary_operator} ${req.secondary_limit_pct}% after both arms settle.`,
          };
          if (testCost !== null) {
            proposed.estimated_cost_usd = testCost;
            proposed.available_for_test_usd = unallocated_budget_usd;
            proposed.fits_budget = unallocated_budget_usd >= testCost;
          }
          comparisons.push(proposed);
          break;
        }
      }
    }

    // If question asks to propose/sketch a test on copy/creative without video segments
    if (
      !bestSegFound &&
      /propose|sketch|controlled test|future test|experiment/i.test(req.question) &&
      allocations.length > 0
    ) {
      const leadAd = allocations[0].ad_variant_id;
      const adObj = store.adsById.get(leadAd);
      creative_recommendations_json.push({
        ad_variant_id: leadAd,
        element: 'primary copy / hook',
        reference: adObj?.ad_copy.slice(0, 90) || leadAd,
        proposed_change: `Test a clarified value/verification hook on ${leadAd} while keeping creative asset and CTA constant.`,
        source_id: leadAd,
      });

      const testCost = parseTestCostFromQuestion(req.question);
      const proposed: ComparisonItem = {
        status: 'proposed',
        comparison_id: null,
        arms: [`A: Current ${leadAd}`, `B: ${leadAd} with revised copy hook`],
        varied: ['primary copy wording'],
        held_fixed: ['media asset', 'CTA', 'audience', 'placement', 'budget per arm'],
        decision_rule: `Switch to B if ${req.objective} improves and ${req.secondary_metric} remains ${req.secondary_operator} ${req.secondary_limit_pct}% after settlement.`,
      };
      if (testCost !== null) {
        proposed.estimated_cost_usd = testCost;
        proposed.available_for_test_usd = unallocated_budget_usd;
        proposed.fits_budget = unallocated_budget_usd >= testCost;
      }
      comparisons.push(proposed);
    }
  }

  // Build concise, grounded rationale
  const rationaleParts: string[] = [];
  if (allocations.length === 0) {
    if (req.budget_usd === 0) {
      rationaleParts.push('Budget is $0; no additional rollout spend allocated.');
    } else {
      rationaleParts.push(
        `No eligible ad-placement pair met both confirmed ${req.objective} evidence and the ${req.secondary_metric} ${req.secondary_operator} ${req.secondary_limit_pct}% limit by ${req.as_of}; leaving $${req.budget_usd} unallocated.`
      );
    }
  } else {
    const summaryAlloc = allocations
      .map((a) => {
        const sc = store.scopesById.get(a.scope.scope_id);
        return `${a.ad_variant_id} in ${sc?.region || a.scope.scope_id} ($${a.allocation_usd})`;
      })
      .join(', ');
    rationaleParts.push(`Fund ${summaryAlloc}.`);

    const failing = candidates.filter(
      (c) => c.scope.eligible === 1 && c.sec_status === 'confirmed' && c.sec_meets_limit === false
    );
    if (failing.length > 0) {
      const f = failing[0];
      rationaleParts.push(
        `${f.ad_id} in ${f.scope.region} failed ${req.secondary_metric} at ${f.sec_value}% (${req.secondary_operator} ${req.secondary_limit_pct}%).`
      );
    }
    const pending = candidates.filter(
      (c) => c.scope.eligible === 1 && (c.primary_status === 'pending' || c.sec_status === 'pending')
    );
    if (pending.length > 0) {
      const p = pending[0];
      rationaleParts.push(
        `${p.ad_id} in ${p.scope.region} remains pending as of ${req.as_of}.`
      );
    }
    if (unallocated_budget_usd > 0) {
      rationaleParts.push(`$${unallocated_budget_usd} remains unallocated due to scope/ad caps or pending evidence.`);
    }
  }

  // Deduplicate evidence refs by source_id
  const uniqueRefsMap = new Map<string, EvidenceRefItem>();
  for (const ref of evidenceRefs) {
    if (!uniqueRefsMap.has(ref.source_id)) {
      uniqueRefsMap.set(ref.source_id, ref);
    }
  }

  return {
    case_id: req.case_id,
    allocations_json: allocations,
    unallocated_budget_usd,
    decision_metrics_json,
    creative_recommendations_json,
    comparisons_json: comparisons,
    evidence_refs_json: Array.from(uniqueRefsMap.values()),
    rationale: rationaleParts.join(' '),
  };
}

import { useState } from 'react';
import { Check, AlertTriangle, X, FileText, ChevronDown, ChevronUp } from 'lucide-react';
import type { CaseDetailResponse } from '../types';
import { MediaPreview } from './MediaPreview';

interface CaseInspectorProps {
  detail: CaseDetailResponse | null;
  loading: boolean;
}

type InspectorTab = 'decision' | 'creatives' | 'evidence' | 'json';

function formatObjective(obj: string): string {
  if (obj === 'cost_per_outcome') return 'Cost per outcome';
  if (obj === 'max_confirmed_outcomes') return 'Max confirmed outcomes';
  if (obj === 'net_value') return 'Net value';
  return obj;
}

export function CaseInspector({ detail, loading }: CaseInspectorProps) {
  const [tab, setTab] = useState<InspectorTab>('decision');
  const [showBrief, setShowBrief] = useState(false);

  if (loading) {
    return (
      <div className="p-8 space-y-6 animate-pulse">
        <div className="h-6 w-48 bg-slate-200 rounded" />
        <div className="h-24 w-full bg-slate-200 rounded" />
        <div className="h-48 w-full bg-slate-200 rounded" />
      </div>
    );
  }

  if (!detail) {
    return (
      <div className="p-12 text-center text-slate-500">
        Select a marketing request from the queue to inspect allocations, evidence, creative assets, and evaluator checks.
      </div>
    );
  }

  const { request, brief, plan, evaluation, scopes, campaign_ads } = detail;
  const allocatedTotal = plan.allocations_json.reduce((s, a) => s + a.allocation_usd, 0);
  const scopeById = new Map(scopes.map((s) => [s.scope_id, s]));

  // Collect all deliveries with video segments
  const videoDeliveries = scopes.flatMap((sc) =>
    sc.deliveries
      .filter((d) => d.video_segments.length > 0 && d.delivery_date <= request.as_of)
      .map((d) => ({ scope: sc, delivery: d }))
  );

  return (
    <div className="p-6 lg:p-8 space-y-8 max-w-6xl">
      {/* Header & Request Summary */}
      <section className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1.5 max-w-3xl">
            <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span className="font-mono font-medium text-slate-700">{request.case_id}</span>
              <span aria-hidden="true">·</span>
              <span>{brief?.brand || request.campaign_id}</span>
              <span aria-hidden="true">·</span>
              <span className="font-mono">{request.campaign_id}</span>
              <span aria-hidden="true">·</span>
              <span>Cutoff {request.as_of}</span>
              <span aria-hidden="true">·</span>
              <span>Deadline {request.decision_deadline}</span>
            </div>
            <h2 className="text-xl font-semibold text-slate-900 leading-snug text-balance">
              {brief?.title || request.campaign_id}
            </h2>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <div className="text-right">
              <div className="text-xs text-slate-500">Evaluator Verdict</div>
              <div
                className={`inline-flex items-center gap-1.5 text-sm font-semibold ${
                  evaluation.verdict === 'PASS'
                    ? 'text-emerald-700'
                    : evaluation.verdict === 'WARN'
                      ? 'text-amber-700'
                      : 'text-red-700'
                }`}
              >
                {evaluation.verdict === 'PASS' ? (
                  <Check className="w-4 h-4" />
                ) : evaluation.verdict === 'WARN' ? (
                  <AlertTriangle className="w-4 h-4" />
                ) : (
                  <X className="w-4 h-4" />
                )}
                <span>
                  {evaluation.verdict} ({evaluation.score}%)
                </span>
              </div>
            </div>
          </div>
        </div>

        <p className="text-sm text-slate-700 leading-relaxed bg-white border border-slate-200 rounded-lg p-4">
          {request.question}
        </p>

        {/* Key KPI Strip */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 bg-white border border-slate-200 rounded-lg p-4">
          <div>
            <div className="text-xs text-slate-500">Request Budget</div>
            <div className="text-lg font-semibold font-mono tabular-nums text-slate-900 mt-0.5">
              ${request.budget_usd.toLocaleString()}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Allocated / Unallocated</div>
            <div className="text-lg font-semibold font-mono tabular-nums text-slate-900 mt-0.5">
              ${allocatedTotal.toLocaleString()}{' '}
              <span className="text-sm font-normal text-slate-500">
                / ${plan.unallocated_budget_usd.toLocaleString()} left
              </span>
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Primary Objective</div>
            <div className="text-sm font-semibold text-slate-900 mt-1">
              {formatObjective(request.objective)}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Secondary Guardrail</div>
            <div className="text-sm font-semibold font-mono tabular-nums text-slate-900 mt-1">
              {request.secondary_metric} {request.secondary_operator} {request.secondary_limit_pct}%
            </div>
          </div>
        </div>

        {brief && (
          <div>
            <button
              type="button"
              onClick={() => setShowBrief((v) => !v)}
              className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-600 hover:text-slate-900 transition-colors"
            >
              <FileText className="w-3.5 h-3.5" />
              <span>{showBrief ? 'Hide Campaign Brief' : 'Read Campaign Brief'}</span>
              {showBrief ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
            </button>
            {showBrief && (
              <div className="mt-3 p-4 bg-white border border-slate-200 rounded-lg text-sm text-slate-700 whitespace-pre-wrap leading-relaxed">
                {brief.markdown}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Section Tabs */}
      <div className="flex items-center gap-1 p-1 bg-slate-200/70 rounded-lg w-fit">
        {(
          [
            ['decision', 'Plan & Metrics'],
            ['creatives', `Creatives & Segments (${campaign_ads.length})`],
            ['evidence', `Evidence & Eval (${evaluation.checks.length})`],
            ['json', 'Output JSON'],
          ] as Array<[InspectorTab, string]>
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            onClick={() => setTab(id)}
            className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
              tab === id
                ? 'bg-white text-slate-900 shadow-xs'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'decision' && (
        <div className="space-y-8">
          {/* Recommended Allocations & Rationale */}
          <section className="space-y-3">
            <h3 className="text-base font-semibold text-slate-900">
              Recommended Allocation Plan
            </h3>
            <div className="bg-white border border-slate-200 rounded-lg overflow-hidden">
              {plan.allocations_json.length === 0 ? (
                <div className="p-4 text-sm text-slate-600">
                  No placements funded ($0 allocated · ${plan.unallocated_budget_usd} unallocated).
                </div>
              ) : (
                <table className="w-full text-sm">
                  <thead>
                    <tr className="border-b border-slate-200 bg-slate-50 text-left text-xs font-medium text-slate-500">
                      <th className="py-2.5 px-4">Ad Variant</th>
                      <th className="py-2.5 px-4">Scope</th>
                      <th className="py-2.5 px-4">Region · Platform · OS</th>
                      <th className="py-2.5 px-4 text-right">Scope Cap</th>
                      <th className="py-2.5 px-4 text-right">Allocation</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {plan.allocations_json.map((alloc) => {
                      const sc = scopeById.get(alloc.scope.scope_id);
                      return (
                        <tr key={`${alloc.ad_variant_id}-${alloc.scope.scope_id}`}>
                          <td className="py-2.5 px-4 font-mono font-medium text-slate-900">
                            {alloc.ad_variant_id}
                          </td>
                          <td className="py-2.5 px-4 font-mono text-slate-700">
                            {alloc.scope.scope_id}
                          </td>
                          <td className="py-2.5 px-4 text-slate-600">
                            {sc ? `${sc.region} · ${sc.platform} · ${sc.os}` : '—'}
                          </td>
                          <td className="py-2.5 px-4 text-right font-mono tabular-nums text-slate-500">
                            {sc?.max_spend_usd !== null && sc?.max_spend_usd !== undefined
                              ? `$${sc.max_spend_usd}`
                              : 'No cap'}
                          </td>
                          <td className="py-2.5 px-4 text-right font-mono tabular-nums font-semibold text-slate-900">
                            ${alloc.allocation_usd.toLocaleString()}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
              <div className="p-4 border-t border-slate-200 bg-slate-50/70 text-sm text-slate-700 leading-relaxed">
                <span className="font-medium text-slate-900">Rationale: </span>
                {plan.rationale}
              </div>
            </div>
          </section>

          {/* Reference Comparison (Sample Cases) */}
          {evaluation.reference_comparison?.has_reference && (
            <section className="space-y-3">
              <div className="flex items-center justify-between">
                <h3 className="text-base font-semibold text-slate-900">
                  Worked Sample Reference Check
                </h3>
                <span
                  className={`text-xs font-semibold ${
                    evaluation.reference_comparison.allocation_exact_match
                      ? 'text-emerald-700'
                      : 'text-amber-700'
                  }`}
                >
                  {evaluation.reference_comparison.allocation_exact_match
                    ? 'Exact Allocation Match'
                    : `Unallocated delta: $${evaluation.reference_comparison.unallocated_diff_usd}`}
                </span>
              </div>
              <div className="bg-white border border-slate-200 rounded-lg p-4 text-sm text-slate-700 space-y-2">
                <div>
                  <span className="font-medium text-slate-900">Reference Allocations: </span>
                  <span className="font-mono text-xs">
                    {JSON.stringify(evaluation.reference_comparison.reference_allocations)}
                  </span>{' '}
                  · Unallocated: ${evaluation.reference_comparison.reference_unallocated_usd}
                </div>
                <div>
                  <span className="font-medium text-slate-900">Reference Rationale: </span>
                  {evaluation.reference_comparison.reference_rationale}
                </div>
              </div>
            </section>
          )}

          {/* Decision Metrics Table */}
          <section className="space-y-3">
            <h3 className="text-base font-semibold text-slate-900">
              Decision Metrics by Placement ({plan.decision_metrics_json.length})
            </h3>
            <div className="bg-white border border-slate-200 rounded-lg overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-slate-200 bg-slate-50 text-left text-xs font-medium text-slate-500">
                    <th className="py-2.5 px-3">Ad</th>
                    <th className="py-2.5 px-3">Scope · Market</th>
                    <th className="py-2.5 px-3 text-right">Spend</th>
                    <th className="py-2.5 px-3 text-right">Outcomes</th>
                    <th className="py-2.5 px-3 text-right">Primary Metric</th>
                    <th className="py-2.5 px-3 text-right">Secondary Rate</th>
                    <th className="py-2.5 px-3">Limit Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {plan.decision_metrics_json.map((m) => {
                    const sc = scopeById.get(m.scope.scope_id);
                    const eligible = sc?.eligible === 1;
                    return (
                      <tr
                        key={`${m.ad_variant_id}-${m.scope.scope_id}`}
                        className="hover:bg-slate-50/70"
                      >
                        <td className="py-2.5 px-3 font-mono font-medium text-slate-900">
                          {m.ad_variant_id}
                        </td>
                        <td className="py-2.5 px-3 text-slate-700">
                          <span className="font-mono text-xs">{m.scope.scope_id}</span>
                          {sc && (
                            <span className="text-slate-500">
                              {' '}
                              · {sc.region} ({eligible ? 'Eligible' : 'Ineligible'})
                            </span>
                          )}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono tabular-nums text-slate-700">
                          ${m.spend_usd}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono tabular-nums text-slate-700">
                          {m.qualifying_outcomes ?? 'pending'}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono tabular-nums font-medium text-slate-900">
                          {m.primary.value !== null
                            ? m.primary.unit === 'USD'
                              ? `$${m.primary.value}`
                              : m.primary.value
                            : m.primary.status}
                        </td>
                        <td className="py-2.5 px-3 text-right font-mono tabular-nums text-slate-700">
                          {m.secondary.value !== null
                            ? `${m.secondary.value}% (${m.secondary.numerator}/${m.secondary.denominator})`
                            : m.secondary.status}
                        </td>
                        <td className="py-2.5 px-3 text-xs font-medium">
                          {m.secondary.meets_limit === true ? (
                            <span className="text-emerald-700">Pass ({m.secondary.operator} {m.secondary.limit}%)</span>
                          ) : m.secondary.meets_limit === false ? (
                            <span className="text-red-700">Fail ({m.secondary.operator} {m.secondary.limit}%)</span>
                          ) : (
                            <span className="text-amber-700">Pending settlement</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          {/* A/B Comparisons & Creative Recommendations */}
          {(plan.comparisons_json.length > 0 || plan.creative_recommendations_json.length > 0) && (
            <section className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              {plan.comparisons_json.length > 0 && (
                <div className="space-y-3">
                  <h3 className="text-base font-semibold text-slate-900">
                    A/B Comparisons ({plan.comparisons_json.length})
                  </h3>
                  <div className="space-y-3">
                    {plan.comparisons_json.map((c, idx) => (
                      <div
                        key={idx}
                        className="bg-white border border-slate-200 rounded-lg p-4 space-y-2 text-sm"
                      >
                        <div className="flex items-center justify-between text-xs text-slate-500">
                          <span className="font-mono font-medium text-slate-900">
                            {c.comparison_id || 'Proposed Test'} · {c.status}
                          </span>
                          <span>Arms: {c.arms.join(' vs ')}</span>
                        </div>
                        <div className="text-slate-700">
                          <span className="font-medium text-slate-900">Varied: </span>
                          {c.varied.join(', ')}
                        </div>
                        <div className="text-slate-600 text-xs">
                          <span className="font-medium text-slate-700">Held fixed: </span>
                          {c.held_fixed.join(', ')}
                        </div>
                        {c.finding && (
                          <p className="text-slate-800 pt-1 border-t border-slate-100">
                            {c.finding}
                          </p>
                        )}
                        {c.decision_rule && (
                          <p className="text-slate-800 pt-1 border-t border-slate-100">
                            <span className="font-medium">Decision rule: </span>
                            {c.decision_rule}
                          </p>
                        )}
                        {c.estimated_cost_usd !== undefined && (
                          <div className="text-xs font-mono text-slate-700 pt-1">
                            Est. Cost: ${c.estimated_cost_usd} · Available: ${c.available_for_test_usd} ·{' '}
                            <span className={c.fits_budget ? 'text-emerald-700 font-semibold' : 'text-red-700 font-semibold'}>
                              {c.fits_budget ? 'Fits budget' : 'Over remaining budget'}
                            </span>
                          </div>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {plan.creative_recommendations_json.length > 0 && (
                <div className="space-y-3">
                  <h3 className="text-base font-semibold text-slate-900">
                    Creative Recommendations ({plan.creative_recommendations_json.length})
                  </h3>
                  <div className="space-y-3">
                    {plan.creative_recommendations_json.map((cr, idx) => (
                      <div
                        key={idx}
                        className="bg-white border border-slate-200 rounded-lg p-4 space-y-2 text-sm"
                      >
                        <div className="text-xs text-slate-500">
                          <span className="font-mono font-medium text-slate-900">
                            {cr.ad_variant_id || 'New Concept'}
                          </span>
                          <span aria-hidden="true"> · </span>
                          <span>{cr.element}</span>
                          {cr.reference && (
                            <>
                              <span aria-hidden="true"> · </span>
                              <span className="font-mono text-slate-700">{cr.reference}</span>
                            </>
                          )}
                        </div>
                        <p className="text-slate-900 font-medium">{cr.proposed_change}</p>
                        {cr.reason && <p className="text-slate-600 text-xs">{cr.reason}</p>}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </section>
          )}
        </div>
      )}

      {tab === 'creatives' && (
        <div className="space-y-8">
          {videoDeliveries.length > 0 && (
            <section className="space-y-3">
              <h3 className="text-base font-semibold text-slate-900">
                Video Segment Engagement Telemetry
              </h3>
              <div className="space-y-4">
                {videoDeliveries.map(({ scope, delivery }) => (
                  <div
                    key={delivery.delivery_id}
                    className="bg-white border border-slate-200 rounded-lg overflow-hidden"
                  >
                    <div className="px-4 py-2.5 bg-slate-50 border-b border-slate-200 text-xs text-slate-600 flex items-center justify-between">
                      <span>
                        <span className="font-mono font-semibold text-slate-900">
                          {delivery.ad_id}
                        </span>{' '}
                        · {delivery.delivery_id} · {scope.region} ({delivery.delivery_date})
                      </span>
                      <span className="font-mono">{delivery.video_starts ?? 0} total starts</span>
                    </div>
                    <table className="w-full text-sm">
                      <thead>
                        <tr className="border-b border-slate-100 text-left text-xs text-slate-500">
                          <th className="py-2 px-4">Segment Window</th>
                          <th className="py-2 px-4 text-right">Playbacks Start</th>
                          <th className="py-2 px-4 text-right">Playbacks End</th>
                          <th className="py-2 px-4 text-right">CTA Clicks</th>
                          <th className="py-2 px-4 text-right">CTA / 100 Starts</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {delivery.video_segments
                          .slice()
                          .sort((a, b) => a.segment_start_ms - b.segment_start_ms)
                          .map((seg) => {
                            const rate =
                              seg.playbacks_at_start > 0
                                ? ((seg.cta_clicks / seg.playbacks_at_start) * 100).toFixed(2)
                                : '0.00';
                            return (
                              <tr key={seg.segment_report_id}>
                                <td className="py-2 px-4 font-mono text-slate-900">
                                  {(seg.segment_start_ms / 1000).toFixed(1)}s –{' '}
                                  {(seg.segment_end_ms / 1000).toFixed(1)}s
                                </td>
                                <td className="py-2 px-4 text-right font-mono tabular-nums">
                                  {seg.playbacks_at_start}
                                </td>
                                <td className="py-2 px-4 text-right font-mono tabular-nums">
                                  {seg.playbacks_at_end}
                                </td>
                                <td className="py-2 px-4 text-right font-mono tabular-nums font-medium">
                                  {seg.cta_clicks}
                                </td>
                                <td className="py-2 px-4 text-right font-mono tabular-nums font-semibold text-slate-900">
                                  {rate}%
                                </td>
                              </tr>
                            );
                          })}
                      </tbody>
                    </table>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="space-y-3">
            <h3 className="text-base font-semibold text-slate-900">
              Campaign & Peer Ad Creatives ({campaign_ads.length})
            </h3>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
              {campaign_ads.map((ad) => (
                <div
                  key={ad.ad_id}
                  className="bg-white border border-slate-200 rounded-lg p-4 space-y-3 flex flex-col justify-between"
                >
                  <div className="space-y-3">
                    <div className="flex items-center justify-between text-xs text-slate-500">
                      <span className="font-mono font-semibold text-slate-900">{ad.ad_id}</span>
                      <span>
                        {ad.ad_source === 'campaign' ? 'Client Ad' : `Peer Benchmark (${ad.brand})`}
                        {ad.cta ? ` · CTA: ${ad.cta}` : ''}
                      </span>
                    </div>
                    <MediaPreview mediaPath={ad.media_path} alt={`${ad.brand} ${ad.ad_id}`} />
                    <p className="text-sm text-slate-700 leading-relaxed">{ad.ad_copy}</p>
                  </div>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}

      {tab === 'evidence' && (
        <div className="space-y-8">
          <section className="space-y-3">
            <h3 className="text-base font-semibold text-slate-900">
              Whole-Agent Evaluator Checks
            </h3>
            <div className="bg-white border border-slate-200 rounded-lg divide-y divide-slate-100">
              {evaluation.checks.map((chk, idx) => (
                <div key={idx} className="p-4 flex items-start justify-between gap-4">
                  <div className="space-y-1">
                    <div className="text-xs text-slate-500 capitalize">
                      {chk.dimension} · {chk.name}
                    </div>
                    <div className="text-sm text-slate-800">{chk.detail}</div>
                  </div>
                  <span
                    className={`text-xs font-semibold shrink-0 ${
                      chk.passed ? 'text-emerald-700' : 'text-red-700'
                    }`}
                  >
                    {chk.passed ? 'PASS' : 'FAIL'}
                  </span>
                </div>
              ))}
            </div>
          </section>

          <section className="space-y-3">
            <h3 className="text-base font-semibold text-slate-900">
              Cited Evidence Records ({plan.evidence_refs_json.length})
            </h3>
            <div className="bg-white border border-slate-200 rounded-lg divide-y divide-slate-100">
              {plan.evidence_refs_json.map((ref) => (
                <div key={ref.source_id} className="px-4 py-3 flex items-start gap-4 text-sm">
                  <span className="font-mono text-xs font-medium text-slate-900 w-36 shrink-0 pt-0.5">
                    {ref.source_id}
                  </span>
                  <span className="text-slate-700">{ref.detail}</span>
                </div>
              ))}
            </div>
          </section>
        </div>
      )}

      {tab === 'json' && (
        <section className="space-y-3">
          <h3 className="text-base font-semibold text-slate-900">
            Structured Output Record (`output.csv` row)
          </h3>
          <pre className="bg-slate-900 text-slate-100 rounded-lg p-4 text-xs font-mono overflow-x-auto leading-relaxed">
            {JSON.stringify(plan, null, 2)}
          </pre>
        </section>
      )}
    </div>
  );
}

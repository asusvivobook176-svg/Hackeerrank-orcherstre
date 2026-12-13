import fs from 'node:fs';
import path from 'node:path';
import type { DatasetStore } from './data.js';
import { analyzeCase } from './engine.js';
import { evaluateCase } from './evaluator.js';
import type { AgentPlan, CaseEvaluation, DatasetKind, MarketingRequest } from './types.js';

function csvEscape(val: string): string {
  if (val.includes(',') || val.includes('"') || val.includes('\n') || val.includes('\r')) {
    return `"${val.replace(/"/g, '""')}"`;
  }
  return val;
}

export function planToCsvRow(plan: AgentPlan): string {
  const fields = [
    plan.case_id,
    JSON.stringify(plan.allocations_json),
    String(plan.unallocated_budget_usd),
    JSON.stringify(plan.decision_metrics_json),
    JSON.stringify(plan.creative_recommendations_json),
    JSON.stringify(plan.comparisons_json),
    JSON.stringify(plan.evidence_refs_json),
    plan.rationale,
  ];
  return fields.map(csvEscape).join(',');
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

export function runBatchEvaluation(
  dataset: DatasetKind,
  store: DatasetStore,
  writeArtifacts = true
): BatchSummary {
  const t0 = Date.now();
  const requests: MarketingRequest[] =
    dataset === 'sample' ? store.sampleRequests : store.scoredRequests;

  const plans: AgentPlan[] = [];
  const evals: CaseEvaluation[] = [];

  let passed = 0;
  let warned = 0;
  let failed = 0;
  let totalBudget = 0;
  let totalAllocated = 0;
  let totalUnallocated = 0;
  let sampleExactMatches = 0;

  const summaryRows: BatchSummary['evaluations'] = [];

  for (const req of requests) {
    const plan = analyzeCase(req, store);
    const ev = evaluateCase(req, plan, store);
    plans.push(plan);
    evals.push(ev);

    if (ev.verdict === 'PASS') passed++;
    else if (ev.verdict === 'WARN') warned++;
    else failed++;

    const allocated = plan.allocations_json.reduce((s, a) => s + a.allocation_usd, 0);
    totalBudget += req.budget_usd;
    totalAllocated += allocated;
    totalUnallocated += plan.unallocated_budget_usd;

    if (ev.reference_comparison?.allocation_exact_match) {
      sampleExactMatches++;
    }

    summaryRows.push({
      case_id: req.case_id,
      campaign_id: req.campaign_id,
      objective: req.objective,
      budget_usd: req.budget_usd,
      allocated_usd: Math.round(allocated * 100) / 100,
      unallocated_budget_usd: plan.unallocated_budget_usd,
      verdict: ev.verdict,
      score: ev.score,
      reference_match: ev.reference_comparison
        ? ev.reference_comparison.allocation_exact_match
        : null,
      summary: ev.checks.map((c) => `${c.name}: ${c.passed ? 'OK' : 'FAIL'}`).join(' | '),
    });
  }

  const duration_ms = Date.now() - t0;
  const generated_at = new Date().toISOString();

  if (writeArtifacts && dataset === 'scored') {
    const header =
      'case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale';
    const csvLines = [header, ...plans.map(planToCsvRow)];
    fs.writeFileSync(path.resolve(process.cwd(), 'output.csv'), csvLines.join('\n') + '\n', 'utf-8');

    const evalDir = path.resolve(process.cwd(), 'code/evaluation');
    fs.mkdirSync(evalDir, { recursive: true });

    const evalMdLines = [
      '# Whole-Agent Evaluation Report',
      '',
      `- **Generated At**: ${generated_at}`,
      `- **Scored Requests**: ${requests.length}`,
      `- **Pass**: ${passed} · **Warn**: ${warned} · **Fail**: ${failed}`,
      `- **Total Budget**: $${Math.round(totalBudget * 100) / 100} · **Allocated**: $${Math.round(totalAllocated * 100) / 100} · **Unallocated**: $${Math.round(totalUnallocated * 100) / 100}`,
      '',
      '| Case ID | Campaign | Objective | Budget | Allocated | Unallocated | Verdict | Score | Checks |',
      '| --- | --- | --- | ---: | ---: | ---: | --- | ---: | --- |',
      ...summaryRows.map(
        (r) =>
          `| ${r.case_id} | ${r.campaign_id} | ${r.objective} | $${r.budget_usd} | $${r.allocated_usd} | $${r.unallocated_budget_usd} | ${r.verdict} | ${r.score}% | ${r.summary} |`
      ),
      '',
    ];
    fs.writeFileSync(path.join(evalDir, 'evaluation.md'), evalMdLines.join('\n'), 'utf-8');

    const usageMd = [
      '# Token Usage and Cost Report',
      '',
      `- **Run Timestamp**: ${generated_at}`,
      `- **Requests Processed**: ${requests.length}`,
      `- **Execution Mode**: Deterministic SQLite + Rule Engine (Node.js 22 \`node:sqlite\`)`,
      `- **Model Providers Used**: None (0 external LLM API calls; 100% deterministic local SQLite synthesis)`,
      `- **Model Calls**: 0`,
      `- **Input Tokens**: 0 (0.00 per request)`,
      `- **Output Tokens**: 0 (0.00 per request)`,
      `- **Total Tokens**: 0 (0.00 per request)`,
      `- **Estimated Total Cost**: $0.00 USD ($0.0000 per request)`,
      `- **Runtime Latency**: ${duration_ms} ms total (${(duration_ms / Math.max(1, requests.length)).toFixed(2)} ms/request)`,
      '',
    ].join('\n');
    fs.writeFileSync(path.join(evalDir, 'usage_report.md'), usageMd, 'utf-8');
  }

  return {
    dataset,
    total_cases: requests.length,
    passed,
    warned,
    failed,
    total_budget_usd: Math.round(totalBudget * 100) / 100,
    total_allocated_usd: Math.round(totalAllocated * 100) / 100,
    total_unallocated_usd: Math.round(totalUnallocated * 100) / 100,
    sample_exact_matches: dataset === 'sample' ? sampleExactMatches : undefined,
    duration_ms,
    generated_at,
    output_csv_written: writeArtifacts && dataset === 'scored',
    evaluations: summaryRows,
  };
}

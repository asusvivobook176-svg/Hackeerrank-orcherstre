import { useEffect, useState } from 'react';
import { Download, Play } from 'lucide-react';
import type { BatchSummary, DatasetKind } from '../types';

interface EvaluatorViewProps {
  onSelectCase: (caseId: string, dataset: DatasetKind) => void;
  onRefreshOverview: () => void;
}

export function EvaluatorView({ onSelectCase, onRefreshOverview }: EvaluatorViewProps) {
  const [dataset, setDataset] = useState<DatasetKind>('sample');
  const [summary, setSummary] = useState<BatchSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [search, setSearch] = useState('');
  const [verdictFilter, setVerdictFilter] = useState<'ALL' | 'PASS' | 'WARN' | 'FAIL'>('ALL');
  const [reports, setReports] = useState<{ evaluation_md: string; usage_report_md: string } | null>(
    null
  );

  async function runBatch(kind: DatasetKind, writeArtifacts: boolean) {
    setLoading(true);
    try {
      const res = await fetch('/api/run-batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dataset: kind, write_artifacts: writeArtifacts }),
      });
      const data = (await res.json()) as BatchSummary;
      setSummary(data);
      if (writeArtifacts) {
        onRefreshOverview();
        const repRes = await fetch('/api/evaluation/reports');
        setReports(await repRes.json());
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    runBatch(dataset, false);
    fetch('/api/evaluation/reports')
      .then((r) => r.json())
      .then((d) => setReports(d))
      .catch(() => {});
  }, [dataset]);

  const rows = (summary?.evaluations || []).filter((r) => {
    if (verdictFilter !== 'ALL' && r.verdict !== verdictFilter) return false;
    const q = search.trim().toLowerCase();
    if (!q) return true;
    return (
      r.case_id.toLowerCase().includes(q) ||
      r.campaign_id.toLowerCase().includes(q) ||
      r.objective.toLowerCase().includes(q)
    );
  });

  return (
    <div className="p-6 lg:p-8 max-w-7xl mx-auto space-y-8">
      {/* Control Header */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <h1 className="text-2xl font-semibold text-slate-900">
            Whole-Agent Evaluator & Output Export
          </h1>
          <p className="text-sm text-slate-600">
            Verify evidence cutoff compliance, metric calculations, budget reconciliation, and export scored submission artifacts.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-1 p-1 bg-slate-200/70 rounded-lg">
            <button
              type="button"
              onClick={() => setDataset('sample')}
              className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                dataset === 'sample'
                  ? 'bg-white text-slate-900 shadow-xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Sample (37)
            </button>
            <button
              type="button"
              onClick={() => setDataset('scored')}
              className={`px-3 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                dataset === 'scored'
                  ? 'bg-white text-slate-900 shadow-xs'
                  : 'text-slate-600 hover:text-slate-900'
              }`}
            >
              Scored (500)
            </button>
          </div>
          <button
            type="button"
            disabled={loading}
            onClick={() => runBatch('scored', true)}
            className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium bg-slate-900 text-white rounded-lg hover:bg-slate-800 disabled:opacity-50 transition-colors whitespace-nowrap shrink-0"
          >
            <Play className="w-3.5 h-3.5" />
            <span>{loading ? 'Running...' : 'Run & Save Artifacts'}</span>
          </button>
          <a
            href="/api/export/output.csv"
            download="output.csv"
            className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium bg-white border border-slate-200 text-slate-800 rounded-lg hover:bg-slate-50 transition-colors whitespace-nowrap shrink-0"
          >
            <Download className="w-3.5 h-3.5" />
            <span>Download output.csv</span>
          </a>
        </div>
      </div>

      {/* Summary Strip */}
      {summary && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-4 bg-white border border-slate-200 rounded-lg p-5">
          <div>
            <div className="text-xs text-slate-500">Requests Evaluated</div>
            <div className="text-xl font-semibold font-mono tabular-nums text-slate-900 mt-0.5">
              {summary.total_cases}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Verdict Breakdown</div>
            <div className="text-sm font-semibold font-mono tabular-nums mt-1.5">
              <span className="text-emerald-700">{summary.passed} PASS</span>
              <span className="text-slate-400"> · </span>
              <span className="text-amber-700">{summary.warned} WARN</span>
              <span className="text-slate-400"> · </span>
              <span className="text-red-700">{summary.failed} FAIL</span>
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Total Budget</div>
            <div className="text-xl font-semibold font-mono tabular-nums text-slate-900 mt-0.5">
              ${summary.total_budget_usd.toLocaleString()}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Total Allocated</div>
            <div className="text-xl font-semibold font-mono tabular-nums text-slate-900 mt-0.5">
              ${summary.total_allocated_usd.toLocaleString()}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">
              {dataset === 'sample' ? 'Worked Sample Parity' : 'Execution Latency'}
            </div>
            <div className="text-xl font-semibold font-mono tabular-nums text-slate-900 mt-0.5">
              {dataset === 'sample'
                ? `${summary.sample_exact_matches ?? 0}/${summary.total_cases}`
                : `${summary.duration_ms} ms`}
            </div>
          </div>
        </div>
      )}

      {/* Filter Bar + Table */}
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Filter by case_id, campaign_id, or objective..."
            className="w-full sm:w-80 px-3 py-2 text-sm bg-white border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-slate-900/10"
          />
          <div className="flex items-center gap-1 p-1 bg-slate-200/70 rounded-lg">
            {(['ALL', 'PASS', 'WARN', 'FAIL'] as const).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => setVerdictFilter(v)}
                className={`px-3 py-1 text-xs font-medium rounded-md transition-colors ${
                  verdictFilter === v
                    ? 'bg-white text-slate-900 shadow-xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {v}
              </button>
            ))}
          </div>
        </div>

        <div className="bg-white border border-slate-200 rounded-lg overflow-x-auto max-h-[520px] overflow-y-auto">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-slate-50 border-b border-slate-200">
              <tr className="text-left text-xs font-medium text-slate-500">
                <th className="py-2.5 px-4">Case</th>
                <th className="py-2.5 px-4">Campaign</th>
                <th className="py-2.5 px-4">Objective</th>
                <th className="py-2.5 px-4 text-right">Budget</th>
                <th className="py-2.5 px-4 text-right">Allocated</th>
                <th className="py-2.5 px-4 text-right">Unallocated</th>
                {dataset === 'sample' && <th className="py-2.5 px-4">Sample Parity</th>}
                <th className="py-2.5 px-4">Verdict</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.slice(0, 200).map((r) => (
                <tr
                  key={r.case_id}
                  onClick={() => onSelectCase(r.case_id, dataset)}
                  className="hover:bg-slate-50 cursor-pointer"
                >
                  <td className="py-2.5 px-4 font-mono font-medium text-slate-900">
                    {r.case_id}
                  </td>
                  <td className="py-2.5 px-4 font-mono text-slate-600">{r.campaign_id}</td>
                  <td className="py-2.5 px-4 text-slate-700">{r.objective}</td>
                  <td className="py-2.5 px-4 text-right font-mono tabular-nums">
                    ${r.budget_usd}
                  </td>
                  <td className="py-2.5 px-4 text-right font-mono tabular-nums font-medium">
                    ${r.allocated_usd}
                  </td>
                  <td className="py-2.5 px-4 text-right font-mono tabular-nums text-slate-500">
                    ${r.unallocated_budget_usd}
                  </td>
                  {dataset === 'sample' && (
                    <td className="py-2.5 px-4 text-xs font-medium">
                      {r.reference_match ? (
                        <span className="text-emerald-700">Exact Match</span>
                      ) : (
                        <span className="text-amber-700">Differs</span>
                      )}
                    </td>
                  )}
                  <td className="py-2.5 px-4 text-xs font-semibold">
                    <span
                      className={
                        r.verdict === 'PASS'
                          ? 'text-emerald-700'
                          : r.verdict === 'WARN'
                            ? 'text-amber-700'
                            : 'text-red-700'
                      }
                    >
                      {r.verdict} ({r.score}%)
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length > 200 && (
            <div className="px-4 py-2.5 bg-slate-50 border-t border-slate-200 text-xs text-slate-500">
              Showing first 200 of {rows.length} matching cases. Use search to narrow results.
            </div>
          )}
        </div>
      </div>

      {/* Token & Usage Report */}
      {reports && reports.usage_report_md && (
        <section className="space-y-3">
          <h3 className="text-base font-semibold text-slate-900">
            Generated Usage & Cost Report (`code/evaluation/usage_report.md`)
          </h3>
          <pre className="bg-white border border-slate-200 rounded-lg p-4 text-xs font-mono text-slate-700 overflow-x-auto whitespace-pre-wrap">
            {reports.usage_report_md}
          </pre>
        </section>
      )}
    </div>
  );
}

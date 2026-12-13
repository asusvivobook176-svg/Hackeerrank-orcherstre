import { useCallback, useEffect, useState } from 'react';
import { Download, Search } from 'lucide-react';
import { CampaignsView } from './components/CampaignsView';
import { CaseInspector } from './components/CaseInspector';
import { EvaluatorView } from './components/EvaluatorView';
import type {
  CampaignItem,
  CaseDetailResponse,
  CaseListItem,
  DatasetKind,
  OverviewData,
} from './types';

type NavView = 'workbench' | 'campaigns' | 'evaluator';

export default function App() {
  const [nav, setNav] = useState<NavView>('workbench');
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [dataset, setDataset] = useState<DatasetKind>('sample');
  const [cases, setCases] = useState<CaseListItem[]>([]);
  const [selectedCaseId, setSelectedCaseId] = useState<string>('case_01');
  const [caseDetail, setCaseDetail] = useState<CaseDetailResponse | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [campaigns, setCampaigns] = useState<CampaignItem[]>([]);

  const [search, setSearch] = useState('');
  const [campaignFilter, setCampaignFilter] = useState('');
  const [objectiveFilter, setObjectiveFilter] = useState('');
  const [exportStatus, setExportStatus] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    const res = await fetch('/api/overview');
    if (res.ok) setOverview(await res.json());
  }, []);

  useEffect(() => {
    loadOverview();
    fetch('/api/campaigns')
      .then((r) => r.json())
      .then((d) => setCampaigns(d.campaigns || []))
      .catch(() => {});
  }, [loadOverview]);

  useEffect(() => {
    const params = new URLSearchParams({ dataset });
    if (campaignFilter) params.set('campaign_id', campaignFilter);
    if (objectiveFilter) params.set('objective', objectiveFilter);
    if (search.trim()) params.set('search', search.trim());

    fetch(`/api/cases?${params.toString()}`)
      .then((r) => r.json())
      .then((d) => {
        const list = (d.cases || []) as CaseListItem[];
        setCases(list);
        if (list.length > 0 && !list.some((c) => c.case_id === selectedCaseId)) {
          setSelectedCaseId(list[0].case_id);
        }
      })
      .catch(() => {});
  }, [dataset, campaignFilter, objectiveFilter, search]);

  useEffect(() => {
    if (!selectedCaseId) return;
    setDetailLoading(true);
    fetch(`/api/cases/${encodeURIComponent(selectedCaseId)}?dataset=${dataset}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setCaseDetail(d))
      .finally(() => setDetailLoading(false));
  }, [selectedCaseId, dataset]);

  async function handleGenerateOutputCsv() {
    setExportStatus('Generating...');
    try {
      const res = await fetch('/api/run-batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ dataset: 'scored', write_artifacts: true }),
      });
      if (res.ok) {
        const summary = await res.json();
        setExportStatus(`Saved ${summary.total_cases} rows`);
        await loadOverview();
        setTimeout(() => setExportStatus(null), 4000);
      } else {
        setExportStatus('Error');
      }
    } catch {
      setExportStatus('Error');
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-slate-50 text-slate-900">
      {/* Top Bar Contract: 3 zones (Wordmark | 3 Nav Links | 1 Primary Action) */}
      <header className="sticky top-0 z-20 bg-white border-b border-slate-200 px-6 py-3.5 flex items-center justify-between gap-8">
        <a
          href="#workbench"
          onClick={(e) => {
            e.preventDefault();
            setNav('workbench');
          }}
          className="text-base font-bold tracking-tight text-slate-900 whitespace-nowrap shrink-0"
        >
          Campaign Allocation Workbench
        </a>

        <nav className="flex items-center gap-6 text-sm font-medium">
          <button
            type="button"
            onClick={() => setNav('workbench')}
            className={`whitespace-nowrap shrink-0 transition-colors ${
              nav === 'workbench'
                ? 'text-slate-900 underline underline-offset-8 decoration-2'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Workbench
          </button>
          <button
            type="button"
            onClick={() => setNav('campaigns')}
            className={`whitespace-nowrap shrink-0 transition-colors ${
              nav === 'campaigns'
                ? 'text-slate-900 underline underline-offset-8 decoration-2'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Campaigns
          </button>
          <button
            type="button"
            onClick={() => setNav('evaluator')}
            className={`whitespace-nowrap shrink-0 transition-colors ${
              nav === 'evaluator'
                ? 'text-slate-900 underline underline-offset-8 decoration-2'
                : 'text-slate-600 hover:text-slate-900'
            }`}
          >
            Evaluator
          </button>
        </nav>

        <div className="flex items-center gap-3 shrink-0">
          {exportStatus && (
            <span className="text-xs font-medium text-emerald-700 whitespace-nowrap shrink-0">
              {exportStatus}
            </span>
          )}
          <button
            type="button"
            onClick={handleGenerateOutputCsv}
            className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-white bg-slate-900 rounded-lg hover:bg-slate-800 transition-colors whitespace-nowrap shrink-0"
          >
            <Download className="w-3.5 h-3.5" />
            <span>Generate output.csv</span>
          </button>
        </div>
      </header>

      {/* Main Content */}
      {nav === 'workbench' && (
        <div className="flex-1 flex flex-col lg:flex-row">
          {/* Left Queue */}
          <aside className="w-full lg:w-88 border-b lg:border-b-0 lg:border-r border-slate-200 bg-white flex flex-col shrink-0">
            <div className="p-4 border-b border-slate-200 space-y-3">
              {overview && (
                <div className="text-xs text-slate-500">
                  <span>{overview.campaigns_count} campaigns</span>
                  <span aria-hidden="true"> · </span>
                  <span>
                    Sample {overview.sample_summary.exact_matches}/{overview.sample_count} exact
                  </span>
                  <span aria-hidden="true"> · </span>
                  <span>
                    Scored {overview.scored_summary.passed}/{overview.scored_count} pass
                  </span>
                </div>
              )}

              <div className="flex items-center gap-1 p-1 bg-slate-100 rounded-lg">
                <button
                  type="button"
                  onClick={() => setDataset('sample')}
                  className={`flex-1 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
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
                  className={`flex-1 py-1.5 text-xs font-medium rounded-md transition-colors whitespace-nowrap shrink-0 ${
                    dataset === 'scored'
                      ? 'bg-white text-slate-900 shadow-xs'
                      : 'text-slate-600 hover:text-slate-900'
                  }`}
                >
                  Scored (500)
                </button>
              </div>

              <div className="relative">
                <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
                <input
                  type="text"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Search case, brand, or metric..."
                  className="w-full pl-9 pr-3 py-2 text-sm bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-slate-900/10"
                />
              </div>

              <div className="grid grid-cols-2 gap-2">
                <select
                  value={campaignFilter}
                  onChange={(e) => setCampaignFilter(e.target.value)}
                  aria-label="Filter by campaign"
                  className="px-2.5 py-1.5 text-xs bg-slate-50 border border-slate-200 rounded-lg text-slate-700"
                >
                  <option value="">All Campaigns</option>
                  {campaigns.map((c) => (
                    <option key={c.campaign_id} value={c.campaign_id}>
                      {c.brand} ({c.campaign_id})
                    </option>
                  ))}
                </select>
                <select
                  value={objectiveFilter}
                  onChange={(e) => setObjectiveFilter(e.target.value)}
                  aria-label="Filter by objective"
                  className="px-2.5 py-1.5 text-xs bg-slate-50 border border-slate-200 rounded-lg text-slate-700"
                >
                  <option value="">All Objectives</option>
                  <option value="cost_per_outcome">cost_per_outcome</option>
                  <option value="max_confirmed_outcomes">max_confirmed_outcomes</option>
                  <option value="net_value">net_value</option>
                </select>
              </div>
            </div>

            <div className="divide-y divide-slate-100 overflow-y-auto max-h-[380px] lg:max-h-[calc(100vh-270px)]">
              {cases.length === 0 ? (
                <div className="p-6 text-center text-xs text-slate-500">
                  No requests match your current filters.
                </div>
              ) : (
                cases.map((c) => {
                  const active = c.case_id === selectedCaseId;
                  return (
                    <button
                      key={c.case_id}
                      type="button"
                      onClick={() => setSelectedCaseId(c.case_id)}
                      className={`w-full text-left px-4 py-3 transition-colors ${
                        active ? 'bg-slate-100' : 'hover:bg-slate-50'
                      }`}
                    >
                      <div className="flex items-center justify-between text-xs text-slate-500">
                        <span className="font-mono font-semibold text-slate-800">
                          {c.case_id} · {c.brand}
                        </span>
                        <span className="font-mono tabular-nums font-medium text-slate-700">
                          ${c.budget_usd}
                        </span>
                      </div>
                      <div className="text-xs text-slate-500 mt-0.5">
                        {c.objective} · cutoff {c.as_of}
                      </div>
                      <p className="text-xs text-slate-700 line-clamp-2 mt-1 leading-relaxed">
                        {c.question_preview}
                      </p>
                    </button>
                  );
                })
              )}
            </div>
          </aside>

          {/* Right Detail Pane */}
          <main className="flex-1 overflow-y-auto">
            <CaseInspector detail={caseDetail} loading={detailLoading} />
          </main>
        </div>
      )}

      {nav === 'campaigns' && (
        <CampaignsView
          campaigns={campaigns}
          onInspectCampaignCases={(campaignId) => {
            setCampaignFilter(campaignId);
            setDataset('scored');
            setNav('workbench');
          }}
        />
      )}

      {nav === 'evaluator' && (
        <EvaluatorView
          onRefreshOverview={loadOverview}
          onSelectCase={(caseId, ds) => {
            setDataset(ds);
            setSelectedCaseId(caseId);
            setNav('workbench');
          }}
        />
      )}
    </div>
  );
}

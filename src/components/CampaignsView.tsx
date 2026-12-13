import { useState } from 'react';
import { Search } from 'lucide-react';
import type { CampaignItem } from '../types';
import { MediaPreview } from './MediaPreview';

interface CampaignsViewProps {
  campaigns: CampaignItem[];
  onInspectCampaignCases: (campaignId: string) => void;
}

export function CampaignsView({ campaigns, onInspectCampaignCases }: CampaignsViewProps) {
  const [search, setSearch] = useState('');
  const [selectedId, setSelectedId] = useState<string>(campaigns[0]?.campaign_id || '');

  const filtered = campaigns.filter((c) => {
    const q = search.trim().toLowerCase();
    if (!q) return true;
    return (
      c.campaign_id.toLowerCase().includes(q) ||
      c.brand.toLowerCase().includes(q) ||
      c.title.toLowerCase().includes(q)
    );
  });

  const active =
    campaigns.find((c) => c.campaign_id === selectedId) || filtered[0] || null;

  return (
    <div className="flex flex-col lg:flex-row min-h-[calc(100vh-65px)]">
      {/* Left Sidebar: 30 Campaigns */}
      <aside className="w-full lg:w-80 border-b lg:border-b-0 lg:border-r border-slate-200 bg-white flex flex-col shrink-0">
        <div className="p-4 border-b border-slate-200 space-y-3">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-slate-900">
              Client Campaigns ({filtered.length})
            </h2>
          </div>
          <div className="relative">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-2.5" />
            <input
              type="text"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Filter brand or campaign ID..."
              className="w-full pl-9 pr-3 py-2 text-sm bg-slate-50 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-slate-900/10"
            />
          </div>
        </div>
        <div className="divide-y divide-slate-100 overflow-y-auto max-h-[420px] lg:max-h-[calc(100vh-180px)]">
          {filtered.map((c) => {
            const isSelected = active?.campaign_id === c.campaign_id;
            return (
              <button
                key={c.campaign_id}
                type="button"
                onClick={() => setSelectedId(c.campaign_id)}
                className={`w-full text-left px-4 py-3 transition-colors ${
                  isSelected ? 'bg-slate-100' : 'hover:bg-slate-50'
                }`}
              >
                <div className="flex items-center justify-between text-xs text-slate-500">
                  <span className="font-mono font-medium text-slate-700">{c.campaign_id}</span>
                  <span className="font-mono tabular-nums">{c.scored_cases_count} cases</span>
                </div>
                <div className="text-sm font-medium text-slate-900 mt-0.5 truncate">
                  {c.brand}
                </div>
                <div className="text-xs text-slate-500 truncate mt-0.5">
                  {c.campaign_ads_count} client ads · {c.peer_ads_count} peer ads
                </div>
              </button>
            );
          })}
        </div>
      </aside>

      {/* Right Pane: Campaign Brief & Ad Catalog */}
      <main className="flex-1 p-6 lg:p-8 overflow-y-auto">
        {!active ? (
          <div className="text-sm text-slate-500">No campaign matched your filter.</div>
        ) : (
          <div className="max-w-5xl space-y-8">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="space-y-1">
                <div className="text-xs text-slate-500">
                  <span className="font-mono font-medium text-slate-700">{active.campaign_id}</span>
                  <span aria-hidden="true"> · </span>
                  <span>{active.scored_cases_count} scored requests</span>
                  <span aria-hidden="true"> · </span>
                  <span>{active.sample_cases_count} sample requests</span>
                </div>
                <h1 className="text-2xl font-semibold text-slate-900 text-balance">
                  {active.title}
                </h1>
              </div>
              <button
                type="button"
                onClick={() => onInspectCampaignCases(active.campaign_id)}
                className="px-4 py-2 text-xs font-medium bg-slate-900 text-white rounded-lg hover:bg-slate-800 transition-colors whitespace-nowrap shrink-0"
              >
                Inspect {active.brand} Cases
              </button>
            </div>

            <section className="space-y-2">
              <h3 className="text-base font-semibold text-slate-900">Campaign Brief</h3>
              <div className="bg-white border border-slate-200 rounded-lg p-5 text-sm text-slate-700 whitespace-pre-wrap leading-relaxed">
                {active.markdown}
              </div>
            </section>

            <section className="space-y-3">
              <h3 className="text-base font-semibold text-slate-900">
                Ad Variants & Peer Benchmarks ({active.ads.length})
              </h3>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                {active.ads.map((ad) => (
                  <div
                    key={ad.ad_id}
                    className="bg-white border border-slate-200 rounded-lg p-4 space-y-3"
                  >
                    <div className="flex items-center justify-between text-xs text-slate-500">
                      <span className="font-mono font-semibold text-slate-900">{ad.ad_id}</span>
                      <span>
                        {ad.ad_source === 'campaign'
                          ? 'Client Variant'
                          : `Peer Benchmark · ${ad.brand}`}
                        {ad.cta ? ` · CTA: ${ad.cta}` : ''}
                      </span>
                    </div>
                    <MediaPreview mediaPath={ad.media_path} alt={`${ad.brand} ${ad.ad_id}`} />
                    <p className="text-sm text-slate-700 leading-relaxed">{ad.ad_copy}</p>
                  </div>
                ))}
              </div>
            </section>
          </div>
        )}
      </main>
    </div>
  );
}

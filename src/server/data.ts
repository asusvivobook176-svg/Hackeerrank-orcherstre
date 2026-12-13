import fs from 'node:fs';
import path from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import type {
  AbTestRow,
  AdLimit,
  AdRecord,
  AgentPlan,
  CampaignBrief,
  CaseScope,
  DeliveryReport,
  MarketingRequest,
  ObjectiveType,
  OutcomeReport,
  SecondaryReport,
  VideoSegmentMetric,
} from './types.js';

const DATASET_DIR = path.resolve(process.cwd(), 'dataset');

export function parseCsv(content: string): Record<string, string>[] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;

  for (let i = 0; i < content.length; i++) {
    const ch = content[i];
    if (inQuotes) {
      if (ch === '"') {
        if (content[i + 1] === '"') {
          field += '"';
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
    } else {
      if (ch === '"') {
        inQuotes = true;
      } else if (ch === ',') {
        row.push(field);
        field = '';
      } else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && content[i + 1] === '\n') i++;
        row.push(field);
        field = '';
        if (row.length > 1 || row[0] !== '') {
          rows.push(row);
        }
        row = [];
      } else {
        field += ch;
      }
    }
  }
  if (field.length > 0 || row.length > 0) {
    row.push(field);
    rows.push(row);
  }
  if (rows.length === 0) return [];
  const headers = rows[0];
  return rows.slice(1).map((r) => {
    const obj: Record<string, string> = {};
    for (let i = 0; i < headers.length; i++) {
      obj[headers[i]] = r[i] ?? '';
    }
    return obj;
  });
}

function toRequest(r: Record<string, string>): MarketingRequest {
  return {
    case_id: r.case_id,
    campaign_id: r.campaign_id,
    question: r.question,
    as_of: r.as_of,
    decision_deadline: r.decision_deadline,
    budget_usd: Number(r.budget_usd || 0),
    objective: (r.objective || 'cost_per_outcome') as ObjectiveType,
    success_event: r.success_event,
    outcome_value_usd: r.outcome_value_usd ? Number(r.outcome_value_usd) : null,
    incentive_cost_usd: r.incentive_cost_usd ? Number(r.incentive_cost_usd) : null,
    secondary_metric: r.secondary_metric,
    secondary_operator: (r.secondary_operator === '>=' ? '>=' : '<='),
    secondary_limit_pct: Number(r.secondary_limit_pct || 0),
  };
}

function safeJsonParse<T>(raw: string, fallback: T): T {
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export interface DatasetStore {
  scoredRequests: MarketingRequest[];
  sampleRequests: MarketingRequest[];
  sampleOutputsByCase: Map<string, AgentPlan>;
  briefsByCampaign: Map<string, CampaignBrief>;
  adsById: Map<string, AdRecord>;
  adsByCampaign: Map<string, AdRecord[]>;
  scopesByCase: Map<string, CaseScope[]>;
  scopesById: Map<string, CaseScope>;
  adLimitsByScope: Map<string, AdLimit[]>;
  deliveriesByScope: Map<string, DeliveryReport[]>;
  deliveriesById: Map<string, DeliveryReport>;
  outcomesByDelivery: Map<string, OutcomeReport[]>;
  secondaryByDelivery: Map<string, SecondaryReport[]>;
  abTestsByDelivery: Map<string, AbTestRow[]>;
  abTestsByComparison: Map<string, AbTestRow[]>;
  videoSegmentsByDelivery: Map<string, VideoSegmentMetric[]>;
}

let cachedStore: DatasetStore | null = null;

function readTable<T>(sqliteName: string, tableName: string): T[] {
  const dbPath = path.join(DATASET_DIR, sqliteName);
  const db = new DatabaseSync(dbPath, { readOnly: true });
  try {
    const stmt = db.prepare(`SELECT * FROM ${tableName}`);
    return stmt.all() as unknown as T[];
  } finally {
    db.close();
  }
}

export function getDatasetStore(): DatasetStore {
  if (cachedStore) return cachedStore;

  const scoredCsv = fs.readFileSync(path.join(DATASET_DIR, 'marketing_requests.csv'), 'utf-8');
  const sampleCsv = fs.readFileSync(path.join(DATASET_DIR, 'sample_marketing_requests.csv'), 'utf-8');
  const sampleOutCsv = fs.readFileSync(path.join(DATASET_DIR, 'sample_output.csv'), 'utf-8');

  const scoredRequests = parseCsv(scoredCsv).map(toRequest);
  const sampleRequests = parseCsv(sampleCsv).map(toRequest);

  const sampleOutputsByCase = new Map<string, AgentPlan>();
  for (const r of parseCsv(sampleOutCsv)) {
    sampleOutputsByCase.set(r.case_id, {
      case_id: r.case_id,
      allocations_json: safeJsonParse(r.allocations_json, []),
      unallocated_budget_usd: Number(r.unallocated_budget_usd || 0),
      decision_metrics_json: safeJsonParse(r.decision_metrics_json, []),
      creative_recommendations_json: safeJsonParse(r.creative_recommendations_json, []),
      comparisons_json: safeJsonParse(r.comparisons_json, []),
      evidence_refs_json: safeJsonParse(r.evidence_refs_json, []),
      rationale: r.rationale || '',
    });
  }

  const briefsDir = path.join(DATASET_DIR, 'campaign_briefs');
  const briefsByCampaign = new Map<string, CampaignBrief>();
  for (const file of fs.readdirSync(briefsDir).sort()) {
    if (!file.endsWith('.md')) continue;
    const markdown = fs.readFileSync(path.join(briefsDir, file), 'utf-8');
    const idMatch = markdown.match(/campaign_\d+/);
    const campaign_id = idMatch ? idMatch[0] : file.replace('.md', '');
    const firstLine = (markdown.split('\n')[0] || '').replace(/^#\s*/, '').trim();
    const brand = firstLine.split('·')[0]?.trim() || file.replace('.md', '');
    briefsByCampaign.set(campaign_id, {
      campaign_id,
      brand,
      title: firstLine || brand,
      slug: file.replace('.md', ''),
      markdown,
    });
  }

  const ads = readTable<AdRecord>('ads.sqlite', 'ads');
  const adsById = new Map<string, AdRecord>();
  const adsByCampaign = new Map<string, AdRecord[]>();
  for (const ad of ads) {
    adsById.set(ad.ad_id, ad);
    const list = adsByCampaign.get(ad.campaign_id) || [];
    list.push(ad);
    adsByCampaign.set(ad.campaign_id, list);
  }

  const scopes = readTable<CaseScope>('case_scopes.sqlite', 'case_scopes');
  const scopesByCase = new Map<string, CaseScope[]>();
  const scopesById = new Map<string, CaseScope>();
  for (const sc of scopes) {
    scopesById.set(sc.scope_id, sc);
    const list = scopesByCase.get(sc.case_id) || [];
    list.push(sc);
    scopesByCase.set(sc.case_id, list);
  }

  const limits = readTable<AdLimit>('ad_limits.sqlite', 'ad_limits');
  const adLimitsByScope = new Map<string, AdLimit[]>();
  for (const lim of limits) {
    const list = adLimitsByScope.get(lim.scope_id) || [];
    list.push(lim);
    adLimitsByScope.set(lim.scope_id, list);
  }

  const deliveries = readTable<DeliveryReport>('delivery_report.sqlite', 'delivery_report');
  const deliveriesByScope = new Map<string, DeliveryReport[]>();
  const deliveriesById = new Map<string, DeliveryReport>();
  for (const d of deliveries) {
    deliveriesById.set(d.delivery_id, d);
    const list = deliveriesByScope.get(d.scope_id) || [];
    list.push(d);
    deliveriesByScope.set(d.scope_id, list);
  }

  const outcomes = readTable<OutcomeReport>('outcome_reports.sqlite', 'outcome_reports');
  const outcomesByDelivery = new Map<string, OutcomeReport[]>();
  for (const o of outcomes) {
    const list = outcomesByDelivery.get(o.delivery_id) || [];
    list.push(o);
    outcomesByDelivery.set(o.delivery_id, list);
  }

  const secondaries = readTable<SecondaryReport>('secondary_reports.sqlite', 'secondary_reports');
  const secondaryByDelivery = new Map<string, SecondaryReport[]>();
  for (const s of secondaries) {
    const list = secondaryByDelivery.get(s.delivery_id) || [];
    list.push(s);
    secondaryByDelivery.set(s.delivery_id, list);
  }

  const abTests = readTable<AbTestRow>('ab_tests.sqlite', 'ab_tests');
  const abTestsByDelivery = new Map<string, AbTestRow[]>();
  const abTestsByComparison = new Map<string, AbTestRow[]>();
  for (const row of abTests) {
    const dList = abTestsByDelivery.get(row.delivery_id) || [];
    dList.push(row);
    abTestsByDelivery.set(row.delivery_id, dList);
    const cList = abTestsByComparison.get(row.comparison_id) || [];
    cList.push(row);
    abTestsByComparison.set(row.comparison_id, cList);
  }

  const segments = readTable<VideoSegmentMetric>('video_segment_metrics.sqlite', 'video_segment_metrics');
  const videoSegmentsByDelivery = new Map<string, VideoSegmentMetric[]>();
  for (const seg of segments) {
    const list = videoSegmentsByDelivery.get(seg.delivery_id) || [];
    list.push(seg);
    videoSegmentsByDelivery.set(seg.delivery_id, list);
  }

  cachedStore = {
    scoredRequests,
    sampleRequests,
    sampleOutputsByCase,
    briefsByCampaign,
    adsById,
    adsByCampaign,
    scopesByCase,
    scopesById,
    adLimitsByScope,
    deliveriesByScope,
    deliveriesById,
    outcomesByDelivery,
    secondaryByDelivery,
    abTestsByDelivery,
    abTestsByComparison,
    videoSegmentsByDelivery,
  };
  return cachedStore;
}

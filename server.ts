import express from 'express';
import fs from 'node:fs';
import path from 'node:path';
import { createServer as createViteServer } from 'vite';
import { runBatchEvaluation } from './src/server/batch.js';
import { getDatasetStore } from './src/server/data.js';
import { analyzeCase } from './src/server/engine.js';
import { evaluateCase } from './src/server/evaluator.js';
import type { DatasetKind } from './src/server/types.js';

const PORT = Number(process.env.PORT || 3000);
const HOST = '0.0.0.0';

async function startServer() {
  const app = express();
  app.use(express.json());

  const store = getDatasetStore();

  // Serve creative media assets directly from /dataset/media
  app.use(
    '/dataset/media',
    express.static(path.resolve(process.cwd(), 'dataset/media'), {
      maxAge: '1h',
    })
  );

  // Overview stats
  app.get('/api/overview', (_req, res) => {
    const sampleBatch = runBatchEvaluation('sample', store, false);
    const scoredBatch = runBatchEvaluation('scored', store, false);

    res.json({
      campaigns_count: store.briefsByCampaign.size,
      ads_count: store.adsById.size,
      sample_count: store.sampleRequests.length,
      scored_count: store.scoredRequests.length,
      deliveries_count: store.deliveriesById.size,
      sample_summary: {
        passed: sampleBatch.passed,
        warned: sampleBatch.warned,
        failed: sampleBatch.failed,
        exact_matches: sampleBatch.sample_exact_matches ?? 0,
      },
      scored_summary: {
        passed: scoredBatch.passed,
        warned: scoredBatch.warned,
        failed: scoredBatch.failed,
        total_budget_usd: scoredBatch.total_budget_usd,
        total_allocated_usd: scoredBatch.total_allocated_usd,
        total_unallocated_usd: scoredBatch.total_unallocated_usd,
      },
      output_csv_exists: fs.existsSync(path.resolve(process.cwd(), 'output.csv')),
    });
  });

  // Campaigns list & detail
  app.get('/api/campaigns', (_req, res) => {
    const campaigns = Array.from(store.briefsByCampaign.values())
      .sort((a, b) => a.campaign_id.localeCompare(b.campaign_id))
      .map((brief) => {
        const ads = store.adsByCampaign.get(brief.campaign_id) || [];
        const scoredCount = store.scoredRequests.filter(
          (r) => r.campaign_id === brief.campaign_id
        ).length;
        const sampleCount = store.sampleRequests.filter(
          (r) => r.campaign_id === brief.campaign_id
        ).length;
        return {
          ...brief,
          campaign_ads_count: ads.filter((a) => a.ad_source === 'campaign').length,
          peer_ads_count: ads.filter((a) => a.ad_source !== 'campaign').length,
          scored_cases_count: scoredCount,
          sample_cases_count: sampleCount,
          ads,
        };
      });
    res.json({ campaigns });
  });

  // Cases list
  app.get('/api/cases', (req, res) => {
    const dataset = (req.query.dataset === 'scored' ? 'scored' : 'sample') as DatasetKind;
    const campaignId = String(req.query.campaign_id || '');
    const objective = String(req.query.objective || '');
    const search = String(req.query.search || '').trim().toLowerCase();

    const source = dataset === 'scored' ? store.scoredRequests : store.sampleRequests;
    const filtered = source.filter((r) => {
      if (campaignId && r.campaign_id !== campaignId) return false;
      if (objective && r.objective !== objective) return false;
      if (search) {
        const brief = store.briefsByCampaign.get(r.campaign_id);
        const hay = `${r.case_id} ${r.campaign_id} ${brief?.brand || ''} ${r.question} ${r.secondary_metric}`.toLowerCase();
        if (!hay.includes(search)) return false;
      }
      return true;
    });

    const items = filtered.map((r) => {
      const brief = store.briefsByCampaign.get(r.campaign_id);
      return {
        case_id: r.case_id,
        campaign_id: r.campaign_id,
        brand: brief?.brand || r.campaign_id,
        as_of: r.as_of,
        decision_deadline: r.decision_deadline,
        budget_usd: r.budget_usd,
        objective: r.objective,
        secondary_metric: r.secondary_metric,
        secondary_operator: r.secondary_operator,
        secondary_limit_pct: r.secondary_limit_pct,
        question_preview: r.question.slice(0, 140),
      };
    });

    res.json({ dataset, total: items.length, cases: items });
  });

  // Single case deep inspection
  app.get('/api/cases/:caseId', (req, res) => {
    const { caseId } = req.params;
    const preferred = req.query.dataset === 'scored' ? 'scored' : 'sample';
    const request =
      (preferred === 'scored'
        ? store.scoredRequests.find((r) => r.case_id === caseId)
        : store.sampleRequests.find((r) => r.case_id === caseId)) ||
      store.sampleRequests.find((r) => r.case_id === caseId) ||
      store.scoredRequests.find((r) => r.case_id === caseId);

    if (!request) {
      return res.status(404).json({ error: `Case ${caseId} not found` });
    }

    const plan = analyzeCase(request, store);
    const evaluation = evaluateCase(request, plan, store);
    const brief = store.briefsByCampaign.get(request.campaign_id) || null;
    const scopes = store.scopesByCase.get(request.case_id) || [];

    const scopeDetails = scopes.map((sc) => {
      const deliveries = store.deliveriesByScope.get(sc.scope_id) || [];
      const limits = store.adLimitsByScope.get(sc.scope_id) || [];
      const enrichedDeliveries = deliveries.map((d) => ({
        ...d,
        ad: store.adsById.get(d.ad_id) || null,
        outcomes: store.outcomesByDelivery.get(d.delivery_id) || [],
        secondary_reports: store.secondaryByDelivery.get(d.delivery_id) || [],
        video_segments: store.videoSegmentsByDelivery.get(d.delivery_id) || [],
        ab_tests: store.abTestsByDelivery.get(d.delivery_id) || [],
      }));
      return {
        ...sc,
        limits,
        deliveries: enrichedDeliveries,
      };
    });

    const campaignAds = store.adsByCampaign.get(request.campaign_id) || [];

    res.json({
      request,
      brief,
      plan,
      evaluation,
      scopes: scopeDetails,
      campaign_ads: campaignAds,
      reference_plan: store.sampleOutputsByCase.get(request.case_id) || null,
    });
  });

  // Run batch evaluation and optionally write output.csv + evaluation reports
  app.post('/api/run-batch', (req, res) => {
    const dataset = (req.body?.dataset === 'sample' ? 'sample' : 'scored') as DatasetKind;
    const writeArtifacts = req.body?.write_artifacts !== false;
    const summary = runBatchEvaluation(dataset, store, writeArtifacts);
    res.json(summary);
  });

  // Download output.csv
  app.get('/api/export/output.csv', (_req, res) => {
    const outPath = path.resolve(process.cwd(), 'output.csv');
    if (!fs.existsSync(outPath)) {
      runBatchEvaluation('scored', store, true);
    }
    res.setHeader('Content-Type', 'text/csv; charset=utf-8');
    res.setHeader('Content-Disposition', 'attachment; filename="output.csv"');
    res.sendFile(outPath);
  });

  // Read evaluation & usage markdown reports
  app.get('/api/evaluation/reports', (_req, res) => {
    const evalPath = path.resolve(process.cwd(), 'code/evaluation/evaluation.md');
    const usagePath = path.resolve(process.cwd(), 'code/evaluation/usage_report.md');
    if (!fs.existsSync(evalPath) || !fs.existsSync(usagePath)) {
      runBatchEvaluation('scored', store, true);
    }
    res.json({
      evaluation_md: fs.existsSync(evalPath) ? fs.readFileSync(evalPath, 'utf-8') : '',
      usage_report_md: fs.existsSync(usagePath) ? fs.readFileSync(usagePath, 'utf-8') : '',
    });
  });

  // Mount Vite middleware in dev, or serve built dist in prod
  if (process.env.NODE_ENV === 'production') {
    const distDir = path.resolve(process.cwd(), 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  } else {
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  }

  app.listen(PORT, HOST, () => {
    console.log(`Campaign Allocation Workbench listening on http://${HOST}:${PORT}`);
  });
}

startServer().catch((err) => {
  console.error('Failed to start server:', err);
  process.exit(1);
});

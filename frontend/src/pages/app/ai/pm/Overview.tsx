/**
 * AI Project Manager dashboard (§50): the latest saved analyses at a glance — projects needing attention, next
 * actions, blockers, priority proposals, risks, owner decisions, active analyses, recent plans and reports — plus
 * the estimated AI spending. Read-only: it never starts an analysis.
 */
import { useState } from 'react';
import { Link, useSearchParams } from 'react-router';
import { StatTile } from '../../../../components/Platform';
import { ErrorState, Loading } from '../../../../components/States';
import { errorMessage } from '../../../../services/apiClient';
import type { AiPmApi } from '../../../../services/aiPmApi';
import {
  PM_FEATURES,
  type AiRun,
  type Finding,
  type PortfolioOutput,
  type PrioritizationOutput,
  type RisksOutput,
  type StatusOutput,
} from '../../../../types/aiPm';
import { formatDateTime, labelize } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import {
  AiGateNotice,
  Evidence,
  NotConfigured,
  PlainText,
  ProjectSelect,
  RunMeta,
  SeverityText,
  useAiGate,
  usePmApi,
  useProjects,
} from './pmKit';

const SEVERITY_RANK: Record<string, number> = { info: 0, low: 1, medium: 2, high: 3, critical: 4 };
const PERIODS: Record<string, number> = { '1': 1, '7': 7, '30': 30 };

interface Dashboard {
  status: AiRun<StatusOutput> | null;
  portfolio: AiRun<PortfolioOutput> | null;
  prioritization: AiRun<PrioritizationOutput> | null;
  risks: AiRun<RisksOutput> | null;
  plans: AiRun[];
  reports: AiRun[];
  active: AiRun[];
}

async function latest<O>(pm: AiPmApi, feature: string, projectId: string, signal: AbortSignal) {
  const list = await pm.listRuns(
    { feature, status: 'succeeded', limit: 1, ...(projectId ? { project_id: projectId } : {}) },
    signal,
  );
  const first = list.data.items[0];
  return first ? ((await pm.getRun(first.run_id, signal)) as AiRun<O>) : null;
}

async function loadDashboard(pm: AiPmApi, projectId: string, signal: AbortSignal): Promise<Dashboard> {
  const scope = projectId ? { project_id: projectId } : {};
  const [status, portfolio, prioritization, risks, plans, reports, recent] = await Promise.all([
    latest<StatusOutput>(pm, PM_FEATURES.status, projectId, signal),
    latest<PortfolioOutput>(pm, PM_FEATURES.portfolio, '', signal),
    latest<PrioritizationOutput>(pm, PM_FEATURES.prioritization, projectId, signal),
    latest<RisksOutput>(pm, PM_FEATURES.risks, projectId, signal),
    pm.listRuns({ feature: PM_FEATURES.plan, limit: 5, ...scope }, signal),
    pm.listRuns({ feature: PM_FEATURES.report, limit: 10, ...scope }, signal),
    pm.listRuns({ limit: 50, ...scope }, signal),
  ]);
  const active = recent.data.items.filter(
    (r) => r.feature.startsWith('pm.') && (r.status === 'queued' || r.status === 'running'),
  );
  return {
    status,
    portfolio,
    prioritization,
    risks,
    plans: plans.data.items,
    reports: reports.data.items,
    active,
  };
}

function within(run: AiRun | null, days: number | undefined): boolean {
  if (!run) return false;
  if (!days) return true;
  return Date.parse(run.created_at) >= Date.now() - days * 86_400_000;
}

function Card({ title, to, children }: { title: string; to?: string; children: React.ReactNode }) {
  return (
    <section className="card flex flex-col gap-2" aria-label={title}>
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="m-0 text-base">{title}</h2>
        {to && (
          <Link to={to} className="text-[0.85rem]">
            Open
          </Link>
        )}
      </div>
      {children}
    </section>
  );
}

function Source({ run }: { run: AiRun | null }) {
  if (!run) return null;
  return (
    <div className="text-[0.75rem] text-muted">
      <RunMeta run={run} />
    </div>
  );
}

function None({ children }: { children: string }) {
  return <p className="m-0 text-muted">{children}</p>;
}

function Findings({ items }: { items: Finding[] }) {
  if (!items.length) return <None>None reported.</None>;
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0">
      {items.map((f, i) => (
        <li key={i} data-testid="dashboard-finding">
          <strong className="wrap-anywhere">{f.title}</strong> <SeverityText value={f.severity} />
          <PlainText className="text-[0.85rem]">{f.detail}</PlainText>
        </li>
      ))}
    </ul>
  );
}

function RunLinks({ runs, path }: { runs: AiRun[]; path: string }) {
  if (!runs.length) return <None>None yet.</None>;
  return (
    <ul className="m-0 flex list-none flex-col gap-1 p-0">
      {runs.map((r) => (
        <li key={r.run_id} className="flex flex-wrap items-center gap-2">
          <Link
            to={`${path}?run=${encodeURIComponent(r.run_id)}${r.project_id ? `&project=${r.project_id}` : ''}`}
          >
            {labelize(String(r.input?.report_type ?? r.feature.replace('pm.', '')))}
          </Link>
          <RunMeta run={r} />
        </li>
      ))}
    </ul>
  );
}

export default function Overview() {
  const pm = usePmApi();
  const gate = useAiGate();
  const { projects } = useProjects();
  const [params, setParams] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const [minSeverity, setMinSeverity] = useState('info');
  const [period, setPeriod] = useState('');
  const state = useLoader(
    (signal) => (pm ? loadDashboard(pm, projectId, signal) : Promise.resolve(null)),
    `pm-dashboard:${projectId}:${Boolean(pm)}`,
  );
  if (!pm) return <NotConfigured />;

  const days = PERIODS[period];
  const sev = (f: { severity: string }) =>
    (SEVERITY_RANK[f.severity] ?? 0) >= (SEVERITY_RANK[minSeverity] ?? 0);
  const d = state.data;
  const status = d && within(d.status, days) ? d.status : null;
  const portfolio = d && within(d.portfolio, days) ? d.portfolio : null;
  const prio = d && within(d.prioritization, days) ? d.prioritization : null;
  const risks = d && within(d.risks, days) ? d.risks : null;
  const so = status?.output ?? null;
  const decisions = [
    ...(prio?.output?.owner_decisions ?? []),
    ...(risks?.output?.risks ?? [])
      .filter((r) => r.owner_decision && sev(r))
      .map((r) => r.owner_decision as string),
  ];
  const spent = gate.status?.usage?.cost_usd;
  const hasAny = Boolean(
    d && (d.status || d.portfolio || d.prioritization || d.risks || d.plans.length || d.reports.length),
  );

  return (
    <div className="flex flex-col gap-4">
      <AiGateNotice gate={gate} />
      <div className="flex flex-wrap items-end gap-3" role="group" aria-label="Filters">
        <div className="min-w-56">
          <ProjectSelect
            projects={projects}
            allowAll
            value={projectId}
            onChange={(id) => {
              const next = new URLSearchParams(params);
              if (id) next.set('project', id);
              else next.delete('project');
              setParams(next, { replace: true });
            }}
          />
        </div>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Minimum severity
          <select value={minSeverity} onChange={(e) => setMinSeverity(e.target.value)}>
            {['info', 'low', 'medium', 'high', 'critical'].map((s) => (
              <option key={s} value={s}>
                {labelize(s)}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Analyses from
          <select value={period} onChange={(e) => setPeriod(e.target.value)}>
            <option value="">Any time</option>
            <option value="1">Last 24 hours</option>
            <option value="7">Last 7 days</option>
            <option value="30">Last 30 days</option>
          </select>
        </label>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile
          label="Project health"
          value={so ? labelize(so.health) : '—'}
          tone={so?.health === 'off_track' ? 'bad' : so?.health === 'at_risk' ? 'warn' : undefined}
          hint={status ? `As of ${formatDateTime(status.created_at)}` : 'No status analysis yet'}
        />
        <StatTile
          label="Critical blockers"
          value={so ? so.critical_blockers.filter(sev).length : '—'}
          tone={so?.critical_blockers.length ? 'bad' : undefined}
        />
        <StatTile label="Active analyses" value={d ? d.active.length : '—'} />
        <StatTile
          label="AI spending (estimated)"
          value={spent === undefined ? '—' : `$${spent.toFixed(2)}`}
          hint="Estimated cost of AI calls; simulated runs cost nothing."
        />
      </div>
      {state.loading && !d && <Loading label="Loading the AI Project Manager dashboard…" />}
      {state.error && !d && <ErrorState message={errorMessage(state.error)} />}
      {d && !hasAny && (
        <section className="card" aria-label="No analyses yet">
          <h2 className="mt-0 text-base">No analyses yet</h2>
          <p className="m-0 text-muted">
            Run a <Link to="/ai/pm/status">project status analysis</Link>, a{' '}
            <Link to="/ai/pm/portfolio">portfolio review</Link> or a{' '}
            <Link to="/ai/pm/risks">risk analysis</Link> to fill this dashboard. Nothing runs automatically
            unless you opt in to <Link to="/ai/pm/reports">scheduled reports</Link>.
          </p>
        </section>
      )}
      {d && hasAny && (
        <div className="grid gap-4 lg:grid-cols-2">
          <Card title="Projects needing attention" to="/ai/pm/portfolio">
            {portfolio?.output?.projects.length ? (
              <ul className="m-0 flex list-none flex-col gap-1 p-0">
                {portfolio.output.projects
                  .filter((p) => p.attention !== 'none')
                  .map((p, i) => (
                    <li key={i}>
                      <strong className="wrap-anywhere">{p.headline}</strong>{' '}
                      <span className="text-[0.8rem] text-muted">{labelize(p.attention)}</span>
                      <PlainText className="text-[0.85rem]">{p.suggested_focus}</PlainText>
                    </li>
                  ))}
              </ul>
            ) : (
              <None>No portfolio review in this period.</None>
            )}
            <Source run={portfolio} />
          </Card>
          <Card title="Next recommended actions" to="/ai/pm/status">
            {so?.recommended_next_actions.length ? (
              <ol className="m-0 flex flex-col gap-1 pl-5">
                {so.recommended_next_actions.map((a, i) => (
                  <li key={i}>
                    <strong className="wrap-anywhere">{a.action}</strong> <SeverityText value={a.priority} />
                    <Evidence refs={a.evidence_refs} />
                  </li>
                ))}
              </ol>
            ) : (
              <None>No status analysis in this period.</None>
            )}
            <Source run={status} />
          </Card>
          <Card title="Blockers" to="/ai/pm/status">
            <Findings items={(so?.critical_blockers ?? []).filter(sev)} />
          </Card>
          <Card title="Priority recommendations" to="/ai/pm/prioritization">
            {prio?.output?.ranked.length ? (
              <ol className="m-0 flex flex-col gap-1 pl-5">
                {prio.output.ranked.slice(0, 5).map((r) => (
                  <li key={`${r.rank}-${r.task_id}`}>
                    <code>{r.task_id}</code> {labelize(r.classification)} → {labelize(r.recommended_priority)}
                  </li>
                ))}
              </ol>
            ) : (
              <None>No prioritization in this period.</None>
            )}
            <p className="m-0 text-[0.8rem] text-muted">
              Priority changes are proposals; review them in the{' '}
              <Link to="/ai/recommendations">Recommendation Center</Link>.
            </p>
            <Source run={prio} />
          </Card>
          <Card title="Risks" to="/ai/pm/risks">
            {risks?.output ? (
              <ul className="m-0 flex list-none flex-col gap-1 p-0">
                {risks.output.risks.filter(sev).map((r, i) => (
                  <li key={i} data-testid="dashboard-risk">
                    <strong className="wrap-anywhere">{r.title}</strong> <SeverityText value={r.severity} />
                  </li>
                ))}
                {risks.output.risks.filter(sev).length === 0 && <None>No risks at this severity.</None>}
              </ul>
            ) : (
              <None>No risk analysis in this period.</None>
            )}
            <Source run={risks} />
          </Card>
          <Card title="Decisions for you">
            {decisions.length ? (
              <ul className="m-0 flex list-disc flex-col gap-1 pl-5">
                {decisions.map((t, i) => (
                  <li key={i} className="wrap-anywhere whitespace-pre-wrap">
                    {t}
                  </li>
                ))}
              </ul>
            ) : (
              <None>No open decisions.</None>
            )}
          </Card>
          <Card title="Active analyses">
            {d.active.length ? (
              <ul className="m-0 flex list-none flex-col gap-1 p-0">
                {d.active.map((r) => (
                  <li key={r.run_id} className="flex flex-wrap gap-2">
                    {labelize(r.feature.replace('pm.', ''))} <RunMeta run={r} />
                  </li>
                ))}
              </ul>
            ) : (
              <None>Nothing is running.</None>
            )}
          </Card>
          <Card title="Recent development plans" to="/ai/pm/planning">
            <RunLinks runs={d.plans.filter((r) => within(r, days))} path="/ai/pm/planning" />
          </Card>
          <Card title="Daily summaries and reports" to="/ai/pm/reports">
            <RunLinks runs={d.reports.filter((r) => within(r, days))} path="/ai/pm/reports" />
          </Card>
        </div>
      )}
      {d && (
        <p className="m-0 text-[0.75rem] text-muted">
          Built from saved analyses. AI output is advisory and can be wrong; check the cited evidence.
        </p>
      )}
    </div>
  );
}

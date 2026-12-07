/**
 * AI usage dashboard (v0.6, spec section 53): requests, tokens and spending by feature, provider, model and project,
 * budget consumption and failed requests. Amounts are estimates (token counts x the configured price table) and
 * simulated calls are labelled "Simulated". Metrics the platform cannot measure are listed as unavailable.
 */
import { useState } from 'react';
import { AiNav, EstimatedBadge, RequireAi, SimulatedBadge } from '../../../components/ai/AiKit';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { FILTER_ROW, PageHeader, StatTile } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import type { AiApi } from '../../../services/aiApi';
import { errorMessage } from '../../../services/apiClient';
import type { AiBudgetPeriod, AiUsageTotal } from '../../../types/aiCenter';
import { formatDateTime } from '../../../utils/format';
import { useLoader } from '../qa/pageKit';

const usd = (value: number | null | undefined) =>
  value == null
    ? '—'
    : `$${value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 4 })}`;

export default function AiUsage() {
  useDocumentTitle('AI usage');
  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        title="AI usage"
        description="Requests, tokens and estimated spending of AI analyses. Providers do not report money per request, so every amount here is an estimate."
      />
      <AiNav />
      <RequireAi>{(ai) => <UsageView ai={ai} />}</RequireAi>
    </div>
  );
}

function UsageView({ ai }: { ai: AiApi }) {
  const [days, setDays] = useState(30);
  const { projects } = useOrchestratorOptions();
  const usage = useLoader((signal) => ai.getUsage({ days, limit: 200 }, signal), `aiusage:${days}`);
  const budgets = useLoader((signal) => ai.getBudgets(signal), 'aibudgets');
  const failed = useLoader((signal) => ai.listRuns({ status: 'failed', limit: 50 }, signal), 'airuns:failed');

  if (usage.loading) return <Loading label="Loading AI usage…" />;
  if (usage.error && !usage.data) return <ErrorState message={errorMessage(usage.error)} />;
  const u = usage.data!;
  const sum = (key: keyof AiUsageTotal) =>
    Object.values(u.totals.provider ?? {}).reduce((acc, row) => acc + Number(row[key] ?? 0), 0);
  const calls = sum('calls');
  const simulatedCalls = sum('simulated');
  const projectName = (id: string) => projects.find((p) => p.project_id === id)?.name ?? id;
  const failedCount = failed.data?.data.items.length;

  return (
    <>
      <div className={FILTER_ROW}>
        <select aria-label="Period" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          <option value={1}>Last 24 hours</option>
          <option value={7}>Last 7 days</option>
          <option value={30}>Last 30 days</option>
          <option value={90}>Last 90 days</option>
        </select>
        <EstimatedBadge />
        {simulatedCalls > 0 && <SimulatedBadge simulated />}
      </div>
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-5">
        <StatTile label="AI requests" value={calls} />
        <StatTile label="Input tokens" value={sum('input_tokens').toLocaleString()} />
        <StatTile label="Output tokens" value={sum('output_tokens').toLocaleString()} />
        <StatTile label="Estimated spend" value={usd(sum('cost_usd'))} hint="Estimated" />
        <StatTile
          label="Failed requests"
          value={
            failedCount === undefined
              ? '—'
              : `${failedCount}${failed.data?.pagination?.next_cursor ? '+' : ''}`
          }
          tone={failedCount ? 'bad' : undefined}
        />
      </div>
      {simulatedCalls > 0 && (
        <Notice kind="info">
          {simulatedCalls} of {calls} request(s) used the simulated provider (no real model, no cost).
        </Notice>
      )}
      {!u.complete && (
        <Notice kind="warning">Only the most recent usage records are included in these totals.</Notice>
      )}

      <section className="card mb-4" aria-label="Budgets">
        <h2>Budget consumption</h2>
        {budgets.loading && <Loading />}
        {budgets.error && <ErrorState message={errorMessage(budgets.error)} />}
        {budgets.data && (
          <div className="grid gap-3 md:grid-cols-2">
            <BudgetTile label="Today (UTC)" period={budgets.data.account.day} />
            <BudgetTile label="This month (UTC)" period={budgets.data.account.month} />
          </div>
        )}
        {budgets.data?.cost_note && (
          <p className="mt-2 text-[0.85rem] text-muted">{budgets.data.cost_note}</p>
        )}
      </section>

      <Breakdown title="By feature" rows={u.totals.feature} />
      <Breakdown title="By provider" rows={u.totals.provider} />
      <Breakdown title="By model" rows={u.totals.model} />
      <Breakdown title="By project" rows={u.totals.project} name={projectName} />

      <section className="card mb-4" aria-label="Recent requests">
        <h2>Recent requests</h2>
        {u.items.length === 0 ? (
          <p className="text-muted">No AI requests in this period.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr>
                  <th>When</th>
                  <th>Feature</th>
                  <th>Provider / model</th>
                  <th className="text-right">Cost</th>
                  <th className="text-right">Latency</th>
                </tr>
              </thead>
              <tbody>
                {u.items.slice(0, 50).map((r) => (
                  <tr key={`${r.run_id}:${r.recorded_at}`}>
                    <td>{formatDateTime(r.recorded_at)}</td>
                    <td>
                      <code>{r.feature}</code>
                    </td>
                    <td>
                      {r.provider} / {r.model} <SimulatedBadge simulated={r.simulated} />
                    </td>
                    <td className="text-right">{r.cost_label ?? usd(r.cost_usd)}</td>
                    <td className="text-right">{r.latency_ms == null ? '—' : `${r.latency_ms} ms`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="card" aria-label="Unavailable metrics">
        <h2>Unavailable metrics</h2>
        <ul>
          {u.unavailable_metrics.map((m) => (
            <li key={m}>{m}</li>
          ))}
          <li>Fallback activity and provider errors are shown per run (AI runs), not aggregated here.</li>
        </ul>
      </section>
    </>
  );
}

function BudgetTile({ label, period }: { label: string; period: AiBudgetPeriod }) {
  const used = period.committed_usd + period.reserved_usd;
  const pct = period.limit_usd ? Math.min(100, Math.round((used / period.limit_usd) * 100)) : null;
  return (
    <div className="rounded-control border border-line p-3" data-testid="ai-budget">
      <div className="text-[0.85rem] text-muted">
        {label} · {period.period}
      </div>
      <div className="text-[1.2rem] font-bold tabular-nums">
        {usd(used)} {period.limit_usd == null ? '(no limit set)' : `of ${usd(period.limit_usd)}`}
      </div>
      {pct !== null && (
        <progress
          className="w-full"
          max={100}
          value={pct}
          aria-label={`${label}: ${pct}% of the limit used`}
        />
      )}
      <div className="text-[0.8rem] text-muted">
        Spent (estimated) {usd(period.spent_estimated_usd)} · reserved {usd(period.reserved_usd)} · remaining{' '}
        {usd(period.remaining_usd)}
      </div>
    </div>
  );
}

function Breakdown({
  title,
  rows,
  name = (k) => k,
}: {
  title: string;
  rows: Record<string, AiUsageTotal> | undefined;
  name?: (key: string) => string;
}) {
  const entries = Object.entries(rows ?? {}).sort((a, b) => b[1].calls - a[1].calls);
  return (
    <section className="card mb-4" aria-label={`Usage ${title.toLowerCase()}`}>
      <h2>{title}</h2>
      {entries.length === 0 ? (
        <p className="text-muted">No data.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead>
              <tr>
                <th>Name</th>
                <th className="text-right">Requests</th>
                <th className="text-right">Input tokens</th>
                <th className="text-right">Output tokens</th>
                <th className="text-right">Estimated cost</th>
              </tr>
            </thead>
            <tbody>
              {entries.map(([key, row]) => (
                <tr key={key}>
                  <td className="wrap-anywhere">
                    {name(key)} {row.simulated ? <SimulatedBadge simulated /> : null}
                  </td>
                  <td className="text-right">{row.calls}</td>
                  <td className="text-right">{row.input_tokens.toLocaleString()}</td>
                  <td className="text-right">{row.output_tokens.toLocaleString()}</td>
                  <td className="text-right">{usd(row.cost_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

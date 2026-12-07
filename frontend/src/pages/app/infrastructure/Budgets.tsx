/**
 * Budgets and cost enforcement (v0.5.1): account settings, project and agent profile limits, today's and
 * this month's usage (UTC) split into provider-reported, estimated and reserved amounts, provider
 * capabilities and budget events. Estimates are always labelled and never shown as exact.
 */
import { useId, useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router';
import { InfraNav } from '../../../components/infrastructure/InfraKit';
import { PageHeader } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type {
  AgentBudgetLimits,
  BudgetBucket,
  BudgetSettings,
  ProjectBudgetPolicy,
  ScopeUsage,
} from '../../../types/budgets';
import {
  budgetTone,
  COST_KIND_TONES,
  costKindLabel,
  formatEstimatedUsd,
  formatLimit,
  formatUsd,
  parseMoney,
  parseThresholds,
} from '../../../utils/budgets';
import { formatDateTime, labelize } from '../../../utils/format';
import { badgeClass, providerLabel } from '../../../utils/orchestratorLabels';
import { ActionError, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

export default function Budgets() {
  useDocumentTitle('Budgets');
  const api = useApi();
  const status = useLoader((signal) => api.budgets.getStatus({}, signal), 'budget-status');
  const [nonce, setNonce] = useState(0);
  const refresh = () => {
    status.reload();
    setNonce((n) => n + 1);
  };

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        title="Budgets"
        description="Spending limits for remote execution: per job, agent profile, project and account."
        breadcrumb={<Link to="/infrastructure">Infrastructure</Link>}
      />
      <InfraNav />
      <Notice kind="info">
        Days and months are <strong>UTC</strong>. Amounts marked “estimated” are reservations or estimates and
        are not exact. Monetary limits can only be enforced from provider-reported usage, at each lease
        renewal, so a running job can overshoot. <Link to="/docs/orchestrator/budgets">How budgets work</Link>
      </Notice>
      {status.loading && <Loading label="Loading budgets…" />}
      {status.error && !status.data && (
        <ErrorState title="Could not load budgets" message={errorMessage(status.error)} />
      )}
      {status.data && (
        <>
          <section className="card" aria-labelledby="account-usage">
            <h2 id="account-usage">Account usage</h2>
            <UsagePair usage={status.data.account} />
            <p className="mt-2 text-[0.8rem] text-muted">
              Day {status.data.day} resets {formatDateTime(status.data.day_resets_at)}; month{' '}
              {status.data.month} resets {formatDateTime(status.data.month_resets_at)}.
            </p>
          </section>
          <AccountSettingsForm
            key={status.data.account.settings.version}
            settings={status.data.account.settings}
            onSaved={refresh}
          />
        </>
      )}
      <ProjectBudgetSection onSaved={refresh} />
      <AgentBudgetSection onSaved={refresh} />
      {status.data && (
        <section className="card" aria-labelledby="provider-costs">
          <h2 id="provider-costs">What each provider can enforce</h2>
          <div className="overflow-x-auto">
            <table className="table" data-testid="provider-capabilities">
              <thead>
                <tr>
                  <th scope="col">Provider</th>
                  <th scope="col">Cost kind</th>
                  <th scope="col">Hard monetary limit</th>
                  <th scope="col">Notes</th>
                </tr>
              </thead>
              <tbody>
                {status.data.providers.map((p) => (
                  <tr key={p.provider}>
                    <td>
                      {providerLabel(p.provider)}
                      {p.simulated && <span className={`${badgeClass('info')} ml-1`}>Simulated</span>}
                    </td>
                    <td>
                      <span className={badgeClass(COST_KIND_TONES[p.cost_kind] ?? 'neutral')}>
                        {costKindLabel(p.cost_kind)}
                      </span>
                    </td>
                    <td>{p.hard_cost_limit ? 'Possible (overshoot window applies)' : 'Not enforceable'}</td>
                    <td className="text-[0.85rem]">{p.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
      <EventsSection key={nonce} />
    </div>
  );
}

// ---------------------------------------------------------------- usage

function BucketView({ title, bucket }: { title: string; bucket: BudgetBucket }) {
  const percent = bucket.percent_used;
  const tone = budgetTone(percent, bucket.exhausted);
  return (
    <div
      className="min-w-0 rounded-control border border-line p-3"
      data-testid={`bucket-${bucket.period_kind}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <strong>
          {title} <span className="text-muted">(UTC {bucket.period})</span>
        </strong>
        {bucket.exhausted ? (
          <span className={badgeClass('bad')}>Exhausted</span>
        ) : percent != null ? (
          <span className={badgeClass(tone)}>{percent}% committed</span>
        ) : (
          <span className={badgeClass('neutral')}>No limit</span>
        )}
      </div>
      {percent != null && (
        <div
          className="mt-2 h-2 overflow-hidden rounded-full bg-line"
          role="progressbar"
          aria-label={`${title} budget committed`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.min(100, Math.round(percent))}
        >
          <div
            className={`h-full ${tone === 'bad' ? 'bg-bad' : tone === 'warn' ? 'bg-warn' : 'bg-good'}`}
            style={{ width: `${Math.min(100, percent)}%` }}
          />
        </div>
      )}
      <dl className="m-0 mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[0.9rem]">
        <dt className="text-muted">Limit</dt>
        <dd className="m-0">{formatLimit(bucket.limit_usd)}</dd>
        <dt className="text-muted">Provider reported</dt>
        <dd className="m-0" data-testid="reported">
          {formatUsd(bucket.provider_reported_usd)}
        </dd>
        <dt className="text-muted">Estimated spend</dt>
        <dd className="m-0" data-testid="estimated">
          {formatEstimatedUsd(bucket.estimated_usd)}
        </dd>
        <dt className="text-muted">Reserved by running jobs</dt>
        <dd className="m-0">{formatEstimatedUsd(bucket.reserved_usd)}</dd>
        <dt className="text-muted">Committed</dt>
        <dd className="m-0" data-testid="committed">
          {bucket.includes_estimates
            ? formatEstimatedUsd(bucket.committed_usd)
            : formatUsd(bucket.committed_usd)}
        </dd>
        {bucket.remaining_usd != null && (
          <>
            <dt className="text-muted">Remaining</dt>
            <dd className="m-0">
              {bucket.includes_estimates
                ? formatEstimatedUsd(bucket.remaining_usd)
                : formatUsd(bucket.remaining_usd)}
            </dd>
          </>
        )}
        <dt className="text-muted">Jobs</dt>
        <dd className="m-0">
          {bucket.jobs.reserved} reserved · {bucket.jobs.settled} settled · {bucket.jobs.released} released
          {bucket.jobs.subscription ? ` · ${bucket.jobs.subscription} subscription` : ''}
        </dd>
      </dl>
    </div>
  );
}

function UsagePair({ usage }: { usage: ScopeUsage }) {
  return (
    <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
      <BucketView title="Today" bucket={usage.day} />
      <BucketView title="This month" bucket={usage.month} />
    </div>
  );
}

// ---------------------------------------------------------------- forms

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: (id: string) => ReactNode;
}) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children(id)}
      {hint && <small className="text-muted">{hint}</small>}
    </div>
  );
}

const money = (v: number | null | undefined) => (v == null ? '' : String(v));
const intText = (v: number | null | undefined) => (v == null ? '' : String(v));

function parseWhole(
  raw: string,
  label: string,
  min: number,
  max: number,
  nullable = true,
): number | null | string {
  const text = raw.trim();
  if (text === '') return nullable ? null : `${label} is required.`;
  const n = Number(text);
  if (!Number.isInteger(n) || n < min || n > max)
    return `${label} must be a whole number between ${min} and ${max}.`;
  return n;
}

function useSave() {
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState('');
  const [busy, setBusy] = useState(false);
  const run = async (fn: () => Promise<unknown>, message: string) => {
    setError(null);
    setSaved('');
    setBusy(true);
    try {
      await fn();
      setSaved(message);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  return { error, setError, saved, busy, run };
}

function firstError(...values: unknown[]): string | null {
  const found = values.find((v) => typeof v === 'string');
  return typeof found === 'string' ? found : null;
}

function AccountSettingsForm({ settings, onSaved }: { settings: BudgetSettings; onSaved: () => void }) {
  const api = useApi();
  const save = useSave();
  const [daily, setDaily] = useState(money(settings.daily_limit_usd));
  const [monthly, setMonthly] = useState(money(settings.monthly_limit_usd));
  const [estimate, setEstimate] = useState(String(settings.default_job_estimate_usd));
  const [thresholds, setThresholds] = useState(settings.warning_thresholds.join(', '));
  const [duration, setDuration] = useState(intText(settings.max_job_duration_seconds));
  const [offline, setOffline] = useState(String(settings.max_offline_seconds));
  const [hard, setHard] = useState(settings.require_hard_cost_limit);

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const d = parseMoney(daily, 'Daily limit');
    const m = parseMoney(monthly, 'Monthly limit');
    const est = parseMoney(estimate, 'Default job estimate');
    const t = parseThresholds(thresholds);
    const dur = parseWhole(duration, 'Maximum job duration', 60, 86400);
    const off = parseWhole(offline, 'Maximum offline time', 60, 3600, false);
    const problem =
      firstError(d, m, est, Array.isArray(t) ? null : t, dur, off) ??
      (est === null ? 'Default job estimate is required (use 0 to reserve nothing).' : null);
    if (problem) {
      save.setError(new Error(problem));
      return;
    }
    void save.run(async () => {
      await api.budgets.updateSettings({
        daily_limit_usd: d as number | null,
        monthly_limit_usd: m as number | null,
        default_job_estimate_usd: est as number,
        warning_thresholds: t as number[],
        max_job_duration_seconds: dur as number | null,
        max_offline_seconds: off as number,
        require_hard_cost_limit: hard,
        expected_version: settings.version,
      });
      onSaved();
    }, 'Budget settings saved.');
  };

  return (
    <section className="card" aria-labelledby="budget-settings">
      <h2 id="budget-settings">Account budget settings</h2>
      {save.saved && <Notice kind="success">{save.saved}</Notice>}
      <ActionError error={save.error} onReload={onSaved} />
      <form onSubmit={onSubmit}>
        <div className="grid grid-cols-1 gap-x-4 sm:grid-cols-2 lg:grid-cols-3">
          <Field label="Daily limit (USD, UTC day)" hint="Empty = no limit">
            {(id) => (
              <input id={id} inputMode="decimal" value={daily} onChange={(e) => setDaily(e.target.value)} />
            )}
          </Field>
          <Field label="Monthly limit (USD, UTC month)" hint="Empty = no limit">
            {(id) => (
              <input
                id={id}
                inputMode="decimal"
                value={monthly}
                onChange={(e) => setMonthly(e.target.value)}
              />
            )}
          </Field>
          <Field label="Default job estimate (USD)" hint="Reserved when a job has no max cost">
            {(id) => (
              <input
                id={id}
                inputMode="decimal"
                value={estimate}
                onChange={(e) => setEstimate(e.target.value)}
              />
            )}
          </Field>
          <Field label="Warning thresholds (%)" hint="For example 50, 80, 100">
            {(id) => <input id={id} value={thresholds} onChange={(e) => setThresholds(e.target.value)} />}
          </Field>
          <Field label="Maximum job duration (seconds)" hint="Caps every job; empty = profile limits only">
            {(id) => (
              <input
                id={id}
                inputMode="numeric"
                value={duration}
                onChange={(e) => setDuration(e.target.value)}
              />
            )}
          </Field>
          <Field
            label="Maximum offline time (seconds)"
            hint="A job stops after this long without a lease renewal"
          >
            {(id) => (
              <input
                id={id}
                inputMode="numeric"
                value={offline}
                onChange={(e) => setOffline(e.target.value)}
              />
            )}
          </Field>
        </div>
        <label className="mb-3 inline-flex items-center gap-2">
          <input type="checkbox" checked={hard} onChange={(e) => setHard(e.target.checked)} />
          Require a hard cost limit for every job (providers that cannot report cost are rejected)
        </label>
        <div>
          <button type="submit" className="btn btn-primary" disabled={save.busy}>
            {save.busy ? 'Saving…' : 'Save budget settings'}
          </button>
        </div>
      </form>
    </section>
  );
}

function ProjectBudgetSection({ onSaved }: { onSaved: () => void }) {
  const api = useApi();
  const pickerId = useId();
  const { projectId, projects, setProjectId, loading, error } = useQaProject();
  const policy = useLoader(
    (signal) => (projectId ? api.budgets.getProjectPolicy(projectId, signal) : Promise.resolve(null)),
    `budget-policy:${projectId}`,
  );
  const usage = useLoader(
    (signal) =>
      projectId ? api.budgets.getStatus({ project_id: projectId }, signal) : Promise.resolve(null),
    `budget-project-usage:${projectId}:${policy.data?.version ?? 0}`,
  );
  const projectUsage = usage.data?.projects.find((p) => p.project_id === projectId);

  return (
    <section className="card" aria-labelledby="project-budget">
      <h2 id="project-budget">Project budget policy</h2>
      {loading && <Loading label="Loading projects…" />}
      {error ? <ErrorState title="Could not load projects" message={errorMessage(error)} /> : null}
      {projects && projects.length === 0 && <p className="text-muted">No projects yet.</p>}
      {projects && projects.length > 0 && (
        <div className="field max-w-full sm:max-w-sm">
          <label htmlFor={pickerId}>Project</label>
          <select id={pickerId} value={projectId} onChange={(e) => setProjectId(e.target.value)}>
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
      )}
      {policy.error && !policy.data && <ErrorState message={errorMessage(policy.error)} />}
      {projectUsage && <UsagePair usage={projectUsage} />}
      {policy.data && (
        <ProjectPolicyForm
          key={`${policy.data.project_id}:${policy.data.version}`}
          policy={policy.data}
          onSaved={(next) => {
            policy.setData(next);
            onSaved();
          }}
          onReload={policy.reload}
        />
      )}
    </section>
  );
}

function ProjectPolicyForm({
  policy,
  onSaved,
  onReload,
}: {
  policy: ProjectBudgetPolicy;
  onSaved: (p: ProjectBudgetPolicy) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const save = useSave();
  const [daily, setDaily] = useState(money(policy.daily_limit_usd));
  const [monthly, setMonthly] = useState(money(policy.monthly_limit_usd));
  const [duration, setDuration] = useState(intText(policy.max_job_duration_seconds));
  const [hard, setHard] = useState(policy.require_hard_cost_limit);
  const [exception, setException] = useState(policy.cost_limit_exception);
  const [reason, setReason] = useState(policy.cost_limit_exception_reason ?? '');

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const d = parseMoney(daily, 'Daily limit');
    const m = parseMoney(monthly, 'Monthly limit');
    const dur = parseWhole(duration, 'Maximum job duration', 60, 86400);
    const problem =
      firstError(d, m, dur) ??
      (exception && !reason.trim()
        ? 'A policy exception needs a reason (it is recorded in the audit log).'
        : null);
    if (problem) {
      save.setError(new Error(problem));
      return;
    }
    void save.run(async () => {
      const next = await api.budgets.updateProjectPolicy(policy.project_id, {
        daily_limit_usd: d as number | null,
        monthly_limit_usd: m as number | null,
        max_job_duration_seconds: dur as number | null,
        require_hard_cost_limit: hard,
        cost_limit_exception: exception,
        ...(exception ? { cost_limit_exception_reason: reason.trim() } : {}),
        expected_version: policy.version,
      });
      onSaved(next);
    }, 'Project budget policy saved.');
  };

  return (
    <form onSubmit={onSubmit} className="mt-3" aria-label="Project budget policy">
      {save.saved && <Notice kind="success">{save.saved}</Notice>}
      <ActionError error={save.error} onReload={onReload} />
      <div className="grid grid-cols-1 gap-x-4 sm:grid-cols-3">
        <Field label="Project daily limit (USD)" hint="Empty = no limit">
          {(id) => (
            <input id={id} inputMode="decimal" value={daily} onChange={(e) => setDaily(e.target.value)} />
          )}
        </Field>
        <Field label="Project monthly limit (USD)" hint="Empty = no limit">
          {(id) => (
            <input id={id} inputMode="decimal" value={monthly} onChange={(e) => setMonthly(e.target.value)} />
          )}
        </Field>
        <Field label="Project maximum job duration (seconds)">
          {(id) => (
            <input
              id={id}
              inputMode="numeric"
              value={duration}
              onChange={(e) => setDuration(e.target.value)}
            />
          )}
        </Field>
      </div>
      <div className="mb-3 flex flex-col gap-2">
        <label className="inline-flex items-center gap-2">
          <input type="checkbox" checked={hard} onChange={(e) => setHard(e.target.checked)} />
          Require a hard cost limit for this project&apos;s jobs
        </label>
        <label className="inline-flex items-center gap-2">
          <input type="checkbox" checked={exception} onChange={(e) => setException(e.target.checked)} />
          Allow jobs that cannot satisfy a required hard cost limit (audited policy exception)
        </label>
        {exception && (
          <Field label="Exception reason (recorded in the audit log)">
            {(id) => (
              <textarea
                id={id}
                rows={2}
                maxLength={500}
                value={reason}
                onChange={(e) => setReason(e.target.value)}
              />
            )}
          </Field>
        )}
      </div>
      <button type="submit" className="btn btn-primary" disabled={save.busy}>
        {save.busy ? 'Saving…' : 'Save project policy'}
      </button>
    </form>
  );
}

function AgentBudgetSection({ onSaved }: { onSaved: () => void }) {
  const api = useApi();
  const pickerId = useId();
  const profiles = useLoader(
    (signal) => api.orchestrator.listAgentProfiles({}, signal),
    'budget-agent-profiles',
  );
  const [selected, setSelected] = useState('');
  const agentId = selected || profiles.data?.[0]?.agent_profile_id || '';
  const limits = useLoader(
    (signal) => (agentId ? api.budgets.getAgentLimits(agentId, signal) : Promise.resolve(null)),
    `budget-agent:${agentId}`,
  );
  const usage = useLoader(
    (signal) =>
      agentId ? api.budgets.getStatus({ agent_profile_id: agentId }, signal) : Promise.resolve(null),
    `budget-agent-usage:${agentId}:${limits.data?.version ?? 0}`,
  );
  const agentUsage = usage.data?.agent_profiles.find((a) => a.agent_profile_id === agentId);

  return (
    <section className="card" aria-labelledby="agent-budget">
      <h2 id="agent-budget">Agent profile spending limits</h2>
      {profiles.loading && <Loading label="Loading agent profiles…" />}
      {profiles.error && <ErrorState message={errorMessage(profiles.error)} />}
      {profiles.data && profiles.data.length === 0 && <p className="text-muted">No agent profiles yet.</p>}
      {profiles.data && profiles.data.length > 0 && (
        <div className="field max-w-full sm:max-w-sm">
          <label htmlFor={pickerId}>Agent profile</label>
          <select id={pickerId} value={agentId} onChange={(e) => setSelected(e.target.value)}>
            {profiles.data.map((p) => (
              <option key={p.agent_profile_id} value={p.agent_profile_id}>
                {p.name} ({providerLabel(p.provider)})
              </option>
            ))}
          </select>
        </div>
      )}
      {agentUsage && <UsagePair usage={agentUsage} />}
      {limits.data && (
        <AgentLimitsForm
          key={`${agentId}:${limits.data.version}`}
          agentProfileId={agentId}
          limits={limits.data}
          onSaved={(next) => {
            limits.setData(next);
            onSaved();
          }}
          onReload={limits.reload}
        />
      )}
    </section>
  );
}

function AgentLimitsForm({
  agentProfileId,
  limits,
  onSaved,
  onReload,
}: {
  agentProfileId: string;
  limits: AgentBudgetLimits;
  onSaved: (l: AgentBudgetLimits) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const save = useSave();
  const [daily, setDaily] = useState(money(limits.daily_limit_usd));
  const [monthly, setMonthly] = useState(money(limits.monthly_limit_usd));
  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const d = parseMoney(daily, 'Daily limit');
    const m = parseMoney(monthly, 'Monthly limit');
    const problem = firstError(d, m);
    if (problem) {
      save.setError(new Error(problem));
      return;
    }
    void save.run(async () => {
      const next = await api.budgets.updateAgentLimits(agentProfileId, {
        daily_limit_usd: d as number | null,
        monthly_limit_usd: m as number | null,
        expected_version: limits.version,
      });
      onSaved(next);
    }, 'Agent profile limits saved.');
  };
  return (
    <form onSubmit={onSubmit} className="mt-3" aria-label="Agent profile spending limits">
      {save.saved && <Notice kind="success">{save.saved}</Notice>}
      <ActionError error={save.error} onReload={onReload} />
      <div className="grid grid-cols-1 gap-x-4 sm:grid-cols-2">
        <Field label="Agent daily limit (USD)" hint="Empty = no limit">
          {(id) => (
            <input id={id} inputMode="decimal" value={daily} onChange={(e) => setDaily(e.target.value)} />
          )}
        </Field>
        <Field label="Agent monthly limit (USD)" hint="Empty = no limit">
          {(id) => (
            <input id={id} inputMode="decimal" value={monthly} onChange={(e) => setMonthly(e.target.value)} />
          )}
        </Field>
      </div>
      <button type="submit" className="btn btn-primary" disabled={save.busy}>
        {save.busy ? 'Saving…' : 'Save agent limits'}
      </button>
    </form>
  );
}

// ---------------------------------------------------------------- events

function EventsSection() {
  const api = useApi();
  const events = useLoader(
    async (signal) => (await api.budgets.listEvents({ limit: 50 }, signal)).data.items,
    'budget-events',
  );
  return (
    <section className="card" aria-labelledby="budget-events">
      <h2 id="budget-events">Budget events</h2>
      {events.loading && <Loading label="Loading events…" />}
      {events.error && <ErrorState message={errorMessage(events.error)} />}
      {events.data && events.data.length === 0 && <p className="text-muted">No budget events yet.</p>}
      {events.data && events.data.length > 0 && (
        <ul className="m-0 list-none p-0" data-testid="budget-events">
          {events.data.map((e) => (
            <li key={e.event_id} className="border-b border-line py-2 last:border-b-0">
              <span className="text-[0.8rem] text-muted">{formatDateTime(e.at)}</span>{' '}
              <strong>{labelize(e.type)}</strong>
              {e.cost_kind && e.cost_kind !== 'released' && (
                <span
                  className={`${badgeClass(COST_KIND_TONES[e.cost_kind as keyof typeof COST_KIND_TONES] ?? 'neutral')} ml-1`}
                >
                  {costKindLabel(e.cost_kind)}
                </span>
              )}
              {e.message && <span> — {e.message}</span>}
              {e.job_id && (
                <>
                  {' '}
                  <Link to={`/orchestrator/jobs/${encodeURIComponent(e.job_id)}`}>Job</Link>
                </>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

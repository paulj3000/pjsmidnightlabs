import { useEffect, useId, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router';
import { Field } from '../../../components/Form';
import { ConfirmDialog } from '../../../components/infrastructure/ConfirmDialog';
import { ResourceLimitsPanel } from '../../../components/infrastructure/ResourceLimitsPanel';
import {
  Facts,
  HostStatusBadge,
  JobStatusBadge,
  Sparkline,
  UtilizationBar,
  YesNo,
  formatMb,
} from '../../../components/infrastructure/InfraKit';
import { agentProfileLink, jobLink } from '../../../components/infrastructure/links';
import { ProviderCapabilities } from '../../../components/infrastructure/ProviderCapabilities';
import { Pager } from '../../../components/Pager';
import { PageHeader } from '../../../components/Platform';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { ExecutionJob, Host, JobStatus } from '../../../types/orchestrator';
import type { Project } from '../../../types/platform';
import { formatDateTime, relativeTime } from '../../../utils/format';
import {
  ENABLE_EXECUTION_PHRASE,
  OPERATION_MODE_LABELS,
  providerLabel,
  roleLabel,
} from '../../../utils/orchestratorLabels';
import { ActionError, STACKED_TABLE, useLoader } from '../qa/pageKit';

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'agents', label: 'Agents' },
  { id: 'active', label: 'Active jobs' },
  { id: 'history', label: 'Execution history' },
  { id: 'resources', label: 'Resources' },
  { id: 'logs', label: 'Logs' },
  { id: 'configuration', label: 'Configuration' },
  { id: 'security', label: 'Security' },
  { id: 'audit', label: 'Audit history' },
  { id: 'worktrees', label: 'Worktrees' },
] as const;
type TabId = (typeof TABS)[number]['id'];

const ACTIVE_STATUSES: JobStatus[] = ['claimed', 'starting', 'running', 'cancelling'];

export default function HostDetail() {
  const { hostId = '' } = useParams();
  const api = useApi();
  const [params, setParams] = useSearchParams();
  const tabParam = params.get('tab') ?? 'overview';
  const tab: TabId = TABS.some((t) => t.id === tabParam) ? (tabParam as TabId) : 'overview';
  const state = useAutoRefresh(
    (signal) => api.orchestrator.getHost(hostId, signal),
    `host:${hostId}`,
    30_000,
  );
  const host = state.data;
  useDocumentTitle(host ? `Host ${host.display_name}` : 'Host');
  const tabsId = useId();

  const select = (id: TabId) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (id === 'overview') next.delete('tab');
        else next.set('tab', id);
        return next;
      },
      { replace: true },
    );

  const onTabKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const idx = TABS.findIndex((t) => t.id === tab);
    let nextIdx = -1;
    if (e.key === 'ArrowRight') nextIdx = (idx + 1) % TABS.length;
    else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + TABS.length) % TABS.length;
    else if (e.key === 'Home') nextIdx = 0;
    else if (e.key === 'End') nextIdx = TABS.length - 1;
    if (nextIdx < 0) return;
    e.preventDefault();
    select(TABS[nextIdx].id);
    document.getElementById(`${tabsId}-tab-${TABS[nextIdx].id}`)?.focus();
  };

  if (state.loading) return <Loading label="Loading host…" />;
  if (!host)
    return (
      <ErrorState
        title="Host not found"
        message={errorMessage(state.error)}
        action={<Link to="/infrastructure">Back to infrastructure</Link>}
      />
    );

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        breadcrumb={<Link to="/infrastructure">Infrastructure</Link>}
        title={
          <span className="inline-flex flex-wrap items-center gap-2">
            {host.display_name} <HostStatusBadge status={host.status} />
          </span>
        }
        description={`${host.hostname} · ${host.os}${host.os_version ? ` ${host.os_version}` : ''}`}
        actions={<RefreshBar {...state} onRefresh={state.refresh} intervalSeconds={30} />}
      />
      {!host.enabled && <Notice kind="warning">This host is disabled and will not receive jobs.</Notice>}
      {host.maintenance && (
        <Notice kind="warning">This host is in maintenance mode and will not claim jobs.</Notice>
      )}

      <div
        role="tablist"
        aria-label="Host sections"
        className="mb-4 flex gap-1 overflow-x-auto border-b border-line"
        onKeyDown={onTabKey}
      >
        {TABS.map((t) => (
          <button
            key={t.id}
            id={`${tabsId}-tab-${t.id}`}
            type="button"
            role="tab"
            aria-selected={tab === t.id}
            aria-controls={`${tabsId}-panel`}
            tabIndex={tab === t.id ? 0 : -1}
            onClick={() => select(t.id)}
            className={`-mb-px border-b-2 bg-transparent px-3 py-2 whitespace-nowrap ${
              tab === t.id ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      <div role="tabpanel" id={`${tabsId}-panel`} aria-labelledby={`${tabsId}-tab-${tab}`}>
        {tab === 'overview' && <OverviewTab host={host} />}
        {tab === 'agents' && <AgentsTab hostId={host.host_id} />}
        {tab === 'active' && <ActiveJobsTab hostId={host.host_id} />}
        {tab === 'history' && <HistoryTab hostId={host.host_id} />}
        {tab === 'resources' && <ResourcesTab host={host} />}
        {tab === 'logs' && <LogsTab host={host} />}
        {tab === 'configuration' && (
          <ConfigurationTab key={host.version} host={host} onSaved={state.refresh} />
        )}
        {tab === 'security' && <SecurityTab host={host} onChanged={state.refresh} />}
        {tab === 'audit' && <AuditTab hostId={host.host_id} />}
        {tab === 'worktrees' && <WorktreesTab hostId={host.host_id} />}
      </div>
    </div>
  );
}

function Card({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card">
      <h2>{title}</h2>
      {children}
    </section>
  );
}

// ---------------------------------------------------------------- overview

function OverviewTab({ host }: { host: Host }) {
  const u = host.utilization ?? {};
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <Card title="Host">
        <Facts
          items={[
            ['Host ID', <code key="id">{host.host_id}</code>],
            ['Hostname', host.hostname],
            ['Operating system', `${host.os}${host.os_version ? ` ${host.os_version}` : ''}`],
            ['Architecture', host.architecture ?? '—'],
            ['CPU count', host.cpu_count ?? '—'],
            ['Memory', formatMb(host.memory_mb)],
            ['Disk', `${formatMb(host.disk_free_mb)} free of ${formatMb(host.disk_total_mb)}`],
            [
              'Orchestrator version',
              <span key="v" className="inline-flex flex-wrap items-center gap-2">
                <code>{host.orchestrator_version ?? '—'}</code>
                <span className={`badge badge-${host.version_compatible ? 'good' : 'bad'}`}>
                  {host.version_compatible ? 'Compatible' : 'Incompatible'}
                </span>
              </span>,
            ],
            ['Operation mode', OPERATION_MODE_LABELS[host.operation_mode] ?? host.operation_mode],
            ['Registered', formatDateTime(host.registered_at)],
            [
              'Last contact',
              host.last_heartbeat_at ? (
                <span title={formatDateTime(host.last_heartbeat_at, 'iso')}>
                  {relativeTime(host.last_heartbeat_at)}
                </span>
              ) : (
                'Never'
              ),
            ],
            ['Tags', host.tags.length ? host.tags.join(', ') : '—'],
          ]}
        />
      </Card>
      <div className="flex min-w-0 flex-col gap-4">
        <Card title="Capacity">
          <Facts
            items={[
              ['Running jobs', host.running_jobs],
              ['Available slots', `${host.available_slots} of ${host.max_concurrent}`],
              ['Queued jobs', host.queued_jobs],
              [
                'Execution (dashboard)',
                <YesNo key="e" value={host.execution_enabled} yes="Enabled" no="Disabled" />,
              ],
              [
                'Execution (local config)',
                <YesNo key="l" value={host.local_execution_enabled} yes="Enabled" no="Disabled" />,
              ],
            ]}
          />
          <div className="mt-3 flex flex-col gap-1">
            <UtilizationBar label="CPU" percent={u.cpu_percent} />
            <UtilizationBar label="Memory" percent={u.memory_percent} />
            <UtilizationBar label="Disk" percent={u.disk_percent} />
          </div>
        </Card>
        <Card title="Providers">
          {host.providers.length === 0 ? (
            <p className="text-muted">No providers reported.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {host.providers.map((p) => (
                <li key={p.provider} className="flex flex-wrap items-center gap-2">
                  <strong>{providerLabel(p.provider)}</strong>
                  <YesNo value={p.available} yes="Available" no="Not available" />
                  {p.version && <code className="text-[0.82rem]">{p.version}</code>}
                  <span className="text-[0.85rem] text-muted">
                    Authentication:{' '}
                    {p.authenticated == null ? 'unknown' : p.authenticated ? 'signed in' : 'not signed in'}
                  </span>
                  <ProviderCapabilities capabilities={p.capabilities} />
                </li>
              ))}
            </ul>
          )}
        </Card>
        {host.warnings.length > 0 && (
          <Card title="Warnings">
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {host.warnings.map((w, i) => (
                <li
                  key={i}
                  className="rounded-control border border-line px-3 py-2 warning-warning wrap-anywhere"
                >
                  {w}
                </li>
              ))}
            </ul>
          </Card>
        )}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- agents & jobs

function AgentsTab({ hostId }: { hostId: string }) {
  const api = useApi();
  const state = useLoader(
    async (signal) =>
      (await api.orchestrator.listAgentProfiles({ host_id: hostId }, signal)).filter(
        (p) => p.host_id === hostId,
      ),
    `host-agents:${hostId}`,
  );
  return (
    <Card title="Agent profiles assigned to this host">
      {state.loading && <Loading />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data &&
        (state.data.length === 0 ? (
          <EmptyState title="No agent profiles use this host">
            <Link to="/agents/profiles">Manage agent profiles</Link>
          </EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className={STACKED_TABLE}>
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Role</th>
                  <th>Provider</th>
                  <th>Enabled</th>
                </tr>
              </thead>
              <tbody>
                {state.data.map((p) => (
                  <tr key={p.agent_profile_id}>
                    <td>
                      <Link to={agentProfileLink(p.agent_profile_id)} className="wrap-anywhere">
                        {p.name}
                      </Link>
                    </td>
                    <td>{roleLabel(p.role)}</td>
                    <td>{providerLabel(p.provider)}</td>
                    <td>
                      <YesNo value={p.enabled} yes="Enabled" no="Disabled" />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </Card>
  );
}

function JobsTable({ jobs }: { jobs: ExecutionJob[] }) {
  return (
    <div className="overflow-x-auto">
      <table className={STACKED_TABLE}>
        <thead>
          <tr>
            <th>Job</th>
            <th>Task</th>
            <th>Status</th>
            <th>Provider</th>
            <th>Repository</th>
            <th>Started</th>
            <th>Finished</th>
          </tr>
        </thead>
        <tbody>
          {jobs.map((j) => (
            <tr key={j.job_id} data-testid="job-row">
              <td>
                <Link to={jobLink(j.job_id)}>
                  <code className="text-[0.82rem]">{j.job_id}</code>
                </Link>
              </td>
              <td className="wrap-anywhere">{j.task_key ?? j.task_id}</td>
              <td>
                <JobStatusBadge status={j.status} />
              </td>
              <td>{providerLabel(j.provider)}</td>
              <td className="wrap-anywhere">{j.repository}</td>
              <td>{j.started_at ? formatDateTime(j.started_at) : '—'}</td>
              <td>{j.finished_at ? formatDateTime(j.finished_at) : '—'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function ActiveJobsTab({ hostId }: { hostId: string }) {
  const api = useApi();
  const state = useAutoRefresh(
    async (signal) => {
      const res = await api.orchestrator.listJobs({ host_id: hostId, limit: 100 }, signal);
      return res.data.items.filter((j) => ACTIVE_STATUSES.includes(j.status));
    },
    `host-active:${hostId}`,
    30_000,
  );
  return (
    <Card title="Active jobs">
      {state.loading && <Loading />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data &&
        (state.data.length === 0 ? (
          <EmptyState title="No job is running on this host" />
        ) : (
          <JobsTable jobs={state.data} />
        ))}
    </Card>
  );
}

function HistoryTab({ hostId }: { hostId: string }) {
  const api = useApi();
  const pager = useCursorPager(`host-history:${hostId}`);
  const state = useLoader(
    (signal) => api.orchestrator.listJobs({ host_id: hostId, limit: 25, cursor: pager.cursor }, signal),
    `host-history:${hostId}:${pager.cursor ?? ''}`,
  );
  const items = state.data?.data.items ?? [];
  return (
    <Card title="Execution history">
      {state.loading && <Loading />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data &&
        (items.length === 0 && pager.page === 1 ? (
          <EmptyState title="No jobs have run on this host" />
        ) : (
          <>
            <JobsTable jobs={items} />
            <Pager
              page={pager.page}
              hasNext={!!state.data.pagination?.next_cursor}
              onPrev={pager.prev}
              onNext={() => pager.next(state.data?.pagination?.next_cursor)}
            />
          </>
        ))}
    </Card>
  );
}

// ---------------------------------------------------------------- resources & logs

function ResourcesTab({ host }: { host: Host }) {
  const hostId = host.host_id;
  const api = useApi();
  const state = useAutoRefresh(
    (signal) => api.orchestrator.listHeartbeats(hostId, { limit: 288 }, signal),
    `host-heartbeats:${hostId}`,
    60_000,
  );
  const samples = [...(state.data ?? [])].sort((a, b) => a.at.localeCompare(b.at));
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <ResourceLimitsPanel host={host} />
      <Card title="Resources over time">
        {state.loading && <Loading />}
        {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
        {state.data &&
          (samples.length === 0 ? (
            <EmptyState title="No heartbeat samples yet" />
          ) : (
            <>
              <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Sparkline label="CPU %" values={samples.map((s) => s.cpu_percent)} />
                <Sparkline label="Memory %" values={samples.map((s) => s.memory_percent)} />
                <Sparkline label="Disk %" values={samples.map((s) => s.disk_percent)} />
              </div>
              <div className="max-h-[480px] overflow-auto">
                <table className="table" aria-label="Heartbeat samples">
                  <thead>
                    <tr>
                      <th scope="col">Time</th>
                      <th scope="col">CPU</th>
                      <th scope="col">Memory</th>
                      <th scope="col">Disk</th>
                      <th scope="col">Running jobs</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...samples].reverse().map((s) => (
                      <tr key={s.at}>
                        <td>{formatDateTime(s.at)}</td>
                        <td>{pct(s.cpu_percent)}</td>
                        <td>{pct(s.memory_percent)}</td>
                        <td>{pct(s.disk_percent)}</td>
                        <td>{s.running_jobs}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ))}
      </Card>
    </div>
  );
}

const pct = (v: number | null | undefined) => (v == null ? 'No data' : `${Math.round(v)}%`);

function LogsTab({ host }: { host: Host }) {
  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <Card title="Recent errors">
        {host.recent_errors.length === 0 ? (
          <p className="text-muted">No errors reported.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {host.recent_errors.map((e, i) => (
              <li key={`${e.at}-${i}`} className="rounded-control border border-line px-3 py-2 warning-error">
                <div className="text-[0.8rem] text-muted">{formatDateTime(e.at)}</div>
                <div className="whitespace-pre-wrap wrap-anywhere">{e.message}</div>
              </li>
            ))}
          </ul>
        )}
      </Card>
      <Card title="Conflicts">
        {host.conflicts.length === 0 ? (
          <p className="text-muted">No conflicting sessions or processes reported.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {host.conflicts.map((c, i) => (
              <li key={i} className="rounded-control border border-line px-3 py-2 warning-warning">
                <strong>
                  {c.kind === 'tmux_session' ? 'tmux session' : c.kind === 'process' ? 'Process' : c.kind}
                </strong>
                <div className="wrap-anywhere">{c.description}</div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- configuration

function ConfigurationTab({ host, onSaved }: { host: Host; onSaved: () => void }) {
  const api = useApi();
  const [displayName, setDisplayName] = useState(host.display_name);
  const [tags, setTags] = useState(host.tags.join(', '));
  const [maintenance, setMaintenance] = useState(host.maintenance);
  const [enabled, setEnabled] = useState(host.enabled);
  const [maxConcurrent, setMaxConcurrent] = useState(String(host.max_concurrent));
  const [projectIds, setProjectIds] = useState<string[]>(host.supported_project_ids);
  const [projects, setProjects] = useState<Project[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [confirming, setConfirming] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    api
      .listProjects({ limit: 100, sort: 'name' }, controller.signal)
      .then((res) => setProjects(res.data.items))
      .catch(() => undefined);
    return () => controller.abort();
  }, [api]);

  const onSave = async (e: FormEvent) => {
    e.preventDefault();
    const n = Number(maxConcurrent);
    if (!Number.isInteger(n) || n < 1 || n > 32) {
      setError(new Error('Maximum concurrent jobs must be a whole number between 1 and 32.'));
      return;
    }
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await api.orchestrator.updateHost(host.host_id, {
        display_name: displayName.trim(),
        tags: [
          ...new Set(
            tags
              .split(',')
              .map((t) => t.trim())
              .filter(Boolean),
          ),
        ],
        maintenance,
        enabled,
        max_concurrent: n,
        supported_project_ids: projectIds,
        expected_version: host.version,
      });
      setSaved(true);
      onSaved();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const disableExecution = async () => {
    setError(null);
    try {
      await api.orchestrator.updateHost(host.host_id, {
        execution_enabled: false,
        expected_version: host.version,
      });
      onSaved();
    } catch (err) {
      setError(err);
    }
  };

  const knownProjects = projects.length
    ? projects
    : projectIds.map((id) => ({ project_id: id, name: id }) as Pick<Project, 'project_id' | 'name'>);

  return (
    <div className="flex flex-col gap-4">
      {saved && <Notice kind="success">Host configuration saved.</Notice>}
      <ActionError error={error} onReload={onSaved} />
      <Card title="Remote execution on this host">
        <p>
          Execution on this host is <YesNo value={host.execution_enabled} yes="enabled" no="disabled" />. The
          host&apos;s local configuration reports execution as{' '}
          <YesNo value={host.local_execution_enabled} yes="enabled" no="disabled" />; both must be enabled
          before a job can run here.
        </p>
        {host.execution_enabled ? (
          <button type="button" className="btn btn-secondary" onClick={() => void disableExecution()}>
            Disable execution on this host
          </button>
        ) : (
          <button type="button" className="btn btn-primary" onClick={() => setConfirming(true)}>
            Enable execution on this host…
          </button>
        )}
        {confirming && (
          <div className="mt-3">
            <ConfirmDialog
              title="Enable remote execution on this host?"
              confirmLabel="Enable execution"
              phrase={ENABLE_EXECUTION_PHRASE}
              onCancel={() => setConfirming(false)}
              onConfirm={async ({ confirm }) => {
                await api.orchestrator.updateHost(host.host_id, {
                  execution_enabled: true,
                  confirm,
                  expected_version: host.version,
                });
                setConfirming(false);
                onSaved();
              }}
            >
              <p>
                Approved jobs will be able to start AI coding agents on {host.display_name}. They run with the
                permissions of the Orchestrator&apos;s local user and can modify the configured repositories.
              </p>
            </ConfirmDialog>
          </div>
        )}
      </Card>

      <Card title="Configuration">
        <form onSubmit={(e) => void onSave(e)}>
          <Field
            label="Display name"
            value={displayName}
            maxLength={100}
            required
            onChange={(e) => setDisplayName(e.target.value)}
          />
          <Field
            label="Tags"
            hint="Comma-separated, e.g. gpu, linux"
            value={tags}
            onChange={(e) => setTags(e.target.value)}
          />
          <Field
            label="Maximum concurrent jobs"
            type="number"
            min={1}
            max={32}
            value={maxConcurrent}
            onChange={(e) => setMaxConcurrent(e.target.value)}
          />
          <div className="mb-3 flex flex-col gap-2">
            <label className="inline-flex items-center gap-2">
              <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
              Host enabled
            </label>
            <label className="inline-flex items-center gap-2">
              <input
                type="checkbox"
                checked={maintenance}
                onChange={(e) => setMaintenance(e.target.checked)}
              />
              Maintenance mode (no new jobs are claimed)
            </label>
          </div>
          <fieldset className="field">
            <legend>Supported projects</legend>
            <p className="text-[0.85rem] text-muted">When none is selected the host can serve any project.</p>
            {knownProjects.length === 0 ? (
              <p className="text-muted">No projects.</p>
            ) : (
              <div className="flex flex-wrap gap-x-4 gap-y-1">
                {knownProjects.map((p) => (
                  <label key={p.project_id} className="inline-flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={projectIds.includes(p.project_id)}
                      onChange={(e) =>
                        setProjectIds((prev) =>
                          e.target.checked ? [...prev, p.project_id] : prev.filter((x) => x !== p.project_id),
                        )
                      }
                    />
                    <span className="wrap-anywhere">{p.name}</span>
                  </label>
                ))}
              </div>
            )}
          </fieldset>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? 'Saving…' : 'Save configuration'}
          </button>
        </form>
      </Card>
    </div>
  );
}

// ---------------------------------------------------------------- security

function SecurityTab({ host, onChanged }: { host: Host; onChanged: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const [pending, setPending] = useState<'revoke' | 'deregister' | null>(null);
  const [done, setDone] = useState('');
  return (
    <div className="flex flex-col gap-4">
      {done && <Notice kind="success">{done}</Notice>}
      <Card title="Host credentials">
        <p>
          Revoking credentials immediately rejects every request from this host. The host stays registered but
          must be enrolled again with a new enrollment token before it can report or run jobs.
        </p>
        <button type="button" className="btn btn-danger" onClick={() => setPending('revoke')}>
          Revoke credentials…
        </button>
      </Card>
      <Card title="Deregister host">
        <p>
          Deregistering revokes the host&apos;s credentials, disables it and requests cancellation of every
          job leased to it. Running agents are asked to stop; uncommitted work stays on the machine for you to
          review.
        </p>
        <button type="button" className="btn btn-danger" onClick={() => setPending('deregister')}>
          Deregister host…
        </button>
      </Card>
      {pending === 'revoke' && (
        <ConfirmDialog
          title={`Revoke credentials for ${host.display_name}?`}
          confirmLabel="Revoke credentials"
          danger
          onCancel={() => setPending(null)}
          onConfirm={async () => {
            await api.orchestrator.revokeHostCredentials(host.host_id);
            setPending(null);
            setDone('Credentials revoked. The host must be enrolled again.');
            onChanged();
          }}
        >
          <p>
            The Orchestrator on {host.hostname} will be rejected immediately. Jobs it is running lose their
            lease and will need recovery. This cannot be undone.
          </p>
        </ConfirmDialog>
      )}
      {pending === 'deregister' && (
        <ConfirmDialog
          title={`Deregister ${host.display_name}?`}
          confirmLabel="Deregister host"
          danger
          onCancel={() => setPending(null)}
          onConfirm={async () => {
            await api.orchestrator.deregisterHost(host.host_id);
            setPending(null);
            navigate('/infrastructure');
          }}
        >
          <p>
            Credentials are revoked, the host is disabled and cancellation is requested for its leased jobs.
            To use this machine again you must enroll it with a new token. This cannot be undone.
          </p>
        </ConfirmDialog>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- audit & worktrees

function AuditTab({ hostId }: { hostId: string }) {
  const api = useApi();
  const pager = useCursorPager(`host-audit:${hostId}`);
  const state = useLoader(
    (signal) => api.orchestrator.listHostAudit(hostId, { limit: 50, cursor: pager.cursor }, signal),
    `host-audit:${hostId}:${pager.cursor ?? ''}`,
  );
  const items = state.data?.data.items ?? [];
  return (
    <Card title="Audit history">
      {state.loading && <Loading />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data &&
        (items.length === 0 && pager.page === 1 ? (
          <EmptyState title="No audit entries" />
        ) : (
          <>
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {items.map((a, i) => (
                <li key={`${a.at}-${i}`} className="rounded-control border border-line px-3 py-2">
                  <div className="flex flex-wrap items-baseline justify-between gap-2">
                    <code className="wrap-anywhere">{a.action}</code>
                    <span className="text-[0.8rem] text-muted">{formatDateTime(a.at)}</span>
                  </div>
                  <div className="text-[0.85rem] text-muted wrap-anywhere">by {a.actor}</div>
                  {a.details && Object.keys(a.details).length > 0 && (
                    <pre className="mt-1 overflow-x-auto text-[0.8rem] whitespace-pre-wrap wrap-anywhere">
                      {JSON.stringify(a.details, null, 2)}
                    </pre>
                  )}
                </li>
              ))}
            </ul>
            <Pager
              page={pager.page}
              hasNext={!!state.data.pagination?.next_cursor}
              onPrev={pager.prev}
              onNext={() => pager.next(state.data?.pagination?.next_cursor)}
            />
          </>
        ))}
    </Card>
  );
}

function WorktreesTab({ hostId }: { hostId: string }) {
  const api = useApi();
  const state = useLoader(
    (signal) => api.orchestrator.listWorktrees(hostId, signal),
    `host-worktrees:${hostId}`,
  );
  return (
    <Card title="Worktrees">
      <p className="text-[0.85rem] text-muted">
        Reported by the Orchestrator. Midnight Labs never deletes worktrees or discards uncommitted changes;
        clean them up on the host.
      </p>
      {state.loading && <Loading />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data &&
        (state.data.length === 0 ? (
          <EmptyState title="No worktrees reported" />
        ) : (
          <div className="overflow-x-auto">
            <table className={STACKED_TABLE}>
              <thead>
                <tr>
                  <th>Repository</th>
                  <th>Branch</th>
                  <th>Head</th>
                  <th>State</th>
                  <th>Owner</th>
                  <th>Job</th>
                  <th>Reported</th>
                </tr>
              </thead>
              <tbody>
                {state.data.map((w) => (
                  <tr key={w.worktree_id} data-testid="worktree-row">
                    <td className="wrap-anywhere">{w.repository_ref}</td>
                    <td className="wrap-anywhere">{w.branch ?? '—'}</td>
                    <td>
                      <code className="text-[0.82rem]">{w.head_sha ? w.head_sha.slice(0, 10) : '—'}</code>
                    </td>
                    <td className="flex flex-wrap gap-1">
                      {w.dirty && <span className="badge badge-warn">Uncommitted changes</span>}
                      {w.stale && <span className="badge badge-neutral">Stale</span>}
                      {!w.dirty && !w.stale && <span className="badge badge-good">Clean</span>}
                    </td>
                    <td>{w.owner === 'orchestrator' ? 'Orchestrator' : 'Owner (manual)'}</td>
                    <td>
                      {w.job_id ? (
                        <Link to={jobLink(w.job_id)}>
                          <code className="text-[0.82rem]">{w.job_id}</code>
                        </Link>
                      ) : (
                        '—'
                      )}
                    </td>
                    <td>{relativeTime(w.reported_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </Card>
  );
}

import { Link } from 'react-router';
import {
  ExecutionStateBanner,
  HostStatusBadge,
  InfraNav,
  UtilizationBar,
} from '../../../components/infrastructure/InfraKit';
import { hostLink } from '../../../components/infrastructure/links';
import { PageHeader, StatTile } from '../../../components/Platform';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { Host, InfrastructureOverview as Overview } from '../../../types/orchestrator';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { STACKED_TABLE } from '../qa/pageKit';

/** Activity types shown as "infrastructure activity" (server-side type-prefix filter). */
const INFRA_ACTIVITY_TYPES = 'host.,execution.,job.,orchestrator.';

export default function InfrastructureOverview() {
  useDocumentTitle('Infrastructure');
  const api = useApi();
  const state = useAutoRefresh(
    async (signal) => {
      const [overview, hosts] = await Promise.all([
        api.orchestrator.getInfrastructureOverview(signal),
        api.orchestrator.listHosts(signal),
      ]);
      return { overview, hosts };
    },
    'infrastructure-overview',
    30_000,
  );
  const { data, error, loading } = state;

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="Infrastructure"
        description="Development hosts running the Midnight Labs Orchestrator, their capacity and health."
        actions={
          <div className="flex flex-col items-start gap-2 sm:items-end">
            <RefreshBar {...state} onRefresh={state.refresh} intervalSeconds={30} />
            <Link to="/infrastructure/enroll" className="btn btn-primary btn-sm">
              Enroll a host
            </Link>
          </div>
        }
      />
      <InfraNav />
      {loading && <Loading label="Loading infrastructure…" />}
      {!data && error && <ErrorState title="Could not load infrastructure" message={errorMessage(error)} />}
      {data && <OverviewBody overview={data.overview} hosts={data.hosts} />}
      <RecentInfraActivity />
    </div>
  );
}

function OverviewBody({ overview: o, hosts }: { overview: Overview; hosts: Host[] }) {
  return (
    <>
      <ExecutionStateBanner
        remoteExecutionEnabled={o.remote_execution_enabled}
        emergencyStop={o.emergency_stop}
      />

      <section
        aria-label="Infrastructure summary"
        className="my-5 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5"
      >
        <StatTile label="Registered hosts" value={o.hosts.total} />
        <StatTile label="Online" value={o.hosts.online} />
        <StatTile label="Delayed" value={o.hosts.delayed} tone={o.hosts.delayed ? 'warn' : undefined} />
        <StatTile label="Offline" value={o.hosts.offline} tone={o.hosts.offline ? 'bad' : undefined} />
        <StatTile
          label="Available slots"
          value={`${o.slots.available} / ${o.slots.total}`}
          hint="Free execution slots across hosts"
        />
        <StatTile label="Running agents" value={o.running_agents} />
        <StatTile label="Queued jobs" value={o.jobs.queued} to="/orchestrator" />
        <StatTile label="Running jobs" value={o.jobs.running} to="/orchestrator" />
        <StatTile
          label="Failed jobs (recent)"
          value={o.jobs.failed_recent}
          tone={o.jobs.failed_recent ? 'bad' : undefined}
          to="/orchestrator"
        />
        <StatTile
          label="Recovery required"
          value={o.jobs.recovery_required}
          tone={o.jobs.recovery_required ? 'bad' : undefined}
          to="/orchestrator"
        />
      </section>

      <div className="mb-5 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <section className="card" aria-labelledby="util-heading">
          <h2 id="util-heading">Host utilization</h2>
          {o.utilization.length === 0 ? (
            <p className="text-muted">No host has reported resource usage yet.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-4 p-0">
              {o.utilization.map((u) => (
                <li key={u.host_id} data-testid="host-utilization">
                  <Link to={hostLink(u.host_id)} className="font-semibold wrap-anywhere">
                    {u.display_name}
                  </Link>
                  <div className="mt-1 flex flex-col gap-1">
                    <UtilizationBar label="CPU" percent={u.cpu_percent} />
                    <UtilizationBar label="Memory" percent={u.memory_percent} />
                    <UtilizationBar label="Disk" percent={u.disk_percent} />
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <div className="flex min-w-0 flex-col gap-4">
          <section className="card" aria-labelledby="versions-heading">
            <h2 id="versions-heading">Orchestrator versions</h2>
            {o.versions.length === 0 ? (
              <p className="text-muted">No versions reported.</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {o.versions.map((v) => (
                  <li key={v.version} className="flex flex-wrap items-center gap-2" data-testid="version-row">
                    <code className="wrap-anywhere">{v.version}</code>
                    <span className="text-muted">
                      {v.hosts} host{v.hosts === 1 ? '' : 's'}
                    </span>
                    <span className={`badge badge-${v.compatible ? 'good' : 'bad'}`}>
                      {v.compatible ? 'Compatible' : 'Incompatible — upgrade required'}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="card" aria-labelledby="warnings-heading">
            <h2 id="warnings-heading">Configuration warnings</h2>
            {o.warnings.length === 0 ? (
              <p className="text-muted">No configuration warnings.</p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Configuration warnings">
                {o.warnings.map((w, i) => (
                  <li
                    key={`${w.host_id ?? ''}-${i}`}
                    data-testid="infra-warning"
                    className="rounded-control border border-line px-3 py-2 warning-warning"
                  >
                    <span className="wrap-anywhere">{w.message}</span>
                    {w.host_id && (
                      <>
                        {' '}
                        <Link to={hostLink(w.host_id)} className="text-[0.85rem]">
                          View host
                        </Link>
                      </>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </div>

      <section className="card mb-5" aria-labelledby="hosts-heading">
        <h2 id="hosts-heading">Hosts</h2>
        {hosts.length === 0 ? (
          <EmptyState title="No hosts registered">
            <Link to="/infrastructure/enroll">Create an enrollment token</Link> and register the Orchestrator
            on a development machine.
          </EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className={STACKED_TABLE}>
              <thead>
                <tr>
                  <th>Host</th>
                  <th>Status</th>
                  <th>Slots</th>
                  <th>Queued</th>
                  <th>Execution</th>
                  <th>Version</th>
                  <th>Last contact</th>
                </tr>
              </thead>
              <tbody>
                {hosts.map((h) => (
                  <tr key={h.host_id} data-testid="host-row">
                    <td>
                      <Link to={hostLink(h.host_id)} className="font-semibold wrap-anywhere">
                        {h.display_name}
                      </Link>
                      <div className="text-[0.8rem] text-muted wrap-anywhere">
                        {h.hostname} · {h.os}
                      </div>
                    </td>
                    <td>
                      <HostStatusBadge status={h.status} />
                    </td>
                    <td className="tabular-nums">
                      {h.running_jobs} running · {h.available_slots} free of {h.max_concurrent}
                    </td>
                    <td className="tabular-nums">{h.queued_jobs}</td>
                    <td>
                      {h.execution_enabled && h.local_execution_enabled ? (
                        <span className="badge badge-info">Enabled</span>
                      ) : (
                        <span className="badge badge-neutral">
                          {h.execution_enabled ? 'Disabled locally' : 'Disabled'}
                        </span>
                      )}
                    </td>
                    <td>
                      <code className="text-[0.82rem]">{h.orchestrator_version ?? '—'}</code>
                      {!h.version_compatible && <span className="badge badge-bad ml-1">Incompatible</span>}
                    </td>
                    <td title={formatDateTime(h.last_heartbeat_at, 'iso')}>
                      {h.last_heartbeat_at ? relativeTime(h.last_heartbeat_at) : 'Never'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}

function RecentInfraActivity() {
  const api = useApi();
  const state = useAutoRefresh(
    (signal) => api.listActivity({ type: INFRA_ACTIVITY_TYPES, limit: 15 }, signal),
    'infrastructure-activity',
  );
  const items = state.data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby="infra-activity-heading">
      <h2 id="infra-activity-heading">Recent infrastructure activity</h2>
      {state.loading && <Loading label="Loading activity…" />}
      {state.error && !state.data && <p className="text-muted">Activity is unavailable right now.</p>}
      {state.data &&
        (items.length === 0 ? (
          <p className="text-muted">No infrastructure activity yet.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Infrastructure activity">
            {items.map((a) => (
              <li
                key={a.event_id}
                className={`rounded-control border border-line px-3 py-2 warning-${a.severity}`}
              >
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="font-semibold wrap-anywhere">{a.title}</span>
                  <span className="text-[0.8rem] text-muted" title={formatDateTime(a.occurred_at, 'iso')}>
                    {relativeTime(a.occurred_at)}
                  </span>
                </div>
                {a.summary && <div className="text-[0.85rem] text-muted wrap-anywhere">{a.summary}</div>}
              </li>
            ))}
          </ul>
        ))}
      <p className="mt-3 text-[0.85rem]">
        <Link to="/activity">Open the full activity timeline</Link>
      </p>
    </section>
  );
}

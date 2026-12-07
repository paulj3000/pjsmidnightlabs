/**
 * Work-in-progress limits of a project with their current counts (v0.5.1). Shown on the Kanban board and
 * the project overview. Counts come from the server's count items (or are computed when a limit has not
 * been used yet); a limit at capacity is highlighted. Loading failures are shown quietly: this panel is
 * informational and never blocks the page around it.
 */
import { useId } from 'react';
import { Link } from 'react-router';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import type { WipLimitRow } from '../../types/branches';
import { taskLink } from '../../utils/taskLabels';

const SCOPE_LABELS: Record<string, string> = {
  project: 'Project',
  stage: 'Stage',
  agent: 'Agent',
  group: 'Capability group (tasks)',
  host: 'Host',
  agent_profile: 'Agent profile',
  group_jobs: 'Capability group (jobs)',
};

// eslint-disable-next-line react-refresh/only-export-components
export function wipRowLabel(row: WipLimitRow): string {
  const name = row.scope === 'stage' ? row.ref.replace(/_/g, ' ') : (row.name ?? row.ref);
  return row.scope === 'project' ? 'Whole project' : `${SCOPE_LABELS[row.scope] ?? row.scope}: ${name}`;
}

export function WipStatusPanel({ projectId, compact = false }: { projectId: string; compact?: boolean }) {
  const api = useApi();
  const id = useId();
  const state = useLoader((signal) => api.work.getProjectWip(projectId, signal), `wip|${projectId}`);
  const data = state.data;
  if (state.loading) return null;
  if (state.error || !data) {
    return compact ? null : (
      <section className="card" aria-labelledby={`${id}-h`}>
        <h2 id={`${id}-h`}>Work-in-progress limits</h2>
        <p className="text-muted">WIP limits are unavailable right now.</p>
      </section>
    );
  }
  if (compact && data.limits.length === 0) return null;
  return (
    <section className="card" aria-labelledby={`${id}-h`} data-testid="wip-status">
      <h2 id={`${id}-h`}>Work-in-progress limits</h2>
      {data.limits.length === 0 ? (
        <p className="text-muted">
          No WIP limits are configured.{' '}
          <Link to={taskLink('/tasks/settings', projectId)}>Configure limits</Link>
        </p>
      ) : (
        <>
          <ul className="m-0 flex list-none flex-wrap gap-2 p-0 text-[0.88rem]">
            {data.limits.map((row) => (
              <li
                key={`${row.scope}|${row.ref}`}
                className={`badge ${row.at_limit ? 'badge-warn' : 'badge-neutral'}`}
                title={`${row.current} of ${row.limit} ${row.unit}`}
              >
                {wipRowLabel(row)}: {row.current} / {row.limit}
                {row.at_limit ? ' (at limit)' : ''}
              </li>
            ))}
          </ul>
          <p className="mt-2 text-[0.82rem] text-muted">
            In progress means {data.wip_statuses.map((s) => s.replace(/_/g, ' ')).join(', ')}.{' '}
            {data.allow_wip_override
              ? 'Users can override a limit with a reason (audited).'
              : 'Overrides are not allowed in this project.'}
          </p>
        </>
      )}
    </section>
  );
}

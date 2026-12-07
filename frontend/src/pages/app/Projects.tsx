import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { Field } from '../../components/Form';
import { Pager } from '../../components/Pager';
import { FILTER_ROW, PageHeader, ProjectStatusBadge } from '../../components/Platform';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useCursorPager } from '../../hooks/useCursorPager';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useQueryParams } from '../../hooks/useQueryParams';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import { PROJECT_STATUSES, PROJECT_STATUS_LABELS, type ProjectStatus } from '../../types/platform';
import { formatDateTime, relativeTime } from '../../utils/format';

const PAGE_SIZE = 25;

export default function Projects() {
  useDocumentTitle('Projects');
  const api = useApi();
  const [f, setF] = useQueryParams(['q', 'status', 'archived', 'sort'] as const);
  const [creating, setCreating] = useState(false);
  const filterKey = JSON.stringify(f);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.listProjects(
        {
          q: f.q.trim(),
          status: f.status,
          include_archived: f.archived === '1' || f.status === 'archived' ? 'true' : undefined,
          sort: f.sort || 'updated',
          limit: PAGE_SIZE,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  const filtered = !!(f.q || f.status);

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="Projects"
        description="Group repositories and agents. A project's status is set by you — it is never inferred."
        actions={
          <div className="flex flex-col items-end gap-2">
            <button type="button" className="btn btn-primary" onClick={() => setCreating((c) => !c)}>
              {creating ? 'Close' : 'New project'}
            </button>
            <RefreshBar {...state} onRefresh={state.refresh} />
          </div>
        }
      />
      {creating && <CreateProject onCancel={() => setCreating(false)} />}

      <section className="card">
        <div className={FILTER_ROW} role="search">
          <input
            type="search"
            placeholder="Search projects…"
            aria-label="Search projects"
            value={f.q}
            onChange={(e) => setF({ q: e.target.value })}
          />
          <select
            aria-label="Filter by status"
            value={f.status}
            onChange={(e) => setF({ status: e.target.value })}
          >
            <option value="">Any status</option>
            {PROJECT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {PROJECT_STATUS_LABELS[s]}
              </option>
            ))}
          </select>
          <select
            aria-label="Sort projects"
            value={f.sort || 'updated'}
            onChange={(e) => setF({ sort: e.target.value })}
          >
            <option value="updated">Recently updated</option>
            <option value="name">Name</option>
            <option value="created">Recently created</option>
            <option value="status">Status</option>
          </select>
          <label className="flex items-center gap-1.5 text-[0.85rem] text-muted">
            <input
              type="checkbox"
              checked={f.archived === '1'}
              onChange={(e) => setF({ archived: e.target.checked ? '1' : '' })}
            />
            Include archived
          </label>
        </div>

        {loading && <Loading label="Loading projects…" />}
        {error && !data && <ErrorState message={errorMessage(error)} />}
        {data &&
          (data.data.items.length === 0 ? (
            <EmptyState title={filtered ? 'No projects match these filters' : 'No projects yet'}>
              {!filtered && 'Create a project to group repositories and agents and track their status.'}
            </EmptyState>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="table table-hover">
                  <thead>
                    <tr>
                      <th>Project</th>
                      <th>Status</th>
                      <th>Owner</th>
                      <th className="text-right">Repositories</th>
                      <th className="text-right">Agents</th>
                      <th>Updated</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.data.items.map((p) => (
                      <tr key={p.project_id} data-testid="project-row">
                        <td>
                          <Link to={`/projects/${p.project_id}`} className="font-semibold wrap-anywhere">
                            {p.name}
                          </Link>
                          {p.description && (
                            <div className="line-clamp-1 max-w-[420px] text-muted text-[0.82rem]">
                              {p.description}
                            </div>
                          )}
                        </td>
                        <td>
                          <ProjectStatusBadge status={p.status} />
                        </td>
                        <td className="wrap-anywhere">{p.owner ?? <span className="text-muted">—</span>}</td>
                        <td className="text-right tabular-nums">{p.repository_ids.length}</td>
                        <td className="text-right tabular-nums">{p.agent_ids.length}</td>
                        <td title={formatDateTime(p.updated_at)}>{relativeTime(p.updated_at)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager
                page={pager.page}
                hasNext={!!data.pagination?.next_cursor}
                onPrev={pager.prev}
                onNext={() => pager.next(data.pagination?.next_cursor)}
                summary={
                  data.pagination?.total !== undefined ? `${data.pagination.total} projects` : undefined
                }
              />
            </>
          ))}
      </section>
    </div>
  );
}

function CreateProject({ onCancel }: { onCancel: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [status, setStatus] = useState<ProjectStatus>('planning');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const project = await api.createProject({
        name: name.trim(),
        status,
        ...(description.trim() ? { description: description.trim() } : {}),
      });
      navigate(`/projects/${project.project_id}`);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="new-project-heading">
      <h2 id="new-project-heading">New project</h2>
      {error && <Notice kind="error">{error}</Notice>}
      <form onSubmit={submit} className="max-w-[560px]">
        <Field
          label="Project name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={100}
          required
        />
        <div className="field">
          <label htmlFor="new-project-description">Description</label>
          <textarea
            id="new-project-description"
            value={description}
            maxLength={2000}
            rows={3}
            onChange={(e) => setDescription(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="new-project-status">Status</label>
          <select
            id="new-project-status"
            value={status}
            onChange={(e) => setStatus(e.target.value as ProjectStatus)}
          >
            {PROJECT_STATUSES.filter((s) => s !== 'archived').map((s) => (
              <option key={s} value={s}>
                {PROJECT_STATUS_LABELS[s]}
              </option>
            ))}
          </select>
        </div>
        <div className="flex gap-2">
          <button type="submit" className="btn btn-primary" disabled={busy || !name.trim()}>
            Create project
          </button>
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

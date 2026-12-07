import { useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW } from '../../../components/Platform';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { MilestoneSelect } from '../../../components/tasks/MilestoneSelect';
import { TaskPriorityBadge, TaskStatusBadge, TaskTypeBadge } from '../../../components/tasks/TaskBadges';
import { TaskActionError } from '../../../components/tasks/TaskError';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type {
  BulkAction,
  BulkRequest,
  BulkResult,
  SavedView,
  Task,
  TaskPriority,
  TaskStatus,
} from '../../../types/work';
import { formatDateTime, relativeTime } from '../../../utils/format';
import {
  TASK_FILTER_KEYS,
  TASK_PRESETS,
  TASK_PRIORITY_LABELS,
  TASK_STATUS_LABELS,
  TASK_TYPE_LABELS,
  taskLink,
  type TaskFilterKey,
} from '../../../utils/taskLabels';
import { STACKED_TABLE, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

const PAGE_SIZE = 25;
const PARAM_KEYS = [...TASK_FILTER_KEYS, 'sort', 'view'] as const;
type ParamKey = (typeof PARAM_KEYS)[number];
type Filters = Record<ParamKey, string>;

/** Filters the account-wide endpoint (`GET /v1/tasks`) accepts. */
const ACCOUNT_FILTERS: TaskFilterKey[] = ['status', 'assigned_agent_id', 'assigned_developer'];

const SORTS: Array<{ value: string; label: string }> = [
  { value: '', label: 'Recently updated' },
  { value: 'priority', label: 'Priority' },
  { value: 'created_at', label: 'Created' },
  { value: 'due_date', label: 'Due date' },
  { value: 'number', label: 'Number' },
  { value: 'status', label: 'Status' },
];

function toggleCsv(csv: string, value: string, on: boolean): string {
  const set = new Set(csv ? csv.split(',') : []);
  if (on) set.add(value);
  else set.delete(value);
  return [...set].join(',');
}

/** URL-backed filters with preset (`?view=`) support: explicit parameters take precedence over the preset. */
function useTaskFilters() {
  const [params, setParams] = useSearchParams();
  const raw = Object.fromEntries(PARAM_KEYS.map((k) => [k, params.get(k) ?? ''])) as Filters;
  const preset = TASK_PRESETS.find((p) => p.id === raw.view);
  const effective = { ...raw };
  if (preset) {
    for (const [k, v] of Object.entries(preset.filters)) {
      const key = k as ParamKey;
      if (!effective[key] && v) effective[key] = v;
    }
  }
  const set = (patch: Partial<Filters>, { keepView = false }: { keepView?: boolean } = {}) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        // Editing a filter turns the preset into explicit filters, so nothing changes under the user.
        if (!keepView && next.get('view')) {
          const p = TASK_PRESETS.find((x) => x.id === next.get('view'));
          for (const [k, v] of Object.entries(p?.filters ?? {})) if (v && !next.get(k)) next.set(k, v);
          next.delete('view');
        }
        for (const [k, v] of Object.entries(patch)) {
          if (v) next.set(k, v);
          else next.delete(k);
        }
        return next;
      },
      { replace: true },
    );
  /** Replaces all filters (saved views and presets). */
  const replace = (values: Partial<Filters>) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams();
        for (const keep of ['project', 'scope']) {
          const v = prev.get(keep);
          if (v) next.set(keep, v);
        }
        for (const [k, v] of Object.entries(values)) if (v) next.set(k, v);
        return next;
      },
      { replace: true },
    );
  return { raw, effective, preset, set, replace, all: params.get('scope') === 'all' };
}

export default function TaskList() {
  useDocumentTitle('Task list');
  const { projectId } = useQaProject();
  const { all } = useTaskFilters();
  return (
    <TaskPage
      title="Task list"
      description={
        all
          ? 'Tasks across all your projects (status, agent and developer filters).'
          : 'Search, filter, sort and update tasks in bulk.'
      }
      actions={
        !all && (
          <Link className="btn btn-primary" to={taskLink('/tasks/new', projectId)}>
            New task
          </Link>
        )
      }
    >
      <TaskListBody />
    </TaskPage>
  );
}

function TaskListBody() {
  const api = useApi();
  const { projectId } = useQaProject();
  const { raw, effective: f, preset, set, replace, all } = useTaskFilters();
  const filterKey = JSON.stringify([all ? '*' : projectId, f]);
  const pager = useCursorPager(filterKey);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const query: Record<string, string | number | undefined> = { limit: PAGE_SIZE, cursor: pager.cursor };
  const allowed: readonly string[] = all ? ACCOUNT_FILTERS : TASK_FILTER_KEYS;
  for (const k of allowed) {
    const v = f[k as ParamKey].trim();
    if (v) query[k] = v;
  }
  if (!all && f.sort) query.sort = f.sort;

  const state = useAutoRefresh(
    (signal) =>
      all ? api.work.listAccountTasks(query, signal) : api.work.listTasks(projectId, query, signal),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  const items = data?.data.items ?? [];
  const statuses = f.status ? f.status.split(',') : [];
  const filtered = PARAM_KEYS.some((k) => k !== 'sort' && !!f[k]);

  const toggle = (id: string, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  const visibleSelected = items.filter((t) => selected.has(t.task_id));
  const allOnPage = items.length > 0 && visibleSelected.length === items.length;

  return (
    <>
      <nav aria-label="Preset views" className="mb-3 flex flex-wrap gap-2">
        <button
          type="button"
          className={`btn btn-sm ${!raw.view && !filtered ? 'btn-primary' : 'btn-secondary'}`}
          aria-pressed={!raw.view && !filtered}
          onClick={() => replace({})}
        >
          All tasks
        </button>
        {TASK_PRESETS.map((p) => (
          <button
            key={p.id}
            type="button"
            title={p.description}
            className={`btn btn-sm ${raw.view === p.id ? 'btn-primary' : 'btn-secondary'}`}
            aria-pressed={raw.view === p.id}
            onClick={() => replace({ view: p.id })}
          >
            {p.label}
          </button>
        ))}
      </nav>
      {preset && <p className="text-[0.88rem] text-muted">{preset.description}</p>}
      {all && (
        <Notice>
          Showing tasks from every project. Open a task to change it; bulk actions and saved views work per
          project.
        </Notice>
      )}

      {!all && <SavedViews projectId={projectId} filters={f} onApply={replace} />}

      <section className="card" aria-label="Task list">
        <div className={FILTER_ROW} role="search">
          <input
            type="search"
            aria-label="Search tasks"
            placeholder="Search title, number, description…"
            value={f.q}
            disabled={all}
            onChange={(e) => set({ q: e.target.value })}
          />
          {!all && (
            <>
              <select aria-label="Type" value={f.type} onChange={(e) => set({ type: e.target.value })}>
                <option value="">Any type</option>
                {Object.entries(TASK_TYPE_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
              <select
                aria-label="Priority"
                value={f.priority}
                onChange={(e) => set({ priority: e.target.value })}
              >
                <option value="">Any priority</option>
                {Object.entries(TASK_PRIORITY_LABELS).map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
              <select aria-label="Sort tasks" value={f.sort} onChange={(e) => set({ sort: e.target.value })}>
                {SORTS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </>
          )}
          <RefreshBar {...state} onRefresh={state.refresh} />
        </div>
        <details className="mb-4" open={filtered && !preset}>
          <summary className="cursor-pointer text-[0.9rem]">
            More filters{statuses.length > 0 && ` (${statuses.length} statuses selected)`}
          </summary>
          <div className="mt-2 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <input
              aria-label="Agent"
              placeholder="Agent id…"
              value={f.assigned_agent_id}
              onChange={(e) => set({ assigned_agent_id: e.target.value })}
            />
            <input
              aria-label="Developer"
              placeholder="Developer…"
              value={f.assigned_developer}
              onChange={(e) => set({ assigned_developer: e.target.value })}
            />
            {!all && (
              <>
                <input
                  aria-label="Subsystem"
                  placeholder="Subsystem…"
                  value={f.subsystem}
                  onChange={(e) => set({ subsystem: e.target.value })}
                />
                <MilestoneSelect
                  compact
                  projectId={projectId}
                  value={f.milestone_id}
                  emptyLabel="Any milestone"
                  onChange={(v) => set({ milestone_id: v })}
                />
                <input
                  aria-label="Repository"
                  placeholder="owner/repo…"
                  value={f.repository}
                  onChange={(e) => set({ repository: e.target.value })}
                />
                <input
                  aria-label="Label"
                  placeholder="Label…"
                  value={f.label}
                  onChange={(e) => set({ label: e.target.value })}
                />
                <label className="flex items-center gap-1.5 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={f.blocked === 'true'}
                    onChange={(e) => set({ blocked: e.target.checked ? 'true' : '' })}
                  />
                  Blocked only
                </label>
                <label className="flex items-center gap-1.5 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={f.include_archived === 'true'}
                    onChange={(e) => set({ include_archived: e.target.checked ? 'true' : '' })}
                  />
                  Include archived
                </label>
              </>
            )}
          </div>
          <fieldset className="mt-3">
            <legend className="font-semibold">Status</legend>
            <div className="flex flex-wrap gap-x-3 gap-y-1">
              {Object.entries(TASK_STATUS_LABELS).map(([v, l]) => (
                <label key={v} className="flex items-center gap-1 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={statuses.includes(v)}
                    onChange={(e) => set({ status: toggleCsv(f.status, v, e.target.checked) })}
                  />
                  {l}
                </label>
              ))}
            </div>
          </fieldset>
        </details>

        {!all && visibleSelected.length > 0 && (
          <BulkBar
            projectId={projectId}
            tasks={visibleSelected}
            onDone={() => {
              state.refresh();
            }}
            onClear={() => setSelected(new Set())}
          />
        )}

        {loading && <Loading label="Loading tasks…" />}
        {error && !data && <ErrorState message={errorMessage(error)} />}
        {data &&
          (items.length === 0 ? (
            <EmptyState title={filtered ? 'No tasks match these filters' : 'No tasks yet'}>
              {!filtered && !all && <Link to={taskLink('/tasks/new', projectId)}>Create the first task</Link>}
            </EmptyState>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className={STACKED_TABLE}>
                  <thead>
                    <tr>
                      {!all && (
                        <th scope="col">
                          <input
                            type="checkbox"
                            aria-label="Select all tasks on this page"
                            checked={allOnPage}
                            onChange={(e) =>
                              setSelected((prev) => {
                                const next = new Set(prev);
                                for (const t of items) {
                                  if (e.target.checked) next.add(t.task_id);
                                  else next.delete(t.task_id);
                                }
                                return next;
                              })
                            }
                          />
                        </th>
                      )}
                      <th scope="col">Task</th>
                      <th scope="col">Status</th>
                      <th scope="col">Priority</th>
                      <th scope="col">Type</th>
                      <th scope="col">Assignee</th>
                      <th scope="col">Updated</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((t) => (
                      <TaskRow
                        key={t.task_id}
                        task={t}
                        selectable={!all}
                        selected={selected.has(t.task_id)}
                        onSelect={(on) => toggle(t.task_id, on)}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
              <Pager
                page={pager.page}
                hasNext={!!data.pagination?.next_cursor}
                onPrev={pager.prev}
                onNext={() => pager.next(data.pagination?.next_cursor)}
                summary={`${items.length} shown`}
              />
            </>
          ))}
      </section>
    </>
  );
}

function TaskRow({
  task: t,
  selectable,
  selected,
  onSelect,
}: {
  task: Task;
  selectable: boolean;
  selected: boolean;
  onSelect: (on: boolean) => void;
}) {
  return (
    <tr data-testid="task-row">
      {selectable && (
        <td>
          <input
            type="checkbox"
            aria-label={`Select ${t.key}`}
            checked={selected}
            onChange={(e) => onSelect(e.target.checked)}
          />
        </td>
      )}
      <td>
        <span className="mr-2 text-[0.8rem] text-muted">{t.key}</span>
        <Link
          to={taskLink(`/tasks/${encodeURIComponent(t.task_id)}`, t.project_id)}
          className="font-semibold wrap-anywhere"
        >
          {t.title}
        </Link>
        {t.labels.length > 0 && (
          <div className="mt-0.5 flex flex-wrap gap-1">
            {t.labels.map((l) => (
              <span key={l} className="badge badge-outline-muted">
                {l}
              </span>
            ))}
          </div>
        )}
        {t.status === 'blocked' && t.blocked_reason && (
          <div className="text-[0.82rem] text-warn wrap-anywhere">Blocked: {t.blocked_reason}</div>
        )}
      </td>
      <td>
        <TaskStatusBadge status={t.status} />
      </td>
      <td>
        <TaskPriorityBadge priority={t.priority} />
      </td>
      <td>
        <TaskTypeBadge type={t.type} />
      </td>
      <td className="wrap-anywhere">
        {t.assigned_developer || t.assigned_agent_id || t.assigned_agent_group || (
          <span className="text-muted">—</span>
        )}
      </td>
      <td title={formatDateTime(t.updated_at)}>{relativeTime(t.updated_at)}</td>
    </tr>
  );
}

// ---------------------------------------------------------------- saved views

function SavedViews({
  projectId,
  filters,
  onApply,
}: {
  projectId: string;
  filters: Filters;
  onApply: (values: Partial<Filters>) => void;
}) {
  const api = useApi();
  const views = useLoader((signal) => api.work.listViews(projectId, signal), `views|${projectId}`);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState('');

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const saved: SavedView['filters'] = {};
      for (const k of TASK_FILTER_KEYS) if (filters[k]) saved[k] = filters[k];
      await api.work.createView(projectId, {
        name: name.trim(),
        filters: saved,
        sort: filters.sort || null,
        layout: 'list',
      });
      setName('');
      setMessage(`Saved view “${name.trim()}”.`);
      views.reload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function remove(view: SavedView) {
    setError(null);
    try {
      await api.work.deleteView(projectId, view.view_id);
      setMessage(`Deleted view “${view.name}”.`);
      views.reload();
    } catch (err) {
      setError(err);
    }
  }

  return (
    <details className="card mb-4">
      <summary className="cursor-pointer font-semibold">
        Saved views{views.data ? ` (${views.data.length})` : ''}
      </summary>
      <div className="mt-3">
        {views.error && <p className="text-muted">Saved views could not be loaded.</p>}
        {views.data && views.data.length === 0 && <p className="text-muted">No saved views yet.</p>}
        {views.data && views.data.length > 0 && (
          <ul className="m-0 mb-3 flex list-none flex-col gap-1 p-0">
            {views.data.map((v) => (
              <li key={v.view_id} className="flex flex-wrap items-center gap-2" data-testid="saved-view">
                <button
                  type="button"
                  className="btn btn-ghost btn-sm wrap-anywhere"
                  onClick={() => onApply({ ...(v.filters as Partial<Filters>), sort: v.sort ?? '' })}
                >
                  {v.name}
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm text-bad"
                  aria-label={`Delete view ${v.name}`}
                  onClick={() => void remove(v)}
                >
                  Delete
                </button>
              </li>
            ))}
          </ul>
        )}
        <form onSubmit={save} className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="field mb-0!">
            <label htmlFor="new-view-name">Save current filters as</label>
            <input id="new-view-name" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} />
          </div>
          <button type="submit" className="btn btn-secondary" disabled={busy || !name.trim()}>
            Save view
          </button>
        </form>
        <TaskActionError error={error} />
        <p className="sr-only" aria-live="polite">
          {message}
        </p>
      </div>
    </details>
  );
}

// ---------------------------------------------------------------- bulk actions

const BULK_ACTIONS: Array<{ value: BulkAction; label: string }> = [
  { value: 'transition', label: 'Change status' },
  { value: 'assign', label: 'Assign' },
  { value: 'set_priority', label: 'Set priority' },
  { value: 'set_milestone', label: 'Set milestone' },
  { value: 'add_labels', label: 'Add labels' },
  { value: 'remove_labels', label: 'Remove labels' },
  { value: 'archive', label: 'Archive' },
];

function BulkBar({
  projectId,
  tasks,
  onDone,
  onClear,
}: {
  projectId: string;
  tasks: Task[];
  onDone: () => void;
  onClear: () => void;
}) {
  const api = useApi();
  const [action, setAction] = useState<BulkAction>('transition');
  const [to, setTo] = useState<TaskStatus>('ready_for_development');
  const [developer, setDeveloper] = useState('');
  const [agent, setAgent] = useState('');
  const [priority, setPriority] = useState<TaskPriority>('medium');
  const [milestone, setMilestone] = useState('');
  const [labels, setLabels] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<{ result: BulkResult; keys: Record<string, string> } | null>(null);

  async function apply(e: FormEvent) {
    e.preventDefault();
    const input: BulkRequest = { task_ids: tasks.map((t) => t.task_id).slice(0, 100), action };
    if (action === 'transition') input.to = to;
    if (action === 'assign') {
      input.assigned_developer = developer.trim() || null;
      input.assigned_agent_id = agent.trim() || null;
    }
    if (action === 'set_priority') input.priority = priority;
    if (action === 'set_milestone') input.milestone_id = milestone || null;
    if (action === 'add_labels' || action === 'remove_labels')
      input.labels = labels
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const res = await api.work.bulk(projectId, input);
      setResult({ result: res, keys: Object.fromEntries(tasks.map((t) => [t.task_id, t.key])) });
      onDone();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="mb-4 rounded-control border border-line p-3" aria-label="Bulk actions">
      <form onSubmit={apply} className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-end">
        <strong className="self-center">{tasks.length} selected</strong>
        <div className="field mb-0!">
          <label htmlFor="bulk-action">Bulk action</label>
          <select id="bulk-action" value={action} onChange={(e) => setAction(e.target.value as BulkAction)}>
            {BULK_ACTIONS.map((a) => (
              <option key={a.value} value={a.value}>
                {a.label}
              </option>
            ))}
          </select>
        </div>
        {action === 'transition' && (
          <div className="field mb-0!">
            <label htmlFor="bulk-to">New status</label>
            <select id="bulk-to" value={to} onChange={(e) => setTo(e.target.value as TaskStatus)}>
              {Object.entries(TASK_STATUS_LABELS)
                .filter(([v]) => v !== 'verified' && v !== 'completed' && v !== 'blocked')
                .map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
            </select>
          </div>
        )}
        {action === 'assign' && (
          <>
            <div className="field mb-0!">
              <label htmlFor="bulk-dev">Developer</label>
              <input id="bulk-dev" value={developer} onChange={(e) => setDeveloper(e.target.value)} />
            </div>
            <div className="field mb-0!">
              <label htmlFor="bulk-agent">Agent id</label>
              <input id="bulk-agent" value={agent} onChange={(e) => setAgent(e.target.value)} />
            </div>
          </>
        )}
        {action === 'set_priority' && (
          <div className="field mb-0!">
            <label htmlFor="bulk-priority">Priority</label>
            <select
              id="bulk-priority"
              value={priority}
              onChange={(e) => setPriority(e.target.value as TaskPriority)}
            >
              {Object.entries(TASK_PRIORITY_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </div>
        )}
        {action === 'set_milestone' && (
          <MilestoneSelect projectId={projectId} value={milestone} onChange={setMilestone} />
        )}
        {(action === 'add_labels' || action === 'remove_labels') && (
          <div className="field mb-0!">
            <label htmlFor="bulk-labels">Labels (comma separated)</label>
            <input id="bulk-labels" value={labels} onChange={(e) => setLabels(e.target.value)} />
          </div>
        )}
        <button type="submit" className="btn btn-primary" disabled={busy}>
          Apply to {tasks.length}
        </button>
        <button type="button" className="btn btn-secondary" onClick={onClear}>
          Clear selection
        </button>
      </form>
      <p className="mt-1 text-[0.82rem] text-muted">
        Verification and completion need evidence and are done on each task, never in bulk.
      </p>
      <TaskActionError error={error} />
      {result && (
        <div role="status" aria-live="polite" className="mt-2" data-testid="bulk-result">
          <p>
            {result.result.succeeded} succeeded, {result.result.failed} failed.
          </p>
          <ul className="m-0 list-none p-0 text-[0.88rem]">
            {result.result.results.map((r) => (
              <li key={r.task_id} className={r.ok ? 'text-good' : 'text-bad'}>
                {result.keys[r.task_id] ?? r.task_id}: {r.ok ? 'updated' : (r.error?.message ?? 'failed')}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

/**
 * Dependencies of one task: what it waits for (prerequisites) and what waits for it (dependents).
 * Prerequisites can be added (same project or another project of the account) and removed. Cycles are
 * rejected by the API (409 dependency_cycle) and the cycle path is shown.
 */
import { useId, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { useQaProject } from '../../pages/app/qa/useQaProject';
import { useApi } from '../../services/ApiContext';
import type { DependencyType, Task, TaskDependency, TaskDetail } from '../../types/work';
import { DEPENDENCY_TYPE_LABELS, taskLink } from '../../utils/taskLabels';
import { SatisfiedBadge, TaskStatusBadge } from './TaskBadges';
import { TaskActionError } from './TaskError';

export function DependenciesPanel({
  task,
  projectId,
  onReload,
}: {
  task: TaskDetail;
  projectId: string;
  onReload: () => void;
}) {
  const id = useId();
  const api = useApi();
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const deps = task.dependencies ?? { prerequisites: [], dependents: [] };

  async function remove(dep: TaskDependency) {
    setBusy(dep.task.task_id);
    setError(null);
    try {
      await api.work.removeDependency(projectId, task.task_id, dep.task.task_id);
      onReload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>Dependencies</h2>
      {task.blocked_by?.length > 0 && (
        <p className="text-warn" data-testid="blocked-by">
          Waiting on {task.blocked_by.map((b) => b.key).join(', ')} before development can start.
        </p>
      )}
      <h3 className="text-[1rem]">This task depends on</h3>
      <DependencyList
        items={deps.prerequisites}
        empty="No prerequisites."
        busy={busy}
        onRemove={(d) => void remove(d)}
      />
      <h3 className="mt-3 text-[1rem]">Tasks that depend on this one</h3>
      <DependencyList items={deps.dependents} empty="Nothing depends on this task." />
      <AddDependency task={task} projectId={projectId} onAdded={onReload} />
      <TaskActionError error={error} onReload={onReload} />
    </section>
  );
}

function DependencyList({
  items,
  empty,
  busy,
  onRemove,
}: {
  items: TaskDependency[];
  empty: string;
  busy?: string | null;
  onRemove?: (dep: TaskDependency) => void;
}) {
  if (items.length === 0) return <p className="text-muted">{empty}</p>;
  return (
    <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
      {items.map((d) => (
        <li
          key={`${d.task.task_id}-${d.type}`}
          className="flex flex-wrap items-center gap-2"
          data-testid="dependency"
        >
          <span className="badge badge-neutral">{DEPENDENCY_TYPE_LABELS[d.type] ?? d.type}</span>
          <span className="text-[0.8rem] text-muted">{d.task.key}</span>
          <Link
            to={taskLink(`/tasks/${encodeURIComponent(d.task.task_id)}`, d.task.project_id)}
            className="wrap-anywhere"
          >
            {d.task.title}
          </Link>
          <TaskStatusBadge status={d.task.status} />
          {d.type !== 'related' && <SatisfiedBadge satisfied={d.satisfied} />}
          {d.cross_project && <span className="badge badge-outline-muted">Other project</span>}
          {onRemove && (
            <button
              type="button"
              className="btn btn-ghost btn-sm text-bad"
              disabled={busy === d.task.task_id}
              aria-label={`Remove dependency on ${d.task.key}`}
              onClick={() => onRemove(d)}
            >
              Remove
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}

function AddDependency({
  task,
  projectId,
  onAdded,
}: {
  task: TaskDetail;
  projectId: string;
  onAdded: () => void;
}) {
  const api = useApi();
  const id = useId();
  const { projects } = useQaProject();
  const [type, setType] = useState<DependencyType>('prerequisite');
  const [targetProject, setTargetProject] = useState(projectId);
  const [q, setQ] = useState('');
  const [results, setResults] = useState<Task[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState('');

  async function search(e: FormEvent) {
    e.preventDefault();
    setSearching(true);
    setError(null);
    try {
      const res = await api.work.listTasks(targetProject, { q: q.trim() || undefined, limit: 10 });
      setResults(res.data.items.filter((t) => t.task_id !== task.task_id));
    } catch (err) {
      setError(err);
    } finally {
      setSearching(false);
    }
  }

  async function add(target: Task) {
    setBusy(true);
    setError(null);
    setMessage('');
    try {
      await api.work.addDependency(projectId, task.task_id, {
        task_id: target.task_id,
        project_id: target.project_id !== projectId ? target.project_id : undefined,
        type,
      });
      setResults(null);
      setQ('');
      setMessage(`Added ${DEPENDENCY_TYPE_LABELS[type].toLowerCase()} ${target.key}.`);
      onAdded();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-4 border-t border-line pt-3">
      <h3 className="text-[1rem]">Add a dependency</h3>
      <form onSubmit={search} className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-end">
        <div className="field mb-0!">
          <label htmlFor={`${id}-type`}>Dependency type</label>
          <select id={`${id}-type`} value={type} onChange={(e) => setType(e.target.value as DependencyType)}>
            <option value="prerequisite">Prerequisite (this task waits for it)</option>
            <option value="blocks">Blocked by (this task waits for it)</option>
            <option value="related">Related (no gating)</option>
          </select>
        </div>
        {projects && projects.length > 1 && (
          <div className="field mb-0!">
            <label htmlFor={`${id}-project`}>Project</label>
            <select
              id={`${id}-project`}
              value={targetProject}
              onChange={(e) => {
                setTargetProject(e.target.value);
                setResults(null);
              }}
            >
              {projects.map((p) => (
                <option key={p.project_id} value={p.project_id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
        )}
        <div className="field mb-0! flex-1">
          <label htmlFor={`${id}-q`}>Find task</label>
          <input
            id={`${id}-q`}
            type="search"
            placeholder="Title or TASK-number"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
        <button type="submit" className="btn btn-secondary" disabled={searching}>
          Find
        </button>
      </form>
      {results && (
        <ul className="mt-2 flex list-none flex-col gap-1 p-0" aria-label="Matching tasks">
          {results.length === 0 && <li className="text-muted">No matching tasks.</li>}
          {results.map((t) => (
            <li key={t.task_id} className="flex flex-wrap items-center gap-2">
              <span className="text-[0.8rem] text-muted">{t.key}</span>
              <span className="wrap-anywhere">{t.title}</span>
              <button
                type="button"
                className="btn btn-primary btn-sm"
                disabled={busy}
                aria-label={`Add ${t.key} as dependency`}
                onClick={() => void add(t)}
              >
                Add
              </button>
            </li>
          ))}
        </ul>
      )}
      <TaskActionError error={error} />
      <p role="status" aria-live="polite" className={message ? 'text-good' : 'sr-only'}>
        {message}
      </p>
    </div>
  );
}

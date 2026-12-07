/**
 * Kanban board. Cards move between status columns by native drag and drop or, for keyboard and screen
 * reader users, with the "Move to" select on each card. Every move is a server transition with the
 * card's version (optimistic concurrency): on a 409 the board reloads and explains what happened, so
 * nothing is overwritten silently. Results are announced through an aria-live region.
 */
import { useRef, useState, type DragEvent, type FormEvent } from 'react';
import { Link } from 'react-router';
import { FILTER_ROW } from '../../../components/Platform';
import { RefreshBar } from '../../../components/RefreshBar';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { TaskPriorityBadge } from '../../../components/tasks/TaskBadges';
import { isVersionConflict, taskErrorText } from '../../../components/tasks/TaskError';
import { WipStatusPanel } from '../../../components/tasks/WipStatusPanel';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import { BOARD_COLUMNS, type DependencyGraph, type Task, type TaskStatus } from '../../../types/work';
import {
  TASK_PRIORITY_LABELS,
  TASK_STATUS_LABELS,
  policyTransitions,
  taskLink,
} from '../../../utils/taskLabels';
import { useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

const BOARD_LIMIT = 100;

export default function TaskBoard() {
  useDocumentTitle('Task board');
  const { projectId } = useQaProject();
  return (
    <TaskPage
      title="Task board"
      description="Drag a card to another column, or use its “Move to” menu, to change its status."
      actions={
        <Link className="btn btn-primary" to={taskLink('/tasks/new', projectId)}>
          New task
        </Link>
      }
    >
      <Board />
    </TaskPage>
  );
}

interface Announcement {
  kind: 'success' | 'error';
  text: string;
}

function Board() {
  const api = useApi();
  const { projectId } = useQaProject();
  const [f, setF] = useQueryParams([
    'q',
    'priority',
    'assigned_agent_id',
    'assigned_developer',
    'milestone_id',
  ] as const);
  const key = JSON.stringify([projectId, f]);
  const state = useAutoRefresh(
    (signal) =>
      api.work.listTasks(
        projectId,
        {
          limit: BOARD_LIMIT,
          sort: 'priority',
          q: f.q.trim() || undefined,
          priority: f.priority || undefined,
          assigned_agent_id: f.assigned_agent_id.trim() || undefined,
          assigned_developer: f.assigned_developer.trim() || undefined,
          milestone_id: f.milestone_id.trim() || undefined,
        },
        signal,
      ),
    key,
  );
  const settings = useLoader((signal) => api.work.getSettings(projectId, signal), `settings|${projectId}`);
  const graph = useLoader(
    (signal) => api.work.getDependencyGraph(projectId, signal),
    `graph|${projectId}|${state.lastUpdated?.getTime() ?? 0}`,
  );

  const [moved, setMoved] = useState<{ base: unknown; map: Record<string, Task> }>({ base: null, map: {} });
  const [busy, setBusy] = useState<string | null>(null);
  const [announcement, setAnnouncement] = useState<Announcement | null>(null);
  const [blocking, setBlocking] = useState<Task | null>(null);
  const [dragging, setDragging] = useState<Task | null>(null);
  const dragRef = useRef<Task | null>(null);

  const { data, error, loading } = state;
  const overrides = moved.base === data ? moved.map : {};
  const tasks = (data?.data.items ?? []).map((t) => overrides[t.task_id] ?? t);
  const openPrereqs = unsatisfiedCounts(graph.data);

  const allowedFrom = (status: TaskStatus) => policyTransitions(status, settings.data);

  async function move(task: Task, to: TaskStatus, reason?: string) {
    if (to === task.status) return;
    if (!allowedFrom(task.status).includes(to)) {
      setAnnouncement({
        kind: 'error',
        text: `${task.key} cannot move from ${TASK_STATUS_LABELS[task.status]} to ${TASK_STATUS_LABELS[to]}: the workflow does not allow it.`,
      });
      return;
    }
    if (to === 'blocked' && !reason) {
      setBlocking(task);
      return;
    }
    setBusy(task.task_id);
    setAnnouncement(null);
    try {
      const updated = await api.work.transitionTask(projectId, task.task_id, {
        to,
        reason,
        expected_version: task.version,
      });
      setMoved((prev) => ({
        base: data,
        map: { ...(prev.base === data ? prev.map : {}), [task.task_id]: updated },
      }));
      setAnnouncement({
        kind: 'success',
        text: `Moved ${task.key} to ${TASK_STATUS_LABELS[updated.status] ?? updated.status}.`,
      });
      state.refresh();
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        state.refresh();
        setAnnouncement({
          kind: 'error',
          text: isVersionConflict(err)
            ? `${task.key} was changed by someone else, so it was not moved. The board has been reloaded with the latest data; nothing was overwritten. Check the card and try again.`
            : `${task.key} was not moved. ${taskErrorText(err)} The board has been reloaded.`,
        });
      } else {
        setAnnouncement({ kind: 'error', text: `${task.key} was not moved. ${taskErrorText(err)}` });
      }
    } finally {
      setBusy(null);
    }
  }

  function onDragStart(e: DragEvent, task: Task) {
    dragRef.current = task;
    setDragging(task);
    try {
      e.dataTransfer?.setData('text/plain', task.task_id);
      if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move';
    } catch {
      /* some environments have no DataTransfer; the ref carries the card */
    }
  }

  function onDragEnd() {
    dragRef.current = null;
    setDragging(null);
  }

  function onDrop(e: DragEvent, to: TaskStatus) {
    e.preventDefault();
    const task = dragRef.current;
    dragRef.current = null;
    setDragging(null);
    if (task) void move(task, to);
  }

  if (loading) return <Loading label="Loading board…" />;
  if (error && !data) return <ErrorState title="Could not load tasks" message={errorMessage(error)} />;

  return (
    <>
      <WipStatusPanel projectId={projectId} compact />
      <div className={FILTER_ROW} role="search">
        <input
          type="search"
          aria-label="Search tasks"
          placeholder="Search tasks…"
          value={f.q}
          onChange={(e) => setF({ q: e.target.value })}
        />
        <select aria-label="Priority" value={f.priority} onChange={(e) => setF({ priority: e.target.value })}>
          <option value="">Any priority</option>
          {Object.entries(TASK_PRIORITY_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        <input
          aria-label="Agent"
          placeholder="Agent id…"
          value={f.assigned_agent_id}
          onChange={(e) => setF({ assigned_agent_id: e.target.value })}
        />
        <input
          aria-label="Developer"
          placeholder="Developer…"
          value={f.assigned_developer}
          onChange={(e) => setF({ assigned_developer: e.target.value })}
        />
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>

      <div aria-live="assertive" role="status" data-testid="board-announcer" className="min-h-[1.5rem]">
        {announcement && (
          <Notice kind={announcement.kind === 'success' ? 'success' : 'error'}>{announcement.text}</Notice>
        )}
      </div>

      {blocking && (
        <BlockReasonForm
          task={blocking}
          onCancel={() => setBlocking(null)}
          onSubmit={(reason) => {
            const task = blocking;
            setBlocking(null);
            void move(task, 'blocked', reason);
          }}
        />
      )}

      {data?.pagination?.next_cursor && (
        <p className="text-[0.88rem] text-muted">
          Showing the first {BOARD_LIMIT} tasks. Narrow the filters, or use the{' '}
          <Link to={taskLink('/tasks/list', projectId)}>task list</Link>, to see the rest.
        </p>
      )}

      <div
        className="flex snap-x gap-3 overflow-x-auto pb-3"
        role="list"
        aria-label="Board columns"
        data-testid="board"
      >
        {BOARD_COLUMNS.map((status) => {
          const cards = tasks.filter((t) => t.status === status);
          const limit = settings.data?.wip_limits?.[status];
          const canDrop = !!dragging && allowedFrom(dragging.status).includes(status);
          return (
            <section
              key={status}
              role="listitem"
              aria-labelledby={`col-${status}`}
              data-testid={`column-${status}`}
              className={`flex w-[270px] flex-none snap-start flex-col rounded-card border bg-card p-2 ${
                canDrop ? 'border-accent' : 'border-line'
              }`}
              onDragOver={(e) => {
                if (dragRef.current) e.preventDefault();
              }}
              onDrop={(e) => onDrop(e, status)}
            >
              <h2 id={`col-${status}`} className="m-0 mb-2 flex items-center justify-between text-[0.95rem]">
                <span>{TASK_STATUS_LABELS[status]}</span>
                <span
                  className={`text-[0.8rem] ${limit !== undefined && cards.length > limit ? 'text-bad' : 'text-muted'}`}
                >
                  {cards.length}
                  {limit !== undefined && ` / ${limit} limit`}
                </span>
              </h2>
              <ul className="m-0 flex min-h-[3rem] list-none flex-col gap-2 p-0">
                {cards.map((t) => (
                  <BoardCard
                    key={t.task_id}
                    task={t}
                    projectId={projectId}
                    busy={busy === t.task_id}
                    openPrerequisites={openPrereqs[t.task_id] ?? 0}
                    targets={allowedFrom(t.status)}
                    onMove={(to) => void move(t, to)}
                    onDragStart={(e) => onDragStart(e, t)}
                    onDragEnd={onDragEnd}
                  />
                ))}
              </ul>
            </section>
          );
        })}
      </div>
      {error && data && (
        <p className="text-[0.85rem] text-warn">The last refresh failed; showing earlier data.</p>
      )}
    </>
  );
}

/** Number of unsatisfied gating prerequisites per task, from the dependency graph (when it loaded). */
function unsatisfiedCounts(graph: DependencyGraph | undefined): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const e of graph?.edges ?? []) {
    if (e.type !== 'related' && !e.satisfied) counts[e.to] = (counts[e.to] ?? 0) + 1; // edges: prerequisite → dependent
  }
  return counts;
}

function BoardCard({
  task: t,
  projectId,
  busy,
  openPrerequisites,
  targets,
  onMove,
  onDragStart,
  onDragEnd,
}: {
  task: Task;
  projectId: string;
  busy: boolean;
  openPrerequisites: number;
  targets: TaskStatus[];
  onMove: (to: TaskStatus) => void;
  onDragStart: (e: DragEvent) => void;
  onDragEnd: () => void;
}) {
  const selectId = `move-${t.task_id}`;
  return (
    <li
      draggable={!busy}
      onDragStart={onDragStart}
      onDragEnd={onDragEnd}
      data-testid="board-card"
      data-task-id={t.task_id}
      aria-busy={busy}
      className="cursor-grab rounded-control border border-line bg-bg p-2 shadow-card active:cursor-grabbing"
    >
      <div className="mb-1 flex items-center justify-between gap-2">
        <span className="text-[0.78rem] text-muted">{t.key}</span>
        <TaskPriorityBadge priority={t.priority} />
      </div>
      <Link
        to={taskLink(`/tasks/${encodeURIComponent(t.task_id)}`, projectId)}
        className="block font-semibold wrap-anywhere"
      >
        {t.title}
      </Link>
      {(t.assigned_developer || t.assigned_agent_id) && (
        <div className="mt-1 text-[0.8rem] text-muted wrap-anywhere">
          {t.assigned_developer || t.assigned_agent_id}
        </div>
      )}
      {t.status === 'blocked' && t.blocked_reason && (
        <div className="mt-1 text-[0.8rem] text-warn wrap-anywhere">Blocked: {t.blocked_reason}</div>
      )}
      {openPrerequisites > 0 && (
        <span className="badge badge-warn mt-1" title="Unfinished prerequisite tasks">
          Waiting on {openPrerequisites} prerequisite{openPrerequisites === 1 ? '' : 's'}
        </span>
      )}
      <div className="mt-2">
        <label htmlFor={selectId} className="sr-only">
          Move {t.key} to
        </label>
        <select
          id={selectId}
          className="w-full text-[0.82rem]"
          value=""
          disabled={busy || targets.length === 0}
          onChange={(e) => {
            if (e.target.value) onMove(e.target.value as TaskStatus);
          }}
        >
          <option value="">{targets.length ? 'Move to…' : 'No moves available'}</option>
          {targets.map((to) => (
            <option key={to} value={to}>
              {TASK_STATUS_LABELS[to]}
            </option>
          ))}
        </select>
      </div>
    </li>
  );
}

function BlockReasonForm({
  task,
  onSubmit,
  onCancel,
}: {
  task: Task;
  onSubmit: (reason: string) => void;
  onCancel: () => void;
}) {
  const [reason, setReason] = useState('');
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (reason.trim()) onSubmit(reason.trim());
  };
  return (
    <form onSubmit={submit} className="card mb-3" aria-label={`Block ${task.key}`}>
      <div className="field">
        <label htmlFor="block-reason">Why is {task.key} blocked?</label>
        <textarea
          id="block-reason"
          rows={2}
          required
          autoFocus
          value={reason}
          maxLength={2000}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
      <div className="flex gap-2">
        <button type="submit" className="btn btn-primary" disabled={!reason.trim()}>
          Mark blocked
        </button>
        <button type="button" className="btn btn-secondary" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

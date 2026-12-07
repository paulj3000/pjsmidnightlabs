import { useState, type ReactNode } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { ExternalLink } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { AcceptanceCriteriaPanel } from '../../../components/tasks/AcceptanceCriteriaPanel';
import { DependenciesPanel } from '../../../components/tasks/DependenciesPanel';
import { RetestPanel } from '../../../components/tasks/RetestPanel';
import { TaskComments, TaskHistory } from '../../../components/tasks/TaskActivity';
import { TaskPriorityBadge, TaskStatusBadge, TaskTypeBadge } from '../../../components/tasks/TaskBadges';
import { TaskActionError } from '../../../components/tasks/TaskError';
import { TaskBranchesPanel } from '../../../components/tasks/TaskBranchesPanel';
import { TaskGitHubPanel } from '../../../components/tasks/TaskGitHubPanel';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { TransitionPanel } from '../../../components/tasks/TransitionPanel';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { TaskDetail as TaskDetailData } from '../../../types/work';
import { formatDateTime, labelize } from '../../../utils/format';
import { TASK_SEVERITY_LABELS, taskLink } from '../../../utils/taskLabels';
import { TextBlock, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

export default function TaskDetail() {
  const { taskId = '' } = useParams();
  const { projectId } = useQaProject();
  return (
    <TaskPage hidePicker title="Task" breadcrumb={<Link to={taskLink('/tasks/list', projectId)}>Tasks</Link>}>
      <TaskBody key={`${projectId}|${taskId}`} projectId={projectId} taskId={taskId} />
    </TaskPage>
  );
}

function TaskBody({ projectId, taskId }: { projectId: string; taskId: string }) {
  const api = useApi();
  const {
    data: task,
    error,
    loading,
    reload,
    setData,
  } = useLoader((signal) => api.work.getTask(projectId, taskId, signal), `${projectId}|${taskId}`);
  useDocumentTitle(task ? `${task.key} ${task.title}` : 'Task');

  if (loading) return <Loading label="Loading task…" />;
  if (error && !task) return <ErrorState title="Could not load the task" message={errorMessage(error)} />;
  if (!task) return null;

  return (
    <div className="flex flex-col gap-4">
      <TaskHeader task={task} projectId={projectId} onChanged={setData} onReload={reload} />
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)] [&>div]:flex [&>div]:min-w-0 [&>div]:flex-col [&>div]:gap-4">
        <div>
          <TaskFields task={task} projectId={projectId} />
          <AcceptanceCriteriaPanel task={task} projectId={projectId} onChanged={setData} onReload={reload} />
          <DependenciesPanel task={task} projectId={projectId} onReload={reload} />
          <Subtasks task={task} projectId={projectId} />
          <TaskBranchesPanel task={task} projectId={projectId} onReload={reload} />
          <TaskGitHubPanel task={task} projectId={projectId} onChanged={setData} onReload={reload} />
          <TaskComments projectId={projectId} taskId={task.task_id} />
        </div>
        <div>
          <TransitionPanel task={task} projectId={projectId} onChanged={setData} onReload={reload} />
          <LinkedWork task={task} projectId={projectId} />
          {task.defect_ids.length > 0 && <RetestPanel task={task} projectId={projectId} onReload={reload} />}
          <ExternalRefs task={task} />
          <TaskHistory projectId={projectId} taskId={task.task_id} version={task.version} />
        </div>
      </div>
    </div>
  );
}

function TaskHeader({
  task,
  projectId,
  onChanged,
  onReload,
}: {
  task: TaskDetailData;
  projectId: string;
  onChanged: (t: TaskDetailData) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [confirmArchive, setConfirmArchive] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const archive = task.allowed_transitions?.find((t) => t.to === 'archived');

  async function duplicate() {
    setBusy(true);
    setError(null);
    try {
      const copy = await api.work.duplicateTask(projectId, task.task_id);
      navigate(taskLink(`/tasks/${encodeURIComponent(copy.task_id)}`, projectId));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function doArchive() {
    setBusy(true);
    setError(null);
    try {
      onChanged(
        await api.work.transitionTask(projectId, task.task_id, {
          to: 'archived',
          expected_version: task.version,
        }),
      );
      setConfirmArchive(false);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Task summary">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div className="min-w-0">
          <div className="text-[0.85rem] text-muted">{task.key}</div>
          <h2 className="m-0 text-[1.35rem] wrap-anywhere" data-testid="task-title">
            {task.title}
          </h2>
          <div className="mt-2 flex flex-wrap gap-2">
            <TaskStatusBadge status={task.status} />
            <TaskPriorityBadge priority={task.priority} />
            <TaskTypeBadge type={task.type} />
            {task.labels.map((l) => (
              <span key={l} className="badge badge-outline-muted">
                {l}
              </span>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link
            className="btn btn-secondary"
            to={taskLink(`/tasks/${encodeURIComponent(task.task_id)}/edit`, projectId)}
          >
            Edit
          </Link>
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy}
            onClick={() => void duplicate()}
          >
            Duplicate
          </button>
          {task.status !== 'archived' &&
            (confirmArchive ? (
              <>
                <button
                  type="button"
                  className="btn btn-danger"
                  disabled={busy}
                  onClick={() => void doArchive()}
                >
                  Confirm archive
                </button>
                <button type="button" className="btn btn-secondary" onClick={() => setConfirmArchive(false)}>
                  Keep
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-secondary"
                disabled={busy || !archive?.allowed}
                title={
                  archive?.allowed
                    ? undefined
                    : (archive?.reason ?? 'Archive is available from backlog, cancelled or completed.')
                }
                onClick={() => setConfirmArchive(true)}
              >
                Archive
              </button>
            ))}
        </div>
      </div>
      {task.status === 'blocked' && task.blocked_reason && (
        <div className="mt-3">
          <Notice kind="warning">
            <strong>Blocked:</strong>{' '}
            <span className="whitespace-pre-wrap wrap-anywhere">{task.blocked_reason}</span>
          </Notice>
        </div>
      )}
      {!archive?.allowed && task.status !== 'archived' && (
        <p className="mt-1 text-[0.82rem] text-muted">
          Archive is available once the task is in backlog, cancelled or completed.
        </p>
      )}
      <TaskActionError error={error} onReload={onReload} />
    </section>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt>{label}</dt>
      <dd className="wrap-anywhere">{children ?? <span className="text-muted">—</span>}</dd>
    </>
  );
}

const orDash = (v: string | number | null | undefined) =>
  v === null || v === undefined || v === '' ? <span className="text-muted">—</span> : String(v);

function duration(seconds: number | null | undefined) {
  if (!seconds) return orDash(null);
  const h = Math.floor(seconds / 3600);
  const m = Math.round((seconds % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min`;
}

function TaskFields({ task, projectId }: { task: TaskDetailData; projectId: string }) {
  const metadata = Object.entries(task.metadata ?? {});
  return (
    <section className="card" aria-labelledby="task-fields-h">
      <h2 id="task-fields-h">Details</h2>
      <h3 className="text-[1rem]">Description</h3>
      <TextBlock>{task.description}</TextBlock>
      <dl className="kv mt-3">
        <Row label="Severity">{task.severity ? TASK_SEVERITY_LABELS[task.severity] : orDash(null)}</Row>
        <Row label="Subsystem">{orDash(task.subsystem)}</Row>
        <Row label="Component">{orDash(task.component)}</Row>
        <Row label="Developer">{orDash(task.assigned_developer)}</Row>
        <Row label="Agent">
          {task.assigned_agent_id ? (
            <Link to={`/agents/${encodeURIComponent(task.assigned_agent_id)}`}>{task.assigned_agent_id}</Link>
          ) : (
            orDash(null)
          )}
        </Row>
        <Row label="Agent group">{orDash(task.assigned_agent_group)}</Row>
        <Row label="Repository">{orDash(task.repository)}</Row>
        <Row label="Target branch">
          {task.target_branch ? <code>{task.target_branch}</code> : orDash(null)}
        </Row>
        <Row label="Estimate">{task.estimate_hours != null ? `${task.estimate_hours} h` : orDash(null)}</Row>
        <Row label="Actual duration">{duration(task.actual_duration_seconds)}</Row>
        <Row label="Due date">{orDash(task.due_date)}</Row>
        <Row label="Milestone">
          {task.milestone ? (
            <Link
              to={taskLink(`/tasks/milestones/${encodeURIComponent(task.milestone.milestone_id)}`, projectId)}
            >
              {task.milestone.key} · {task.milestone.name}
            </Link>
          ) : (
            orDash(task.milestone_id)
          )}
        </Row>
        <Row label="Parent task">
          {task.parent_task_id ? (
            <Link to={taskLink(`/tasks/${encodeURIComponent(task.parent_task_id)}`, projectId)}>
              Open parent task
            </Link>
          ) : (
            orDash(null)
          )}
        </Row>
        <Row label="Status changed">{formatDateTime(task.status_changed_at)}</Row>
        <Row label="Created">
          {formatDateTime(task.created_at)}
          {task.created_by ? ` by ${task.created_by}` : ''}
        </Row>
        <Row label="Updated">
          {formatDateTime(task.updated_at)}
          {task.updated_by ? ` by ${task.updated_by}` : ''}
        </Row>
        <Row label="Version">{task.version}</Row>
      </dl>
      {metadata.length > 0 && (
        <>
          <h3 className="mt-3 text-[1rem]">Metadata</h3>
          <dl className="kv">
            {metadata.map(([k, v]) => (
              <Row key={k} label={k}>
                {String(v)}
              </Row>
            ))}
          </dl>
        </>
      )}
    </section>
  );
}

function Subtasks({ task, projectId }: { task: TaskDetailData; projectId: string }) {
  return (
    <section className="card" aria-labelledby="subtasks-h">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="subtasks-h">Subtasks</h2>
        <Link
          className="btn btn-secondary btn-sm"
          to={`/tasks/new?project=${encodeURIComponent(projectId)}&parent=${encodeURIComponent(task.task_id)}`}
        >
          Add subtask
        </Link>
      </div>
      {task.subtasks.length === 0 ? (
        <p className="text-muted">No subtasks.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-1 p-0">
          {task.subtasks.map((s) => (
            <li key={s.task_id} className="flex flex-wrap items-center gap-2">
              <span className="text-[0.8rem] text-muted">{s.key}</span>
              <Link
                to={taskLink(`/tasks/${encodeURIComponent(s.task_id)}`, projectId)}
                className="wrap-anywhere"
              >
                {s.title}
              </Link>
              <TaskStatusBadge status={s.status} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function IdLinks({ ids, to, empty }: { ids: string[]; to: (id: string) => string; empty: string }) {
  if (ids.length === 0) return <span className="text-muted">{empty}</span>;
  return (
    <ul className="m-0 list-none p-0">
      {ids.map((id) => (
        <li key={id}>
          <Link to={to(id)} className="wrap-anywhere">
            {id}
          </Link>
        </li>
      ))}
    </ul>
  );
}

function LinkedWork({ task, projectId }: { task: TaskDetailData; projectId: string }) {
  const enc = encodeURIComponent;
  return (
    <section className="card" aria-labelledby="linked-h">
      <h2 id="linked-h">Linked work</h2>
      <h3 className="text-[1rem]">Requirements</h3>
      {task.requirements.length === 0 ? (
        <p className="text-muted">No requirements linked.</p>
      ) : (
        <ul className="m-0 list-none p-0">
          {task.requirements.map((r) => (
            <li key={r.requirement_id} className="wrap-anywhere">
              <span className="mr-1 text-[0.8rem] text-muted">{r.key}</span>
              <Link to={taskLink(`/requirements/${enc(r.requirement_id)}`, projectId)}>{r.title}</Link>{' '}
              <span className="text-[0.82rem] text-muted">({labelize(r.status)})</span>
            </li>
          ))}
        </ul>
      )}
      <dl className="kv mt-3">
        <dt>Defects</dt>
        <dd>
          <IdLinks
            ids={task.defect_ids}
            empty="None"
            to={(id) => taskLink(`/qa/defects/${enc(id)}`, projectId)}
          />
        </dd>
        <dt>Test cases</dt>
        <dd>
          <IdLinks
            ids={task.test_case_ids}
            empty="None"
            to={(id) => taskLink(`/qa/cases/${enc(id)}`, projectId)}
          />
        </dd>
        <dt>Test plans</dt>
        <dd>
          <IdLinks
            ids={task.test_plan_ids}
            empty="None"
            to={(id) => taskLink(`/qa/plans/${enc(id)}`, projectId)}
          />
        </dd>
        <dt>Pull requests</dt>
        <dd>
          {task.pull_requests.length === 0 ? (
            <span className="text-muted">None</span>
          ) : (
            task.pull_requests.map((p) => (
              <div key={`${p.repository}#${p.number}`} className="wrap-anywhere">
                {p.repository}#{p.number}
              </div>
            ))
          )}
        </dd>
        <dt>Issues</dt>
        <dd>
          {task.issues.length === 0 ? (
            <span className="text-muted">None</span>
          ) : (
            task.issues.map((i) => (
              <div key={`${i.repository}#${i.number}`} className="wrap-anywhere">
                {i.repository}#{i.number}
              </div>
            ))
          )}
        </dd>
      </dl>
    </section>
  );
}

function ExternalRefs({ task }: { task: TaskDetailData }) {
  if (!task.external_refs?.length) return null;
  return (
    <section className="card" aria-labelledby="external-h">
      <h2 id="external-h">External references</h2>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {task.external_refs.map((r) => (
          <li
            key={`${r.provider}-${r.connection_id}-${r.external_id}`}
            className="text-[0.9rem] wrap-anywhere"
          >
            <strong>{r.provider === 'trello' ? 'Trello' : 'GitHub Issues'}</strong>{' '}
            <ExternalLink href={r.url}>{r.external_id}</ExternalLink>{' '}
            <span
              className={`badge ${r.sync_status === 'error' || r.sync_status === 'conflict' ? 'badge-bad' : 'badge-neutral'}`}
            >
              {labelize(r.sync_status)}
            </span>
            {r.last_synced_at && (
              <span className="text-muted"> · last synchronized {formatDateTime(r.last_synced_at)}</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

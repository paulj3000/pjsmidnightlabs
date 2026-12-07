import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { ErrorState, Loading } from '../../../components/States';
import { MilestoneProgressView } from '../../../components/tasks/MilestoneProgressView';
import {
  MilestoneStatusBadge,
  TaskPriorityBadge,
  TaskStatusBadge,
} from '../../../components/tasks/TaskBadges';
import { TaskActionError } from '../../../components/tasks/TaskError';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type {
  MilestoneDetail as MilestoneDetailData,
  MilestoneInput,
  MilestoneStatus,
} from '../../../types/work';
import { labelize } from '../../../utils/format';
import { MILESTONE_STATUS_LABELS, taskLink, taskListLink } from '../../../utils/taskLabels';
import { TextBlock, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

export default function MilestoneDetail() {
  const { milestoneId = '' } = useParams();
  const { projectId } = useQaProject();
  return (
    <TaskPage
      hidePicker
      title="Milestone"
      breadcrumb={<Link to={taskLink('/tasks/milestones', projectId)}>Milestones</Link>}
    >
      <Body key={`${projectId}|${milestoneId}`} projectId={projectId} milestoneId={milestoneId} />
    </TaskPage>
  );
}

function Body({ projectId, milestoneId }: { projectId: string; milestoneId: string }) {
  const api = useApi();
  const {
    data: m,
    error,
    loading,
    reload,
    setData,
  } = useLoader(
    (signal) => api.work.getMilestone(projectId, milestoneId, signal),
    `${projectId}|${milestoneId}`,
  );
  const [busy, setBusy] = useState(false);
  const [saveError, setSaveError] = useState<unknown>(null);
  useDocumentTitle(m ? `${m.key} ${m.name}` : 'Milestone');

  if (loading) return <Loading label="Loading milestone…" />;
  if (error && !m) return <ErrorState title="Could not load the milestone" message={errorMessage(error)} />;
  if (!m) return null;

  async function update(patch: MilestoneInput) {
    if (!m) return;
    setBusy(true);
    setSaveError(null);
    try {
      setData(
        await api.work.updateMilestone(projectId, m.milestone_id, { ...patch, expected_version: m.version }),
      );
    } catch (err) {
      setSaveError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <section aria-label="Milestone summary">
        <div className="text-[0.85rem] text-muted">{m.key}</div>
        <h2 className="m-0 text-[1.35rem] wrap-anywhere">{m.name}</h2>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <MilestoneStatusBadge status={m.status} />
          {m.target_date && <span className="text-muted">Target {m.target_date}</span>}
          <label className="flex items-center gap-2 text-[0.88rem]">
            Status
            <select
              value={m.status}
              disabled={busy}
              onChange={(e) => void update({ status: e.target.value as MilestoneStatus })}
            >
              {Object.entries(MILESTONE_STATUS_LABELS).map(([v, l]) => (
                <option key={v} value={v}>
                  {l}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="mt-2">
          <TextBlock>{m.description}</TextBlock>
        </div>
        <TaskActionError error={saveError} onReload={reload} />
      </section>

      <section className="card" aria-labelledby="ms-progress-h">
        <h2 id="ms-progress-h">Progress</h2>
        <MilestoneProgressView progress={m.progress} projectId={projectId} />
        {m.release_candidate_id && (
          <p className="mt-2">
            <Link to={taskLink(`/qa/readiness/${encodeURIComponent(m.release_candidate_id)}`, projectId)}>
              Open release readiness
            </Link>
          </p>
        )}
      </section>

      <CompletionCriteria milestone={m} busy={busy} onUpdate={(p) => void update(p)} />

      <section className="card" aria-labelledby="ms-tasks-h">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="ms-tasks-h">Tasks ({m.tasks.length})</h2>
          <Link to={taskListLink(projectId, { milestone_id: m.milestone_id })}>Open in task list</Link>
        </div>
        {m.tasks.length === 0 ? (
          <p className="text-muted">No tasks in this milestone yet.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {m.tasks.map((t) => (
              <li key={t.task_id} className="flex flex-wrap items-center gap-2" data-testid="milestone-task">
                <span className="text-[0.8rem] text-muted">{t.key}</span>
                <Link
                  to={taskLink(`/tasks/${encodeURIComponent(t.task_id)}`, projectId)}
                  className="wrap-anywhere"
                >
                  {t.title}
                </Link>
                <TaskStatusBadge status={t.status} />
                <TaskPriorityBadge priority={t.priority} />
                {t.blocked && <span className="badge badge-warn">Waiting on prerequisites</span>}
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="card" aria-labelledby="ms-req-h">
        <h2 id="ms-req-h">Requirements ({m.requirements.length})</h2>
        {m.requirements.length === 0 ? (
          <p className="text-muted">No requirements linked.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1 p-0">
            {m.requirements.map((r) => (
              <li key={r.requirement_id} className="wrap-anywhere">
                <span className="mr-1 text-[0.8rem] text-muted">{r.key}</span>
                <Link to={taskLink(`/requirements/${encodeURIComponent(r.requirement_id)}`, projectId)}>
                  {r.title}
                </Link>{' '}
                <span className="text-[0.82rem] text-muted">({labelize(r.status)})</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function CompletionCriteria({
  milestone,
  busy,
  onUpdate,
}: {
  milestone: MilestoneDetailData;
  busy: boolean;
  onUpdate: (patch: MilestoneInput) => void;
}) {
  const [text, setText] = useState('');
  const criteria = milestone.completion_criteria ?? [];
  return (
    <section className="card" aria-labelledby="ms-cc-h">
      <h2 id="ms-cc-h">Completion criteria</h2>
      {criteria.length === 0 ? (
        <p className="text-muted">No completion criteria.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-1 p-0">
          {criteria.map((c) => (
            <li key={c.id}>
              <label className="flex items-start gap-2">
                <input
                  type="checkbox"
                  checked={c.met}
                  disabled={busy}
                  onChange={(e) =>
                    onUpdate({
                      completion_criteria: criteria.map((x) =>
                        x.id === c.id ? { ...x, met: e.target.checked } : x,
                      ),
                    })
                  }
                />
                <span className="whitespace-pre-wrap wrap-anywhere">{c.text}</span>
              </label>
            </li>
          ))}
        </ul>
      )}
      <form
        className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end"
        onSubmit={(e) => {
          e.preventDefault();
          if (!text.trim()) return;
          onUpdate({ completion_criteria: [...criteria, { text: text.trim(), met: false }] });
          setText('');
        }}
      >
        <div className="field mb-0! flex-1">
          <label htmlFor="ms-new-criterion">New completion criterion</label>
          <input
            id="ms-new-criterion"
            value={text}
            maxLength={1000}
            onChange={(e) => setText(e.target.value)}
          />
        </div>
        <button type="submit" className="btn btn-secondary" disabled={busy || !text.trim()}>
          Add
        </button>
      </form>
    </section>
  );
}

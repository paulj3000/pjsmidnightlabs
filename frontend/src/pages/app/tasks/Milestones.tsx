import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { Field } from '../../../components/Form';
import { Pager } from '../../../components/Pager';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { MilestoneProgressView } from '../../../components/tasks/MilestoneProgressView';
import { MilestoneStatusBadge } from '../../../components/tasks/TaskBadges';
import { TaskActionError } from '../../../components/tasks/TaskError';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { MilestoneStatus } from '../../../types/work';
import { MILESTONE_STATUS_LABELS, taskLink } from '../../../utils/taskLabels';
import { SelectField, TextAreaField, optionsFrom } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

export default function Milestones() {
  useDocumentTitle('Milestones');
  const [creating, setCreating] = useState(false);
  return (
    <TaskPage
      title="Milestones"
      description="Lightweight release planning. Progress is computed only from what is known and always explained."
      actions={
        <button type="button" className="btn btn-primary" onClick={() => setCreating((c) => !c)}>
          {creating ? 'Close' : 'New milestone'}
        </button>
      }
    >
      {creating && <CreateMilestone onCancel={() => setCreating(false)} />}
      <MilestoneList />
    </TaskPage>
  );
}

function MilestoneList() {
  const api = useApi();
  const { projectId } = useQaProject();
  const pager = useCursorPager(projectId);
  const state = useAutoRefresh(
    (signal) => api.work.listMilestones(projectId, { limit: 25, cursor: pager.cursor }, signal),
    `${projectId}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  if (loading) return <Loading label="Loading milestones…" />;
  if (error && !data) return <ErrorState title="Could not load milestones" message={errorMessage(error)} />;
  if (!data) return null;
  const items = data.data.items;
  return (
    <section aria-label="Milestones">
      <div className="mb-3">
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      {items.length === 0 ? (
        <EmptyState title="No milestones yet">Create a milestone to group tasks for a release.</EmptyState>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
          {items.map((m) => (
            <li key={m.milestone_id} className="card" data-testid="milestone-row">
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <span className="text-[0.8rem] text-muted">{m.key}</span>
                <Link
                  to={taskLink(`/tasks/milestones/${encodeURIComponent(m.milestone_id)}`, projectId)}
                  className="font-semibold wrap-anywhere"
                >
                  {m.name}
                </Link>
                <MilestoneStatusBadge status={m.status} />
                {m.target_date && <span className="text-[0.85rem] text-muted">Target {m.target_date}</span>}
                <span className="text-[0.85rem] text-muted">
                  {m.progress.counts.total} tasks · {m.progress.outstanding_defects} outstanding defects
                </span>
              </div>
              <MilestoneProgressView progress={m.progress} projectId={projectId} compact />
            </li>
          ))}
        </ul>
      )}
      {(pager.page > 1 || data.pagination?.next_cursor) && (
        <Pager
          page={pager.page}
          hasNext={!!data.pagination?.next_cursor}
          onPrev={pager.prev}
          onNext={() => pager.next(data.pagination?.next_cursor)}
        />
      )}
    </section>
  );
}

function CreateMilestone({ onCancel }: { onCancel: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const { projectId } = useQaProject();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [targetDate, setTargetDate] = useState('');
  const [status, setStatus] = useState<MilestoneStatus>('planned');
  const [rc, setRc] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const m = await api.work.createMilestone(projectId, {
        name: name.trim(),
        description: description.trim() || null,
        target_date: targetDate || null,
        status,
        release_candidate_id: rc.trim() || null,
      });
      navigate(taskLink(`/tasks/milestones/${encodeURIComponent(m.milestone_id)}`, projectId));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="new-milestone-h">
      <h2 id="new-milestone-h">New milestone</h2>
      <form onSubmit={submit} className="max-w-[720px]">
        <Field label="Name" required maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
        <TextAreaField
          label="Description"
          maxLength={10000}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
        <div className="grid gap-x-4 sm:grid-cols-2">
          <Field
            label="Target date"
            type="date"
            value={targetDate}
            onChange={(e) => setTargetDate(e.target.value)}
          />
          <SelectField
            label="Status"
            value={status}
            options={optionsFrom(MILESTONE_STATUS_LABELS)}
            onChange={(e) => setStatus(e.target.value as MilestoneStatus)}
          />
        </div>
        <Field
          label="Release candidate id (optional)"
          hint="Links the milestone to a QA release candidate so its readiness assessment is shown."
          value={rc}
          onChange={(e) => setRc(e.target.value)}
        />
        <TaskActionError error={error} />
        <div className="flex gap-2">
          <button type="submit" className="btn btn-primary" disabled={busy || !name.trim()}>
            Create milestone
          </button>
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

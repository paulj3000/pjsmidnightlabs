/**
 * Create (/tasks/new) and edit (/tasks/:taskId/edit). Edits send the loaded version as
 * expected_version: if someone else changed the task meanwhile, nothing is overwritten and the user is
 * offered the latest version.
 */
import { useState, type FormEvent, type ReactNode } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router';
import { Field } from '../../../components/Form';
import { ErrorState, Loading } from '../../../components/States';
import { MilestoneSelect } from '../../../components/tasks/MilestoneSelect';
import { TaskActionError } from '../../../components/tasks/TaskError';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type {
  AcceptanceCriterion,
  TaskDetail,
  TaskInput,
  TaskPriority,
  TaskSeverity,
  TaskType,
} from '../../../types/work';
import {
  TASK_PRIORITY_LABELS,
  TASK_SEVERITY_LABELS,
  TASK_TYPE_LABELS,
  taskLink,
} from '../../../utils/taskLabels';
import { SelectField, TextAreaField, lines, optionsFrom, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

interface Values {
  title: string;
  description: string;
  type: TaskType;
  priority: TaskPriority;
  severity: TaskSeverity | '';
  subsystem: string;
  component: string;
  assigned_developer: string;
  assigned_agent_id: string;
  assigned_agent_group: string;
  repository: string;
  target_branch: string;
  labels: string;
  estimate_hours: string;
  milestone_id: string;
  due_date: string;
  parent_task_id: string;
  criteria: string;
  requirement_ids: string;
  defect_ids: string;
  test_case_ids: string;
  test_plan_ids: string;
}

const EMPTY: Values = {
  title: '',
  description: '',
  type: 'feature',
  priority: 'medium',
  severity: '',
  subsystem: '',
  component: '',
  assigned_developer: '',
  assigned_agent_id: '',
  assigned_agent_group: '',
  repository: '',
  target_branch: '',
  labels: '',
  estimate_hours: '',
  milestone_id: '',
  due_date: '',
  parent_task_id: '',
  criteria: '',
  requirement_ids: '',
  defect_ids: '',
  test_case_ids: '',
  test_plan_ids: '',
};

function fromTask(t: TaskDetail): Values {
  return {
    title: t.title,
    description: t.description ?? '',
    type: t.type,
    priority: t.priority,
    severity: t.severity ?? '',
    subsystem: t.subsystem ?? '',
    component: t.component ?? '',
    assigned_developer: t.assigned_developer ?? '',
    assigned_agent_id: t.assigned_agent_id ?? '',
    assigned_agent_group: t.assigned_agent_group ?? '',
    repository: t.repository ?? '',
    target_branch: t.target_branch ?? '',
    labels: t.labels.join(', '),
    estimate_hours: t.estimate_hours != null ? String(t.estimate_hours) : '',
    milestone_id: t.milestone_id ?? '',
    due_date: t.due_date ?? '',
    parent_task_id: t.parent_task_id ?? '',
    criteria: t.acceptance_criteria.map((c) => c.text).join('\n'),
    requirement_ids: t.requirement_ids.join('\n'),
    defect_ids: t.defect_ids.join('\n'),
    test_case_ids: t.test_case_ids.join('\n'),
    test_plan_ids: t.test_plan_ids.join('\n'),
  };
}

function toInput(v: Values, existing?: AcceptanceCriterion[]): TaskInput {
  const byText = new Map((existing ?? []).map((c) => [c.text, c]));
  const nullable = (s: string) => s.trim() || null;
  const estimate = v.estimate_hours.trim() ? Number(v.estimate_hours) : null;
  return {
    title: v.title.trim(),
    description: v.description.trim() || null,
    type: v.type,
    priority: v.priority,
    severity: v.severity || null,
    subsystem: nullable(v.subsystem),
    component: nullable(v.component),
    assigned_developer: nullable(v.assigned_developer),
    assigned_agent_id: nullable(v.assigned_agent_id),
    assigned_agent_group: nullable(v.assigned_agent_group),
    repository: nullable(v.repository),
    target_branch: nullable(v.target_branch),
    labels: [
      ...new Set(
        v.labels
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean),
      ),
    ],
    estimate_hours: estimate !== null && Number.isFinite(estimate) ? estimate : null,
    milestone_id: nullable(v.milestone_id),
    due_date: nullable(v.due_date),
    parent_task_id: nullable(v.parent_task_id),
    // Existing criteria keep their id, met state and evidence when their text is unchanged.
    acceptance_criteria: lines(v.criteria).map((text) => byText.get(text) ?? { text }),
    requirement_ids: lines(v.requirement_ids),
    defect_ids: lines(v.defect_ids),
    test_case_ids: lines(v.test_case_ids),
    test_plan_ids: lines(v.test_plan_ids),
  };
}

export default function TaskForm() {
  const { taskId } = useParams();
  const { projectId } = useQaProject();
  useDocumentTitle(taskId ? 'Edit task' : 'New task');
  return (
    <TaskPage
      hidePicker={!!taskId}
      title={taskId ? 'Edit task' : 'New task'}
      breadcrumb={<Link to={taskLink('/tasks/list', projectId)}>Tasks</Link>}
    >
      {taskId ? (
        <EditTask key={`${projectId}|${taskId}`} projectId={projectId} taskId={taskId} />
      ) : (
        <CreateTask projectId={projectId} />
      )}
    </TaskPage>
  );
}

function CreateTask({ projectId }: { projectId: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const initial = { ...EMPTY, parent_task_id: params.get('parent') ?? '' };
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  async function submit(values: Values) {
    setBusy(true);
    setError(null);
    try {
      const task = await api.work.createTask(projectId, toInput(values));
      navigate(taskLink(`/tasks/${encodeURIComponent(task.task_id)}`, projectId));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <TaskFields
      projectId={projectId}
      initial={initial}
      busy={busy}
      submitLabel="Create task"
      cancelTo={taskLink('/tasks/list', projectId)}
      onSubmit={(v) => void submit(v)}
      error={<TaskActionError error={error} />}
    />
  );
}

function EditTask({ projectId, taskId }: { projectId: string; taskId: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const {
    data: task,
    error: loadError,
    loading,
    reload,
  } = useLoader((signal) => api.work.getTask(projectId, taskId, signal), `${projectId}|${taskId}`);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  if (loading) return <Loading label="Loading task…" />;
  if (loadError && !task)
    return <ErrorState title="Could not load the task" message={errorMessage(loadError)} />;
  if (!task) return null;

  const detailPath = taskLink(`/tasks/${encodeURIComponent(task.task_id)}`, projectId);

  async function submit(values: Values) {
    if (!task) return;
    setBusy(true);
    setError(null);
    try {
      await api.work.updateTask(projectId, task.task_id, {
        ...toInput(values, task.acceptance_criteria),
        expected_version: task.version,
      });
      navigate(detailPath);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <>
      <p className="text-muted">
        Editing {task.key} (version {task.version}). Status changes are made on the task page.
      </p>
      <TaskFields
        key={task.version}
        projectId={projectId}
        initial={fromTask(task)}
        busy={busy}
        submitLabel="Save changes"
        cancelTo={detailPath}
        onSubmit={(v) => void submit(v)}
        error={
          <TaskActionError
            error={error}
            onReload={() => {
              setError(null);
              reload();
            }}
          />
        }
      />
    </>
  );
}

function TaskFields({
  projectId,
  initial,
  busy,
  submitLabel,
  cancelTo,
  onSubmit,
  error,
}: {
  projectId: string;
  initial: Values;
  busy: boolean;
  submitLabel: string;
  cancelTo: string;
  onSubmit: (values: Values) => void;
  error: ReactNode;
}) {
  const [v, setV] = useState<Values>(initial);
  const set = (patch: Partial<Values>) => setV((prev) => ({ ...prev, ...patch }));
  const estimateInvalid = v.estimate_hours.trim() !== '' && !(Number(v.estimate_hours) >= 0);

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!v.title.trim() || estimateInvalid) return;
    onSubmit(v);
  }

  return (
    <form onSubmit={submit} className="card max-w-[960px]" aria-label="Task">
      <Field
        label="Title"
        required
        maxLength={300}
        value={v.title}
        onChange={(e) => set({ title: e.target.value })}
      />
      <TextAreaField
        label="Description"
        rows={6}
        maxLength={20000}
        value={v.description}
        onChange={(e) => set({ description: e.target.value })}
        hint="Plain text."
      />
      <div className="grid gap-x-4 sm:grid-cols-3">
        <SelectField
          label="Type"
          value={v.type}
          options={optionsFrom(TASK_TYPE_LABELS)}
          onChange={(e) => set({ type: e.target.value as TaskType })}
        />
        <SelectField
          label="Priority"
          value={v.priority}
          options={optionsFrom(TASK_PRIORITY_LABELS)}
          onChange={(e) => set({ priority: e.target.value as TaskPriority })}
        />
        <SelectField
          label="Severity"
          value={v.severity}
          options={optionsFrom(TASK_SEVERITY_LABELS, 'None')}
          onChange={(e) => set({ severity: e.target.value as TaskSeverity | '' })}
        />
      </div>
      <TextAreaField
        label="Acceptance criteria"
        hint="One criterion per line. Met state and evidence are recorded on the task page."
        value={v.criteria}
        onChange={(e) => set({ criteria: e.target.value })}
      />
      <fieldset className="mb-3">
        <legend className="font-semibold">Assignment</legend>
        <div className="grid gap-x-4 sm:grid-cols-3">
          <Field
            label="Developer"
            maxLength={120}
            value={v.assigned_developer}
            onChange={(e) => set({ assigned_developer: e.target.value })}
          />
          <Field
            label="Agent id"
            maxLength={120}
            value={v.assigned_agent_id}
            onChange={(e) => set({ assigned_agent_id: e.target.value })}
          />
          <Field
            label="Agent group"
            maxLength={120}
            value={v.assigned_agent_group}
            onChange={(e) => set({ assigned_agent_group: e.target.value })}
          />
        </div>
      </fieldset>
      <fieldset className="mb-3">
        <legend className="font-semibold">Code</legend>
        <div className="grid gap-x-4 sm:grid-cols-2">
          <Field
            label="Repository"
            placeholder="owner/repo"
            value={v.repository}
            onChange={(e) => set({ repository: e.target.value })}
          />
          <Field
            label="Target branch"
            value={v.target_branch}
            onChange={(e) => set({ target_branch: e.target.value })}
          />
          <Field label="Subsystem" value={v.subsystem} onChange={(e) => set({ subsystem: e.target.value })} />
          <Field label="Component" value={v.component} onChange={(e) => set({ component: e.target.value })} />
        </div>
      </fieldset>
      <fieldset className="mb-3">
        <legend className="font-semibold">Planning</legend>
        <div className="grid gap-x-4 sm:grid-cols-2">
          <MilestoneSelect
            projectId={projectId}
            value={v.milestone_id}
            onChange={(m) => set({ milestone_id: m })}
          />
          <Field
            label="Due date"
            type="date"
            value={v.due_date}
            onChange={(e) => set({ due_date: e.target.value })}
          />
          <Field
            label="Estimate (hours)"
            type="number"
            min={0}
            step="0.5"
            value={v.estimate_hours}
            aria-invalid={estimateInvalid || undefined}
            onChange={(e) => set({ estimate_hours: e.target.value })}
          />
          <Field
            label="Labels"
            hint="Comma separated."
            value={v.labels}
            onChange={(e) => set({ labels: e.target.value })}
          />
          <Field
            label="Parent task id"
            value={v.parent_task_id}
            onChange={(e) => set({ parent_task_id: e.target.value })}
          />
        </div>
      </fieldset>
      <details className="mb-3">
        <summary className="cursor-pointer font-semibold">Linked requirements, defects and tests</summary>
        <div className="mt-2 grid gap-x-4 sm:grid-cols-2">
          <TextAreaField
            label="Requirement ids"
            hint="One per line."
            value={v.requirement_ids}
            onChange={(e) => set({ requirement_ids: e.target.value })}
          />
          <TextAreaField
            label="Defect ids"
            hint="One per line."
            value={v.defect_ids}
            onChange={(e) => set({ defect_ids: e.target.value })}
          />
          <TextAreaField
            label="Test case ids"
            hint="One per line."
            value={v.test_case_ids}
            onChange={(e) => set({ test_case_ids: e.target.value })}
          />
          <TextAreaField
            label="Test plan ids"
            hint="One per line."
            value={v.test_plan_ids}
            onChange={(e) => set({ test_plan_ids: e.target.value })}
          />
        </div>
      </details>
      {error}
      <div className="flex gap-2">
        <button
          type="submit"
          className="btn btn-primary"
          disabled={busy || !v.title.trim() || estimateInvalid}
        >
          {submitLabel}
        </button>
        <Link className="btn btn-secondary" to={cancelTo}>
          Cancel
        </Link>
      </div>
    </form>
  );
}

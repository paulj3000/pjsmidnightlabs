/** Create/edit form with every editable TestPlan field. */
import { useId, useState, type FormEvent, type ReactNode } from 'react';
import { Notice } from '../../../components/States';
import type { PlanStatus, QaEnvironment, QaPriority, TestPlan, TestPlanInput } from '../../../types/qa';
import {
  ENVIRONMENTS,
  ENVIRONMENT_LABELS,
  PLAN_STATUSES,
  PLAN_STATUS_LABELS,
  PRIORITIES,
  PRIORITY_LABELS,
  qaErrorMessage,
  splitList,
} from '../../../utils/qaLabels';

interface FormState {
  name: string;
  description: string;
  subsystem: string;
  feature: string;
  priority: QaPriority;
  owner: string;
  assigned_testers: string;
  target_release: string;
  repository: string;
  target_branch: string;
  environment: '' | QaEnvironment;
  prerequisites: string;
  acceptance_criteria: string;
  status: PlanStatus;
  metadata: string;
}

function toForm(p?: TestPlan): FormState {
  return {
    name: p?.name ?? '',
    description: p?.description ?? '',
    subsystem: p?.subsystem ?? '',
    feature: p?.feature ?? '',
    priority: p?.priority ?? 'medium',
    owner: p?.owner ?? '',
    assigned_testers: (p?.assigned_testers ?? []).join('\n'),
    target_release: p?.target_release ?? '',
    repository: p?.repository ?? '',
    target_branch: p?.target_branch ?? '',
    environment: p?.environment ?? '',
    prerequisites: p?.prerequisites ?? '',
    acceptance_criteria: p?.acceptance_criteria ?? '',
    status: p?.status ?? 'draft',
    metadata: Object.entries(p?.metadata ?? {})
      .map(([k, v]) => `${k}=${v}`)
      .join('\n'),
  };
}

/** Parses "key=value" lines; returns an error message for a malformed line. */
function parseMetadata(text: string): Record<string, string> | string {
  const meta: Record<string, string> = {};
  for (const line of text.split('\n')) {
    if (!line.trim()) continue;
    const idx = line.indexOf('=');
    if (idx < 1) return `Metadata lines must look like key=value ("${line.slice(0, 40)}").`;
    meta[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  }
  return meta;
}

const nullable = (v: string) => (v.trim() ? v.trim() : null);

export function PlanForm({
  plan,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  plan?: TestPlan;
  submitLabel: string;
  onSubmit: (input: TestPlanInput) => Promise<void>;
  onCancel?: () => void;
}) {
  const id = useId();
  const [form, setForm] = useState<FormState>(() => toForm(plan));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set =
    <K extends keyof FormState>(k: K) =>
    (e: { target: { value: string } }) =>
      setForm((f) => ({ ...f, [k]: e.target.value as FormState[K] }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!form.name.trim()) {
      setError('Name is required.');
      return;
    }
    const metadata = parseMetadata(form.metadata);
    if (typeof metadata === 'string') {
      setError(metadata);
      return;
    }
    const input: TestPlanInput = {
      name: form.name.trim(),
      description: nullable(form.description),
      subsystem: nullable(form.subsystem),
      feature: nullable(form.feature),
      priority: form.priority,
      owner: nullable(form.owner),
      assigned_testers: splitList(form.assigned_testers),
      target_release: nullable(form.target_release),
      repository: nullable(form.repository),
      target_branch: nullable(form.target_branch),
      environment: form.environment || null,
      prerequisites: nullable(form.prerequisites),
      acceptance_criteria: nullable(form.acceptance_criteria),
      status: form.status,
      metadata,
    };
    if (plan) input.expected_version = plan.version;
    setBusy(true);
    try {
      await onSubmit(input);
    } catch (err) {
      setError(qaErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const text = (
    k: keyof FormState,
    label: string,
    extra: { placeholder?: string; maxLength?: number } = {},
  ) => (
    <Row id={`${id}-${k}`} label={label}>
      <input
        id={`${id}-${k}`}
        value={form[k]}
        onChange={set(k)}
        maxLength={extra.maxLength ?? 200}
        placeholder={extra.placeholder}
      />
    </Row>
  );
  const area = (k: keyof FormState, label: string, hint?: string) => (
    <Row id={`${id}-${k}`} label={label} wide hint={hint}>
      <textarea id={`${id}-${k}`} rows={3} maxLength={5000} value={form[k]} onChange={set(k)} />
    </Row>
  );

  return (
    <form onSubmit={submit} className="grid grid-cols-1 gap-x-5 md:grid-cols-2" aria-label={submitLabel}>
      {error && (
        <div className="md:col-span-2">
          <Notice kind="error">{error}</Notice>
        </div>
      )}
      <Row id={`${id}-name`} label="Name" wide>
        <input id={`${id}-name`} value={form.name} onChange={set('name')} maxLength={200} required />
      </Row>
      {area('description', 'Description')}
      <Row id={`${id}-priority`} label="Priority">
        <select id={`${id}-priority`} value={form.priority} onChange={set('priority')}>
          {PRIORITIES.map((p) => (
            <option key={p} value={p}>
              {PRIORITY_LABELS[p]}
            </option>
          ))}
        </select>
      </Row>
      <Row id={`${id}-status`} label="Status">
        <select id={`${id}-status`} value={form.status} onChange={set('status')}>
          {PLAN_STATUSES.filter((s) => s !== 'archived' || plan?.status === 'archived').map((s) => (
            <option key={s} value={s}>
              {PLAN_STATUS_LABELS[s]}
            </option>
          ))}
        </select>
      </Row>
      {text('subsystem', 'Subsystem')}
      {text('feature', 'Feature')}
      {text('owner', 'Owner')}
      {text('target_release', 'Target release')}
      {text('repository', 'Repository', { placeholder: 'owner/name' })}
      {text('target_branch', 'Target branch')}
      <Row id={`${id}-environment`} label="Environment">
        <select id={`${id}-environment`} value={form.environment} onChange={set('environment')}>
          <option value="">Not set</option>
          {ENVIRONMENTS.map((e) => (
            <option key={e} value={e}>
              {ENVIRONMENT_LABELS[e]}
            </option>
          ))}
        </select>
      </Row>
      <span className="hidden md:block" />
      {area(
        'assigned_testers',
        'Assigned testers',
        'One per line or comma-separated. Agent ids (agt_…) are informational; nothing is dispatched.',
      )}
      {area('prerequisites', 'Prerequisites')}
      {area('acceptance_criteria', 'Acceptance criteria')}
      {area('metadata', 'Metadata', 'One key=value per line.')}
      <div className="flex flex-wrap gap-2 md:col-span-2">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

function Row({
  id,
  label,
  wide,
  hint,
  children,
}: {
  id: string;
  label: string;
  wide?: boolean;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <div className={`field ${wide ? 'md:col-span-2' : ''}`}>
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <small className="text-muted">{hint}</small>}
    </div>
  );
}

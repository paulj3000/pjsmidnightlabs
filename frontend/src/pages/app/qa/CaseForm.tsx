/** Create/edit form for a test case, with an ordered steps editor. */
import { useId, useState, type FormEvent, type ReactNode } from 'react';
import { Notice } from '../../../components/States';
import type { QaPriority, TestCase, TestCaseInput, TestType } from '../../../types/qa';
import {
  PRIORITIES,
  PRIORITY_LABELS,
  qaErrorMessage,
  splitList,
  TEST_TYPES,
  TEST_TYPE_LABELS,
} from '../../../utils/qaLabels';

interface StepDraft {
  key: number;
  instruction: string;
  expected_result: string;
}

let stepKey = 0;
const newStep = (instruction = '', expected_result = ''): StepDraft => ({
  key: ++stepKey,
  instruction,
  expected_result,
});

function toForm(c?: TestCase) {
  return {
    title: c?.title ?? '',
    description: c?.description ?? '',
    feature: c?.feature ?? '',
    preconditions: c?.preconditions ?? '',
    expected_result: c?.expected_result ?? '',
    priority: (c?.priority ?? 'medium') as QaPriority,
    test_type: (c?.test_type ?? 'manual') as TestType,
    estimated_minutes: c?.estimated_minutes ? String(c.estimated_minutes) : '',
    tags: (c?.tags ?? []).join(', '),
    requirements: (c?.requirements ?? []).join('\n'),
    github_issues: (c?.github_issues ?? []).join('\n'),
    repositories: (c?.repositories ?? []).join('\n'),
    source_paths: (c?.source_paths ?? []).join('\n'),
    automated_test_id: c?.automated_test_id ?? '',
    change_note: '',
  };
}
type FormState = ReturnType<typeof toForm>;

const nullable = (v: string) => (v.trim() ? v.trim() : null);

export function CaseForm({
  testCase,
  submitLabel,
  onSubmit,
  onCancel,
}: {
  testCase?: TestCase;
  submitLabel: string;
  onSubmit: (input: TestCaseInput) => Promise<void>;
  onCancel?: () => void;
}) {
  const id = useId();
  const [form, setForm] = useState<FormState>(() => toForm(testCase));
  const [steps, setSteps] = useState<StepDraft[]>(() =>
    testCase?.steps.length
      ? [...testCase.steps]
          .sort((a, b) => a.index - b.index)
          .map((s) => newStep(s.instruction, s.expected_result ?? ''))
      : [newStep()],
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof FormState) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  function moveStep(i: number, delta: number) {
    setSteps((s) => {
      const j = i + delta;
      if (j < 0 || j >= s.length) return s;
      const next = [...s];
      [next[i], next[j]] = [next[j], next[i]];
      return next;
    });
  }
  const updateStep = (key: number, patch: Partial<StepDraft>) =>
    setSteps((s) => s.map((x) => (x.key === key ? { ...x, ...patch } : x)));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    if (!form.title.trim()) {
      setError('Title is required.');
      return;
    }
    const filled = steps.filter((s) => s.instruction.trim() || s.expected_result.trim());
    const missing = filled.findIndex((s) => !s.instruction.trim());
    if (missing >= 0) {
      setError(`Step ${missing + 1} needs an instruction.`);
      return;
    }
    let minutes: number | null = null;
    if (form.estimated_minutes.trim()) {
      minutes = Number(form.estimated_minutes);
      if (!Number.isInteger(minutes) || minutes < 0) {
        setError('Estimated minutes must be a whole number.');
        return;
      }
    }
    const input: TestCaseInput = {
      title: form.title.trim(),
      description: nullable(form.description),
      feature: nullable(form.feature),
      preconditions: nullable(form.preconditions),
      steps: filled.map((s) => ({
        instruction: s.instruction.trim(),
        ...(s.expected_result.trim() ? { expected_result: s.expected_result.trim() } : {}),
      })),
      expected_result: nullable(form.expected_result),
      priority: form.priority,
      test_type: form.test_type,
      estimated_minutes: minutes,
      tags: splitList(form.tags),
      requirements: splitList(form.requirements),
      github_issues: splitList(form.github_issues),
      repositories: splitList(form.repositories),
      source_paths: splitList(form.source_paths),
      automated_test_id: nullable(form.automated_test_id),
    };
    if (testCase) {
      input.expected_version = testCase.version;
      if (form.change_note.trim()) input.change_note = form.change_note.trim();
    }
    setBusy(true);
    try {
      await onSubmit(input);
    } catch (err) {
      setError(qaErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const input = (k: keyof FormState, label: string, placeholder?: string) => (
    <Row id={`${id}-${k}`} label={label}>
      <input id={`${id}-${k}`} value={form[k]} onChange={set(k)} maxLength={500} placeholder={placeholder} />
    </Row>
  );
  const area = (k: keyof FormState, label: string, hint?: string) => (
    <Row id={`${id}-${k}`} label={label} wide hint={hint}>
      <textarea id={`${id}-${k}`} rows={2} maxLength={5000} value={form[k]} onChange={set(k)} />
    </Row>
  );

  return (
    <form onSubmit={submit} className="grid grid-cols-1 gap-x-5 md:grid-cols-2" aria-label={submitLabel}>
      {error && (
        <div className="md:col-span-2">
          <Notice kind="error">{error}</Notice>
        </div>
      )}
      <Row id={`${id}-title`} label="Title" wide>
        <input id={`${id}-title`} value={form.title} onChange={set('title')} maxLength={300} required />
      </Row>
      {area('description', 'Description')}
      <Row id={`${id}-test_type`} label="Test type">
        <select id={`${id}-test_type`} value={form.test_type} onChange={set('test_type')}>
          {TEST_TYPES.map((t) => (
            <option key={t} value={t}>
              {TEST_TYPE_LABELS[t]}
            </option>
          ))}
        </select>
      </Row>
      <Row id={`${id}-priority`} label="Priority">
        <select id={`${id}-priority`} value={form.priority} onChange={set('priority')}>
          {PRIORITIES.map((p) => (
            <option key={p} value={p}>
              {PRIORITY_LABELS[p]}
            </option>
          ))}
        </select>
      </Row>
      {input('feature', 'Feature')}
      <Row id={`${id}-estimated_minutes`} label="Estimated minutes">
        <input
          id={`${id}-estimated_minutes`}
          type="number"
          min={0}
          value={form.estimated_minutes}
          onChange={set('estimated_minutes')}
        />
      </Row>
      {area('preconditions', 'Preconditions')}

      <fieldset className="mb-4 rounded-control border border-line p-3 md:col-span-2">
        <legend className="px-1 text-[0.88rem] font-semibold">Steps</legend>
        <ol className="m-0 flex list-none flex-col gap-3 p-0" aria-label="Steps">
          {steps.map((s, i) => (
            <li
              key={s.key}
              className="rounded-control border border-line bg-elev p-3"
              data-testid="step-editor"
            >
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <strong>Step {i + 1}</strong>
                <span className="flex gap-1">
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    aria-label={`Move step ${i + 1} up`}
                    disabled={i === 0}
                    onClick={() => moveStep(i, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    aria-label={`Move step ${i + 1} down`}
                    disabled={i === steps.length - 1}
                    onClick={() => moveStep(i, 1)}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    aria-label={`Remove step ${i + 1}`}
                    onClick={() => setSteps((x) => x.filter((y) => y.key !== s.key))}
                  >
                    Remove
                  </button>
                </span>
              </div>
              <div className="grid grid-cols-1 gap-x-3 md:grid-cols-2">
                <div className="field mb-0!">
                  <label htmlFor={`${id}-step-${s.key}-i`}>Step {i + 1} instruction</label>
                  <textarea
                    id={`${id}-step-${s.key}-i`}
                    rows={2}
                    maxLength={2000}
                    value={s.instruction}
                    onChange={(e) => updateStep(s.key, { instruction: e.target.value })}
                  />
                </div>
                <div className="field mb-0!">
                  <label htmlFor={`${id}-step-${s.key}-e`}>Step {i + 1} expected result</label>
                  <textarea
                    id={`${id}-step-${s.key}-e`}
                    rows={2}
                    maxLength={2000}
                    value={s.expected_result}
                    onChange={(e) => updateStep(s.key, { expected_result: e.target.value })}
                  />
                </div>
              </div>
            </li>
          ))}
        </ol>
        <button
          type="button"
          className="btn btn-secondary btn-sm mt-3"
          onClick={() => setSteps((s) => [...s, newStep()])}
        >
          Add step
        </button>
      </fieldset>

      {area('expected_result', 'Overall expected result')}
      {input('tags', 'Tags', 'comma-separated')}
      {input('automated_test_id', 'Linked automated test', 'suite::classname::name')}
      {area('requirements', 'Requirements', 'One per line.')}
      {area('github_issues', 'GitHub issues', 'owner/repo#123 or issue URLs, one per line.')}
      {area('repositories', 'Repositories', 'owner/name, one per line.')}
      {area('source_paths', 'Source paths', 'Repository-relative paths or globs, one per line.')}
      {testCase && area('change_note', 'Change note', 'Saved with the new version (optional).')}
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

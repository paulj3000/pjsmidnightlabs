import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { Field } from '../../../components/Form';
import { RequirementsPage } from '../../../components/requirements/RequirementsPage';
import { REQUIREMENT_PRIORITIES } from '../../../components/requirements/requirementOptions';
import { ErrorState, Loading } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import {
  REQUIREMENT_TYPES,
  type Requirement,
  type RequirementInput,
  type RequirementType,
} from '../../../types/work';
import { labelize } from '../../../utils/format';
import { ActionError, SelectField, TextAreaField, lines, useLoader } from '../qa/pageKit';
import { qaLink, useQaProject } from '../qa/useQaProject';

const MAX_CRITERIA = 50;

interface Values {
  title: string;
  description: string;
  business_justification: string;
  type: RequirementType;
  priority: Requirement['priority'];
  criteria: Array<{ id?: string; text: string; key: string }>;
  repositories: string;
  test_case_ids: string;
  defect_ids: string;
}

let keySeq = 0;
const nextKey = () => `c${++keySeq}`;

function valuesFrom(r?: Requirement): Values {
  return {
    title: r?.title ?? '',
    description: r?.description ?? '',
    business_justification: r?.business_justification ?? '',
    type: r?.type ?? 'functional',
    priority: r?.priority ?? 'medium',
    criteria: (r?.acceptance_criteria ?? []).map((c) => ({ id: c.id, text: c.text, key: nextKey() })),
    repositories: (r?.repositories ?? []).join('\n'),
    test_case_ids: (r?.test_case_ids ?? []).join('\n'),
    defect_ids: (r?.defect_ids ?? []).join('\n'),
  };
}

function toInput(v: Values): RequirementInput {
  return {
    title: v.title.trim(),
    description: v.description.trim() || null,
    business_justification: v.business_justification.trim() || null,
    type: v.type,
    priority: v.priority,
    acceptance_criteria: v.criteria
      .filter((c) => c.text.trim())
      .map((c) => (c.id ? { id: c.id, text: c.text.trim() } : { text: c.text.trim() })),
    repositories: lines(v.repositories),
    test_case_ids: lines(v.test_case_ids),
    defect_ids: lines(v.defect_ids),
  };
}

export default function RequirementForm() {
  const { requirementId } = useParams();
  const { projectId } = useQaProject();
  const editing = !!requirementId;
  useDocumentTitle(editing ? 'Edit requirement' : 'New requirement');
  return (
    <RequirementsPage
      title={editing ? 'Edit requirement' : 'New requirement'}
      breadcrumb={
        <Link to={qaLink(editing ? `/requirements/${requirementId}` : '/requirements', projectId)}>
          ← {editing ? 'Requirement' : 'Requirements'}
        </Link>
      }
    >
      {editing ? <EditLoader requirementId={requirementId} /> : <RequirementEditor key="new" />}
    </RequirementsPage>
  );
}

function EditLoader({ requirementId }: { requirementId: string }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const loader = useLoader(
    (signal) => api.work.getRequirement(projectId, requirementId, signal),
    `${projectId}|${requirementId}`,
  );
  if (loader.loading) return <Loading label="Loading requirement…" />;
  if (loader.error && !loader.data)
    return <ErrorState title="Could not load the requirement" message={errorMessage(loader.error)} />;
  if (!loader.data) return null;
  return <RequirementEditor key={loader.data.version} existing={loader.data} onReload={loader.reload} />;
}

function RequirementEditor({ existing, onReload }: { existing?: Requirement; onReload?: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const { projectId } = useQaProject();
  const [v, setV] = useState<Values>(() => valuesFrom(existing));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const set = (patch: Partial<Values>) => setV((prev) => ({ ...prev, ...patch }));

  function setCriterion(key: string, text: string) {
    set({ criteria: v.criteria.map((c) => (c.key === key ? { ...c, text } : c)) });
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!v.title.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const saved = existing
        ? await api.work.updateRequirement(projectId, existing.requirement_id, {
            ...toInput(v),
            expected_version: existing.version,
          })
        : await api.work.createRequirement(projectId, toInput(v));
      navigate(qaLink(`/requirements/${saved.requirement_id}`, projectId));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card">
      <form onSubmit={submit} className="max-w-[900px]" aria-label="Requirement">
        {existing && (
          <p className="text-[0.85rem] text-muted">
            Editing {existing.key} (version {existing.version}). Changing the content creates a new immutable
            version; earlier versions stay available.
          </p>
        )}
        <Field
          label="Title"
          value={v.title}
          maxLength={300}
          required
          onChange={(e) => set({ title: e.target.value })}
        />
        <div className="grid gap-x-4 sm:grid-cols-2">
          <SelectField
            label="Type"
            value={v.type}
            onChange={(e) => set({ type: e.target.value as RequirementType })}
            options={REQUIREMENT_TYPES.map((t) => ({ value: t, label: labelize(t) }))}
          />
          <SelectField
            label="Priority"
            value={v.priority}
            onChange={(e) => set({ priority: e.target.value as Requirement['priority'] })}
            options={REQUIREMENT_PRIORITIES.map((t) => ({ value: t, label: labelize(t) }))}
          />
        </div>
        <TextAreaField
          label="Description"
          rows={5}
          maxLength={10000}
          value={v.description}
          onChange={(e) => set({ description: e.target.value })}
        />
        <TextAreaField
          label="Business justification"
          maxLength={5000}
          value={v.business_justification}
          onChange={(e) => set({ business_justification: e.target.value })}
        />
        <fieldset className="mb-4">
          <legend className="font-semibold">Acceptance criteria</legend>
          {v.criteria.length === 0 && (
            <p className="text-[0.85rem] text-muted">No acceptance criteria yet.</p>
          )}
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {v.criteria.map((c, i) => (
              <li key={c.key} className="flex items-start gap-2">
                <label className="sr-only" htmlFor={`ac-${c.key}`}>
                  Acceptance criterion {i + 1}
                </label>
                <textarea
                  id={`ac-${c.key}`}
                  rows={2}
                  maxLength={2000}
                  className="min-w-0 flex-1"
                  value={c.text}
                  onChange={(e) => setCriterion(c.key, e.target.value)}
                />
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  aria-label={`Remove acceptance criterion ${i + 1}`}
                  onClick={() => set({ criteria: v.criteria.filter((x) => x.key !== c.key) })}
                >
                  Remove
                </button>
              </li>
            ))}
          </ol>
          <button
            type="button"
            className="btn btn-secondary btn-sm mt-2"
            disabled={v.criteria.length >= MAX_CRITERIA}
            onClick={() => set({ criteria: [...v.criteria, { text: '', key: nextKey() }] })}
          >
            Add acceptance criterion
          </button>
        </fieldset>
        <div className="grid gap-x-4 sm:grid-cols-3">
          <TextAreaField
            label="Repositories"
            hint="One owner/repo per line."
            value={v.repositories}
            onChange={(e) => set({ repositories: e.target.value })}
          />
          <TextAreaField
            label="Test case ids"
            hint="One per line."
            value={v.test_case_ids}
            onChange={(e) => set({ test_case_ids: e.target.value })}
          />
          <TextAreaField
            label="Defect ids"
            hint="One per line."
            value={v.defect_ids}
            onChange={(e) => set({ defect_ids: e.target.value })}
          />
        </div>
        <ActionError error={error} onReload={onReload} />
        <div className="flex flex-wrap gap-2">
          <button type="submit" className="btn btn-primary" disabled={busy || !v.title.trim()}>
            {existing ? 'Save changes' : 'Create requirement'}
          </button>
          <Link
            className="btn btn-secondary"
            to={qaLink(existing ? `/requirements/${existing.requirement_id}` : '/requirements', projectId)}
          >
            Cancel
          </Link>
        </div>
      </form>
    </section>
  );
}

/** The defect form shared by the defect list (create) and the defect detail page (edit). */
import { Field } from '../../../components/Form';
import type { DefectInput, DefectSeverity, QaEnvironment, QaPriority } from '../../../types/qa';
import { ENVIRONMENT_LABELS, PRIORITY_LABELS, SEVERITY_LABELS } from '../../../utils/qaLabels';
import { SelectField, TextAreaField, lines, optionsFrom } from './pageKit';

export interface DefectFormValues {
  title: string;
  description: string;
  severity: DefectSeverity;
  priority: QaPriority;
  environment: QaEnvironment | '';
  reproduction_steps: string;
  expected_behavior: string;
  actual_behavior: string;
  affected_version: string;
  affected_commit: string;
  repository: string;
  github_issue: string;
  pull_requests: string;
  assignee: string;
  resolution_notes: string;
  fix_commit: string;
  duplicate_of: string;
  tags: string;
}

// eslint-disable-next-line react-refresh/only-export-components
export const EMPTY_DEFECT: DefectFormValues = {
  title: '',
  description: '',
  severity: 'medium',
  priority: 'medium',
  environment: '',
  reproduction_steps: '',
  expected_behavior: '',
  actual_behavior: '',
  affected_version: '',
  affected_commit: '',
  repository: '',
  github_issue: '',
  pull_requests: '',
  assignee: '',
  resolution_notes: '',
  fix_commit: '',
  duplicate_of: '',
  tags: '',
};

/** Converts the form to API input. On update, cleared text fields are sent as null. */
// eslint-disable-next-line react-refresh/only-export-components
export function defectInput(v: DefectFormValues, forUpdate: boolean): DefectInput {
  const text = (s: string) => (s.trim() ? s.trim() : forUpdate ? null : undefined);
  const input: DefectInput = {
    title: v.title.trim(),
    description: text(v.description),
    severity: v.severity,
    priority: v.priority,
    environment: v.environment ? v.environment : forUpdate ? null : undefined,
    reproduction_steps: text(v.reproduction_steps),
    expected_behavior: text(v.expected_behavior),
    actual_behavior: text(v.actual_behavior),
    affected_version: text(v.affected_version),
    affected_commit: text(v.affected_commit),
    repository: text(v.repository),
    github_issue: text(v.github_issue),
    pull_requests: lines(v.pull_requests),
    assignee: text(v.assignee),
    resolution_notes: text(v.resolution_notes),
    fix_commit: text(v.fix_commit),
    duplicate_of: text(v.duplicate_of),
    tags: lines(v.tags.replace(/,/g, '\n')),
  };
  for (const k of Object.keys(input) as (keyof DefectInput)[]) if (input[k] === undefined) delete input[k];
  return input;
}

/** Every editable DefectInput field. Used for both create and edit. */
export function DefectFields({
  values,
  onChange,
}: {
  values: DefectFormValues;
  onChange: (patch: Partial<DefectFormValues>) => void;
}) {
  const t = (k: keyof DefectFormValues) => ({
    value: values[k],
    onChange: (e: { target: { value: string } }) =>
      onChange({ [k]: e.target.value } as Partial<DefectFormValues>),
  });
  return (
    <div className="grid gap-x-4 sm:grid-cols-2">
      <div className="sm:col-span-2">
        <Field label="Title" required maxLength={200} {...t('title')} />
      </div>
      <SelectField label="Severity" options={optionsFrom(SEVERITY_LABELS)} {...t('severity')} />
      <SelectField label="Priority" options={optionsFrom(PRIORITY_LABELS)} {...t('priority')} />
      <SelectField
        label="Environment"
        options={optionsFrom(ENVIRONMENT_LABELS, 'Not specified')}
        {...t('environment')}
      />
      <Field
        label="Assignee"
        hint="A developer name, or an agent id (agt_…)"
        maxLength={200}
        {...t('assignee')}
      />
      <div className="sm:col-span-2">
        <TextAreaField label="Description" maxLength={10000} {...t('description')} />
      </div>
      <div className="sm:col-span-2">
        <TextAreaField label="Reproduction steps" maxLength={10000} {...t('reproduction_steps')} />
      </div>
      <TextAreaField label="Expected behavior" maxLength={4000} {...t('expected_behavior')} />
      <TextAreaField label="Actual behavior" maxLength={4000} {...t('actual_behavior')} />
      <Field label="Affected version" maxLength={100} {...t('affected_version')} />
      <Field label="Affected commit" maxLength={40} {...t('affected_commit')} />
      <Field label="Repository" placeholder="owner/name" maxLength={200} {...t('repository')} />
      <Field
        label="GitHub issue"
        placeholder="owner/repo#123 or issue URL"
        maxLength={500}
        {...t('github_issue')}
      />
      <TextAreaField
        label="Pull requests"
        hint="One per line: owner/repo#123 or a pull request URL"
        rows={2}
        {...t('pull_requests')}
      />
      <Field label="Tags" hint="Comma separated" maxLength={500} {...t('tags')} />
      <Field label="Fix commit" maxLength={40} {...t('fix_commit')} />
      <Field label="Duplicate of" hint="Defect id or key" maxLength={100} {...t('duplicate_of')} />
      <div className="sm:col-span-2">
        <TextAreaField label="Resolution notes" maxLength={4000} {...t('resolution_notes')} />
      </div>
    </div>
  );
}

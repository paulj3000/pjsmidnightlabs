/**
 * Field-level comparison of two requirement versions. Values are flattened to plain text; nothing is
 * interpreted as markup.
 */
import type { RequirementVersion } from '../../types/work';
import { labelize } from '../../utils/format';

export interface FieldDiff {
  field: string;
  label: string;
  from: string;
  to: string;
  changed: boolean;
}

const FIELDS: Array<{ field: keyof RequirementVersion; label: string }> = [
  { field: 'title', label: 'Title' },
  { field: 'type', label: 'Type' },
  { field: 'priority', label: 'Priority' },
  { field: 'description', label: 'Description' },
  { field: 'business_justification', label: 'Business justification' },
  { field: 'acceptance_criteria', label: 'Acceptance criteria' },
];

export function versionText(v: RequirementVersion, field: keyof RequirementVersion): string {
  const value = v[field];
  if (field === 'acceptance_criteria') {
    return v.acceptance_criteria.map((c, i) => `${i + 1}. ${c.text}`).join('\n');
  }
  if (field === 'type' || field === 'priority') return value ? labelize(String(value)) : '';
  if (value === null || value === undefined) return '';
  return String(value);
}

export function diffVersions(a: RequirementVersion, b: RequirementVersion): FieldDiff[] {
  return FIELDS.map(({ field, label }) => {
    const from = versionText(a, field);
    const to = versionText(b, field);
    return { field, label, from, to, changed: from !== to };
  });
}

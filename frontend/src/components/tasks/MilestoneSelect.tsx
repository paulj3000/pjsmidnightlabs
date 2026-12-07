/** Milestone picker: a select of the project's milestones, or a plain id field when they cannot load. */
import { useId } from 'react';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';

export function MilestoneSelect({
  projectId,
  value,
  onChange,
  label = 'Milestone',
  emptyLabel = 'No milestone',
  compact = false,
}: {
  projectId: string;
  value: string;
  onChange: (value: string) => void;
  label?: string;
  emptyLabel?: string;
  /** Compact mode (filter rows): no visible label, aria-label only. */
  compact?: boolean;
}) {
  const api = useApi();
  const id = useId();
  const { data, error } = useLoader(
    (signal) => api.work.listMilestones(projectId, { limit: 100 }, signal).then((r) => r.data.items),
    `milestones|${projectId}`,
  );
  const control =
    error || !data ? (
      <input
        id={id}
        aria-label={compact ? label : undefined}
        placeholder={compact ? `${label} id…` : 'Milestone id'}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    ) : (
      <select
        id={id}
        aria-label={compact ? label : undefined}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        <option value="">{emptyLabel}</option>
        {value && !data.some((m) => m.milestone_id === value) && <option value={value}>{value}</option>}
        {data.map((m) => (
          <option key={m.milestone_id} value={m.milestone_id}>
            {m.key} · {m.name}
          </option>
        ))}
      </select>
    );
  if (compact) return control;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {control}
    </div>
  );
}

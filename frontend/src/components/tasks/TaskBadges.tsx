/** Badges for the Task Manager. Values are always rendered as text. */
import type { ReactNode } from 'react';
import type { MilestoneStatus, TaskPriority, TaskStatus, TaskType } from '../../types/work';
import {
  MILESTONE_STATUS_LABELS,
  MILESTONE_STATUS_TONES,
  TASK_PRIORITY_LABELS,
  TASK_PRIORITY_TONES,
  TASK_STATUS_LABELS,
  TASK_STATUS_TONES,
  TASK_TYPE_LABELS,
  percentText,
  type TaskTone,
} from '../../utils/taskLabels';

function Badge({ tone, children, title }: { tone: TaskTone; children: ReactNode; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}

export function TaskStatusBadge({ status }: { status: TaskStatus }) {
  return (
    <Badge tone={TASK_STATUS_TONES[status] ?? 'neutral'} title="Task status">
      {TASK_STATUS_LABELS[status] ?? status}
    </Badge>
  );
}

export function TaskPriorityBadge({ priority }: { priority: TaskPriority }) {
  return (
    <Badge tone={TASK_PRIORITY_TONES[priority] ?? 'neutral'} title="Priority">
      {TASK_PRIORITY_LABELS[priority] ?? priority}
    </Badge>
  );
}

export function TaskTypeBadge({ type }: { type: TaskType }) {
  return (
    <Badge tone="neutral" title="Task type">
      {TASK_TYPE_LABELS[type] ?? type}
    </Badge>
  );
}

export function MilestoneStatusBadge({ status }: { status: MilestoneStatus }) {
  return (
    <Badge tone={MILESTONE_STATUS_TONES[status] ?? 'neutral'} title="Milestone status">
      {MILESTONE_STATUS_LABELS[status] ?? status}
    </Badge>
  );
}

export function SatisfiedBadge({ satisfied }: { satisfied: boolean }) {
  return satisfied ? (
    <Badge tone="good" title="Dependency state">
      Satisfied
    </Badge>
  ) : (
    <Badge tone="warn" title="Dependency state">
      Not satisfied
    </Badge>
  );
}

/** A percentage, or "Not enough data" when the API returned null (never a fabricated 0 %). */
export function Percent({ value, label }: { value: number | null | undefined; label: string }) {
  const known = value !== null && value !== undefined && !Number.isNaN(value);
  return (
    <div className="flex flex-col gap-1" data-testid="percent">
      <span className="text-[0.8rem] text-muted">{label}</span>
      <span className={known ? 'text-[1.3rem] font-bold tabular-nums' : 'text-muted'}>
        {percentText(value)}
      </span>
      {known && (
        <div
          role="progressbar"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(value)}
          className="h-1.5 w-full overflow-hidden rounded-full bg-line"
        >
          <div className="h-full bg-accent" style={{ width: `${Math.max(0, Math.min(100, value))}%` }} />
        </div>
      )}
    </div>
  );
}

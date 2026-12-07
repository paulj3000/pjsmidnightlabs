/**
 * Badges and labels for the Requirements Manager and traceability. Values render as text only.
 */
import type { ReactNode } from 'react';
import type { RequirementStatus, TaskStatus, TraceVerdict } from '../../types/work';
import { labelize } from '../../utils/format';
import { VERDICT_LABELS } from './requirementOptions';

type Tone = 'good' | 'info' | 'warn' | 'bad' | 'neutral';

function Badge({ tone, title, children }: { tone: Tone; title?: string; children: ReactNode }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      {children}
    </span>
  );
}

const REQUIREMENT_TONES: Partial<Record<RequirementStatus, Tone>> = {
  approved: 'info',
  in_development: 'info',
  implemented: 'info',
  awaiting_verification: 'warn',
  verified: 'good',
  rejected: 'bad',
  deferred: 'neutral',
  archived: 'neutral',
};

export function RequirementStatusBadge({ status }: { status: RequirementStatus }) {
  return (
    <Badge tone={REQUIREMENT_TONES[status] ?? 'neutral'} title="Requirement status">
      {labelize(status)}
    </Badge>
  );
}

const TASK_TONES: Partial<Record<TaskStatus, Tone>> = {
  in_development: 'info',
  assigned: 'info',
  code_review: 'info',
  integration: 'info',
  ready_for_qa: 'warn',
  qa_in_progress: 'warn',
  blocked: 'warn',
  qa_failed: 'bad',
  verified: 'good',
  completed: 'good',
};

export function TaskStatusPill({ status }: { status: TaskStatus }) {
  return (
    <Badge tone={TASK_TONES[status] ?? 'neutral'} title="Task status">
      {labelize(status)}
    </Badge>
  );
}

const VERDICT_TONES: Record<TraceVerdict, Tone> = {
  verified: 'good',
  in_progress: 'info',
  not_started: 'neutral',
  failing: 'bad',
  unknown: 'warn',
};

export function VerdictBadge({ verdict }: { verdict: TraceVerdict }) {
  return (
    <Badge tone={VERDICT_TONES[verdict] ?? 'neutral'} title="Traceability verdict">
      {VERDICT_LABELS[verdict] ?? labelize(verdict)}
    </Badge>
  );
}

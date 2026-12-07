/** Option lists shared by the Requirements Manager pages. */
import { TASK_PRIORITIES, type TraceVerdict } from '../../types/work';

export const REQUIREMENT_PRIORITIES = TASK_PRIORITIES.filter((p) => p !== 'backlog');

export const VERDICT_LABELS: Record<TraceVerdict, string> = {
  verified: 'Verified',
  in_progress: 'In progress',
  not_started: 'Not started',
  failing: 'Failing',
  unknown: 'Unknown',
};

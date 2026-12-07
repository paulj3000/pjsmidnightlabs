/**
 * Error notices for Task Manager writes. A 409 can mean several different things (a concurrent edit, an
 * invalid transition, incomplete dependencies, a dependency cycle, …); each is explained separately so a
 * concurrent edit is never confused with a workflow rule.
 */
import { Notice } from '../States';
import { ApiError, errorMessage } from '../../services/apiClient';

// eslint-disable-next-line react-refresh/only-export-components
export function errorCode(err: unknown): string | null {
  return err instanceof ApiError ? err.code : null;
}

/** True for the API's optimistic-concurrency rejection (409 version_conflict). */
// eslint-disable-next-line react-refresh/only-export-components
export function isVersionConflict(err: unknown): boolean {
  return (
    err instanceof ApiError &&
    err.status === 409 &&
    (err.code === 'version_conflict' || err.code === 'conflict')
  );
}

const TITLES: Record<string, string> = {
  invalid_transition: 'That status change is not allowed by the project workflow.',
  dependencies_incomplete: 'Prerequisite tasks are not finished yet.',
  acceptance_criteria_unmet: 'Every acceptance criterion must be met with evidence first.',
  dependency_cycle: 'That dependency would create a cycle.',
  external_write_disabled: 'Writing to the external system is disabled.',
  wip_limit_reached: 'A work-in-progress limit is reached.',
};

/** Plain-text explanation of a failed task write. */
// eslint-disable-next-line react-refresh/only-export-components
export function taskErrorText(err: unknown): string {
  const code = errorCode(err);
  const title = code ? TITLES[code] : undefined;
  const message = errorMessage(err);
  return title ? `${title} ${message}` : message;
}

export function TaskActionError({ error, onReload }: { error: unknown; onReload?: () => void }) {
  if (!error) return null;
  if (isVersionConflict(error)) {
    return (
      <Notice kind="error">
        <strong>Someone else changed this task while you were working on it.</strong> Your change was not
        saved. Reload to see the latest version, then apply your change again.{' '}
        {onReload && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={onReload}>
            Reload latest
          </button>
        )}
      </Notice>
    );
  }
  const code = errorCode(error);
  const title = code ? TITLES[code] : undefined;
  return (
    <Notice kind="error">
      {title && <strong>{title} </strong>}
      <span className="wrap-anywhere">{errorMessage(error)}</span>
    </Notice>
  );
}

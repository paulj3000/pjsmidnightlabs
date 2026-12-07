/**
 * Traceability chain of one requirement:
 * requirement → tasks → pull requests → automated tests → manual QA → verification.
 * Code alone never verifies a requirement; the verdict and its explanation come from the API and are
 * shown as text.
 */
import type { ReactNode } from 'react';
import { Link } from 'react-router';
import type { RequirementTrace, TraceTask } from '../../types/work';
import { qaLink } from '../../pages/app/qa/useQaProject';
import { ExternalLink } from '../Platform';
import { TaskStatusPill, VerdictBadge } from './RequirementBadges';

function prLabel(pr: TraceTask['pull_requests'][number]): string {
  const state = pr.merged ? 'merged' : pr.state || 'state unknown';
  return `${pr.repository}#${pr.number} (${state})`;
}

function Step({ label, children }: { label: string; children: ReactNode }) {
  return (
    <li className="min-w-0 rounded border border-line p-2">
      <div className="text-[0.75rem] font-semibold tracking-wide text-muted uppercase">{label}</div>
      <div className="text-[0.88rem] wrap-anywhere">{children}</div>
    </li>
  );
}

function TaskChain({ t, projectId }: { t: TraceTask; projectId: string }) {
  const { automated: a, manual: m } = t;
  return (
    <li className="mb-3" data-testid="trace-task">
      <ol
        className="m-0 grid list-none gap-2 p-0 sm:grid-cols-2 lg:grid-cols-5"
        aria-label={`Chain for ${t.task.key}`}
      >
        <Step label="Task">
          <Link to={qaLink(`/tasks/${t.task.task_id}`, projectId)}>
            <span className="mr-1 text-muted">{t.task.key}</span>
            {t.task.title}
          </Link>
          <div className="mt-1">
            <TaskStatusPill status={t.task.status} />
          </div>
        </Step>
        <Step label="Pull requests">
          {t.pull_requests.length === 0 ? (
            <span className="text-muted">None linked</span>
          ) : (
            <ul className="m-0 list-none p-0">
              {t.pull_requests.map((pr) => (
                <li key={`${pr.repository}#${pr.number}`}>
                  <ExternalLink href={pr.url}>{prLabel(pr)}</ExternalLink>
                </li>
              ))}
            </ul>
          )}
        </Step>
        <Step label="Automated tests">
          {a.reports === 0 && a.passed === 0 && a.failed === 0 ? (
            <span className="text-muted">No results</span>
          ) : (
            `${a.passed} passed, ${a.failed} failed`
          )}
        </Step>
        <Step label="Manual QA">
          {m.passed + m.failed + m.not_run === 0 ? (
            <span className="text-muted">No linked QA</span>
          ) : (
            `${m.passed} passed, ${m.failed} failed, ${m.not_run} not run`
          )}
        </Step>
        <Step label="Verification">{t.verified ? 'Verified by a user' : 'Not verified'}</Step>
      </ol>
    </li>
  );
}

export function TraceChain({ trace, projectId }: { trace: RequirementTrace; projectId: string }) {
  return (
    <div>
      <p className="mb-2 flex flex-wrap items-center gap-2">
        <strong>Verdict:</strong> <VerdictBadge verdict={trace.verdict} />
      </p>
      {trace.explanation.length > 0 && (
        <ul className="mb-3 pl-5 text-[0.88rem]" aria-label="How the verdict was determined">
          {trace.explanation.map((e, i) => (
            <li key={i} className="wrap-anywhere">
              {e}
            </li>
          ))}
        </ul>
      )}
      {trace.tasks.length === 0 ? (
        <p className="text-muted">No tasks implement this requirement yet.</p>
      ) : (
        <ul className="m-0 list-none p-0" aria-label="Implementation chain">
          {trace.tasks.map((t) => (
            <TaskChain key={t.task.task_id} t={t} projectId={projectId} />
          ))}
        </ul>
      )}
      <dl className="kv mt-2">
        <dt>Linked test cases</dt>
        <dd>
          {trace.test_cases.length === 0 ? (
            <span className="text-muted">None</span>
          ) : (
            <ul className="m-0 list-none p-0">
              {trace.test_cases.map((c) => (
                <li key={c.case_id} className="wrap-anywhere">
                  <Link to={qaLink(`/qa/cases/${c.case_id}`, projectId)}>{c.title}</Link>{' '}
                  <span className="text-muted">({c.latest_result.replace(/_/g, ' ')})</span>
                </li>
              ))}
            </ul>
          )}
        </dd>
        <dt>Defects</dt>
        <dd>
          {trace.defects.open} open, {trace.defects.closed} closed
        </dd>
      </dl>
    </div>
  );
}

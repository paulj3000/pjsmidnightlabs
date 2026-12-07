import { useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router';
import { ConfirmDialog } from '../../../components/orchestrator/ConfirmDialog';
import { ExecutionBanners } from '../../../components/orchestrator/ExecutionBanners';
import { ExecutionLog } from '../../../components/orchestrator/ExecutionLog';
import { JobBudgetPanel } from '../../../components/orchestrator/JobBudgetPanel';
import { AgentReportedBadge, JobStatusBadge } from '../../../components/orchestrator/OrchestratorBadges';
import {
  ACTIVE_STATUSES,
  CANCELLABLE_STATUSES,
  DISPATCHABLE_STATUSES,
  LEASED_STATUSES,
  RECONCILE_RESOLUTIONS,
  RESCHEDULABLE_STATUSES,
  RETRYABLE_STATUSES,
  withProject,
  type ReconcileResolution,
} from '../../../components/orchestrator/constants';
import { PageHeader } from '../../../components/Platform';
import { JobTaskBranch } from '../../../components/tasks/JobTaskBranch';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type { DispatchCandidate, ExecutionJob, JobResult } from '../../../types/orchestrator';
import { formatDateTime, labelize, localInputToIso } from '../../../utils/format';
import { modelProviderLabel, providerLabel } from '../../../utils/orchestratorLabels';
import { TextBlock, useLoader } from '../qa/pageKit';

type DialogKind =
  'submit' | 'approve' | 'reject' | 'dispatch' | 'cancel' | 'reschedule' | 'retry' | 'reconcile' | 'edit';

const has = (list: readonly string[], status: string) => list.includes(status);
const REPO_RE = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;

export default function JobDetail() {
  const { jobId = '' } = useParams();
  const api = useApi();
  const [fast, setFast] = useState(false);
  const state = useAutoRefresh(
    (signal) => api.orchestrator.getJob(jobId, signal),
    `job:${jobId}`,
    fast ? 5000 : 60_000,
  );
  const job = state.data;
  const active = !!job && has(ACTIVE_STATUSES, job.status);
  // A dispatched job is about to be claimed: poll as often as for a running one so the page follows it.
  const awaitingClaim = !!job && !!job.host_id && has(DISPATCHABLE_STATUSES, job.status);
  if ((active || awaitingClaim) !== fast) setFast(active || awaitingClaim);
  useDocumentTitle(job ? `Job ${job.task_key ?? job.job_id}` : 'Job');

  if (state.loading) return <Loading label="Loading job…" />;
  if (!job) {
    if (state.error instanceof ApiError && state.error.status === 404) {
      return (
        <div className="mx-auto max-w-[1280px]">
          <EmptyState title="Job not found">
            <Link to="/orchestrator">Back to jobs</Link>
          </EmptyState>
        </div>
      );
    }
    return <ErrorState message={errorMessage(state.error)} />;
  }

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/orchestrator">Orchestrator</Link> / <span>Job</span>
          </>
        }
        title={
          <span className="flex flex-wrap items-center gap-3">
            {job.task_key ?? job.job_id} <JobStatusBadge status={job.status} />
          </span>
        }
        description={`Job ${job.job_id} · attempt ${job.attempt}`}
        actions={<RefreshBar {...state} onRefresh={state.refresh} intervalSeconds={fast ? 5 : 60} />}
      />
      <ExecutionBanners />
      <JobActions job={job} onChanged={state.refresh} />
      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-[3fr_2fr]">
        <div className="min-w-0">
          <PromptReview job={job} />
          <ResultSection job={job} />
        </div>
        <div className="min-w-0">
          <Summary job={job} />
          <LinkedTask job={job} />
          <JobTaskBranch job={job} />
          <UsageSection result={job.result} provider={job.provider} />
          <JobBudgetPanel jobId={job.job_id} refreshKey={`${job.status}:${job.attempt}`} />
        </div>
      </div>
      <ExecutionLog
        key={job.job_id}
        jobId={job.job_id}
        active={active}
        status={job.status}
        attempts={job.attempt}
      />
      <HistorySection job={job} />
      <GitHubSection job={job} />
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted">{label}</dt>
      <dd className="m-0 wrap-anywhere">{children}</dd>
    </>
  );
}

const DL = 'grid grid-cols-[minmax(110px,auto)_1fr] gap-x-4 gap-y-1.5 text-[0.9rem]';

function Summary({ job }: { job: ExecutionJob }) {
  return (
    <section className="card" aria-labelledby="job-summary">
      <h2 id="job-summary">Summary</h2>
      <dl className={DL}>
        <Row label="Runtime">{providerLabel(job.provider)}</Row>
        <Row label="Model provider">{modelProviderLabel(job.model_provider)}</Row>
        <Row label="Model">{job.model ? <code>{job.model}</code> : 'Runtime default'}</Row>
        <Row label="Agent profile">
          <Link to={`/agents/profiles/${encodeURIComponent(job.agent_profile_id)}`}>
            {job.agent_profile_id}
          </Link>
        </Row>
        <Row label="Host">
          {job.host_id ? (
            <Link to={`/infrastructure/hosts/${encodeURIComponent(job.host_id)}`}>{job.host_id}</Link>
          ) : (
            'Not assigned'
          )}
        </Row>
        <Row label="Repository">{job.repository}</Row>
        <Row label="Base branch">{job.base_branch ?? '—'}</Row>
        <Row label="Target branch">{job.target_branch ?? '—'}</Row>
        <Row label="Priority">{labelize(job.priority)}</Row>
        <Row label="Scheduled">
          {job.scheduled_at ? formatDateTime(job.scheduled_at) : 'As soon as possible'}
        </Row>
        <Row label="Limits">
          {Math.round(job.limits.max_duration_seconds / 60)} min,{' '}
          {Math.round(job.limits.max_output_bytes / 1024)} KB output
          {job.limits.max_cost_usd != null ? `, $${job.limits.max_cost_usd}` : ''}
        </Row>
        <Row label="Created">{formatDateTime(job.created_at)}</Row>
        <Row label="Approved">
          {job.approved_at
            ? `${formatDateTime(job.approved_at)}${job.approved_by ? ` by ${job.approved_by}` : ''}`
            : '—'}
        </Row>
        <Row label="Started">{formatDateTime(job.started_at)}</Row>
        <Row label="Finished">{formatDateTime(job.finished_at)}</Row>
        {job.lease_expires_at && <Row label="Lease expires">{formatDateTime(job.lease_expires_at)}</Row>}
        {job.cancel_requested && <Row label="Cancellation">Requested; waiting for the host</Row>}
      </dl>
    </section>
  );
}

function LinkedTask({ job }: { job: ExecutionJob }) {
  const api = useApi();
  const task = useLoader(
    (signal) => api.work.getTask(job.project_id, job.task_id, signal),
    `task:${job.project_id}:${job.task_id}`,
  );
  const href = withProject(`/tasks/${encodeURIComponent(job.task_id)}`, job.project_id);
  return (
    <section className="card" aria-labelledby="job-task">
      <h2 id="job-task">Linked task</h2>
      <p className="m-0">
        <Link to={href} className="font-semibold">
          {task.data ? `${task.data.key} — ${task.data.title}` : (job.task_key ?? job.task_id)}
        </Link>
      </p>
      {task.data && (
        <p className="m-0 text-[0.85rem] text-muted">Task status: {labelize(task.data.status)}</p>
      )}
      {task.error && <p className="m-0 text-[0.85rem] text-muted">Task details are unavailable right now.</p>}
      {job.acceptance_criteria.length > 0 && (
        <>
          <h3 className="mt-3 text-[0.95rem]">Acceptance criteria</h3>
          <ul className="m-0 pl-5">
            {job.acceptance_criteria.map((c, i) => (
              <li key={i} className="wrap-anywhere">
                {c}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function PromptReview({ job }: { job: ExecutionJob }) {
  return (
    <section className="card" aria-labelledby="job-prompt">
      <h2 id="job-prompt">Prompt</h2>
      <p className="text-[0.85rem] text-muted">
        This exact text is sent to the agent. Approval is bound to its hash: any edit invalidates the
        approval.
      </p>
      <p className="text-[0.85rem]">
        Prompt hash:{' '}
        <code data-testid="prompt-hash" className="wrap-anywhere">
          {job.prompt_hash}
        </code>
      </p>
      <pre
        data-testid="prompt-text"
        className="max-h-[60vh] overflow-auto rounded-control border border-line p-3 text-[0.85rem] whitespace-pre-wrap wrap-anywhere"
      >
        {job.prompt}
      </pre>
    </section>
  );
}

function ResultSection({ job }: { job: ExecutionJob }) {
  const r = job.result;
  return (
    <section className="card" aria-labelledby="job-result">
      <h2 id="job-result">Result</h2>
      <Notice kind="info">
        A finished job does not complete or verify its task. Verification needs evidence recorded by a person
        on the task.
      </Notice>
      {job.error && (
        <Notice kind="error">
          {labelize(job.error.code)}: {job.error.message}
        </Notice>
      )}
      <h3 className="mt-3 flex items-center gap-2 text-[1rem]">
        What the agent reported <AgentReportedBadge />
      </h3>
      {!r ? (
        <p className="text-muted">No result has been reported yet.</p>
      ) : (
        <dl className={DL} data-testid="agent-result">
          <Row label="Outcome">{labelize(r.outcome)}</Row>
          <Row label="Exit code">{r.exit_code ?? '—'}</Row>
          <Row label="Summary">
            <TextBlock>{r.summary}</TextBlock>
          </Row>
          <Row label="Branch">{r.branch ?? '—'}</Row>
          <Row label="Commits">
            {r.commits.length === 0 ? (
              '—'
            ) : (
              <ul className="m-0 list-none p-0">
                {r.commits.map((c) => (
                  <li key={`${c.repository}@${c.sha}`}>
                    {c.repository}@<code>{c.sha.slice(0, 12)}</code>
                  </li>
                ))}
              </ul>
            )}
          </Row>
          <Row label="Pull requests">
            {r.pull_requests.length === 0 ? (
              '—'
            ) : (
              <ul className="m-0 list-none p-0">
                {r.pull_requests.map((p) => (
                  <li key={`${p.repository}#${p.number}`}>
                    {REPO_RE.test(p.repository) && Number.isInteger(p.number) ? (
                      <a
                        href={`https://github.com/${p.repository}/pull/${p.number}`}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        {p.repository}#{p.number}
                      </a>
                    ) : (
                      `${p.repository}#${p.number}`
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Row>
        </dl>
      )}
      <h3 className="mt-4 text-[1rem]">Verified evidence</h3>
      <p className="text-[0.9rem] text-muted" data-testid="verified-evidence">
        Nothing here is verified by the job itself. Review the commits and pull requests, then record evidence
        and verify the task from the{' '}
        <Link to={withProject(`/tasks/${encodeURIComponent(job.task_id)}`, job.project_id)}>task page</Link>.
      </p>
    </section>
  );
}

function UsageList({ values }: { values: Record<string, number> | null | undefined }) {
  if (!values || Object.keys(values).length === 0) return <p className="m-0 text-muted">Not reported</p>;
  return (
    <dl className={DL}>
      {Object.entries(values).map(([k, v]) => (
        <Row key={k} label={labelize(k)}>
          {typeof v === 'number' ? v.toLocaleString() : String(v)}
        </Row>
      ))}
    </dl>
  );
}

function UsageSection({
  result,
  provider,
}: {
  result: JobResult | null | undefined;
  provider?: ExecutionJob['provider'];
}) {
  return (
    <section className="card" aria-labelledby="job-usage">
      <h2 id="job-usage">Usage</h2>
      <h3 className="text-[0.95rem]">Reported by the provider</h3>
      <div data-testid="usage-provider">
        <UsageList values={result?.usage?.provider_reported} />
      </div>
      <h3 className="mt-3 text-[0.95rem]">Estimated</h3>
      <div data-testid="usage-estimated">
        <UsageList values={result?.usage?.estimated} />
      </div>
      <p className="mt-2 text-[0.8rem] text-muted">
        Estimates are calculated by PJS Midnight Labs and may differ from what the provider bills.
      </p>
      {provider === 'opencode' && (
        <p className="mt-1 text-[0.8rem] text-muted" data-testid="usage-opencode-note">
          OpenCode reports cost estimated from models.dev pricing, not the amount billed; budgets are enforced
          by the Orchestrator from that estimate and the reported tokens.
        </p>
      )}
    </section>
  );
}

function HistorySection({ job }: { job: ExecutionJob }) {
  const api = useApi();
  const history = useLoader(
    (signal) => api.orchestrator.getJobHistory(job.job_id, signal),
    `history:${job.job_id}:${job.status}:${job.attempt}:${job.version}`,
  );
  const h = history.data;
  return (
    <section className="card" aria-labelledby="job-history">
      <h2 id="job-history">History</h2>
      {history.loading && <Loading label="Loading history…" />}
      {history.error && !h && (
        <Notice kind="error">History could not be loaded: {errorMessage(history.error)}</Notice>
      )}
      {h && (
        <div className="grid grid-cols-1 gap-x-5 lg:grid-cols-3">
          <div className="min-w-0">
            <h3 className="text-[0.95rem]">Status changes</h3>
            {h.history.length === 0 ? (
              <p className="text-muted">None yet.</p>
            ) : (
              <ol className="m-0 flex list-none flex-col gap-1.5 p-0 text-[0.88rem]">
                {h.history.map((e, i) => (
                  <li key={i} data-testid="history-entry">
                    <span className="text-muted">{formatDateTime(e.at)}</span> —{' '}
                    {e.from ? `${labelize(e.from)} → ` : ''}
                    {labelize(e.to)} <span className="text-muted">by {e.actor}</span>
                    {e.reason && <div className="wrap-anywhere text-muted">{e.reason}</div>}
                  </li>
                ))}
              </ol>
            )}
          </div>
          <div className="min-w-0">
            <h3 className="text-[0.95rem]">Approvals</h3>
            {h.approvals.length === 0 ? (
              <p className="text-muted">None yet.</p>
            ) : (
              <ol className="m-0 flex list-none flex-col gap-1.5 p-0 text-[0.88rem]">
                {h.approvals.map((a, i) => (
                  <li key={i}>
                    <span className="text-muted">{formatDateTime(a.at)}</span> — {labelize(a.decision)} by{' '}
                    {a.by}
                    <div className="wrap-anywhere text-[0.8rem] text-muted">hash {a.prompt_hash}</div>
                  </li>
                ))}
              </ol>
            )}
          </div>
          <div className="min-w-0">
            <h3 className="text-[0.95rem]">Attempts</h3>
            {h.attempts.length === 0 ? (
              <p className="text-muted">No attempt yet.</p>
            ) : (
              <ol className="m-0 flex list-none flex-col gap-1.5 p-0 text-[0.88rem]">
                {h.attempts.map((a) => (
                  <li key={a.attempt}>
                    Attempt {a.attempt}
                    {a.host_id ? ` on ${a.host_id}` : ''} — {a.outcome ? labelize(a.outcome) : 'in progress'}
                    <div className="text-[0.8rem] text-muted">
                      started {formatDateTime(a.started_at ?? a.claimed_at)}, finished{' '}
                      {formatDateTime(a.finished_at)}
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </div>
        </div>
      )}
    </section>
  );
}

function GitHubSection({ job }: { job: ExecutionJob }) {
  const api = useApi();
  const gh = useLoader(
    (signal) => api.work.getTaskGitHub(job.project_id, job.task_id, signal),
    `task-github:${job.project_id}:${job.task_id}:${job.status}`,
  );
  const d = gh.data;
  const prs = d ? [...d.linked.pull_requests, ...d.detected.pull_requests] : [];
  const commits = d ? [...d.linked.commits, ...d.detected.commits] : [];
  return (
    <section className="card" aria-labelledby="job-github">
      <h2 id="job-github">Related GitHub activity</h2>
      {gh.loading && <Loading label="Loading GitHub activity…" />}
      {gh.error && !d && (
        <p className="text-muted">GitHub activity for this task is unavailable right now.</p>
      )}
      {d && prs.length === 0 && commits.length === 0 && d.detected.branches.length === 0 && (
        <p className="text-muted">No pull requests, commits or branches found for this task yet.</p>
      )}
      {d && (prs.length > 0 || commits.length > 0 || d.detected.branches.length > 0) && (
        <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.9rem]">
          {prs.map((p) => (
            <li key={`pr-${p.repository}#${p.number}`}>
              Pull request {p.repository}#{p.number}
              {p.title ? ` — ${p.title}` : ''}
              {p.state ? <span className="text-muted"> ({p.merged ? 'merged' : p.state})</span> : null}
            </li>
          ))}
          {commits.map((c) => (
            <li key={`c-${c.repository}@${c.sha}`}>
              Commit {c.repository}@<code>{c.sha.slice(0, 12)}</code>
              {c.message ? ` — ${c.message.split('\n')[0]}` : ''}
            </li>
          ))}
          {d.detected.branches.map((b) => (
            <li key={`b-${b.repository}:${b.name}`}>
              Branch {b.repository}:{b.name}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- actions

function JobActions({ job, onChanged }: { job: ExecutionJob; onChanged: () => void }) {
  const [dialog, setDialog] = useState<DialogKind | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const s = job.status;
  const close = (message?: string) => {
    setDialog(null);
    if (message) {
      setDone(message);
      onChanged();
    }
  };
  const btn = (kind: DialogKind, label: string, cls = 'btn btn-secondary') => (
    <button
      type="button"
      className={cls}
      onClick={() => {
        setDone(null);
        setDialog(kind);
      }}
    >
      {label}
    </button>
  );
  const buttons: ReactNode[] = [];
  if (s === 'draft') {
    buttons.push(btn('edit', 'Edit prompt'));
    buttons.push(btn('submit', 'Submit for approval', 'btn btn-primary'));
  }
  if (s === 'awaiting_approval') {
    buttons.push(btn('approve', 'Approve', 'btn btn-primary'));
    buttons.push(btn('reject', 'Reject'));
    buttons.push(btn('edit', 'Edit prompt'));
  }
  if (has(DISPATCHABLE_STATUSES, s)) buttons.push(btn('dispatch', 'Dispatch', 'btn btn-primary'));
  if (has(RESCHEDULABLE_STATUSES, s)) buttons.push(btn('reschedule', 'Reschedule'));
  if (has(RETRYABLE_STATUSES, s)) buttons.push(btn('retry', 'Retry', 'btn btn-primary'));
  if (s === 'recovery_required') buttons.push(btn('reconcile', 'Reconcile', 'btn btn-primary'));
  if (has(CANCELLABLE_STATUSES, s) && !job.cancel_requested)
    buttons.push(btn('cancel', 'Cancel job', 'btn btn-danger'));

  return (
    <section className="card" aria-label="Job actions">
      {s === 'recovery_required' && (
        <Notice kind="warning">
          <strong>Recovery required.</strong> The host lost track of this job after the agent had started, so
          it may already have changed files, pushed commits or opened pull requests. It is never restarted
          automatically: check the repository and the host, then reconcile it.
        </Notice>
      )}
      {done && <Notice kind="success">{done}</Notice>}
      {buttons.length === 0 ? (
        <p className="m-0 text-muted">
          No actions are available while the job is {labelize(s).toLowerCase()}.
        </p>
      ) : (
        <div className="flex flex-wrap gap-2">{buttons}</div>
      )}
      {dialog === 'submit' && <SubmitDialog job={job} onClose={close} />}
      {dialog === 'approve' && <ApproveDialog job={job} onClose={close} />}
      {dialog === 'reject' && <RejectDialog job={job} onClose={close} />}
      {dialog === 'dispatch' && <DispatchDialog job={job} onClose={close} />}
      {dialog === 'cancel' && <CancelDialog job={job} onClose={close} />}
      {dialog === 'reschedule' && <RescheduleDialog job={job} onClose={close} />}
      {dialog === 'retry' && <RetryDialog job={job} onClose={close} />}
      {dialog === 'reconcile' && <ReconcileDialog job={job} onClose={close} />}
      {dialog === 'edit' && <EditPromptDialog job={job} onClose={close} />}
    </section>
  );
}

type DialogProps = { job: ExecutionJob; onClose: (message?: string) => void };

/** Runs one action; keeps the dialog open with the error on failure. */
function useAction(onClose: (message?: string) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function run(fn: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      onClose(message);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }
  return { busy, error, run };
}

function SubmitDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  return (
    <ConfirmDialog
      title="Submit job for approval"
      confirmLabel="Submit"
      busy={a.busy}
      error={a.error}
      onCancel={() => onClose()}
      onConfirm={() => void a.run(() => api.orchestrator.submitJob(job.job_id), 'Job submitted.')}
    >
      <p>The prompt can no longer change without invalidating its approval once submitted.</p>
    </ConfirmDialog>
  );
}

function ApproveDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  return (
    <ConfirmDialog
      title="Approve job"
      confirmLabel="Approve"
      busy={a.busy}
      error={a.error}
      onCancel={() => onClose()}
      onConfirm={() =>
        void a.run(
          () => api.orchestrator.approveJob(job.job_id, { prompt_hash: job.prompt_hash }),
          'Job approved.',
        )
      }
    >
      <p>
        You approve exactly the prompt shown on this page (hash{' '}
        <code className="wrap-anywhere">{job.prompt_hash}</code>
        ). If it changed since you loaded the page, the approval is rejected and you need to review it again.
      </p>
      <p className="text-[0.9rem] text-muted">
        The job runs {providerLabel(job.provider)} on repository {job.repository}
        {job.target_branch ? `, branch ${job.target_branch}` : ''}.
      </p>
    </ConfirmDialog>
  );
}

function RejectDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  const [reason, setReason] = useState('');
  return (
    <ConfirmDialog
      title="Reject job"
      confirmLabel="Reject"
      danger
      busy={a.busy}
      error={a.error}
      confirmDisabled={!reason.trim()}
      onCancel={() => onClose()}
      onConfirm={() =>
        void a.run(
          () => api.orchestrator.rejectJob(job.job_id, { reason: reason.trim() }),
          'Job sent back to draft.',
        )
      }
    >
      <div className="field">
        <label htmlFor="reject-reason">Reason</label>
        <textarea
          id="reject-reason"
          required
          rows={3}
          maxLength={1000}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
    </ConfirmDialog>
  );
}

function DispatchDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  const preview = useLoader(
    (signal) => api.orchestrator.getDispatchPreview(job.job_id, signal),
    `preview:${job.job_id}`,
  );
  const [hostId, setHostId] = useState('');
  const candidates: DispatchCandidate[] = preview.data ?? [];
  const anyEligible = candidates.some((c) => c.eligible);
  return (
    <ConfirmDialog
      title="Dispatch job"
      confirmLabel="Dispatch"
      busy={a.busy}
      error={a.error}
      confirmDisabled={!preview.data || !anyEligible}
      onCancel={() => onClose()}
      onConfirm={() =>
        void a.run(
          () => api.orchestrator.dispatchJob(job.job_id, hostId ? { host_id: hostId } : {}),
          'Job dispatched.',
        )
      }
    >
      <p className="text-[0.9rem]">
        Dispatch checks the task&apos;s dependencies and every safety switch again. The chosen host claims the
        job on its next poll.
      </p>
      {preview.loading && <Loading label="Checking hosts…" />}
      {preview.error && <Notice kind="error">Could not check hosts: {errorMessage(preview.error)}</Notice>}
      {preview.data && (
        <fieldset>
          <legend className="font-semibold">Host</legend>
          <label className="flex items-start gap-2 py-1">
            <input
              type="radio"
              name="dispatch-host"
              value=""
              checked={hostId === ''}
              onChange={() => setHostId('')}
              disabled={!anyEligible}
            />
            <span>Automatic (best eligible host, chosen deterministically)</span>
          </label>
          {candidates.map((c) => (
            <label key={c.host_id} className="flex items-start gap-2 py-1" data-testid="dispatch-candidate">
              <input
                type="radio"
                name="dispatch-host"
                value={c.host_id}
                checked={hostId === c.host_id}
                onChange={() => setHostId(c.host_id)}
                disabled={!c.eligible}
              />
              <span className="min-w-0">
                <span className="font-semibold">{c.display_name}</span>{' '}
                <span className={c.eligible ? 'badge badge-good' : 'badge badge-neutral'}>
                  {c.eligible ? 'Eligible' : 'Not eligible'}
                </span>
                {c.reasons.length > 0 && (
                  <ul className="m-0 pl-5 text-[0.85rem] text-muted">
                    {c.reasons.map((r, i) => (
                      <li key={i}>{r}</li>
                    ))}
                  </ul>
                )}
              </span>
            </label>
          ))}
          {candidates.length === 0 && <p className="text-muted">No hosts are registered.</p>}
          {candidates.length > 0 && !anyEligible && (
            <Notice kind="warning">
              No host can run this job right now. The reasons are listed for each host.
            </Notice>
          )}
        </fieldset>
      )}
    </ConfirmDialog>
  );
}

function CancelDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  const [reason, setReason] = useState('');
  const leased = has(LEASED_STATUSES, job.status);
  return (
    <ConfirmDialog
      title="Cancel job"
      confirmLabel="Cancel job"
      danger
      busy={a.busy}
      error={a.error}
      onCancel={() => onClose()}
      onConfirm={() =>
        void a.run(
          () => api.orchestrator.cancelJob(job.job_id, reason.trim() ? { reason: reason.trim() } : {}),
          leased
            ? 'Cancellation requested. The host stops the agent on its next check-in.'
            : 'Job cancelled.',
        )
      }
    >
      {leased && (
        <p>
          A host is working on this job. It is asked to stop the agent; the job stays “cancelling” until the
          host confirms.
        </p>
      )}
      <div className="field">
        <label htmlFor="cancel-reason">Reason (optional)</label>
        <input
          id="cancel-reason"
          maxLength={500}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </div>
    </ConfirmDialog>
  );
}

function RescheduleDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  const [when, setWhen] = useState('');
  const iso = localInputToIso(when);
  return (
    <ConfirmDialog
      title="Reschedule job"
      confirmLabel="Reschedule"
      busy={a.busy}
      error={a.error}
      confirmDisabled={!iso}
      onCancel={() => onClose()}
      onConfirm={() =>
        iso &&
        void a.run(
          () => api.orchestrator.rescheduleJob(job.job_id, { scheduled_at: iso }),
          'Job rescheduled.',
        )
      }
    >
      <div className="field">
        <label htmlFor="reschedule-at">Run not before</label>
        <input
          id="reschedule-at"
          type="datetime-local"
          required
          value={when}
          onChange={(e) => setWhen(e.target.value)}
        />
        <small className="text-muted">Your local time.</small>
      </div>
    </ConfirmDialog>
  );
}

function RetryDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  return (
    <ConfirmDialog
      title="Retry job"
      confirmLabel="Retry"
      busy={a.busy}
      error={a.error}
      onCancel={() => onClose()}
      onConfirm={() => void a.run(() => api.orchestrator.retryJob(job.job_id), 'A new attempt was queued.')}
    >
      <p>
        A new attempt ({job.attempt + 1}) is queued with the same approved prompt. Check the previous
        attempt&apos;s log first if it may have left partial changes.
      </p>
    </ConfirmDialog>
  );
}

function ReconcileDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  const [resolution, setResolution] = useState<ReconcileResolution | ''>('');
  const [note, setNote] = useState('');
  const valid = !!resolution && !!note.trim();
  return (
    <ConfirmDialog
      title="Reconcile job"
      confirmLabel="Record resolution"
      busy={a.busy}
      error={a.error}
      confirmDisabled={!valid}
      onCancel={() => onClose()}
      onConfirm={() =>
        resolution &&
        void a.run(
          () => api.orchestrator.reconcileJob(job.job_id, { resolution, note: note.trim() }),
          'Resolution recorded.',
        )
      }
    >
      <p className="text-[0.9rem]">
        Contact with the agent was lost after it started. It may have modified the working tree, pushed
        commits or opened pull requests, so the job is not restarted automatically — doing so could duplicate
        or conflict with that work. Check the repository and host, then record what you found.
      </p>
      <div className="field">
        <label htmlFor="reconcile-resolution">Resolution</label>
        <select
          id="reconcile-resolution"
          required
          value={resolution}
          onChange={(e) => setResolution(e.target.value as ReconcileResolution | '')}
        >
          <option value="">Choose…</option>
          {Object.entries(RECONCILE_RESOLUTIONS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor="reconcile-note">Note (required)</label>
        <textarea
          id="reconcile-note"
          required
          rows={4}
          maxLength={2000}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="What you checked and found (branches, commits, pull requests, files)."
        />
      </div>
    </ConfirmDialog>
  );
}

function EditPromptDialog({ job, onClose }: DialogProps) {
  const api = useApi();
  const a = useAction(onClose);
  const [prompt, setPrompt] = useState(job.prompt);
  return (
    <ConfirmDialog
      title="Edit prompt"
      confirmLabel="Save prompt"
      busy={a.busy}
      error={a.error}
      confirmDisabled={!prompt.trim() || prompt === job.prompt}
      onCancel={() => onClose()}
      onConfirm={() =>
        void a.run(
          () => api.orchestrator.updateJob(job.job_id, { prompt, expected_version: job.version }),
          'Prompt saved. It has a new hash and needs approval again.',
        )
      }
    >
      <div className="field">
        <label htmlFor="edit-prompt">Prompt (plain text)</label>
        <textarea
          id="edit-prompt"
          rows={16}
          className="font-mono"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
        />
        <small className="text-muted">
          Saving changes the prompt hash; any earlier approval no longer applies.
        </small>
      </div>
    </ConfirmDialog>
  );
}

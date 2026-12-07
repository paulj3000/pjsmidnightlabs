import { useEffect, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { ErrorState, Loading, Notice } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import type { AiReviewApi } from '../../../../services/aiReviewApi';
import { errorMessage } from '../../../../services/apiClient';
import {
  FINDING_STATUSES,
  REASON_REQUIRED,
  type CodeLine,
  type FindingStatus,
  type ProposalAction,
  type ReviewDetail as ReviewDetailData,
  type ReviewFinding,
  type SourceContext,
  type VerificationLedger,
} from '../../../../types/aiReview';
import { labelize } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import { NotConfigured, PlainText, SeverityText, TextList, useAiGate } from '../pm/pmKit';
import {
  AdvisoryBadge,
  ReferenceBadge,
  shortSha,
  SimulatedBadge,
  SourceNotice,
  StalenessNotice,
  useReviewApi,
} from './reviewKit';

const POLL_MS = 3000;
const PROPOSALS: { action: ProposalAction; label: string }[] = [
  { action: 'corrective_task', label: 'Propose corrective task' },
  { action: 'qa_plan', label: 'Propose QA plan' },
  { action: 'defect', label: 'Propose defect' },
];
const CLOSED: FindingStatus[] = ['verified', 'dismissed', 'accepted_risk', 'superseded'];

function Code({ lines }: { lines: CodeLine[] }) {
  if (!lines.length) return null;
  return (
    <pre
      className="m-0 overflow-x-auto rounded-control border border-line p-2 text-[0.8rem]"
      data-testid="code"
    >
      {lines.map((l) => `${String(l.line).padStart(5)}${l.changed ? '+' : ' '} ${l.text}`).join('\n')}
    </pre>
  );
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      className="btn btn-secondary btn-sm"
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => setDone(true));
      }}
    >
      {done ? 'Copied' : label}
    </button>
  );
}

function StatusForm({
  api,
  reviewId,
  finding,
  onChanged,
}: {
  api: AiReviewApi;
  reviewId: string;
  finding: ReviewFinding;
  onChanged: () => void;
}) {
  const [status, setStatus] = useState<FindingStatus>(finding.status);
  const [reason, setReason] = useState('');
  const [evidence, setEvidence] = useState('');
  const [taskId, setTaskId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api.updateFinding(reviewId, finding.finding_id, {
        status,
        ...(reason.trim() ? { reason: reason.trim() } : {}),
        ...(evidence.trim() ? { evidence: evidence.trim() } : {}),
        ...(taskId.trim() ? { task_id: taskId.trim() } : {}),
        ...(finding.version ? { expected_version: finding.version } : {}),
      });
      onChanged();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form className="flex flex-wrap items-end gap-2" onSubmit={submit} aria-label="Change status">
      <label className="flex flex-col gap-1 text-[0.8rem]">
        Status
        <select
          aria-label="Finding status"
          value={status}
          onChange={(e) => setStatus(e.target.value as FindingStatus)}
        >
          {FINDING_STATUSES.map((s) => (
            <option key={s} value={s}>
              {labelize(s)}
            </option>
          ))}
        </select>
      </label>
      {status === 'assigned' && (
        <label className="flex flex-col gap-1 text-[0.8rem]">
          Existing task id
          <input value={taskId} onChange={(e) => setTaskId(e.target.value)} placeholder="tsk_…" />
        </label>
      )}
      {REASON_REQUIRED.includes(status) && (
        <label className="flex flex-col gap-1 text-[0.8rem]">
          Reason
          <input
            aria-label="Reason"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            maxLength={2000}
          />
        </label>
      )}
      <label className="flex flex-col gap-1 text-[0.8rem]">
        Evidence{status === 'verified' ? ' (required)' : ''}
        <input
          aria-label="Evidence"
          value={evidence}
          onChange={(e) => setEvidence(e.target.value)}
          maxLength={4000}
        />
      </label>
      <button type="submit" className="btn btn-secondary btn-sm" disabled={busy || status === finding.status}>
        Save status
      </button>
      {error && <Notice kind="error">{error}</Notice>}
    </form>
  );
}

function FindingCard({
  api,
  reviewId,
  finding,
  onChanged,
}: {
  api: AiReviewApi;
  reviewId: string;
  finding: ReviewFinding;
  onChanged: () => void;
}) {
  const [source, setSource] = useState<SourceContext | null>(null);
  const [message, setMessage] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const propose = async (action: ProposalAction) => {
    setMessage(null);
    try {
      const p = await api.proposeFromFinding(reviewId, finding.finding_id, action);
      setMessage({
        kind: 'success',
        text: `Pending ${labelize(p.kind)} proposal ${p.recommendation_id} created. It changes nothing until an owner approves it in the Recommendation Center.`,
      });
      onChanged();
    } catch (err) {
      setMessage({ kind: 'error', text: errorMessage(err) });
    }
  };
  const showSource = async () => {
    try {
      setSource(await api.getFindingSource(reviewId, finding.finding_id));
    } catch (err) {
      setSource({ available: false, reason: errorMessage(err) });
    }
  };
  const closed = CLOSED.includes(finding.status);
  return (
    <li className="flex flex-col gap-2 rounded-control border border-line p-3" data-testid="review-finding">
      <div className="flex flex-wrap items-baseline gap-2">
        <SeverityText value={finding.severity} />
        <strong className="wrap-anywhere">{finding.title}</strong>
        <span className="text-[0.8rem] text-muted">
          {labelize(finding.category)} · {labelize(finding.status)}
          {finding.confirmation ? ` · ${labelize(finding.confirmation)} vulnerability` : ''}
          {finding.reevaluation ? ` · ${labelize(finding.reevaluation)}` : ''}
        </span>
        <SimulatedBadge simulated={finding.simulated} label={finding.label} />
      </div>
      <ReferenceBadge finding={finding} />
      {finding.reviewed_sha && (
        <span className="text-[0.75rem] text-muted">Reported at commit {shortSha(finding.reviewed_sha)}</span>
      )}
      <Code lines={finding.code_evidence ?? []} />
      <PlainText>{finding.explanation}</PlainText>
      <div className="text-[0.85rem]">
        <strong>Impact:</strong> <span className="whitespace-pre-wrap">{finding.impact}</span>
      </div>
      <div className="text-[0.85rem]">
        <strong>Suggested correction:</strong>{' '}
        <span className="whitespace-pre-wrap">{finding.recommended_correction}</span>
      </div>
      {finding.recommended_tests.length > 0 && (
        <div className="text-[0.85rem]">
          <strong>Suggested tests:</strong>
          <TextList items={finding.recommended_tests} />
        </div>
      )}
      {finding.limitations && (
        <p className="m-0 text-[0.8rem] text-muted">Limitations: {finding.limitations}</p>
      )}
      <span className="text-[0.75rem] text-muted">
        {finding.standard === 'project_standard' ? 'Project standard' : 'General recommendation'} · evidence
        type: AI recommendation (not verification)
      </span>
      {finding.dismissal && (
        <span className="text-[0.8rem] text-muted">Dismissed: {finding.dismissal.reason}</span>
      )}
      {finding.task_id && <span className="text-[0.8rem]">Assigned to task {finding.task_id}</span>}
      {finding.recommendation_ids.length > 0 && (
        <span className="text-[0.8rem]">
          Proposals:{' '}
          {finding.recommendation_ids.map((r) => (
            <Link key={r} to={`/ai/recommendations/${encodeURIComponent(r)}`} className="mr-2">
              {r}
            </Link>
          ))}
        </span>
      )}
      <div className="flex flex-wrap gap-2">
        {finding.location_verified && finding.line_start != null && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void showSource()}>
            Show source context
          </button>
        )}
        {!closed &&
          PROPOSALS.map((p) => (
            <button
              key={p.action}
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => void propose(p.action)}
            >
              {p.label}
            </button>
          ))}
        <CopyButton text={finding.copy.github_comment} label="Copy as GitHub comment" />
        <CopyButton text={finding.copy.corrective_prompt} label="Copy corrective prompt" />
      </div>
      {message && <Notice kind={message.kind}>{message.text}</Notice>}
      {source &&
        (source.available ? (
          <div data-testid="source-context">
            <span className="text-[0.8rem] text-muted">
              {source.file_path} at {shortSha(source.sha)}
            </span>
            <Code lines={source.lines ?? []} />
          </div>
        ) : (
          <Notice kind="warning">{source.reason}</Notice>
        ))}
      <StatusForm api={api} reviewId={reviewId} finding={finding} onChanged={onChanged} />
      {finding.history.length > 0 && (
        <details>
          <summary className="text-[0.8rem]">History</summary>
          <ul className="m-0 pl-5 text-[0.8rem]">
            {finding.history.map((h, i) => (
              <li key={i}>
                {labelize(h.status)} by {h.actor === 'ai' ? 'AI review' : h.actor}
                {h.reason ? ` — ${h.reason}` : ''}
                {h.evidence ? ` (evidence: ${h.evidence})` : ''}
              </li>
            ))}
          </ul>
        </details>
      )}
    </li>
  );
}

function Verification({ ledger }: { ledger: VerificationLedger }) {
  return (
    <section className="card" aria-label="Independent verification" data-testid="verification">
      <h2 className="mt-0 text-base">Independent verification</h2>
      <p className="m-0 text-[0.85rem]">
        {ledger.independently_verified
          ? 'Every required step has non-AI evidence for this commit.'
          : 'Not independently verified: AI reviews never count as verification of software behaviour.'}
      </p>
      <ul className="m-0 mt-2 flex list-none flex-col gap-1 p-0 text-[0.85rem]">
        {ledger.steps.map((s) => (
          <li key={s.step}>
            {s.satisfied ? 'Done' : 'Missing'} — {s.label}
            {s.advisory ? ' (advisory)' : ''}
          </li>
        ))}
      </ul>
      <p className="m-0 mt-2 text-[0.75rem] text-muted">{ledger.note}</p>
    </section>
  );
}

export default function ReviewDetail() {
  const { reviewId = '' } = useParams();
  useDocumentTitle('AI code review');
  const gate = useAiGate();
  const api = useReviewApi();
  const state = useLoader(
    (signal) => (api ? api.getReview(reviewId, signal) : Promise.resolve(undefined)),
    `review:${reviewId}:${api ? 1 : 0}`,
  );
  const [severity, setSeverity] = useState('');
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [report, setReport] = useState<string | null>(null);
  const [ledger, setLedger] = useState<VerificationLedger | null>(null);
  const [panelError, setPanelError] = useState<string | null>(null);
  const review: ReviewDetailData | undefined = state.data;
  const running = review?.status === 'queued' || review?.status === 'analyzing';
  const { reload } = state;
  useEffect(() => {
    if (!running) return;
    const t = setTimeout(reload, POLL_MS);
    return () => clearTimeout(t);
  }, [running, reload, review?.status]);

  if (!gate.configured) return <NotConfigured />;
  if (state.loading) return <Loading label="Loading the review…" />;
  if (state.error && !review) return <ErrorState message={errorMessage(state.error)} />;
  if (!review || !api) return null;
  const findings = review.findings.filter(
    (f) => (!severity || f.severity === severity) && (!onlyOpen || !CLOSED.includes(f.status)),
  );
  const loadReport = async () => {
    try {
      setReport((await api.getReportMarkdown(review.review_id)).content);
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  };
  const loadLedger = async () => {
    try {
      setLedger(await api.getVerification(review.review_id));
    } catch (err) {
      setPanelError(errorMessage(err));
    }
  };
  return (
    <div className="flex flex-col gap-4" data-testid="review-detail">
      <p className="m-0 text-[0.85rem]">
        <Link to="/ai/review/reviews">All reviews</Link>
      </p>
      <section className="card flex flex-col gap-2" aria-label="Review">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="m-0 text-base wrap-anywhere">
            {labelize(review.kind)} review of {review.repository}
            {review.pull_number ? ` PR #${review.pull_number}` : ''}
          </h2>
          <SimulatedBadge simulated={review.simulated} label={review.label} />
          <AdvisoryBadge />
        </div>
        <span className="text-[0.85rem]" data-testid="reviewed-sha">
          Commit <code>{review.head_sha}</code>
          {review.incremental && review.base_sha
            ? ` (changes since ${shortSha(review.base_sha)})`
            : ''} · {labelize(review.status)} · {review.file_count ?? 0} file(s)
        </span>
        <StalenessNotice review={review} />
        <SourceNotice review={review} />
        <Notice kind="info">{review.notice}</Notice>
        {running && <Loading label="The AI review is running…" />}
        {review.status === 'failed' && (
          <ErrorState
            title="The review failed"
            message={`${review.error?.message ?? 'Unknown error.'} (${review.error?.code ?? 'error'})`}
          />
        )}
        <PlainText>{review.summary}</PlainText>
        {review.references && (review.references.invalid_lines || review.references.unknown_file) ? (
          <Notice kind="warning">
            {(review.references.invalid_lines ?? 0) + (review.references.unknown_file ?? 0)} finding(s) cite
            locations that are not in the reviewed snapshot. They are flagged below and must be checked by
            hand.
          </Notice>
        ) : null}
        {review.context_truncated && (
          <Notice kind="warning">
            Part of the snapshot did not fit in the AI context; coverage is partial.
          </Notice>
        )}
        {(review.reevaluation_areas?.length ?? 0) > 0 && (
          <div className="text-[0.85rem]">
            <strong>Areas to re-evaluate:</strong>
            <TextList items={review.reevaluation_areas ?? []} />
          </div>
        )}
        {(review.missing_information?.length ?? 0) > 0 && (
          <div className="text-[0.85rem]">
            <strong>Missing information:</strong>
            <TextList items={review.missing_information ?? []} />
          </div>
        )}
      </section>

      <section className="card flex flex-col gap-2" aria-label="Findings">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <h2 className="m-0 text-base">Findings ({review.findings.length})</h2>
          <div className="flex flex-wrap gap-2">
            <label className="flex flex-col gap-1 text-[0.8rem]">
              Severity
              <select
                aria-label="Filter by severity"
                value={severity}
                onChange={(e) => setSeverity(e.target.value)}
              >
                <option value="">All</option>
                {['critical', 'high', 'medium', 'low', 'informational'].map((s) => (
                  <option key={s} value={s}>
                    {labelize(s)}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex items-center gap-1 text-[0.8rem]">
              <input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} />
              Unresolved only
            </label>
          </div>
        </div>
        {findings.length === 0 && <p className="text-muted">No findings to show.</p>}
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {findings.map((f) => (
            <FindingCard
              key={f.finding_id}
              api={api}
              reviewId={review.review_id}
              finding={f}
              onChanged={reload}
            />
          ))}
        </ul>
      </section>

      <section className="card flex flex-col gap-2" aria-label="Reviewed files">
        <h2 className="m-0 text-base">Reviewed files</h2>
        <ul className="m-0 pl-5 text-[0.85rem]">
          {review.snapshot.map((s) => (
            <li key={s.file_ref}>
              <code className="wrap-anywhere">{s.path}</code> ({labelize(s.status ?? 'modified')})
              {s.truncated ? ' · truncated' : ''}
              {s.binary ? ' · binary, not reviewed' : ''}
            </li>
          ))}
        </ul>
      </section>

      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn btn-secondary" onClick={() => void loadReport()}>
          Show report
        </button>
        <button type="button" className="btn btn-secondary" onClick={() => void loadLedger()}>
          Show verification status
        </button>
      </div>
      {panelError && <Notice kind="error">{panelError}</Notice>}
      {ledger && <Verification ledger={ledger} />}
      {report != null && (
        <section className="card" aria-label="Report">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="m-0 text-base">Report (Markdown)</h2>
            <CopyButton text={report} label="Copy report" />
          </div>
          <pre className="m-0 mt-2 overflow-x-auto text-[0.8rem] whitespace-pre-wrap" data-testid="report">
            {report}
          </pre>
        </section>
      )}
    </div>
  );
}

import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { ExternalLink, ShortSha } from '../../../components/Platform';
import { GateResultBadge, ReadinessBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type { ReadinessAssessment, ReleaseCandidateDetail } from '../../../types/qa';
import { formatDateTime, labelize } from '../../../utils/format';
import { ENVIRONMENT_LABELS, GATE_TYPE_LABELS, READINESS_LABELS } from '../../../utils/qaLabels';
import { ActionError, TextAreaField, TextBlock, useLoader } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

const NO_DEPLOY = 'Approval records a decision only. Nothing is deployed or merged.';

export default function ReleaseDetail() {
  const { rcId = '' } = useParams();
  const { projectId } = useQaProject();
  useDocumentTitle('Release candidate');
  return (
    <QaPage
      title="Release candidate"
      description={NO_DEPLOY}
      breadcrumb={<Link to={qaLink('/qa/readiness', projectId)}>← Release readiness</Link>}
    >
      <ReleaseBody rcId={rcId} />
    </QaPage>
  );
}

function ReleaseBody({ rcId }: { rcId: string }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const rc = useLoader((signal) => api.qa.getRelease(projectId, rcId, signal), `${projectId}|${rcId}`);
  const history = useLoader(
    (signal) => api.qa.listAssessments(projectId, rcId, signal),
    `h|${projectId}|${rcId}`,
  );
  const [assessing, setAssessing] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [fresh, setFresh] = useState<ReadinessAssessment | null>(null);

  if (rc.loading) return <Loading label="Loading release candidate…" />;
  if (rc.error && !rc.data) {
    const notFound = rc.error instanceof ApiError && rc.error.status === 404;
    return (
      <ErrorState
        title={notFound ? 'Release candidate not found' : 'Could not load the release candidate'}
        message={errorMessage(rc.error)}
      />
    );
  }
  const r = rc.data;
  if (!r) return null;
  const assessment = fresh && fresh.rc_id === r.rc_id ? fresh : r.latest_assessment;

  async function assess() {
    setAssessing(true);
    setError(null);
    try {
      const a = await api.qa.assessRelease(projectId, rcId);
      setFresh(a);
      rc.reload();
      history.reload();
    } catch (err) {
      setError(err);
    } finally {
      setAssessing(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <section className="card" aria-labelledby="rc-heading">
        <h2 id="rc-heading" className="mb-1 wrap-anywhere">
          {r.name}
          {r.version_label && (
            <span className="ml-2 text-[0.9rem] font-normal text-muted">{r.version_label}</span>
          )}
        </h2>
        <div className="mb-3 flex flex-wrap items-center gap-2">
          <ReadinessBadge status={r.status} />
          <span className="text-[0.85rem] text-muted">
            {ENVIRONMENT_LABELS[r.environment] ?? r.environment}
          </span>
        </div>
        <h3 className="mb-1 text-[0.95rem]">Commits</h3>
        <ul className="m-0 mb-3 pl-5 text-[0.88rem]" aria-label="Release commits">
          {r.commits.map((c) => (
            <li key={`${c.repository}@${c.commit_sha}`} className="wrap-anywhere">
              {c.repository} <ShortSha sha={c.commit_sha} />
              {c.pull_number !== undefined && <span className="text-muted"> · PR #{c.pull_number}</span>}
            </li>
          ))}
        </ul>
        <h3 className="mb-1 text-[0.95rem]">Gates</h3>
        <ul className="m-0 mb-3 pl-5 text-[0.88rem]" aria-label="Gate configuration">
          {r.gates.map((g) => (
            <li key={g.gate_id} className="wrap-anywhere">
              <strong>{g.label}</strong>{' '}
              <span className="text-muted">({GATE_TYPE_LABELS[g.type] ?? g.type})</span>
              {g.required ? ' · required' : ' · optional'}
              {Object.keys(g.config).length > 0 && (
                <span className="text-muted"> · {configText(g.config)}</span>
              )}
            </li>
          ))}
        </ul>
        {r.notes && <TextBlock>{r.notes}</TextBlock>}
        <ActionError error={error} />
        <button
          type="button"
          className="btn btn-primary mt-2"
          onClick={() => void assess()}
          disabled={assessing}
        >
          {assessing ? 'Assessing…' : 'Run assessment'}
        </button>
      </section>

      {assessment ? (
        <AssessmentView assessment={assessment} />
      ) : (
        <section className="card">
          <p className="m-0 text-muted">Not assessed yet. Run an assessment to evaluate every gate.</p>
        </section>
      )}

      <Decision rc={r} projectId={projectId} onDecided={() => rc.reload()} />

      <section className="card" aria-labelledby="hist-heading">
        <h3 id="hist-heading">Assessment history</h3>
        {history.loading && <Loading label="Loading assessments…" />}
        {history.data && history.data.length === 0 && <p className="text-muted">No assessments yet.</p>}
        {history.data && history.data.length > 0 && (
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[0.88rem]">
            {history.data.map((a) => (
              <li key={a.assessment_id}>
                <ReadinessBadge status={a.status} /> {formatDateTime(a.assessed_at)}
                {a.assessed_by && <span className="text-muted"> by {a.assessed_by}</span>} ·{' '}
                {a.results.filter((x) => x.result === 'passed').length}/{a.results.length} gates passed
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function configText(config: Record<string, unknown>): string {
  return Object.entries(config)
    .filter(([, v]) => v !== undefined && v !== null && !(Array.isArray(v) && v.length === 0))
    .map(([k, v]) => `${labelize(k)}: ${Array.isArray(v) ? v.join(', ') : String(v)}`)
    .join('; ');
}

function AssessmentView({ assessment }: { assessment: ReadinessAssessment }) {
  const unknown = assessment.results.some((r) => r.result === 'unknown' || r.result === 'incomplete');
  return (
    <section className="card" aria-labelledby="assess-heading" data-testid="assessment">
      <h3 id="assess-heading">
        Assessment · <ReadinessBadge status={assessment.status} />
      </h3>
      <p className="text-[0.85rem] text-muted">
        Assessed {formatDateTime(assessment.assessed_at)}
        {assessment.assessed_by && ` by ${assessment.assessed_by}`} against {assessment.commits.length} commit
        {assessment.commits.length === 1 ? '' : 's'}. Results for other commits are never used.
      </p>
      {unknown && (
        <Notice kind="warning">
          Some gates are not passed because evidence is missing. Unknown means Midnight Labs has no evidence
          for this gate on these commits; unknown and incomplete gates are never treated as passed.
        </Notice>
      )}
      <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Gate results">
        {assessment.results.map((g) => (
          <li
            key={g.gate_id}
            className="rounded-control border border-line p-3"
            data-testid="gate-result"
            data-result={g.result}
          >
            <div className="flex flex-wrap items-center gap-2">
              <GateResultBadge result={g.result} />
              <strong className="wrap-anywhere">{g.label}</strong>
              <span className="text-[0.8rem] text-muted">
                {GATE_TYPE_LABELS[g.type] ?? g.type} · {g.required ? 'required' : 'optional'}
              </span>
            </div>
            <p className="m-0 mt-1 text-[0.88rem] wrap-anywhere">{g.summary}</p>
            {g.result === 'unknown' && (
              <p className="m-0 text-[0.8rem] text-muted">
                Unknown means Midnight Labs has no evidence for this gate on these commits.
              </p>
            )}
            {g.details.length > 0 && (
              <ul className="m-0 mt-1 pl-5 text-[0.85rem]">
                {g.details.map((d, i) => (
                  <li key={i} className="wrap-anywhere">
                    {d}
                  </li>
                ))}
              </ul>
            )}
            {g.evidence.length > 0 && (
              <div className="mt-1 text-[0.82rem]">
                <span className="text-muted">Evidence: </span>
                {g.evidence.map((e, i) => (
                  <span key={i} className="mr-2 wrap-anywhere">
                    {e.url ? <ExternalLink href={e.url}>{e.label}</ExternalLink> : e.label}
                    {e.ref && <span className="text-muted"> ({e.ref})</span>}
                  </span>
                ))}
              </div>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Decision({
  rc,
  projectId,
  onDecided,
}: {
  rc: ReleaseCandidateDetail;
  projectId: string;
  onDecided: () => void;
}) {
  const api = useApi();
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const ready = rc.status === 'ready_for_approval';
  const decided = rc.status === 'approved' || rc.status === 'rejected';

  async function decide(decision: 'approve' | 'reject') {
    const verb = decision === 'approve' ? 'Approve' : 'Reject';
    if (!window.confirm(`${verb} "${rc.name}"? ${NO_DEPLOY}`)) return;
    setBusy(true);
    setError(null);
    try {
      await api.qa.decideRelease(projectId, rc.rc_id, {
        decision,
        ...(notes.trim() ? { notes: notes.trim() } : {}),
      });
      setNotes('');
      onDecided();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="decision-heading">
      <h3 id="decision-heading">Decision</h3>
      <p className="text-[0.85rem] text-muted">{NO_DEPLOY}</p>
      {!ready && !decided && (
        <p className="text-[0.88rem]" data-testid="approve-hint">
          Approval is available once the latest assessment is "{READINESS_LABELS.ready_for_approval}". Current
          status: <ReadinessBadge status={rc.status} />
        </p>
      )}
      {!decided && (
        <>
          <TextAreaField
            label="Decision notes"
            rows={2}
            maxLength={2000}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
          <ActionError error={error} />
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !ready}
              onClick={() => void decide('approve')}
            >
              Approve release
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy}
              onClick={() => void decide('reject')}
            >
              Reject release
            </button>
          </div>
        </>
      )}
      <h4 className="mt-4 mb-1 text-[0.9rem]">Approvals</h4>
      {rc.approvals.length === 0 ? (
        <p className="m-0 text-muted text-[0.88rem]">No decisions recorded.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Approvals">
          {rc.approvals.map((a) => (
            <li key={a.approval_id} className="text-[0.88rem]" data-testid="approval">
              <span className={`badge badge-${a.decision === 'approved' ? 'good' : 'bad'}`}>
                {labelize(a.decision)}
              </span>{' '}
              by {a.actor} · {formatDateTime(a.at)}
              {a.notes && <div className="whitespace-pre-wrap wrap-anywhere">{a.notes}</div>}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

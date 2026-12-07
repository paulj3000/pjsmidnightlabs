/**
 * One AI recommendation (v0.6, spec section 25): the preview (what changes, affected resources, evidence, required
 * permissions, potential cost, risks, expected outcome) and the decisions. Approval is bound to the recommendation's
 * approval hash; high-impact and irreversible actions need a typed confirmation. Applying calls the platform's
 * existing code paths; an execution job is only ever created as a draft that still needs Orchestrator approval.
 */
import { useState } from 'react';
import { Link, useParams } from 'react-router';
import {
  AiNav,
  ImpactBadge,
  ModeBadge,
  OperationBadge,
  PlainText,
  RecStatusBadge,
  RequireAi,
  SimulatedBadge,
  labelOf,
} from '../../../components/ai/AiKit';
import { CopyButton } from '../../../components/CopyButton';
import { ConfirmDialog } from '../../../components/orchestrator/ConfirmDialog';
import { withProject } from '../../../components/orchestrator/constants';
import { PageHeader } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import type { AiApi } from '../../../services/aiApi';
import { errorMessage } from '../../../services/apiClient';
import type { RecommendationDetail as Detail } from '../../../types/aiCenter';
import { formatDateTime } from '../../../utils/format';
import { ActionError, useLoader } from '../qa/pageKit';

const OPEN = ['draft', 'proposed', 'awaiting_approval', 'approved'];

export default function RecommendationDetail() {
  useDocumentTitle('AI recommendation');
  const { recommendationId = '' } = useParams();
  return (
    <div className="mx-auto max-w-[1000px]">
      <PageHeader
        title="Recommendation"
        breadcrumb={<Link to="/ai/recommendations">Recommendation Center</Link>}
      />
      <AiNav />
      <RequireAi>{(ai) => <DetailView ai={ai} id={recommendationId} />}</RequireAi>
    </div>
  );
}

/** Same-app link for something a recommendation created (never an external URL). */
function createdLink(type: string, id: string, projectId: string | null): string | null {
  const e = encodeURIComponent(id);
  if (type === 'task') return withProject(`/tasks/${e}`, projectId);
  if (type === 'requirement') return `/requirements/${e}`;
  if (type === 'job') return `/orchestrator/jobs/${e}`;
  if (type === 'qa_plan') return withProject(`/qa/plans/${e}`, projectId);
  if (type === 'defect') return withProject(`/qa/defects/${e}`, projectId);
  if (type === 'project') return `/projects/${e}`;
  return null;
}

type Dialog = 'approve' | 'apply' | 'reject' | null;

function DetailView({ ai, id }: { ai: AiApi; id: string }) {
  const state = useLoader((signal) => ai.getRecommendation(id, signal), `airec:${id}`);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [confirmation, setConfirmation] = useState('');
  const [note, setNote] = useState('');
  const [message, setMessage] = useState<string | null>(null);

  if (state.loading) return <Loading label="Loading recommendation…" />;
  if (state.error && !state.data) return <ErrorState message={errorMessage(state.error)} />;
  const r = state.data as Detail;
  const p = r.preview;
  const caps = p.capabilities;
  const open = OPEN.includes(r.status);
  const canApprove = caps.can_approve && (r.status === 'proposed' || r.status === 'awaiting_approval');
  const canApply = caps.can_apply && r.status === 'approved';
  const prompt = typeof r.action.params?.prompt === 'string' ? r.action.params.prompt : null;

  async function run(fn: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    try {
      await fn();
      setDialog(null);
      setConfirmation('');
      setNote('');
      setMessage(done);
      state.reload();
    } catch (err) {
      setError(err);
      state.reload();
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <section className="card mb-4" aria-label="Summary">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <h2 className="m-0 wrap-anywhere">{r.title}</h2>
          <div className="flex flex-wrap gap-1.5">
            <RecStatusBadge status={r.status} />
            <OperationBadge operation={p.operation} />
            <ImpactBadge impact={r.impact} />
            <SimulatedBadge simulated={r.simulated} />
            <ModeBadge mode={caps.mode} />
          </div>
        </div>
        <p className="text-[0.85rem] text-muted">
          {labelOf(r.kind)} · proposed by {r.feature ?? 'AI'} · {formatDateTime(r.created_at)}
          {r.expires_at ? ` · expires ${formatDateTime(r.expires_at)}` : ''}
          {r.source_run_id ? ` · run ${r.source_run_id}` : ''}
        </p>
        <PlainText>{r.summary}</PlainText>
        {message && <Notice kind="success">{message}</Notice>}
        {error !== null && dialog === null && <ActionError error={error} />}
        {!caps.can_approve && open && caps.reason && <Notice kind="info">{caps.reason}</Notice>}
        {!p.executor.supported && (
          <Notice kind="warning">
            <strong>Cannot be applied in this release.</strong> {p.executor.reason}
          </Notice>
        )}
        {r.error && (
          <Notice kind="error">
            {r.status === 'failed' ? 'Applying failed: ' : ''}
            {r.error.message}
          </Notice>
        )}
        {r.approval?.invalidated && (
          <Notice kind="warning">
            The earlier approval was invalidated because material conditions changed.
          </Notice>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          {canApprove && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => setDialog('approve')}
            >
              Approve
            </button>
          )}
          {canApply && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => setDialog('apply')}
            >
              Apply
            </button>
          )}
          {open && (
            <>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={busy}
                onClick={() => setDialog('reject')}
              >
                Reject
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={() => void run(() => ai.dismissRecommendation(r.recommendation_id), 'Dismissed.')}
              >
                Dismiss
              </button>
            </>
          )}
        </div>
      </section>

      <section className="card mb-4" aria-label="Preview">
        <h2>Preview</h2>
        <h3 className="text-[0.95rem]">What will change</h3>
        {p.what_changes.length ? (
          <ul>
            {p.what_changes.map((w, i) => (
              <li key={i} className="wrap-anywhere">
                {w}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted">Nothing on the platform changes (informational).</p>
        )}
        {prompt && (
          <>
            <h3 className="text-[0.95rem]">
              Development prompt <CopyButton text={prompt} label="Copy prompt" />
            </h3>
            <p className="text-[0.85rem] text-muted">
              The prompt is data: it is never executed here. It is sent to an agent only by a job that passes
              the Orchestrator's own approvals.
            </p>
            <pre className="code-block max-h-[320px] whitespace-pre-wrap! wrap-anywhere">{prompt}</pre>
          </>
        )}
        <h3 className="text-[0.95rem]">Affected resources</h3>
        {p.affected_resources.length ? (
          <ul>
            {p.affected_resources.map((t) => (
              <li key={`${t.type}:${t.id}`} className="wrap-anywhere">
                {labelOf(t.type)} {t.label ?? t.id}
                {t.version_at_proposal != null && ` (version ${t.version_at_proposal}`}
                {t.version_at_proposal != null &&
                  (t.changed_since_proposal
                    ? `, now ${t.current_version ?? 'missing'} — changed since proposal)`
                    : ')')}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted">No existing resource is modified.</p>
        )}
        <h3 className="text-[0.95rem]">Supporting evidence</h3>
        {p.evidence.length ? (
          <ul>
            {p.evidence.map((e, i) => (
              <li key={i} className="wrap-anywhere">
                <code>{e.ref}</code>
                {e.note ? ` — ${e.note}` : ''}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted">No evidence references.</p>
        )}
        <h3 className="text-[0.95rem]">Required permissions</h3>
        <ul>
          {p.required_permissions.map((perm) => (
            <li key={perm}>{perm}</li>
          ))}
        </ul>
        <h3 className="text-[0.95rem]">Potential cost</h3>
        <p className="text-[0.9rem]">{p.potential_cost.note}</p>
        <h3 className="text-[0.95rem]">Risks</h3>
        {p.risks.length ? (
          <ul>
            {p.risks.map((risk, i) => (
              <li key={i} className="wrap-anywhere">
                {risk}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted">None identified.</p>
        )}
        <h3 className="text-[0.95rem]">Expected outcome</h3>
        <PlainText>{p.expected_outcome ?? '—'}</PlainText>
      </section>

      {r.result?.created && r.result.created.length > 0 && (
        <section className="card mb-4" aria-label="Result">
          <h2>Result</h2>
          <ul>
            {r.result.created.map((c) => {
              const link = createdLink(c.type, c.id, r.project_id);
              const text = `${labelOf(c.type)} ${c.key ?? c.id}${c.status ? ` (${labelOf(c.status)})` : ''}`;
              return (
                <li key={`${c.type}:${c.id}`} data-testid="ai-created">
                  Created {link ? <Link to={link}>{text}</Link> : text}
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <section className="card" aria-label="History">
        <h2>History</h2>
        <ol className="m-0 pl-5">
          {r.history.map((h, i) => (
            <li key={i} className="wrap-anywhere">
              {formatDateTime(h.at)} · {labelOf(h.event)} → {labelOf(h.to)} · {h.actor}
              {h.note ? ` · ${h.note}` : ''}
            </li>
          ))}
        </ol>
      </section>

      {dialog === 'approve' && (
        <ConfirmDialog
          title="Approve recommendation"
          confirmLabel="Approve"
          busy={busy}
          error={error}
          danger={r.requires_confirmation}
          confirmDisabled={r.requires_confirmation && confirmation !== p.confirmation_phrase}
          onCancel={() => setDialog(null)}
          onConfirm={() =>
            void run(
              () =>
                ai.approveRecommendation(r.recommendation_id, {
                  approval_hash: r.approval_hash,
                  ...(r.requires_confirmation ? { confirmation } : {}),
                  ...(note.trim() ? { note: note.trim() } : {}),
                }),
              'Approved. Nothing has changed yet: apply it to make the change.',
            )
          }
        >
          <p className="wrap-anywhere">
            <strong>{r.title}</strong>
          </p>
          <p className="text-[0.9rem] text-muted">
            Your approval is bound to exactly this action, its targets and limits. If any of them change, the
            approval is invalidated.
          </p>
          {r.requires_confirmation && (
            <label className="mb-2 block">
              <span className="block text-[0.9rem]">
                This is a {r.impact}-impact action. Type <code>{p.confirmation_phrase}</code> to confirm.
              </span>
              <input
                aria-label="Confirmation phrase"
                value={confirmation}
                onChange={(e) => setConfirmation(e.target.value)}
                autoComplete="off"
              />
            </label>
          )}
          <label className="block">
            <span className="block text-[0.9rem]">Note (optional)</span>
            <input
              aria-label="Approval note"
              value={note}
              maxLength={500}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
        </ConfirmDialog>
      )}
      {dialog === 'apply' && (
        <ConfirmDialog
          title="Apply recommendation"
          confirmLabel="Apply"
          busy={busy}
          error={error}
          onCancel={() => setDialog(null)}
          onConfirm={() =>
            void run(() => ai.applyRecommendation(r.recommendation_id, r.approval_hash), 'Applied.')
          }
        >
          <p className="wrap-anywhere">
            <strong>{r.title}</strong>
          </p>
          <ul>
            {p.what_changes.map((w, i) => (
              <li key={i} className="wrap-anywhere">
                {w}
              </li>
            ))}
          </ul>
          <p className="text-[0.9rem] text-muted">
            The change is recorded as made by you through the platform's normal rules. AI never dispatches or
            approves execution jobs.
          </p>
        </ConfirmDialog>
      )}
      {dialog === 'reject' && (
        <ConfirmDialog
          title="Reject recommendation"
          confirmLabel="Reject"
          busy={busy}
          error={error}
          onCancel={() => setDialog(null)}
          onConfirm={() =>
            void run(
              () => ai.rejectRecommendation(r.recommendation_id, note.trim() || undefined),
              'Rejected.',
            )
          }
        >
          <label className="block">
            <span className="block text-[0.9rem]">Reason (optional)</span>
            <input
              aria-label="Reason"
              value={note}
              maxLength={500}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
        </ConfirmDialog>
      )}
    </>
  );
}

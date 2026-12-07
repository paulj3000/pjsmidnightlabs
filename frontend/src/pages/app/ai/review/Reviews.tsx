import { useState, type FormEvent } from 'react';
import { useNavigate, useSearchParams } from 'react-router';
import { ErrorState, Loading, Notice } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { errorMessage } from '../../../../services/apiClient';
import type { ReviewKind, ReviewRequest, ReviewTarget } from '../../../../types/aiReview';
import { labelize, relativeTime } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import {
  AiGateNotice,
  NotConfigured,
  ProjectSelect,
  useAiGate,
  useProjects,
  type ProjectOption,
} from '../pm/pmKit';
import { ReviewLink, shortSha, SimulatedBadge, useReviewApi } from './reviewKit';

const KINDS: ReviewKind[] = ['code', 'security', 'architecture'];
const TARGETS: ReviewTarget[] = ['pull_request', 'commit', 'compare'];
const SHA = /^[0-9a-f]{40}$/;

function NewReviewForm({
  projects,
  projectId,
  disabled,
}: {
  projects: ProjectOption[];
  projectId: string;
  disabled: boolean;
}) {
  const reviewApi = useReviewApi();
  const navigate = useNavigate();
  const [project, setProject] = useState(projectId);
  const [kind, setKind] = useState<ReviewKind>('code');
  const [repository, setRepository] = useState('');
  const [target, setTarget] = useState<ReviewTarget>('pull_request');
  const [pull, setPull] = useState('');
  const [headSha, setHeadSha] = useState('');
  const [baseSha, setBaseSha] = useState('');
  const [baseReview, setBaseReview] = useState('');
  const [sourceType, setSourceType] = useState<'supplied' | 'github'>('supplied');
  const [diff, setDiff] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!reviewApi) return;
    const head = headSha.trim().toLowerCase();
    const base = baseSha.trim().toLowerCase();
    if (head && !SHA.test(head)) return setError('The head commit must be a full 40-character SHA.');
    if (base && !SHA.test(base)) return setError('The base commit must be a full 40-character SHA.');
    if (sourceType === 'supplied' && !diff.trim()) return setError('Paste the diff to review.');
    const body: ReviewRequest = {
      project_id: project,
      kind,
      repository: repository.trim(),
      target,
      source: sourceType === 'supplied' ? { type: 'supplied', diff } : { type: 'github' },
      ...(target === 'pull_request' && pull ? { pull_number: Number(pull) } : {}),
      ...(head ? { head_sha: head } : {}),
      ...(base ? { base_sha: base } : {}),
      ...(baseReview.trim() ? { base_review_id: baseReview.trim() } : {}),
    };
    setBusy(true);
    setError(null);
    try {
      const review = await reviewApi.createReview(body);
      navigate(`/ai/review/reviews/${encodeURIComponent(review.review_id)}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="card flex flex-col gap-3" aria-label="Request a review" onSubmit={submit}>
      <h2 className="m-0 text-base">Request a review</h2>
      <p className="m-0 text-[0.85rem] text-muted">
        Reviews one exact commit of a repository linked to the project. The diff is untrusted data:
        instructions in it are never followed. Nothing is posted to GitHub.
      </p>
      <div className="grid gap-3 sm:grid-cols-2">
        <ProjectSelect projects={projects} value={project} onChange={setProject} />
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Review type
          <select
            aria-label="Review type"
            value={kind}
            onChange={(e) => setKind(e.target.value as ReviewKind)}
          >
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {labelize(k)}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Repository (owner/name)
          <input
            value={repository}
            onChange={(e) => setRepository(e.target.value)}
            required
            maxLength={200}
          />
        </label>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Target
          <select
            aria-label="Target"
            value={target}
            onChange={(e) => setTarget(e.target.value as ReviewTarget)}
          >
            {TARGETS.map((t) => (
              <option key={t} value={t}>
                {labelize(t)}
              </option>
            ))}
          </select>
        </label>
        {target === 'pull_request' && (
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Pull request number
            <input type="number" min={1} value={pull} onChange={(e) => setPull(e.target.value)} required />
          </label>
        )}
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Head commit SHA
          <input value={headSha} onChange={(e) => setHeadSha(e.target.value)} maxLength={40} />
        </label>
        {target === 'compare' && (
          <label className="flex flex-col gap-1 text-[0.85rem]">
            Base commit SHA
            <input value={baseSha} onChange={(e) => setBaseSha(e.target.value)} maxLength={40} />
          </label>
        )}
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Previous review (incremental, optional)
          <input value={baseReview} onChange={(e) => setBaseReview(e.target.value)} placeholder="airev_…" />
        </label>
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Source
          <select
            aria-label="Source"
            value={sourceType}
            onChange={(e) => setSourceType(e.target.value as 'supplied' | 'github')}
          >
            <option value="supplied">Supplied diff</option>
            <option value="github">GitHub (read-only, where available)</option>
          </select>
        </label>
      </div>
      {sourceType === 'supplied' && (
        <label className="flex flex-col gap-1 text-[0.85rem]">
          Unified diff
          <textarea rows={8} value={diff} onChange={(e) => setDiff(e.target.value)} className="font-mono" />
        </label>
      )}
      {error && <Notice kind="error">{error}</Notice>}
      <div>
        <button type="submit" className="btn btn-primary" disabled={disabled || busy || !project}>
          {busy ? 'Requesting…' : 'Request review'}
        </button>
      </div>
    </form>
  );
}

export default function Reviews() {
  useDocumentTitle('AI code reviews');
  const gate = useAiGate();
  const reviewApi = useReviewApi();
  const { projects } = useProjects();
  const [params, setParams] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const state = useLoader(
    (signal) =>
      reviewApi
        ? reviewApi.listReviews({ project_id: projectId || undefined, limit: 50 }, signal)
        : Promise.resolve(undefined),
    `reviews:${projectId}:${reviewApi ? 1 : 0}`,
  );
  if (!gate.configured) return <NotConfigured />;
  const items = state.data?.data.items ?? [];
  return (
    <div className="flex flex-col gap-4">
      <AiGateNotice gate={gate} />
      <NewReviewForm projects={projects} projectId={projectId} disabled={!gate.canRun} />
      <section className="card" aria-label="Reviews">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <h2 className="m-0 text-base">Reviews</h2>
          <div className="max-w-sm">
            <ProjectSelect
              projects={projects}
              value={projectId}
              allowAll
              onChange={(id) => setParams(id ? { project: id } : {})}
            />
          </div>
        </div>
        {state.loading && <Loading label="Loading reviews…" />}
        {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
        {state.data && items.length === 0 && <p className="text-muted">No reviews yet.</p>}
        <ul className="m-0 mt-2 flex list-none flex-col gap-2 p-0">
          {items.map((r) => (
            <li key={r.review_id} className="flex flex-wrap items-center gap-2" data-testid="review-row">
              <ReviewLink review={r} />
              <span className="text-[0.8rem] text-muted">
                {labelize(r.kind)} · {r.pull_number ? `PR #${r.pull_number} · ` : ''}
                {shortSha(r.head_sha)}
                {r.incremental ? ` (since ${shortSha(r.base_sha)})` : ''} · {labelize(r.status)}
                {r.staleness.stale ? ' · out of date' : ''} · {relativeTime(r.created_at)}
              </span>
              <SimulatedBadge simulated={r.simulated} label={r.label} />
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}

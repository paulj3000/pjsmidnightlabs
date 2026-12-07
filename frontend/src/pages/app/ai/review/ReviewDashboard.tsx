import { useSearchParams } from 'react-router';
import { Link } from 'react-router';
import { ErrorState, Loading, Notice } from '../../../../components/States';
import { useDocumentTitle } from '../../../../hooks/useDocumentTitle';
import { errorMessage } from '../../../../services/apiClient';
import type { BriefFinding } from '../../../../types/aiReview';
import { labelize, relativeTime } from '../../../../utils/format';
import { useLoader } from '../../qa/pageKit';
import {
  AiGateNotice,
  NotConfigured,
  ProjectSelect,
  SeverityText,
  useAiGate,
  useProjects,
} from '../pm/pmKit';
import { ReviewLink, shortSha, SimulatedBadge, useReviewApi } from './reviewKit';

function Count({ label, value, testId }: { label: string; value: number; testId: string }) {
  return (
    <div className="card flex min-w-32 flex-col gap-1" data-testid={testId}>
      <span className="text-[0.8rem] text-muted">{label}</span>
      <strong className="text-xl">{value}</strong>
    </div>
  );
}

function BriefList({ title, items, empty }: { title: string; items: BriefFinding[]; empty: string }) {
  return (
    <section className="card" aria-label={title}>
      <h2 className="mt-0 text-base">{title}</h2>
      {items.length === 0 && <p className="text-muted">{empty}</p>}
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {items.map((f) => (
          <li key={f.finding_id} className="flex flex-wrap items-baseline gap-2" data-testid="brief-finding">
            <SeverityText value={f.severity} />
            <Link to={`/ai/review/reviews/${encodeURIComponent(f.review_id)}`} className="wrap-anywhere">
              {f.title}
            </Link>
            <span className="text-[0.8rem] text-muted">
              {labelize(f.status)} · {f.repository} {f.file_path ? `· ${f.file_path}` : ''} @{' '}
              {shortSha(f.reviewed_sha)}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export default function ReviewDashboard() {
  useDocumentTitle('AI Code Review');
  const gate = useAiGate();
  const reviewApi = useReviewApi();
  const { projects } = useProjects();
  const [params, setParams] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const state = useLoader(
    (signal) =>
      reviewApi ? reviewApi.getDashboard(projectId || undefined, signal) : Promise.resolve(undefined),
    `review-dashboard:${projectId}:${reviewApi ? 1 : 0}`,
  );
  if (!gate.configured) return <NotConfigured />;
  const d = state.data;
  return (
    <div className="flex flex-col gap-4" data-testid="review-dashboard">
      <AiGateNotice gate={gate} />
      <div className="max-w-sm">
        <ProjectSelect
          projects={projects}
          value={projectId}
          allowAll
          onChange={(id) => setParams(id ? { project: id } : {})}
        />
      </div>
      {state.loading && <Loading label="Loading the review dashboard…" />}
      {state.error && !d && <ErrorState message={errorMessage(state.error)} />}
      {d && (
        <>
          <Notice kind="info">
            Automatic reviews: {d.settings.automatic_reviews === 'off' ? 'off' : d.settings.automatic_reviews}
            . {d.settings.automatic_reviews_note} Posting to GitHub: {d.settings.github_posting}.
          </Notice>
          <div className="flex flex-wrap gap-2">
            <Count label="Awaiting analysis" value={d.reviews.awaiting_analysis} testId="count-awaiting" />
            <Count label="In progress" value={d.reviews.in_progress} testId="count-in-progress" />
            <Count label="Completed" value={d.reviews.completed} testId="count-completed" />
            <Count label="Failed" value={d.reviews.failed} testId="count-failed" />
            <Count
              label="Invalidated by newer commits"
              value={d.reviews.invalidated_by_newer_commits}
              testId="count-stale"
            />
          </div>
          <div className="flex flex-wrap gap-2">
            <Count label="Critical findings" value={d.findings.critical} testId="count-critical" />
            <Count label="High findings" value={d.findings.high} testId="count-high" />
            <Count label="Unresolved" value={d.findings.unresolved} testId="count-unresolved" />
            <Count
              label="Awaiting verification"
              value={d.findings.awaiting_verification}
              testId="count-verification"
            />
            <Count
              label="Unverified references"
              value={d.findings.invalid_references}
              testId="count-invalid"
            />
          </div>
          <BriefList
            title="Critical and high findings"
            items={d.critical_and_high}
            empty="No unresolved critical or high findings."
          />
          <BriefList
            title="Findings awaiting verification"
            items={d.awaiting_verification}
            empty="Nothing is awaiting verification."
          />
          <section className="card" aria-label="Corrective work">
            <h2 className="mt-0 text-base">Corrective work</h2>
            {d.corrective_work.length === 0 && <p className="text-muted">No corrective work linked yet.</p>}
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {d.corrective_work.map((c) => (
                <li key={c.finding_id} className="text-[0.85rem]">
                  <code>{c.finding_id}</code>
                  {c.task_id && (
                    <>
                      {' '}
                      · task <code>{c.task_id}</code>
                    </>
                  )}
                  {c.recommendation_ids.map((r) => (
                    <span key={r}>
                      {' '}
                      · <Link to={`/ai/recommendations/${encodeURIComponent(r)}`}>proposal {r}</Link>
                    </span>
                  ))}
                </li>
              ))}
            </ul>
          </section>
          <section className="card" aria-label="Review history">
            <h2 className="mt-0 text-base">Review history</h2>
            {d.history.length === 0 && (
              <p className="text-muted">
                No reviews yet. <Link to="/ai/review/reviews">Request a review</Link>.
              </p>
            )}
            <ul className="m-0 flex list-none flex-col gap-1 p-0">
              {d.history.map((r) => (
                <li
                  key={r.review_id}
                  className="flex flex-wrap items-center gap-2"
                  data-testid="history-review"
                >
                  <ReviewLink review={r} />
                  <span className="text-[0.8rem] text-muted">
                    {labelize(r.kind)} · {labelize(r.status)} · {shortSha(r.head_sha)}
                    {r.staleness.stale ? ' · out of date' : ''} · {relativeTime(r.created_at)}
                  </span>
                  <SimulatedBadge simulated={r.simulated} label={r.label} />
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}

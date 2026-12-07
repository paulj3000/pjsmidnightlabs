/**
 * Shared pieces of the AI Code Review pages (v0.7, PML05). Review text (titles, explanations, code evidence) is
 * untrusted data and is always rendered as React text nodes: no HTML or Markdown is interpreted and nothing is
 * made clickable. Simulated reviews always carry the "Simulated" label; every review is labelled advisory.
 */
import { Link } from 'react-router';
import { Notice } from '../../../../components/States';
import { useApi } from '../../../../services/ApiContext';
import type { AiReviewApi } from '../../../../services/aiReviewApi';
import type { Review, ReviewFinding } from '../../../../types/aiReview';
import { labelize } from '../../../../utils/format';

/** The review API, or null when this site has no AI API. */
// eslint-disable-next-line react-refresh/only-export-components
export function useReviewApi(): AiReviewApi | null {
  const api = useApi();
  return api.ai?.configured ? api.ai.review : null;
}

// eslint-disable-next-line react-refresh/only-export-components
export const shortSha = (sha: string | null | undefined) => (sha ? sha.slice(0, 12) : '');

export function SimulatedBadge({ simulated, label }: { simulated: boolean; label?: string | null }) {
  if (!simulated) return null;
  return (
    <span
      className="rounded-control border border-warn px-1.5 text-[0.8rem] font-semibold text-warn"
      data-testid="simulated"
    >
      {label ?? 'Simulated'}
    </span>
  );
}

export function AdvisoryBadge() {
  return (
    <span
      className="rounded-control border border-line px-1.5 text-[0.8rem] text-muted"
      data-testid="advisory"
    >
      AI recommendation (advisory)
    </span>
  );
}

export function ReviewLink({ review }: { review: Pick<Review, 'review_id' | 'repository'> }) {
  return <Link to={`/ai/review/reviews/${encodeURIComponent(review.review_id)}`}>{review.repository}</Link>;
}

/** Is the location of a finding verified against the snapshot? Invalid references are flagged, never hidden. */
export function ReferenceBadge({ finding }: { finding: ReviewFinding }) {
  const ref = finding.reference;
  if (!ref || ref.status === 'not_applicable') {
    return <span className="text-[0.8rem] text-muted">No source location</span>;
  }
  if (finding.location_verified) {
    const lines =
      finding.line_start != null
        ? `:${finding.line_start}${finding.line_end && finding.line_end !== finding.line_start ? `-${finding.line_end}` : ''}`
        : '';
    return (
      <span className="text-[0.8rem]" data-testid="reference-verified">
        <code className="wrap-anywhere">
          {finding.file_path}
          {lines}
        </code>{' '}
        <span className="text-good">location verified at {shortSha(finding.reviewed_sha)}</span>
      </span>
    );
  }
  const claim = [
    ref.file_ref,
    ref.line_start != null ? `lines ${ref.line_start}-${ref.line_end ?? ref.line_start}` : '',
  ]
    .filter(Boolean)
    .join(' ');
  return (
    <span className="text-[0.8rem] font-semibold text-bad" data-testid="reference-invalid">
      Unverified reference ({labelize(ref.status)}): the AI cited {claim || 'a location'} that is not in the
      reviewed snapshot{finding.file_path ? ` (file ${finding.file_path})` : ''}.
    </span>
  );
}

export function StalenessNotice({ review }: { review: Review }) {
  if (!review.staleness?.stale) return null;
  return (
    <Notice kind="warning">
      Out of date: {review.staleness.reason} This review covers commit {shortSha(review.head_sha)} only.
      {review.staleness.superseded_by_review_id && (
        <>
          {' '}
          <Link to={`/ai/review/reviews/${encodeURIComponent(review.staleness.superseded_by_review_id)}`}>
            Open the newer review
          </Link>
        </>
      )}
    </Notice>
  );
}

export function SourceNotice({ review }: { review: Review }) {
  const notes = review.source?.notes ?? [];
  return (
    <>
      {review.source?.type === 'supplied' && (
        <Notice kind="info">
          Reviewed from a supplied diff. The content was not fetched from GitHub
          {review.source.sha_known_to_github_manager
            ? '; GitHub Manager knows this commit.'
            : ', and GitHub Manager has not seen this commit.'}
        </Notice>
      )}
      {review.source?.complete === false && (
        <Notice kind="warning">The snapshot is incomplete: some files were not reviewed.</Notice>
      )}
      {notes.length > 0 && (
        <ul className="m-0 pl-5 text-[0.8rem] text-muted">
          {notes.map((n, i) => (
            <li key={i}>{n}</li>
          ))}
        </ul>
      )}
    </>
  );
}

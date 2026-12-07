import { Link, useParams } from 'react-router';
import {
  ChecksBadge,
  ConclusionBadge,
  Dash,
  ExternalLink,
  MergeStateBadge,
  PageHeader,
  ReviewBadge,
  ShortSha,
} from '../../components/Platform';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import { formatDateTime, relativeTime } from '../../utils/format';

export default function PullRequestDetail() {
  const params = useParams();
  const repoId = params.repoId ?? '';
  const number = Number(params.number);
  const api = useApi();
  const valid = Number.isInteger(number) && number > 0;
  const pr = useAutoRefresh(
    (signal) =>
      valid
        ? api.getPullRequest(repoId, number, signal)
        : Promise.reject(new Error('Invalid pull request number.')),
    `pr:${repoId}:${params.number}`,
  );
  const sha = pr.data?.head_sha ?? '';
  const checks = useAutoRefresh(
    (signal) =>
      sha ? api.listRepositoryResource(repoId, 'checks', { sha, limit: 100 }, signal) : Promise.resolve(null),
    `checks:${repoId}:${sha}`,
  );
  useDocumentTitle(pr.data ? `#${pr.data.number} ${pr.data.title ?? ''}` : 'Pull request');

  if (pr.loading) return <Loading label="Loading pull request…" />;
  if (pr.error && !pr.data) return <ErrorState message={errorMessage(pr.error)} />;
  const p = pr.data!;
  const repoBase = `/github/repositories/${encodeURIComponent(repoId)}`;
  const items = checks.data?.data.items ?? [];

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/github">GitHub</Link> / <Link to={repoBase}>{p.repo_name ?? 'Repository'}</Link> /{' '}
            <Link to={`${repoBase}/pulls`}>Pull requests</Link>
          </>
        }
        title={
          <>
            #{p.number} {p.title}
          </>
        }
        description={<ExternalLink href={p.html_url}>Open on GitHub</ExternalLink>}
        actions={<RefreshBar {...pr} onRefresh={pr.refresh} />}
      />
      <section className="card">
        <dl className="kv">
          <dt>State</dt>
          <dd>
            <MergeStateBadge state={p.merge_state} />{' '}
            {p.draft && <span className="badge badge-neutral">draft</span>}
          </dd>
          <dt>Author</dt>
          <dd>{p.author ?? <Dash />}</dd>
          <dt>Branches</dt>
          <dd>
            <code className="wrap-anywhere">{p.head_ref ?? '?'}</code> → <code>{p.base_ref ?? '?'}</code>
          </dd>
          <dt>Head commit</dt>
          <dd>
            <ShortSha sha={p.head_sha} />
          </dd>
          <dt>Checks</dt>
          <dd>
            <ChecksBadge checks={p.checks} />
          </dd>
          <dt>Review</dt>
          <dd>
            <ReviewBadge review={p.review} />
            {p.requested_reviewers.length > 0 && (
              <span className="text-muted"> · requested: {p.requested_reviewers.join(', ')}</span>
            )}
          </dd>
          <dt>Mergeable</dt>
          <dd>{p.mergeable === null ? 'Unknown' : p.mergeable ? 'Yes' : 'No'}</dd>
          <dt>Labels</dt>
          <dd>{p.labels.length ? p.labels.join(', ') : <Dash />}</dd>
          <dt>Opened</dt>
          <dd title={formatDateTime(p.created_at)}>{relativeTime(p.created_at)}</dd>
          <dt>Updated</dt>
          <dd title={formatDateTime(p.updated_at)}>{relativeTime(p.updated_at)}</dd>
          {p.merged_at && (
            <>
              <dt>Merged</dt>
              <dd>{formatDateTime(p.merged_at)}</dd>
            </>
          )}
          {!p.merged && p.closed_at && (
            <>
              <dt>Closed</dt>
              <dd>{formatDateTime(p.closed_at)}</dd>
            </>
          )}
        </dl>
      </section>
      <section className="card" aria-labelledby="checks-heading">
        <h2 id="checks-heading">Checks on the head commit</h2>
        {!sha ? (
          <EmptyState title="Head commit unknown" />
        ) : checks.loading ? (
          <Loading />
        ) : checks.error && !checks.data ? (
          <ErrorState message={errorMessage(checks.error)} />
        ) : items.length === 0 ? (
          <EmptyState title="No check runs recorded for this commit" />
        ) : (
          <div className="overflow-x-auto">
            <table className="table">
              <thead>
                <tr>
                  <th>Check</th>
                  <th>Result</th>
                  <th>App</th>
                  <th>Completed</th>
                </tr>
              </thead>
              <tbody>
                {items.map((c) => (
                  <tr key={c.check_id} data-testid="check-row">
                    <td>
                      <ExternalLink href={c.html_url}>{c.name}</ExternalLink>
                    </td>
                    <td>
                      <ConclusionBadge status={c.status} conclusion={c.conclusion} />
                    </td>
                    <td>{c.app ?? <Dash />}</td>
                    <td title={formatDateTime(c.completed_at)}>
                      {c.completed_at ? relativeTime(c.completed_at) : <Dash />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

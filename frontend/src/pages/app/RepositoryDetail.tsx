import { useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router';
import { Pager } from '../../components/Pager';
import {
  ChecksBadge,
  ConclusionBadge,
  Dash,
  ExternalLink,
  MergeStateBadge,
  PageHeader,
  ReviewBadge,
  ShortSha,
  StatTile,
  Tabs,
} from '../../components/Platform';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useCursorPager } from '../../hooks/useCursorPager';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { RepositoryResources, RepositorySummary } from '../../types/platform';
import { formatDateTime, relativeTime } from '../../utils/format';
import { SyncBadge } from './GitHub';

const TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'branches', label: 'Branches' },
  { id: 'commits', label: 'Commits' },
  { id: 'pulls', label: 'Pull requests' },
  { id: 'issues', label: 'Issues' },
  { id: 'runs', label: 'Builds' },
  { id: 'releases', label: 'Releases & tags' },
  { id: 'contributors', label: 'Contributors' },
  { id: 'workflows', label: 'Workflows' },
] as const;

export default function RepositoryDetail() {
  const params = useParams();
  const repoId = params.repoId ?? '';
  const tab = (params['*'] || 'overview').split('/')[0];
  const api = useApi();
  const state = useAutoRefresh((signal) => api.getRepository(repoId, signal), `repo:${repoId}`);
  useDocumentTitle(state.data?.full_name ?? 'Repository');

  if (state.loading) return <Loading label="Loading repository…" />;
  if (state.error && !state.data) return <ErrorState message={errorMessage(state.error)} />;
  const repo = state.data!;
  const base = `/github/repositories/${encodeURIComponent(repoId)}`;

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/github">GitHub</Link> / <span>{repo.full_name}</span>
          </>
        }
        title={repo.full_name}
        description={
          <>
            {repo.description ?? 'No description.'}{' '}
            <ExternalLink href={repo.html_url}>Open on GitHub</ExternalLink>
          </>
        }
        actions={<RefreshBar {...state} onRefresh={state.refresh} />}
      />
      {repo.access === 'revoked' && (
        <Notice kind="warning">
          The GitHub App no longer has access to this repository. Data shown may be stale.
        </Notice>
      )}
      {repo.sync_status === 'error' && repo.last_sync_error && (
        <Notice kind="error">Last sync failed: {repo.last_sync_error}</Notice>
      )}
      <Tabs
        base={base}
        label="Repository sections"
        tabs={TABS.map((t) => ({
          id: t.id,
          label: t.label,
          count:
            t.id === 'branches'
              ? repo.counts.branches
              : t.id === 'pulls'
                ? repo.counts.open_pull_requests
                : t.id === 'issues'
                  ? repo.counts.open_issues
                  : undefined,
        }))}
      />
      {tab === 'overview' && <Overview repo={repo} base={base} />}
      {tab === 'branches' && <BranchesTab repoId={repoId} defaultBranch={repo.default_branch} />}
      {tab === 'commits' && <CommitsTab repoId={repoId} />}
      {tab === 'pulls' && <PullsTab repoId={repoId} />}
      {tab === 'issues' && <IssuesTab repoId={repoId} />}
      {tab === 'runs' && <RunsTab repoId={repoId} />}
      {tab === 'releases' && <ReleasesTab repoId={repoId} />}
      {tab === 'contributors' && <ContributorsTab repoId={repoId} />}
      {tab === 'workflows' && <WorkflowsTab repoId={repoId} />}
      {!TABS.some((t) => t.id === tab) && <EmptyState title="Unknown section" />}
    </div>
  );
}

function Overview({ repo, base }: { repo: RepositorySummary; base: string }) {
  const c = repo.counts;
  return (
    <>
      <div className="mb-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        <StatTile
          label="Open pull requests"
          value={c.open_pull_requests}
          hint={`${c.draft_pull_requests} draft`}
          to={`${base}/pulls`}
        />
        <StatTile
          label="Open issues"
          value={c.open_issues}
          hint={`${c.closed_issues} closed`}
          to={`${base}/issues`}
        />
        <StatTile label="Branches" value={c.branches} to={`${base}/branches`} />
        <StatTile
          label="Latest build"
          value={
            repo.latest_run ? (
              <ConclusionBadge status={repo.latest_run.status} conclusion={repo.latest_run.conclusion} />
            ) : (
              'Unknown'
            )
          }
          hint={repo.latest_run?.name ?? undefined}
          to={`${base}/runs`}
          tone={repo.latest_run?.conclusion === 'failure' ? 'bad' : undefined}
        />
      </div>
      <section className="card">
        <h2>Repository</h2>
        <dl className="kv">
          <dt>Visibility</dt>
          <dd>{repo.private ? 'Private' : 'Public'}</dd>
          <dt>Default branch</dt>
          <dd>{repo.default_branch ? <code>{repo.default_branch}</code> : <Dash />}</dd>
          <dt>Language</dt>
          <dd>{repo.language ?? <Dash />}</dd>
          <dt>Archived</dt>
          <dd>{repo.archived ? 'Yes' : 'No'}</dd>
          <dt>Last push</dt>
          <dd title={formatDateTime(repo.pushed_at)}>{relativeTime(repo.pushed_at)}</dd>
          <dt>Sync</dt>
          <dd>
            <SyncBadge repo={repo} />{' '}
            {repo.last_synced_at && <span className="text-muted">{relativeTime(repo.last_synced_at)}</span>}
          </dd>
          <dt>Last webhook event</dt>
          <dd>{repo.last_event_at ? relativeTime(repo.last_event_at) : 'None received'}</dd>
        </dl>
        <p className="mt-3">
          <Link to={`/activity?repo_id=${encodeURIComponent(repo.repo_id)}`}>
            View activity for this repository
          </Link>
        </p>
      </section>
    </>
  );
}

/** Loads one page of a repository resource with server-side cursors. */
function useResource<K extends keyof RepositoryResources>(
  repoId: string,
  resource: K,
  query: Record<string, string | undefined> = {},
) {
  const api = useApi();
  const key = JSON.stringify([repoId, resource, query]);
  const pager = useCursorPager(key);
  const state = useAutoRefresh(
    (signal) =>
      api.listRepositoryResource(repoId, resource, { ...query, limit: 50, cursor: pager.cursor }, signal),
    `${key}|${pager.cursor ?? ''}`,
    60_000,
  );
  return { ...state, pager };
}

function ResourceSection<T>({
  res,
  empty,
  head,
  row,
  toolbar,
}: {
  res: {
    data: { data: { items: T[] }; pagination?: { next_cursor?: string | null } | null } | undefined;
    error: unknown;
    loading: boolean;
    pager: ReturnType<typeof useCursorPager>;
  };
  empty: string;
  head: ReactNode;
  row: (item: T) => ReactNode;
  toolbar?: ReactNode;
}) {
  return (
    <section className="card">
      {toolbar && <div className="mb-3 flex flex-wrap gap-2">{toolbar}</div>}
      {res.loading && !res.data ? (
        <Loading />
      ) : res.error && !res.data ? (
        <ErrorState message={errorMessage(res.error)} />
      ) : !res.data || res.data.data.items.length === 0 ? (
        <EmptyState title={empty}>Data appears after the repository has been synchronized.</EmptyState>
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="table">
              <thead>{head}</thead>
              <tbody>{res.data.data.items.map(row)}</tbody>
            </table>
          </div>
          <Pager
            page={res.pager.page}
            hasNext={!!res.data.pagination?.next_cursor}
            onPrev={res.pager.prev}
            onNext={() => res.pager.next(res.data?.pagination?.next_cursor)}
          />
        </>
      )}
    </section>
  );
}

function StateSelect({
  value,
  onChange,
  label,
}: {
  value: string;
  onChange: (v: string) => void;
  label: string;
}) {
  return (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="open">Open</option>
      <option value="closed">Closed</option>
      <option value="all">All</option>
    </select>
  );
}

function BranchesTab({ repoId, defaultBranch }: { repoId: string; defaultBranch: string | null }) {
  const res = useResource(repoId, 'branches');
  return (
    <ResourceSection<RepositoryResources['branches']>
      res={res}
      empty="No branches synchronized"
      head={
        <tr>
          <th>Branch</th>
          <th>Head</th>
          <th>Last commit</th>
        </tr>
      }
      row={(b) => (
        <tr key={b.name}>
          <td>
            <code className="wrap-anywhere">{b.name}</code>{' '}
            {b.name === defaultBranch && <span className="badge badge-neutral">default</span>}{' '}
            {b.protected && <span className="badge badge-neutral">protected</span>}
          </td>
          <td>
            <ShortSha sha={b.head_sha} />
          </td>
          <td>
            {b.last_commit_message ?? <Dash />}
            <div className="text-muted text-[0.8rem]">{relativeTime(b.last_commit_at)}</div>
          </td>
        </tr>
      )}
    />
  );
}

function CommitsTab({ repoId }: { repoId: string }) {
  const [branch, setBranch] = useState('');
  const res = useResource(repoId, 'commits', { branch: branch.trim() || undefined });
  return (
    <ResourceSection<RepositoryResources['commits']>
      res={res}
      empty="No commits synchronized"
      toolbar={
        <input
          type="search"
          aria-label="Branch"
          placeholder="Filter by branch name…"
          value={branch}
          onChange={(e) => setBranch(e.target.value)}
        />
      }
      head={
        <tr>
          <th>Commit</th>
          <th>Message</th>
          <th>Author</th>
          <th>Branch</th>
          <th>When</th>
        </tr>
      }
      row={(c) => (
        <tr key={c.sha}>
          <td>
            <ExternalLink href={c.html_url}>
              <ShortSha sha={c.sha} />
            </ExternalLink>
          </td>
          <td className="max-w-[480px] wrap-anywhere">{c.message?.split('\n')[0] ?? <Dash />}</td>
          <td>{c.author_login ?? c.author_name ?? <Dash />}</td>
          <td>{c.branch ? <code>{c.branch}</code> : <Dash />}</td>
          <td title={formatDateTime(c.committed_at)}>{relativeTime(c.committed_at)}</td>
        </tr>
      )}
    />
  );
}

function PullsTab({ repoId }: { repoId: string }) {
  const [state, setState] = useState('open');
  const res = useResource(repoId, 'pulls', { state });
  return (
    <ResourceSection<RepositoryResources['pulls']>
      res={res}
      empty={`No ${state === 'all' ? '' : state + ' '}pull requests`}
      toolbar={<StateSelect label="Pull request state" value={state} onChange={setState} />}
      head={
        <tr>
          <th>Pull request</th>
          <th>State</th>
          <th>Checks</th>
          <th>Review</th>
          <th>Updated</th>
        </tr>
      }
      row={(pr) => (
        <tr key={pr.number} data-testid="pr-row">
          <td className="max-w-[420px]">
            <Link
              to={`/github/repositories/${encodeURIComponent(repoId)}/pulls/${pr.number}`}
              className="wrap-anywhere"
            >
              #{pr.number} {pr.title}
            </Link>
            <div className="text-muted text-[0.8rem]">
              {pr.author ?? 'unknown'} · <code>{pr.head_ref}</code> → <code>{pr.base_ref}</code>
            </div>
          </td>
          <td>
            <MergeStateBadge state={pr.merge_state} />
          </td>
          <td>
            <ChecksBadge checks={pr.checks} />
          </td>
          <td>
            <ReviewBadge review={pr.review} />
          </td>
          <td title={formatDateTime(pr.updated_at)}>{relativeTime(pr.updated_at)}</td>
        </tr>
      )}
    />
  );
}

function IssuesTab({ repoId }: { repoId: string }) {
  const [state, setState] = useState('open');
  const res = useResource(repoId, 'issues', { state });
  return (
    <ResourceSection<RepositoryResources['issues']>
      res={res}
      empty={`No ${state === 'all' ? '' : state + ' '}issues`}
      toolbar={<StateSelect label="Issue state" value={state} onChange={setState} />}
      head={
        <tr>
          <th>Issue</th>
          <th>State</th>
          <th>Labels</th>
          <th>Comments</th>
          <th>Updated</th>
        </tr>
      }
      row={(i) => (
        <tr key={i.number}>
          <td className="max-w-[420px]">
            <ExternalLink href={i.html_url}>
              #{i.number} {i.title}
            </ExternalLink>
            <div className="text-muted text-[0.8rem]">{i.author ?? 'unknown'}</div>
          </td>
          <td>
            <span className={`badge ${i.state === 'open' ? 'badge-good' : 'badge-neutral'}`}>{i.state}</span>
          </td>
          <td>{i.labels.length ? i.labels.join(', ') : <Dash />}</td>
          <td className="tabular-nums">{i.comments ?? <Dash />}</td>
          <td title={formatDateTime(i.updated_at)}>{relativeTime(i.updated_at)}</td>
        </tr>
      )}
    />
  );
}

function RunsTab({ repoId }: { repoId: string }) {
  const [conclusion, setConclusion] = useState('');
  const res = useResource(repoId, 'runs', { conclusion: conclusion || undefined });
  return (
    <ResourceSection<RepositoryResources['runs']>
      res={res}
      empty="No workflow runs synchronized"
      toolbar={
        <select aria-label="Conclusion" value={conclusion} onChange={(e) => setConclusion(e.target.value)}>
          <option value="">All conclusions</option>
          <option value="success">Success</option>
          <option value="failure">Failure</option>
          <option value="cancelled">Cancelled</option>
        </select>
      }
      head={
        <tr>
          <th>Run</th>
          <th>Result</th>
          <th>Branch</th>
          <th>Commit</th>
          <th>Updated</th>
        </tr>
      }
      row={(r) => (
        <tr key={r.run_id}>
          <td>
            <ExternalLink href={r.html_url}>
              {r.name ?? 'Workflow'} #{r.run_number ?? r.run_id}
            </ExternalLink>
            {r.event && <div className="text-muted text-[0.8rem]">{r.event}</div>}
          </td>
          <td>
            <ConclusionBadge status={r.status} conclusion={r.conclusion} />
          </td>
          <td>{r.head_branch ? <code>{r.head_branch}</code> : <Dash />}</td>
          <td>
            <ShortSha sha={r.head_sha} />
          </td>
          <td title={formatDateTime(r.updated_at)}>{relativeTime(r.updated_at)}</td>
        </tr>
      )}
    />
  );
}

function ReleasesTab({ repoId }: { repoId: string }) {
  const releases = useResource(repoId, 'releases');
  const tags = useResource(repoId, 'tags');
  return (
    <>
      <ResourceSection<RepositoryResources['releases']>
        res={releases}
        empty="No releases"
        head={
          <tr>
            <th>Release</th>
            <th>Tag</th>
            <th>Published</th>
          </tr>
        }
        row={(r) => (
          <tr key={r.release_id}>
            <td>
              <ExternalLink href={r.html_url}>{r.name || r.tag_name}</ExternalLink>{' '}
              {r.draft && <span className="badge badge-neutral">draft</span>}{' '}
              {r.prerelease && <span className="badge badge-warn">pre-release</span>}
            </td>
            <td>
              <code>{r.tag_name}</code>
            </td>
            <td title={formatDateTime(r.published_at)}>
              {r.published_at ? relativeTime(r.published_at) : <Dash />}
            </td>
          </tr>
        )}
      />
      <ResourceSection<RepositoryResources['tags']>
        res={tags}
        empty="No tags"
        head={
          <tr>
            <th>Tag</th>
            <th>Commit</th>
          </tr>
        }
        row={(t) => (
          <tr key={t.name}>
            <td>
              <code>{t.name}</code>
            </td>
            <td>
              <ShortSha sha={t.sha} />
            </td>
          </tr>
        )}
      />
    </>
  );
}

function ContributorsTab({ repoId }: { repoId: string }) {
  const res = useResource(repoId, 'contributors');
  return (
    <ResourceSection<RepositoryResources['contributors']>
      res={res}
      empty="No contributors synchronized"
      head={
        <tr>
          <th>Contributor</th>
          <th>Contributions</th>
        </tr>
      }
      row={(c) => (
        <tr key={c.login}>
          <td>
            <ExternalLink href={c.html_url}>{c.login}</ExternalLink>
            {c.type === 'Bot' && <span className="badge badge-neutral ml-1">bot</span>}
          </td>
          <td className="tabular-nums">{c.contributions}</td>
        </tr>
      )}
    />
  );
}

function WorkflowsTab({ repoId }: { repoId: string }) {
  const res = useResource(repoId, 'workflows');
  return (
    <ResourceSection<RepositoryResources['workflows']>
      res={res}
      empty="No workflows"
      head={
        <tr>
          <th>Workflow</th>
          <th>File</th>
          <th>State</th>
        </tr>
      }
      row={(w) => (
        <tr key={w.workflow_id}>
          <td>
            <ExternalLink href={w.html_url}>{w.name}</ExternalLink>
          </td>
          <td>{w.path ? <code className="wrap-anywhere">{w.path}</code> : <Dash />}</td>
          <td>{w.state ?? <Dash />}</td>
        </tr>
      )}
    />
  );
}

import { useState } from 'react';
import { Link } from 'react-router';
import { Pager } from '../../../components/Pager';
import { ExternalLink, FILTER_ROW } from '../../../components/Platform';
import { IntegrationsPage } from '../../../components/integrations/IntegrationsKit';
import { ProjectPicker } from '../../../components/qa/QaPage';
import { TaskStatusPill } from '../../../components/requirements/RequirementBadges';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { GitHubIssueImportResult, GitHubIssueRow } from '../../../types/integrations';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { ActionError, STACKED_TABLE, useLoader } from '../qa/pageKit';
import { qaLink, useQaProject } from '../qa/useQaProject';

const MAX_IMPORT = 50;

export default function GitHubIssues() {
  useDocumentTitle('GitHub issues');
  const { projectId, projects, loading, error } = useQaProject();
  let body;
  if (loading) body = <Loading label="Loading projects…" />;
  else if (error) body = <ErrorState title="Could not load projects" message={errorMessage(error)} />;
  else if (!projects || projects.length === 0)
    body = (
      <EmptyState title="No projects yet">
        Issues are imported into a project. <Link to="/projects">Create a project</Link> and link its
        repositories first.
      </EmptyState>
    );
  else if (!projectId) body = <EmptyState title="Select a project" />;
  else body = <IssueList key={projectId} projectId={projectId} />;
  return (
    <IntegrationsPage
      title="GitHub issues"
      description="Synchronized, read-only issues from the project's repositories. Import them as tasks; Midnight Labs never writes to GitHub."
      actions={<ProjectPicker />}
    >
      {body}
    </IntegrationsPage>
  );
}

const rowKey = (i: GitHubIssueRow) => `${i.repo_id}#${i.number}`;

function IssueList({ projectId }: { projectId: string }) {
  const api = useApi();
  const [f, setF] = useQueryParams(['state', 'q'] as const);
  const filterKey = JSON.stringify([projectId, f]);
  const pager = useCursorPager(filterKey);
  const list = useLoader(
    (signal) =>
      api.integrations.listGitHubIssues(
        projectId,
        { state: f.state || undefined, q: f.q.trim() || undefined, limit: 50, cursor: pager.cursor },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const [selected, setSelected] = useState<Record<string, GitHubIssueRow>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<GitHubIssueImportResult | null>(null);
  const data = list.data;
  const count = Object.keys(selected).length;

  function toggle(row: GitHubIssueRow, on: boolean) {
    setSelected((prev) => {
      const next = { ...prev };
      if (on && Object.keys(next).length < MAX_IMPORT) next[rowKey(row)] = row;
      else delete next[rowKey(row)];
      return next;
    });
  }

  async function importSelected() {
    const byRepo = new Map<number, number[]>();
    for (const row of Object.values(selected)) {
      byRepo.set(row.repo_id, [...(byRepo.get(row.repo_id) ?? []), row.number]);
    }
    setBusy(true);
    setError(null);
    setResult(null);
    const total: GitHubIssueImportResult = { created: [], existing: [], skipped: [] };
    try {
      for (const [repoId, numbers] of byRepo) {
        const r = await api.integrations.importGitHubIssues(projectId, { repo_id: repoId, numbers });
        total.created.push(...r.created);
        total.existing.push(...r.existing);
        total.skipped.push(...r.skipped);
      }
      setSelected({});
      list.reload();
    } catch (err) {
      setError(err);
    } finally {
      setResult(total.created.length + total.existing.length + total.skipped.length ? total : null);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-label="GitHub issues">
      <div className={FILTER_ROW} role="search">
        <input
          type="search"
          aria-label="Search issues"
          placeholder="Search issues…"
          value={f.q}
          onChange={(e) => setF({ q: e.target.value })}
        />
        <select
          aria-label="Filter by state"
          value={f.state}
          onChange={(e) => setF({ state: e.target.value })}
        >
          <option value="">Open and closed</option>
          <option value="open">Open</option>
          <option value="closed">Closed</option>
        </select>
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy || count === 0}
          onClick={() => void importSelected()}
        >
          {busy ? 'Importing…' : count ? `Import ${count} selected as tasks` : 'Import selected as tasks'}
        </button>
      </div>
      <ActionError error={error} />
      {result && <ImportResults result={result} projectId={projectId} />}
      {list.loading && <Loading label="Loading issues…" />}
      {list.error && !data && <ErrorState message={errorMessage(list.error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title="No synchronized issues">
            Issues appear here once the project's repositories are tracked and synchronized on the{' '}
            <Link to="/github">GitHub</Link> page.
          </EmptyState>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>
                      <span className="sr-only">Select</span>
                    </th>
                    <th>Issue</th>
                    <th>State</th>
                    <th>Labels</th>
                    <th>Task</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((i) => (
                    <tr key={rowKey(i)} data-testid="issue-row">
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Select ${i.repository}#${i.number}`}
                          checked={!!selected[rowKey(i)]}
                          disabled={!!i.linked_task}
                          onChange={(e) => toggle(i, e.target.checked)}
                        />
                      </td>
                      <td className="wrap-anywhere">
                        <span className="mr-1 text-[0.8rem] text-muted">
                          {i.repository}#{i.number}
                        </span>
                        <ExternalLink href={i.url}>{i.title}</ExternalLink>
                      </td>
                      <td>{i.state}</td>
                      <td className="wrap-anywhere text-[0.85rem]">{i.labels.join(', ') || '—'}</td>
                      <td>
                        {i.linked_task ? (
                          <>
                            <Link to={qaLink(`/tasks/${i.linked_task.task_id}`, projectId)}>
                              {i.linked_task.key}
                            </Link>{' '}
                            <TaskStatusPill status={i.linked_task.status} />
                          </>
                        ) : (
                          <span className="text-muted">Not linked</span>
                        )}
                      </td>
                      <td title={formatDateTime(i.updated_at)}>
                        {i.updated_at ? relativeTime(i.updated_at) : '—'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager
              page={pager.page}
              hasNext={!!data.pagination?.next_cursor}
              onPrev={pager.prev}
              onNext={() => pager.next(data.pagination?.next_cursor)}
            />
          </>
        ))}
    </section>
  );
}

function ImportResults({ result, projectId }: { result: GitHubIssueImportResult; projectId: string }) {
  return (
    <Notice kind={result.skipped.length ? 'warning' : 'success'}>
      <div data-testid="import-results">
        <strong>
          {result.created.length} created, {result.existing.length} already imported, {result.skipped.length}{' '}
          skipped.
        </strong>
        {result.created.length > 0 && (
          <div>
            Created:{' '}
            {result.created.map((r, idx) => (
              <span key={r.task_id}>
                {idx > 0 && ', '}
                <Link to={qaLink(`/tasks/${r.task_id}`, projectId)}>{r.key}</Link> (#{r.number})
              </span>
            ))}
          </div>
        )}
        {result.existing.length > 0 && (
          <div>
            Already linked:{' '}
            {result.existing.map((r, idx) => (
              <span key={r.task_id}>
                {idx > 0 && ', '}
                <Link to={qaLink(`/tasks/${r.task_id}`, projectId)}>{r.key}</Link> (#{r.number})
              </span>
            ))}
          </div>
        )}
        {result.skipped.length > 0 && (
          <ul className="m-0 pl-5">
            {result.skipped.map((s, idx) => (
              <li key={`${s.number}-${idx}`} className="wrap-anywhere">
                #{s.number}: {s.reason}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Notice>
  );
}

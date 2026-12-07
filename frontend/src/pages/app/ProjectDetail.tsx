import { useEffect, useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { ActivityTimeline } from '../../components/ActivityTimeline';
import { Field } from '../../components/Form';
import {
  AgentStatusBadge,
  ChecksBadge,
  ConclusionBadge,
  ConnectivityBadge,
  Dash,
  ExternalLink,
  MergeStateBadge,
  PageHeader,
  ProjectStatusBadge,
  ReviewBadge,
  ShortSha,
  StatTile,
  Tabs,
  WarningList,
} from '../../components/Platform';
import { CommandCenter } from '../../components/orchestrator/CommandCenter';
import { ProjectQaTab } from '../../components/qa/ProjectQaTab';
import {
  branchTaskIndex,
  ProjectBranchesPanel,
  ProjectBranchSummary,
  useProjectBranches,
} from '../../components/tasks/ProjectBranchesPanel';
import { WipStatusPanel } from '../../components/tasks/WipStatusPanel';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { ApiError, errorMessage } from '../../services/apiClient';
import type { Repository } from '../../types/platform';
import {
  PROJECT_STATUSES,
  PROJECT_STATUS_LABELS,
  type PlatformAgent,
  type Project,
  type ProjectOverview,
  type ProjectStatus,
} from '../../types/platform';
import { formatDateTime, labelize, relativeTime } from '../../utils/format';

const TABS = [
  'overview',
  'agents',
  'repositories',
  'branches',
  'pull-requests',
  'issues',
  'builds',
  'qa',
  'command-center',
  'activity',
  'settings',
] as const;
type Tab = (typeof TABS)[number];

export default function ProjectDetail() {
  const params = useParams();
  const projectId = params.projectId ?? '';
  const tab = (TABS as readonly string[]).includes(params['*'] ?? '') ? (params['*'] as Tab) : 'overview';
  const api = useApi();
  const state = useAutoRefresh((signal) => api.getProjectOverview(projectId, signal), `project:${projectId}`);
  const { data, error, loading } = state;
  useDocumentTitle(data?.project.name ?? 'Project');

  if (loading) return <Loading label="Loading project…" />;
  if (error && !data) {
    if (error instanceof ApiError && error.status === 404) {
      return (
        <div className="mx-auto max-w-[1280px]">
          <EmptyState title="Project not found">
            <Link to="/projects">Back to projects</Link>
          </EmptyState>
        </div>
      );
    }
    return <ErrorState message={errorMessage(error)} />;
  }
  if (!data) return null;
  const p = data.project;
  const base = `/projects/${encodeURIComponent(projectId)}`;
  const s = data.summary;

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/projects">Projects</Link> / <span>{p.name}</span>
          </>
        }
        title={
          <span className="flex flex-wrap items-center gap-3">
            {p.name} <ProjectStatusBadge status={p.status} />
          </span>
        }
        description={p.description ?? undefined}
        actions={<RefreshBar {...state} onRefresh={state.refresh} />}
      />
      <Tabs
        base={base}
        label="Project sections"
        tabs={[
          { id: 'overview', label: 'Overview' },
          { id: 'agents', label: 'Agents', count: s.agents },
          { id: 'repositories', label: 'Repositories', count: s.repositories },
          { id: 'branches', label: 'Branches', count: data.branches.length },
          { id: 'pull-requests', label: 'Pull Requests', count: s.open_pull_requests },
          { id: 'issues', label: 'Issues', count: s.open_issues },
          { id: 'builds', label: 'Builds' },
          { id: 'qa', label: 'QA' },
          { id: 'command-center', label: 'Command center' },
          { id: 'activity', label: 'Activity' },
          { id: 'settings', label: 'Settings' },
        ]}
      />
      {tab === 'overview' && <OverviewTab data={data} base={base} projectId={projectId} />}
      {tab === 'agents' && <AgentsTab data={data} />}
      {tab === 'repositories' && <RepositoriesTab data={data} />}
      {tab === 'branches' && <BranchesTab data={data} projectId={projectId} />}
      {tab === 'pull-requests' && <PullRequestsTab data={data} />}
      {tab === 'issues' && <IssuesTab data={data} />}
      {tab === 'builds' && <BuildsTab data={data} />}
      {tab === 'qa' && <ProjectQaTab projectId={projectId} />}
      {tab === 'command-center' && <CommandCenter projectId={projectId} />}
      {tab === 'activity' && <ActivityTimeline scope={{ project_id: projectId }} title="Project activity" />}
      {tab === 'settings' && <SettingsTab project={p} onSaved={state.refresh} />}
    </div>
  );
}

function OverviewTab({ data, base, projectId }: { data: ProjectOverview; base: string; projectId: string }) {
  const p = data.project;
  const s = data.summary;
  const agentNames = Object.fromEntries(data.agents.map((a) => [a.agent_id, a.agent_name]));
  return (
    <>
      <section
        className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-[0.9rem]"
        aria-label="Project summary"
      >
        <StatTile label="Agents" value={s.agents} to={`${base}/agents`} />
        <StatTile label="Working" value={s.agents_working} />
        <StatTile label="Blocked" value={s.agents_blocked} tone={s.agents_blocked ? 'warn' : undefined} />
        <StatTile label="Offline" value={s.agents_offline} tone={s.agents_offline ? 'warn' : undefined} />
        <StatTile label="Open pull requests" value={s.open_pull_requests} to={`${base}/pull-requests`} />
        <StatTile label="Open issues" value={s.open_issues} to={`${base}/issues`} />
        <StatTile label="Builds passing" value={s.builds_passing} to={`${base}/builds`} />
        <StatTile
          label="Builds failing"
          value={s.builds_failing}
          to={`${base}/builds`}
          tone={s.builds_failing ? 'bad' : undefined}
        />
      </section>
      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-[2fr_1fr]">
        <section className="card" aria-labelledby="project-warnings">
          <h2 id="project-warnings">Needs attention</h2>
          <WarningList warnings={data.warnings} agentNames={agentNames} />
        </section>
        <section className="card" aria-labelledby="project-details">
          <h2 id="project-details">Details</h2>
          <dl className="kv">
            <dt>Status</dt>
            <dd>
              <ProjectStatusBadge status={p.status} />
            </dd>
            <dt>Owner</dt>
            <dd>{p.owner ?? <Dash />}</dd>
            <dt>Development branch</dt>
            <dd>{p.default_development_branch ?? <Dash />}</dd>
            <dt>Production branch</dt>
            <dd>{p.default_production_branch ?? <Dash />}</dd>
            <dt>Website</dt>
            <dd>
              {p.website_url ? <ExternalLink href={p.website_url}>{p.website_url}</ExternalLink> : <Dash />}
            </dd>
            <dt>Development URL</dt>
            <dd>
              {p.development_url ? (
                <ExternalLink href={p.development_url}>{p.development_url}</ExternalLink>
              ) : (
                <Dash />
              )}
            </dd>
            <dt>Production URL</dt>
            <dd>
              {p.production_url ? (
                <ExternalLink href={p.production_url}>{p.production_url}</ExternalLink>
              ) : (
                <Dash />
              )}
            </dd>
            <dt>Created</dt>
            <dd>{formatDateTime(p.created_at)}</dd>
            <dt>Updated</dt>
            <dd>{formatDateTime(p.updated_at)}</dd>
            {Object.entries(p.metadata).map(([k, v]) => (
              <MetadataRow key={k} k={k} v={v} />
            ))}
          </dl>
        </section>
      </div>
      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-2">
        <WipStatusPanel projectId={projectId} compact />
        <ProjectBranchSummary projectId={projectId} branchesHref={`${base}/branches`} />
      </div>
    </>
  );
}

function MetadataRow({ k, v }: { k: string; v: string }) {
  return (
    <>
      <dt>{k}</dt>
      <dd>{v}</dd>
    </>
  );
}

function AgentsTab({ data }: { data: ProjectOverview }) {
  if (data.agents.length === 0) {
    return (
      <section className="card">
        <EmptyState title="No agents in this project">
          Agents join a project when they report its <code>project_id</code>, work in one of its repositories,
          or are linked in Settings.
        </EmptyState>
      </section>
    );
  }
  return (
    <section className="card">
      <div className="overflow-x-auto">
        <table className="table">
          <thead>
            <tr>
              <th>Agent</th>
              <th>Status</th>
              <th>Connectivity</th>
              <th>Assignment</th>
              <th>Branch / PR</th>
              <th>Last seen</th>
            </tr>
          </thead>
          <tbody>
            {data.agents.map((a) => (
              <tr key={a.agent_id}>
                <td>
                  <Link
                    to={`/agents/${encodeURIComponent(a.agent_id)}`}
                    className="font-semibold wrap-anywhere"
                  >
                    {a.agent_name}
                  </Link>
                  {!a.explicitly_linked && (
                    <div className="text-muted text-[0.78rem]">via reported context</div>
                  )}
                </td>
                <td>
                  <AgentStatusBadge status={a.effective_status} />
                  {a.warnings.length > 0 && (
                    <div className="text-warn text-[0.78rem]">{a.warnings.length} warning(s)</div>
                  )}
                </td>
                <td>
                  <ConnectivityBadge connectivity={a.connectivity} />
                </td>
                <td className="max-w-[280px] wrap-anywhere">{a.assignment ?? <Dash />}</td>
                <td>
                  {a.git?.branch ? <code>{a.git.branch}</code> : <Dash />}
                  {a.correlation.pull_request && (
                    <div>
                      <ExternalLink href={a.correlation.pull_request.html_url}>
                        PR #{a.correlation.pull_request.number}
                      </ExternalLink>
                    </div>
                  )}
                </td>
                <td title={formatDateTime(a.last_seen_at)}>{relativeTime(a.last_seen_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function RepositoriesTab({ data }: { data: ProjectOverview }) {
  if (data.repositories.length === 0) {
    return (
      <section className="card">
        <EmptyState title="No repositories linked">
          Link tracked GitHub repositories in this project's Settings.
        </EmptyState>
      </section>
    );
  }
  return (
    <section className="card">
      <ul className="m-0 grid list-none grid-cols-[repeat(auto-fill,minmax(280px,1fr))] gap-[0.9rem] p-0">
        {data.repositories.map((r) => (
          <li key={r.repo_id} className="rounded-card border border-line bg-elev p-4">
            <Link to={`/github/repositories/${r.repo_id}`} className="font-semibold wrap-anywhere">
              {r.full_name}
            </Link>
            {r.description && <p className="my-1 text-muted text-[0.85rem]">{r.description}</p>}
            <div className="flex flex-wrap gap-x-3 text-[0.8rem] text-muted">
              <span>Sync: {labelize(r.sync_status)}</span>
              <span>Synced {relativeTime(r.last_synced_at)}</span>
              {r.access === 'revoked' && <span className="text-bad">Access revoked</span>}
              <ExternalLink href={r.html_url}>GitHub</ExternalLink>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function BranchesTab({ data, projectId }: { data: ProjectOverview; projectId: string }) {
  const taskBranches = useProjectBranches(projectId);
  const index = branchTaskIndex(taskBranches.data);
  if (data.branches.length === 0) {
    return (
      <>
        <NoGitHubData what="branches" />
        <ProjectBranchesPanel projectId={projectId} />
      </>
    );
  }
  return (
    <>
      <section className="card">
        <div className="overflow-x-auto">
          <table className="table">
            <thead>
              <tr>
                <th>Branch</th>
                <th>Repository</th>
                <th>Tasks</th>
                <th>Head</th>
                <th>Last commit</th>
              </tr>
            </thead>
            <tbody>
              {data.branches.map((b) => (
                <tr key={`${b.repo_id}:${b.name}`}>
                  <td>
                    <code className="wrap-anywhere">{b.name}</code>{' '}
                    {b.is_default && <span className="badge badge-neutral">default</span>}{' '}
                    {b.protected && <span className="badge badge-neutral">protected</span>}
                  </td>
                  <td>{b.repo_name}</td>
                  <td>
                    {(index.get(`${String(b.repo_name).toLowerCase()}|${b.name}`)?.tasks ?? []).map(
                      (t, i) => (
                        <span key={t.task_id}>
                          {i > 0 && ', '}
                          <Link
                            to={`/tasks/${encodeURIComponent(t.task_id)}?project=${encodeURIComponent(projectId)}`}
                          >
                            {t.key}
                          </Link>
                        </span>
                      ),
                    )}
                  </td>
                  <td>
                    <ShortSha sha={b.head_sha} />
                  </td>
                  <td>
                    {b.last_commit_message ?? <Dash />}
                    <div className="text-muted text-[0.8rem]">{relativeTime(b.last_commit_at)}</div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <ProjectBranchesPanel projectId={projectId} />
    </>
  );
}

export function PullRequestTable({
  prs,
  showRepo = true,
}: {
  prs: ProjectOverview['pull_requests'];
  showRepo?: boolean;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="table">
        <thead>
          <tr>
            <th>Pull request</th>
            {showRepo && <th>Repository</th>}
            <th>State</th>
            <th>Checks</th>
            <th>Review</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {prs.map((pr) => (
            <tr key={`${pr.repo_name ?? ''}#${pr.number}`} data-testid="pr-row">
              <td className="max-w-[420px]">
                <ExternalLink href={pr.html_url}>
                  #{pr.number} {pr.title}
                </ExternalLink>
                <div className="text-muted text-[0.8rem]">
                  {pr.author ?? 'unknown'} · <code>{pr.head_ref}</code> → <code>{pr.base_ref}</code>
                </div>
              </td>
              {showRepo && <td>{pr.repo_name}</td>}
              <td>
                {pr.merged ? (
                  <span className="badge badge-good">Merged</span>
                ) : pr.state === 'closed' ? (
                  <span className="badge badge-neutral">Closed</span>
                ) : (
                  <MergeStateBadge state={pr.merge_state} />
                )}
              </td>
              <td>{pr.state === 'open' ? <ChecksBadge checks={pr.checks} /> : <Dash />}</td>
              <td>{pr.state === 'open' && !pr.draft ? <ReviewBadge review={pr.review} /> : <Dash />}</td>
              <td title={formatDateTime(pr.updated_at)}>{relativeTime(pr.updated_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function PullRequestsTab({ data }: { data: ProjectOverview }) {
  const [state, setState] = useState<'open' | 'closed' | 'all'>('open');
  const prs = data.pull_requests.filter((p) => state === 'all' || p.state === state);
  if (data.pull_requests.length === 0) return <NoGitHubData what="pull requests" />;
  return (
    <section className="card">
      <div className="mb-3">
        <select
          aria-label="Pull request state"
          value={state}
          onChange={(e) => setState(e.target.value as typeof state)}
        >
          <option value="open">Open</option>
          <option value="closed">Closed</option>
          <option value="all">All</option>
        </select>
      </div>
      {prs.length === 0 ? <EmptyState title={`No ${state} pull requests`} /> : <PullRequestTable prs={prs} />}
    </section>
  );
}

function IssuesTab({ data }: { data: ProjectOverview }) {
  const [state, setState] = useState<'open' | 'closed' | 'all'>('open');
  const issues = data.issues.filter((i) => state === 'all' || i.state === state);
  if (data.issues.length === 0) return <NoGitHubData what="issues" />;
  return (
    <section className="card">
      <div className="mb-3">
        <select
          aria-label="Issue state"
          value={state}
          onChange={(e) => setState(e.target.value as typeof state)}
        >
          <option value="open">Open</option>
          <option value="closed">Closed</option>
          <option value="all">All</option>
        </select>
      </div>
      {issues.length === 0 ? (
        <EmptyState title={`No ${state} issues`} />
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {issues.map((i) => (
            <li
              key={`${i.repo_id}#${i.number}`}
              className="rounded-control border border-line bg-elev px-3 py-2"
            >
              <ExternalLink href={i.html_url}>
                #{i.number} {i.title}
              </ExternalLink>{' '}
              <span className={`badge ${i.state === 'open' ? 'badge-info' : 'badge-neutral'}`}>
                {labelize(i.state)}
              </span>
              <div className="text-muted text-[0.8rem]">
                {i.repo_name} · {i.author ?? 'unknown'} · updated {relativeTime(i.updated_at)}
                {i.labels.length > 0 && ` · ${i.labels.join(', ')}`}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function BuildsTab({ data }: { data: ProjectOverview }) {
  const b = data.builds;
  return (
    <section className="card">
      <p className="text-muted">
        Latest completed run of each workflow in the last 30 days: {b.passing} passing, {b.failing} failing,{' '}
        {b.other} other.
      </p>
      {b.latest.length === 0 ? (
        <NoGitHubData what="workflow runs" />
      ) : (
        <div className="overflow-x-auto">
          <table className="table">
            <thead>
              <tr>
                <th>Workflow</th>
                <th>Result</th>
                <th>Repository</th>
                <th>Branch</th>
                <th>Commit</th>
                <th>Updated</th>
              </tr>
            </thead>
            <tbody>
              {b.latest.map((r) => (
                <tr key={`${r.repo_id}-${r.run_id}`}>
                  <td>
                    <ExternalLink href={r.html_url}>
                      {r.name} #{r.run_number}
                    </ExternalLink>
                  </td>
                  <td>
                    <ConclusionBadge status={r.status} conclusion={r.conclusion} />
                  </td>
                  <td>{r.repo_name}</td>
                  <td>
                    <code>{r.head_branch}</code>
                  </td>
                  <td>
                    <ShortSha sha={r.head_sha} />
                  </td>
                  <td>{relativeTime(r.updated_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function NoGitHubData({ what }: { what: string }) {
  return (
    <section className="card">
      <EmptyState title={`No ${what}`}>
        GitHub data appears here for repositories linked to this project.{' '}
        <Link to="/github">Manage GitHub</Link>.
      </EmptyState>
    </section>
  );
}

// ---------------------------------------------------------------- settings

function SettingsTab({ project, onSaved }: { project: Project; onSaved: () => void }) {
  return (
    <>
      <ProjectForm project={project} onSaved={onSaved} />
      <LinkedRepositories project={project} onChanged={onSaved} />
      <LinkedAgents project={project} onChanged={onSaved} />
      <ArchiveProject project={project} onChanged={onSaved} />
    </>
  );
}

const nullable = (v: string) => (v.trim() ? v.trim() : null);

function ProjectForm({ project, onSaved }: { project: Project; onSaved: () => void }) {
  const api = useApi();
  const [form, setForm] = useState(() => toForm(project));
  const [metadata, setMetadata] = useState(() =>
    Object.entries(project.metadata)
      .map(([k, v]) => `${k}=${v}`)
      .join('\n'),
  );
  const [notice, setNotice] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const set = (k: keyof ReturnType<typeof toForm>) => (e: { target: { value: string } }) =>
    setForm((f) => ({ ...f, [k]: e.target.value }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setNotice(null);
    const meta: Record<string, string> = {};
    for (const line of metadata.split('\n')) {
      if (!line.trim()) continue;
      const idx = line.indexOf('=');
      if (idx < 1) {
        setNotice({
          kind: 'error',
          text: `Metadata lines must look like key=value ("${line.slice(0, 40)}").`,
        });
        return;
      }
      meta[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
    }
    try {
      await api.updateProject(project.project_id, {
        expected_version: project.version,
        name: form.name.trim(),
        description: nullable(form.description),
        status: form.status,
        owner: nullable(form.owner),
        default_development_branch: nullable(form.default_development_branch),
        default_production_branch: nullable(form.default_production_branch),
        website_url: nullable(form.website_url),
        development_url: nullable(form.development_url),
        production_url: nullable(form.production_url),
        metadata: meta,
        settings: {
          heartbeat_warning_minutes: Number(form.heartbeat_warning_minutes),
          heartbeat_offline_minutes: Number(form.heartbeat_offline_minutes),
          branch_inactive_days: Number(form.branch_inactive_days),
          review_waiting_hours: Number(form.review_waiting_hours),
        },
      });
      setNotice({ kind: 'success', text: 'Project saved.' });
      onSaved();
    } catch (err) {
      setNotice({
        kind: 'error',
        text:
          err instanceof ApiError && err.code === 'version_conflict'
            ? 'This project was changed elsewhere. Reload the page and try again.'
            : errorMessage(err),
      });
    }
  }

  return (
    <section className="card" aria-labelledby="project-settings-heading">
      <h2 id="project-settings-heading">Project settings</h2>
      {notice && <Notice kind={notice.kind}>{notice.text}</Notice>}
      <form onSubmit={submit} className="grid max-w-[880px] grid-cols-1 gap-x-5 md:grid-cols-2">
        <Field label="Name" value={form.name} onChange={set('name')} maxLength={100} required />
        <div className="field">
          <label htmlFor="project-status">Status</label>
          <select
            id="project-status"
            value={form.status}
            onChange={(e) => setForm((f) => ({ ...f, status: e.target.value as ProjectStatus }))}
          >
            {PROJECT_STATUSES.map((s) => (
              <option key={s} value={s}>
                {PROJECT_STATUS_LABELS[s]}
              </option>
            ))}
          </select>
        </div>
        <div className="field md:col-span-2">
          <label htmlFor="project-description">Description</label>
          <textarea
            id="project-description"
            rows={3}
            maxLength={2000}
            value={form.description}
            onChange={set('description')}
          />
        </div>
        <Field label="Owner" value={form.owner} onChange={set('owner')} maxLength={200} />
        <span />
        <Field
          label="Development branch"
          value={form.default_development_branch}
          onChange={set('default_development_branch')}
        />
        <Field
          label="Production branch"
          value={form.default_production_branch}
          onChange={set('default_production_branch')}
        />
        <Field
          label="Website URL"
          type="url"
          value={form.website_url}
          onChange={set('website_url')}
          placeholder="https://"
        />
        <Field
          label="Development URL"
          type="url"
          value={form.development_url}
          onChange={set('development_url')}
          placeholder="https://"
        />
        <Field
          label="Production URL"
          type="url"
          value={form.production_url}
          onChange={set('production_url')}
          placeholder="https://"
        />
        <span />
        <Field
          label="Heartbeat warning (minutes)"
          type="number"
          min={1}
          max={1440}
          value={form.heartbeat_warning_minutes}
          onChange={set('heartbeat_warning_minutes')}
        />
        <Field
          label="Heartbeat offline (minutes)"
          type="number"
          min={1}
          max={10080}
          value={form.heartbeat_offline_minutes}
          onChange={set('heartbeat_offline_minutes')}
        />
        <Field
          label="Inactive branch after (days)"
          type="number"
          min={1}
          max={365}
          value={form.branch_inactive_days}
          onChange={set('branch_inactive_days')}
        />
        <Field
          label="Review waiting after (hours)"
          type="number"
          min={1}
          max={720}
          value={form.review_waiting_hours}
          onChange={set('review_waiting_hours')}
        />
        <div className="field md:col-span-2">
          <label htmlFor="project-metadata">Metadata (one key=value per line)</label>
          <textarea
            id="project-metadata"
            rows={4}
            value={metadata}
            onChange={(e) => setMetadata(e.target.value)}
          />
        </div>
        <div>
          <button type="submit" className="btn btn-primary">
            Save project
          </button>
        </div>
      </form>
    </section>
  );
}

function toForm(p: Project) {
  return {
    name: p.name,
    description: p.description ?? '',
    status: p.status,
    owner: p.owner ?? '',
    default_development_branch: p.default_development_branch ?? '',
    default_production_branch: p.default_production_branch ?? '',
    website_url: p.website_url ?? '',
    development_url: p.development_url ?? '',
    production_url: p.production_url ?? '',
    heartbeat_warning_minutes: String(p.settings.heartbeat_warning_minutes),
    heartbeat_offline_minutes: String(p.settings.heartbeat_offline_minutes),
    branch_inactive_days: String(p.settings.branch_inactive_days),
    review_waiting_hours: String(p.settings.review_waiting_hours),
  };
}

function LinkedRepositories({ project, onChanged }: { project: Project; onChanged: () => void }) {
  const api = useApi();
  const [repos, setRepos] = useState<Repository[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    api
      .listRepositories({ scope: 'tracked' }, ctrl.signal)
      .then(setRepos)
      .catch((err) => !ctrl.signal.aborted && setError(errorMessage(err)));
    return () => ctrl.abort();
  }, [api]);

  async function toggle(repoId: string, linked: boolean) {
    setError(null);
    try {
      if (linked) await api.unlinkProjectRepository(project.project_id, repoId);
      else await api.linkProjectRepository(project.project_id, repoId);
      onChanged();
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <section className="card" aria-labelledby="linked-repos-heading">
      <h2 id="linked-repos-heading">Repositories</h2>
      {error && <Notice kind="error">{error}</Notice>}
      {!repos ? (
        !error && <Loading label="Loading repositories…" />
      ) : repos.length === 0 ? (
        <p className="text-muted">
          No tracked repositories yet. <Link to="/github">Connect GitHub and track repositories</Link> first.
        </p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
          {repos.map((r) => {
            const linked = project.repository_ids.includes(r.repo_id);
            return (
              <li key={r.repo_id} className="flex flex-wrap items-center justify-between gap-2">
                <span className="wrap-anywhere">{r.full_name}</span>
                <button
                  type="button"
                  className={`btn btn-sm ${linked ? 'btn-secondary' : 'btn-primary'}`}
                  onClick={() => void toggle(r.repo_id, linked)}
                  aria-label={`${linked ? 'Unlink' : 'Link'} ${r.full_name}`}
                >
                  {linked ? 'Unlink' : 'Link'}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function LinkedAgents({ project, onChanged }: { project: Project; onChanged: () => void }) {
  const api = useApi();
  const [agents, setAgents] = useState<PlatformAgent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    const ctrl = new AbortController();
    api
      .listAgents({ limit: 200, sort: 'name' }, ctrl.signal)
      .then((r) => setAgents(r.data.items as PlatformAgent[]))
      .catch((err) => !ctrl.signal.aborted && setError(errorMessage(err)));
    return () => ctrl.abort();
  }, [api]);

  async function toggle(agentId: string, linked: boolean) {
    setError(null);
    try {
      if (linked) await api.unlinkProjectAgent(project.project_id, agentId);
      else await api.linkProjectAgent(project.project_id, agentId);
      onChanged();
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <section className="card" aria-labelledby="linked-agents-heading">
      <h2 id="linked-agents-heading">Agents</h2>
      <p className="text-muted text-[0.85rem]">
        Linking an agent attaches it to this project. It never changes the project's status.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
      {!agents ? (
        !error && <Loading label="Loading agents…" />
      ) : agents.length === 0 ? (
        <p className="text-muted">No agents have reported yet.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
          {agents.map((a) => {
            const linked = project.agent_ids.includes(a.agent_id);
            return (
              <li key={a.agent_id} className="flex flex-wrap items-center justify-between gap-2">
                <span className="wrap-anywhere">{a.agent_name}</span>
                <button
                  type="button"
                  className={`btn btn-sm ${linked ? 'btn-secondary' : 'btn-primary'}`}
                  onClick={() => void toggle(a.agent_id, linked)}
                  aria-label={`${linked ? 'Unlink' : 'Link'} ${a.agent_name}`}
                >
                  {linked ? 'Unlink' : 'Link'}
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

function ArchiveProject({ project, onChanged }: { project: Project; onChanged: () => void }) {
  const api = useApi();
  const [error, setError] = useState<string | null>(null);
  if (project.status === 'archived') {
    return (
      <section className="card">
        <h2>Archived</h2>
        <p className="text-muted">
          Archived {formatDateTime(project.archived_at)}. Change the status above to restore the project.
        </p>
      </section>
    );
  }
  return (
    <section className="card" aria-labelledby="archive-heading">
      <h2 id="archive-heading">Archive project</h2>
      <p className="text-muted">
        Archived projects are hidden from lists and the dashboard. Nothing is deleted and they can be
        restored.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
      <button
        type="button"
        className="btn btn-secondary"
        onClick={() => {
          if (!window.confirm(`Archive ${project.name}?`)) return;
          api
            .archiveProject(project.project_id)
            .then(onChanged)
            .catch((err) => setError(errorMessage(err)));
        }}
      >
        Archive project
      </button>
    </section>
  );
}

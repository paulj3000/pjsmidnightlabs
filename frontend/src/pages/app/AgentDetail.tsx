import type { ReactNode } from 'react';
import { Link, useParams } from 'react-router';
import { ActivityItem } from '../../components/ActivityTimeline';
import { CopyButton } from '../../components/CopyButton';
import { DataSummary } from '../../components/JsonView';
import { MessageExplorer } from '../../components/MessageExplorer';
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
  WarningList,
} from '../../components/Platform';
import { AgentQaSection } from '../../components/qa/AgentQaSection';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { ApiError, errorMessage } from '../../services/apiClient';
import type { AgentCorrelation, MatchLabel } from '../../types/platform';
import { formatDateTime, labelize, relativeTime } from '../../utils/format';

const MATCH_TEXT: Record<MatchLabel, string> = {
  explicit: 'reported by the agent',
  derived: 'found from the reported branch',
  not_found: 'reported, but not found on GitHub',
  not_connected: 'repository is not connected',
  not_reported: 'not reported',
};

export default function AgentDetail() {
  const { agentId = '' } = useParams();
  const api = useApi();
  const state = useAutoRefresh((signal) => api.getAgentCorrelation(agentId, signal), `agent:${agentId}`);
  const executions = useAutoRefresh(
    (signal) => api.listAgentExecutions(agentId, signal),
    `executions:${agentId}`,
  );
  const { data, error, loading } = state;
  useDocumentTitle(data?.agent.agent_name ?? 'Agent');

  if (loading) return <Loading label="Loading agent…" />;
  if (error && !data) {
    if (error instanceof ApiError && error.status === 404) {
      return (
        <div className="mx-auto max-w-[1280px]">
          <EmptyState title="Agent not found">
            <Link to="/agents">Back to agents</Link>
          </EmptyState>
        </div>
      );
    }
    return <ErrorState message={errorMessage(error)} />;
  }
  if (!data) return null;
  const agent = data.agent;

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/agents">Agents</Link> / <span>{agent.agent_name}</span>
          </>
        }
        title={agent.agent_name}
        description={
          data.projects.length > 0 ? (
            <>
              Projects:{' '}
              {data.projects.map((p, i) => (
                <span key={p.project_id}>
                  {i > 0 && ', '}
                  <Link to={`/projects/${p.project_id}`}>{p.name}</Link>
                </span>
              ))}
            </>
          ) : agent.latest_project ? (
            `Project: ${agent.latest_project}`
          ) : undefined
        }
        actions={
          <div className="flex flex-col items-end gap-2">
            <CopyButton text={agent.agent_name} label="Copy agent name" />
            <RefreshBar {...state} onRefresh={state.refresh} />
          </div>
        }
      />

      <section
        className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(170px,1fr))] gap-[0.9rem]"
        aria-label="Agent summary"
      >
        <Tile label="Agent status">
          <AgentStatusBadge
            status={agent.effective_status}
            title="Reported status, or Offline when the agent has stopped reporting"
          />
          <span className="text-xs text-muted">
            Reported: {agent.latest_status ?? 'nothing'}
            {agent.agent_status &&
              agent.agent_status !== agent.effective_status &&
              ` (${labelize(agent.agent_status)})`}
          </span>
        </Tile>
        <Tile label="Connectivity">
          <ConnectivityBadge connectivity={agent.connectivity} />
          <span className="text-xs text-muted">Last seen {relativeTime(agent.last_seen_at)}</span>
        </Tile>
        <Tile label="Last heartbeat">
          <span className="font-bold">
            {agent.last_heartbeat_at ? relativeTime(agent.last_heartbeat_at) : 'none'}
          </span>
          <span className="text-xs text-muted">{formatDateTime(agent.last_heartbeat_at)}</span>
        </Tile>
        <Tile label="Last report">
          <span className="font-bold">{relativeTime(agent.last_reported_at)}</span>
          <span className="text-xs text-muted">{formatDateTime(agent.last_reported_at)}</span>
        </Tile>
        <Tile label="Total messages">
          <span className="text-[1.6rem] font-bold tabular-nums">{agent.message_count.toLocaleString()}</span>
        </Tile>
      </section>

      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-2">
        <section className="card" aria-labelledby="context-heading">
          <h2 id="context-heading">Reported context</h2>
          <dl className="kv">
            <dt>Assignment</dt>
            <dd>{agent.assignment ?? <Dash />}</dd>
            <dt>Session</dt>
            <dd>{agent.session_id ? <code>{agent.session_id}</code> : <Dash />}</dd>
            <dt>Host</dt>
            <dd>
              {agent.host?.hostname ?? <Dash />}
              {agent.host?.os && <span className="text-muted"> · {agent.host.os}</span>}
            </dd>
            <dt>AI</dt>
            <dd>{agent.ai ? [agent.ai.provider, agent.ai.model].filter(Boolean).join(' · ') : <Dash />}</dd>
            <dt>Repository</dt>
            <dd>{agent.git?.repository ?? <Dash />}</dd>
            <dt>Branch</dt>
            <dd>{agent.git?.branch ? <code>{agent.git.branch}</code> : <Dash />}</dd>
            <dt>Commit</dt>
            <dd>
              <ShortSha sha={agent.git?.commit_sha} />
            </dd>
            <dt>Pull request</dt>
            <dd>{agent.git?.pull_request ? `#${agent.git.pull_request}` : <Dash />}</dd>
            <dt>Issue</dt>
            <dd>{agent.git?.issue ? `#${agent.git.issue}` : <Dash />}</dd>
            <dt>Execution</dt>
            <dd>
              {agent.execution?.started_at ? (
                `started ${formatDateTime(agent.execution.started_at)}`
              ) : (
                <Dash />
              )}
              {agent.execution?.completed_at && `, completed ${formatDateTime(agent.execution.completed_at)}`}
            </dd>
          </dl>
          {agent.metadata && Object.keys(agent.metadata).length > 0 && (
            <>
              <h3 className="mt-4">Metadata</h3>
              <DataSummary data={agent.metadata} />
            </>
          )}
        </section>
        <section className="card" aria-labelledby="warnings-heading">
          <h2 id="warnings-heading">Warnings</h2>
          <WarningList warnings={data.correlation.warnings} empty="No warnings for this agent." />
        </section>
      </div>

      <GitHubCorrelation data={data} />

      <section className="card">
        <h2>Latest message</h2>
        <p className="my-2 whitespace-pre-wrap wrap-anywhere">{agent.latest_message}</p>
        {agent.latest_data && <DataSummary data={agent.latest_data} />}
      </section>

      <section className="card" aria-labelledby="executions-heading">
        <h2 id="executions-heading">Executions</h2>
        {executions.data === undefined ? (
          executions.error ? (
            <p className="text-muted">{errorMessage(executions.error)}</p>
          ) : (
            <Loading label="Loading executions…" />
          )
        ) : executions.data.length === 0 ? (
          <p className="text-muted">
            No executions recorded. Report a <code>session_id</code> or <code>execution.started_at</code> to
            track runs.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="table">
              <thead>
                <tr>
                  <th>Session</th>
                  <th>Status</th>
                  <th>Assignment</th>
                  <th>Started</th>
                  <th>Completed</th>
                  <th>Last message</th>
                </tr>
              </thead>
              <tbody>
                {executions.data.map((x) => (
                  <tr key={x.execution_key}>
                    <td>
                      <code className="wrap-anywhere">{x.session_id ?? x.execution_key}</code>
                    </td>
                    <td>
                      <AgentStatusBadge status={x.status} />
                    </td>
                    <td className="max-w-[260px] wrap-anywhere">{x.assignment ?? <Dash />}</td>
                    <td>{formatDateTime(x.started_at)}</td>
                    <td>{formatDateTime(x.completed_at)}</td>
                    <td className="max-w-[300px] truncate" title={x.last_message ?? ''}>
                      {x.last_message ?? <Dash />}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <AgentQaSection agentId={agentId} />

      {data.related_github_activity.length > 0 && (
        <section className="card" aria-labelledby="related-heading">
          <h2 id="related-heading">Related GitHub activity</h2>
          <ol className="m-0 flex list-none flex-col gap-2 p-0">
            {data.related_github_activity.map((e) => (
              <ActivityItem key={e.event_id} event={e} />
            ))}
          </ol>
        </section>
      )}

      <MessageExplorer
        scopeKey={`agent:${agentId}`}
        showAgent={false}
        fetcher={(query, signal) => api.listAgentMessages(agentId, query, signal)}
      />
    </div>
  );
}

function Tile({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-1 rounded-card border border-line bg-card p-4 text-ink">
      <span className="text-[0.8rem] text-muted">{label}</span>
      {children}
    </div>
  );
}

function GitHubCorrelation({ data }: { data: AgentCorrelation }) {
  const c = data.correlation;
  return (
    <section className="card" aria-labelledby="github-heading">
      <h2 id="github-heading">GitHub</h2>
      <p className="text-muted text-[0.85rem]">
        Matched only from what the agent reports explicitly (repository, branch, commit, pull request, issue).
        Nothing is guessed from names or timing.
      </p>
      <dl className="kv">
        <dt>Repository</dt>
        <dd>
          {c.repository ? (
            <Link to={`/github/repositories/${c.repository.repo_id}`}>{c.repository.full_name}</Link>
          ) : (
            <span className="text-muted">{MATCH_TEXT[c.match.repository]}</span>
          )}
        </dd>
        <dt>Branch</dt>
        <dd>
          {c.branch ? (
            <>
              <code>{c.branch.name}</code> · <ShortSha sha={c.branch.head_sha} /> · last commit{' '}
              {relativeTime(c.branch.last_commit_at)}
            </>
          ) : (
            <span className="text-muted">{MATCH_TEXT[c.match.branch]}</span>
          )}
        </dd>
        <dt>Commit</dt>
        <dd>
          {c.commit ? (
            <ExternalLink href={c.commit.html_url}>
              {c.commit.sha.slice(0, 7)} {c.commit.message}
            </ExternalLink>
          ) : (
            <span className="text-muted">{MATCH_TEXT[c.match.commit]}</span>
          )}
        </dd>
        <dt>Pull request</dt>
        <dd>
          {c.pull_request ? (
            <span className="flex flex-wrap items-center gap-1.5">
              <ExternalLink href={c.pull_request.html_url}>
                #{c.pull_request.number} {c.pull_request.title}
              </ExternalLink>
              {c.pull_request.merged ? (
                <span className="badge badge-good">Merged</span>
              ) : c.pull_request.state === 'closed' ? (
                <span className="badge badge-neutral">Closed</span>
              ) : (
                <>
                  <MergeStateBadge state={c.pull_request.merge_state} />
                  <ChecksBadge checks={c.pull_request.checks} />
                  <ReviewBadge review={c.pull_request.review} />
                </>
              )}
              <span className="text-muted text-[0.8rem]">({MATCH_TEXT[c.match.pull_request]})</span>
            </span>
          ) : (
            <span className="text-muted">{MATCH_TEXT[c.match.pull_request]}</span>
          )}
        </dd>
        <dt>Issue</dt>
        <dd>
          {c.issue ? (
            <ExternalLink href={c.issue.html_url}>
              #{c.issue.number} {c.issue.title}
            </ExternalLink>
          ) : (
            <span className="text-muted">{MATCH_TEXT[c.match.issue]}</span>
          )}
        </dd>
      </dl>
      {c.workflow_runs.length > 0 && (
        <>
          <h3 className="mt-4">Workflow runs</h3>
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {c.workflow_runs.map((r) => (
              <li key={r.run_id} className="flex flex-wrap items-center gap-2">
                <ConclusionBadge status={r.status} conclusion={r.conclusion} />
                <ExternalLink href={r.html_url}>
                  {r.name} #{r.run_number}
                </ExternalLink>
                <span className="text-muted text-[0.8rem]">
                  {r.head_branch} · {relativeTime(r.updated_at)}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {data.projects.length > 0 && (
        <div className="mt-3 flex flex-wrap gap-2">
          {data.projects.map((p) => (
            <Link key={p.project_id} to={`/projects/${p.project_id}`} className="no-underline!">
              <ProjectStatusBadge status={p.status} /> {p.name}
            </Link>
          ))}
        </div>
      )}
    </section>
  );
}

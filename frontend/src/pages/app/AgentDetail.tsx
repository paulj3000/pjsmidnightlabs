import { Link, useParams } from 'react-router';
import { StatusBadge } from '../../components/Badges';
import { CopyButton } from '../../components/CopyButton';
import { DataSummary } from '../../components/JsonView';
import { MessageExplorer } from '../../components/MessageExplorer';
import { EmptyState, ErrorState, Loading } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { ApiError, errorMessage } from '../../services/apiClient';
import { formatDateTime, relativeTime } from '../../utils/format';

export default function AgentDetail() {
  const { agentId = '' } = useParams();
  const api = useApi();
  const {
    data: agent,
    error,
    loading,
  } = useAutoRefresh((signal) => api.getAgent(agentId, signal), `agent:${agentId}`);
  useDocumentTitle(agent?.agent_name ?? 'Agent');

  if (loading) return <Loading label="Loading agent…" />;
  if (error && !agent) {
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
  if (!agent) return null;

  return (
    <div className="mx-auto max-w-[1280px]">
      <nav className="mb-2 text-[0.85rem] text-muted" aria-label="Breadcrumb">
        <Link to="/agents">Agents</Link> / <span>{agent.agent_name}</span>
      </nav>
      <div className="mb-5 flex flex-col items-start justify-between gap-4 sm:flex-row sm:flex-wrap">
        <div>
          <h1 className="wrap-anywhere">{agent.agent_name}</h1>
          {agent.latest_project && <p className="text-muted">Project: {agent.latest_project}</p>}
        </div>
        <CopyButton text={agent.agent_name} label="Copy agent name" />
      </div>

      <section
        className="mb-5 grid grid-cols-[repeat(auto-fit,minmax(160px,1fr))] gap-[0.9rem]"
        aria-label="Agent summary"
      >
        <div className="flex flex-col gap-1 rounded-card border border-line bg-card p-4 text-ink no-underline!">
          <span className="text-[0.8rem] text-muted">Latest status</span>
          <span className="text-[1.6rem] font-bold tabular-nums">
            <StatusBadge status={agent.latest_status} />
          </span>
        </div>
        <div className="flex flex-col gap-1 rounded-card border border-line bg-card p-4 text-ink no-underline!">
          <span className="text-[0.8rem] text-muted">Total messages</span>
          <span className="text-[1.6rem] font-bold tabular-nums">{agent.message_count.toLocaleString()}</span>
        </div>
        <div className="flex flex-col gap-1 rounded-card border border-line bg-card p-4 text-ink no-underline!">
          <span className="text-[0.8rem] text-muted">First report</span>
          <span className="text-base font-bold tabular-nums">{formatDateTime(agent.first_reported_at)}</span>
        </div>
        <div className="flex flex-col gap-1 rounded-card border border-line bg-card p-4 text-ink no-underline!">
          <span className="text-[0.8rem] text-muted">Last report</span>
          <span className="text-base font-bold tabular-nums">{formatDateTime(agent.last_reported_at)}</span>
          <span className="text-xs text-muted">{relativeTime(agent.last_reported_at)}</span>
        </div>
      </section>

      <section className="card">
        <h2>Latest message</h2>
        <p className="my-2 whitespace-pre-wrap wrap-anywhere">{agent.latest_message}</p>
        {agent.latest_data && <DataSummary data={agent.latest_data} />}
      </section>

      <MessageExplorer
        scopeKey={`agent:${agentId}`}
        showAgent={false}
        fetcher={(query, signal) => api.listAgentMessages(agentId, query, signal)}
      />
    </div>
  );
}

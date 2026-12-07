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
        <div className="page">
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
    <div className="page">
      <nav className="breadcrumb" aria-label="Breadcrumb">
        <Link to="/agents">Agents</Link> / <span>{agent.agent_name}</span>
      </nav>
      <div className="page-header">
        <div>
          <h1 className="agent-title">{agent.agent_name}</h1>
          {agent.latest_project && <p className="muted">Project: {agent.latest_project}</p>}
        </div>
        <CopyButton text={agent.agent_name} label="Copy agent name" />
      </div>

      <section className="stat-grid" aria-label="Agent summary">
        <div className="stat">
          <span className="stat-label">Latest status</span>
          <span className="stat-value">
            <StatusBadge status={agent.latest_status} />
          </span>
        </div>
        <div className="stat">
          <span className="stat-label">Total messages</span>
          <span className="stat-value">{agent.message_count.toLocaleString()}</span>
        </div>
        <div className="stat">
          <span className="stat-label">First report</span>
          <span className="stat-value stat-value-sm">{formatDateTime(agent.first_reported_at)}</span>
        </div>
        <div className="stat">
          <span className="stat-label">Last report</span>
          <span className="stat-value stat-value-sm">{formatDateTime(agent.last_reported_at)}</span>
          <span className="stat-hint muted">{relativeTime(agent.last_reported_at)}</span>
        </div>
      </section>

      <section className="card latest">
        <h2>Latest message</h2>
        <p className="message-text">{agent.latest_message}</p>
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

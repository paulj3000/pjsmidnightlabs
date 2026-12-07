import { useEffect, useState } from 'react';
import { Link } from 'react-router';
import { MessageExplorer } from '../../components/MessageExplorer';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import type { AgentListResponse } from '../../types/api';

export default function Messages() {
  useDocumentTitle('Messages');
  const api = useApi();
  const [agents, setAgents] = useState<AgentListResponse | null>(null);

  useEffect(() => {
    const ctrl = new AbortController();
    api
      .listAgents({ sort: 'name', limit: 200 }, ctrl.signal)
      .then((r) => setAgents(r.data))
      .catch(() => setAgents(null));
    return () => ctrl.abort();
  }, [api]);

  return (
    <div className="mx-auto max-w-[1280px]">
      <div className="mb-5 flex flex-col items-start justify-between gap-4 sm:flex-row sm:flex-wrap">
        <div>
          <h1>Messages</h1>
          <p className="text-muted">Every report across all of your agents, newest first.</p>
        </div>
      </div>
      <MessageExplorer
        scopeKey="messages"
        fetcher={(query, signal) => api.listMessages(query, signal)}
        emptyHint={
          <>
            Reports appear here after your applications start sending them.{' '}
            <Link to="/integration">Get started</Link>.
          </>
        }
        extraFilters={(f, set) => (
          <>
            <select
              aria-label="Filter by agent"
              value={f.agent_id}
              onChange={(e) => set({ agent_id: e.target.value })}
            >
              <option value="">All agents</option>
              {agents?.items.map((a) => (
                <option key={a.agent_id} value={a.agent_id}>
                  {a.agent_name}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter by project"
              value={f.project}
              onChange={(e) => set({ project: e.target.value })}
            >
              <option value="">All projects</option>
              {agents?.facets.projects.map((p) => (
                <option key={p} value={p}>
                  {p}
                </option>
              ))}
            </select>
            <select
              aria-label="Filter by reported status"
              value={f.status}
              onChange={(e) => set({ status: e.target.value })}
            >
              <option value="">Any status</option>
              {agents?.facets.statuses.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </>
        )}
      />
    </div>
  );
}

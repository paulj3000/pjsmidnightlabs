import { Link } from 'react-router';
import { CAPABILITY_LABELS } from '../../../components/integrations/integrationLabels';
import {
  ConnectionStatusBadge,
  IntegrationsPage,
  WriteStateBadge,
} from '../../../components/integrations/IntegrationsKit';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { Connection } from '../../../types/integrations';
import { formatDateTime, labelize, relativeTime } from '../../../utils/format';
import { useLoader } from '../qa/pageKit';

export default function Integrations() {
  useDocumentTitle('Integrations');
  return (
    <IntegrationsPage
      title="Integrations"
      description="Connect project management tools. Connections are read-only until you explicitly enable writes."
      actions={
        <Link className="btn btn-primary" to="/integrations/trello/new">
          Connect Trello
        </Link>
      }
    >
      <ConnectionList />
      <GitHubIssuesSection />
    </IntegrationsPage>
  );
}

function ConnectionList() {
  const api = useApi();
  const list = useLoader((signal) => api.integrations.listConnections(signal), 'connections');
  return (
    <section className="card" aria-labelledby="connections-heading">
      <h2 id="connections-heading">Connections</h2>
      {list.loading && <Loading label="Loading connections…" />}
      {list.error && !list.data && <ErrorState message={errorMessage(list.error)} />}
      {list.data &&
        (list.data.length === 0 ? (
          <EmptyState title="No connections yet">
            <Link to="/integrations/trello/new">Connect a Trello account</Link> to import boards as tasks.
          </EmptyState>
        ) : (
          <ul className="m-0 grid list-none gap-3 p-0 md:grid-cols-2" aria-label="Connections">
            {list.data.map((c) => (
              <ConnectionCard key={c.connection_id} c={c} />
            ))}
          </ul>
        ))}
    </section>
  );
}

function ConnectionCard({ c }: { c: Connection }) {
  return (
    <li className="rounded border border-line p-3" data-testid="connection-card">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to={`/integrations/${c.connection_id}`} className="font-semibold wrap-anywhere">
          {c.name}
        </Link>
        <div className="flex flex-wrap gap-1.5">
          <ConnectionStatusBadge status={c.status} />
          <WriteStateBadge connection={c} />
        </div>
      </div>
      <div className="mt-1 text-[0.85rem] text-muted">
        {labelize(c.provider)}
        {c.external_account?.username && <> · {c.external_account.username}</>}
      </div>
      <div className="mt-2 text-[0.85rem]">
        <span className="text-muted">Capabilities: </span>
        {c.capabilities.length === 0
          ? 'none discovered'
          : c.capabilities.map((cap) => CAPABILITY_LABELS[cap] ?? cap).join(', ')}
      </div>
      {c.write_enabled && c.write_permissions.length > 0 && (
        <div className="text-[0.85rem]">
          <span className="text-muted">Writes allowed: </span>
          {c.write_permissions.map((cap) => CAPABILITY_LABELS[cap] ?? cap).join(', ')}
        </div>
      )}
      <div className="text-[0.85rem]" title={formatDateTime(c.last_sync_at)}>
        <span className="text-muted">Last sync: </span>
        {c.last_sync_at ? relativeTime(c.last_sync_at) : 'never'}
      </div>
      {c.last_error && (
        <p className="mt-1 text-[0.85rem] text-bad wrap-anywhere">Last error: {c.last_error.message}</p>
      )}
    </li>
  );
}

function GitHubIssuesSection() {
  return (
    <section className="card" aria-labelledby="gh-issues-heading">
      <h2 id="gh-issues-heading">GitHub Issues</h2>
      <p className="text-[0.9rem]">
        Issues from repositories tracked by your GitHub App installation are synchronized read-only. You can
        import them as tasks or link them to existing tasks. Midnight Labs never requests additional GitHub
        permissions and never writes to GitHub.
      </p>
      <div className="flex flex-wrap gap-2">
        <Link className="btn btn-secondary" to="/integrations/github-issues">
          Browse and import GitHub issues
        </Link>
        <Link className="btn btn-secondary" to="/github">
          Manage GitHub repositories
        </Link>
      </div>
    </section>
  );
}

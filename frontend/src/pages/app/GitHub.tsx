import { useState } from 'react';
import { Link } from 'react-router';
import { GitHubAppValues } from '../../components/GitHubAppValues';
import { ExternalLink, PageHeader } from '../../components/Platform';
import { config } from '../../config';
import { RefreshBar } from '../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { GitHubInstallation, Repository } from '../../types/platform';
import { formatDateTime, labelize, relativeTime } from '../../utils/format';

const SYNC_TONE: Record<Repository['sync_status'], string> = {
  never: 'badge-neutral',
  queued: 'badge-info',
  syncing: 'badge-info',
  ok: 'badge-good',
  error: 'badge-bad',
  rate_limited: 'badge-warn',
  revoked: 'badge-bad',
};

export function SyncBadge({ repo }: { repo: Repository }) {
  const label = repo.sync_status === 'ok' ? 'Synced' : labelize(repo.sync_status);
  return (
    <span
      className={`badge ${SYNC_TONE[repo.sync_status] ?? 'badge-neutral'}`}
      title={repo.last_sync_error ?? undefined}
    >
      {label}
    </span>
  );
}

export default function GitHub() {
  useDocumentTitle('GitHub');
  const api = useApi();
  const [notice, setNotice] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const status = useAutoRefresh((signal) => api.getGitHubStatus(signal), 'github-status');
  const repos = useAutoRefresh(
    (signal) => api.listRepositories({ scope: 'all' }, signal),
    'github-repos',
    30_000,
  );
  const refreshAll = () => {
    status.refresh();
    repos.refresh();
  };

  async function run(action: () => Promise<unknown>, success: string) {
    setNotice(null);
    try {
      await action();
      setNotice({ kind: 'success', text: success });
    } catch (err) {
      setNotice({ kind: 'error', text: errorMessage(err) });
    }
    refreshAll();
  }

  if (status.loading) return <Loading label="Loading GitHub…" />;
  if (status.error && !status.data) return <ErrorState message={errorMessage(status.error)} />;
  const s = status.data!;
  const active = s.installations.filter((i) => i.status === 'active' || i.status === 'suspended');
  const all = repos.data ?? [];
  const tracked = all.filter((r) => r.tracked);
  const available = all.filter((r) => !r.tracked && r.access === 'active');

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="GitHub"
        description="Read-only GitHub integration through a GitHub App. No personal access tokens are used or stored."
        actions={<RefreshBar {...status} onRefresh={refreshAll} />}
      />
      {notice && <Notice kind={notice.kind}>{notice.text}</Notice>}

      {!s.configured ? (
        <section className="card">
          <h2>GitHub App not configured</h2>
          <p>{s.setup_hint}</p>
          <p className="text-muted">
            Until then, agents, projects and activity work normally; GitHub data is shown as unknown.
          </p>
          <GitHubAppValues apiUrl={config.apiUrl} origin={window.location.origin} />
          <p>
            Full walkthrough: <Link to="/docs/github-integration">GitHub integration guide</Link>.
          </p>
        </section>
      ) : (
        <section className="card" aria-labelledby="installations-heading">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <h2 id="installations-heading">Connections</h2>
            {s.install_url && (
              <a className="btn btn-primary" href={s.install_url}>
                {active.length ? 'Connect another account' : 'Connect GitHub'}
              </a>
            )}
          </div>
          <p className="text-muted text-[0.85rem]">
            You choose which repositories the App can read on GitHub. The App requests read-only access to
            code metadata, pull requests, issues, checks and Actions. You can disconnect at any time.
          </p>
          {!s.webhooks_enabled && (
            <Notice kind="warning">
              Webhooks are not configured, so changes appear only after a manual or scheduled refresh.
            </Notice>
          )}
          {s.installations.length === 0 ? (
            <EmptyState title="No GitHub account connected">
              Use “Connect GitHub” to install the App.
            </EmptyState>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-2 p-0">
              {s.installations.map((i) => (
                <InstallationRow
                  key={i.installation_id}
                  installation={i}
                  onRefresh={() =>
                    void run(
                      () => api.refreshGitHubInstallation(i.installation_id),
                      'Repository list refreshed from GitHub.',
                    )
                  }
                  onDisconnect={() => {
                    if (
                      !window.confirm(
                        `Disconnect ${i.account_login ?? i.installation_id}? Repositories stop syncing and their synchronized data is removed. To revoke the App's access on GitHub, uninstall it there as well.`,
                      )
                    )
                      return;
                    void run(
                      () => api.disconnectGitHubInstallation(i.installation_id),
                      'GitHub account disconnected.',
                    );
                  }}
                />
              ))}
            </ul>
          )}
        </section>
      )}

      <section className="card" aria-labelledby="tracked-heading">
        <h2 id="tracked-heading">Tracked repositories</h2>
        {repos.loading ? (
          <Loading label="Loading repositories…" />
        ) : tracked.length === 0 ? (
          <EmptyState title="No repositories tracked yet">
            {available.length
              ? 'Choose repositories to track below.'
              : 'Connect GitHub to choose repositories.'}
          </EmptyState>
        ) : (
          <div className="overflow-x-auto">
            <table className="table table-hover">
              <thead>
                <tr>
                  <th>Repository</th>
                  <th>Sync</th>
                  <th>Last synced</th>
                  <th>Last event</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {tracked.map((r) => (
                  <tr key={r.repo_id} data-testid="tracked-repo">
                    <td>
                      <Link to={`/github/repositories/${r.repo_id}`} className="font-semibold wrap-anywhere">
                        {r.full_name}
                      </Link>
                      <div className="text-muted text-[0.8rem]">
                        {r.private ? 'Private' : 'Public'}
                        {r.language && ` · ${r.language}`} ·{' '}
                        <ExternalLink href={r.html_url}>GitHub</ExternalLink>
                      </div>
                    </td>
                    <td>
                      <SyncBadge repo={r} />
                      {r.sync_status === 'rate_limited' && r.sync_retry_at && (
                        <div className="text-muted text-[0.78rem]">retry {relativeTime(r.sync_retry_at)}</div>
                      )}
                    </td>
                    <td title={formatDateTime(r.last_synced_at)}>{relativeTime(r.last_synced_at)}</td>
                    <td>
                      {r.last_event_at ? (
                        relativeTime(r.last_event_at)
                      ) : (
                        <span className="text-muted">none</span>
                      )}
                    </td>
                    <td className="whitespace-nowrap">
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() =>
                          void run(() => api.syncRepository(r.repo_id), `Refresh of ${r.full_name} queued.`)
                        }
                      >
                        Refresh
                      </button>{' '}
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => {
                          if (
                            !window.confirm(`Stop tracking ${r.full_name}? Its synchronized data is removed.`)
                          )
                            return;
                          void run(
                            () => api.untrackRepository(r.repo_id),
                            `${r.full_name} is no longer tracked.`,
                          );
                        }}
                      >
                        Stop tracking
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {available.length > 0 && (
        <AvailableRepositories
          repos={available}
          onTrack={(ids) =>
            void run(
              () => api.trackRepositories(ids),
              `Tracking ${ids.length} repositories; initial sync queued.`,
            )
          }
        />
      )}

      {all.some((r) => r.access === 'revoked') && (
        <section className="card" aria-labelledby="revoked-heading">
          <h2 id="revoked-heading">Access removed</h2>
          <p className="text-muted text-[0.85rem]">
            These repositories are no longer accessible to the App. Their synchronized data is being removed.
          </p>
          <ul className="m-0 list-none p-0">
            {all
              .filter((r) => r.access === 'revoked')
              .map((r) => (
                <li key={r.repo_id} className="text-muted">
                  {r.full_name}
                </li>
              ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function InstallationRow({
  installation: i,
  onRefresh,
  onDisconnect,
}: {
  installation: GitHubInstallation;
  onRefresh: () => void;
  onDisconnect: () => void;
}) {
  const live = i.status === 'active' || i.status === 'suspended';
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 rounded-control border border-line bg-elev px-3 py-2">
      <div>
        <strong>{i.account_login ?? `Installation ${i.installation_id}`}</strong>{' '}
        <span className={`badge ${i.status === 'active' ? 'badge-good' : 'badge-warn'}`}>
          {labelize(i.status)}
        </span>
        <div className="text-muted text-[0.8rem]">
          {i.account_type} · {i.repository_selection === 'all' ? 'all repositories' : 'selected repositories'}{' '}
          · connected {formatDateTime(i.connected_at)}
        </div>
        <div className="text-muted text-[0.78rem]">
          Permissions:{' '}
          {Object.entries(i.permissions)
            .map(([k, v]) => `${labelize(k)}: ${v}`)
            .join(', ') || 'unknown'}
        </div>
      </div>
      {live && (
        <div className="flex gap-2">
          <ExternalLink href={i.html_url}>Configure on GitHub</ExternalLink>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onRefresh}>
            Refresh list
          </button>
          <button type="button" className="btn btn-secondary btn-sm" onClick={onDisconnect}>
            Disconnect
          </button>
        </div>
      )}
    </li>
  );
}

function AvailableRepositories({
  repos,
  onTrack,
}: {
  repos: Repository[];
  onTrack: (ids: string[]) => void;
}) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [q, setQ] = useState('');
  const visible = repos.filter((r) => r.full_name.toLowerCase().includes(q.trim().toLowerCase()));
  const toggle = (id: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  return (
    <section className="card" aria-labelledby="available-heading">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2 id="available-heading">Available repositories</h2>
        <button
          type="button"
          className="btn btn-primary"
          disabled={selected.size === 0}
          onClick={() => {
            onTrack([...selected]);
            setSelected(new Set());
          }}
        >
          Track selected ({selected.size})
        </button>
      </div>
      <input
        type="search"
        placeholder="Filter repositories…"
        aria-label="Filter available repositories"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        className="mb-3 w-full sm:w-[320px]"
      />
      <ul className="m-0 flex list-none flex-col gap-1 p-0">
        {visible.map((r) => (
          <li key={r.repo_id}>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={selected.has(r.repo_id)} onChange={() => toggle(r.repo_id)} />
              <span className="wrap-anywhere">{r.full_name}</span>
              <span className="text-muted text-[0.8rem]">{r.private ? 'private' : 'public'}</span>
            </label>
          </li>
        ))}
      </ul>
    </section>
  );
}

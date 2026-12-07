import { useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { Pager } from '../../../components/Pager';
import { CAPABILITY_LABELS } from '../../../components/integrations/integrationLabels';
import {
  ConfirmDialog,
  ConnectionStatusBadge,
  IntegrationsPage,
  SecretField,
  SyncRunStatusBadge,
  WriteStateBadge,
} from '../../../components/integrations/IntegrationsKit';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import {
  WRITE_CAPABILITIES,
  type Binding,
  type Capability,
  type Connection,
  type ExternalContainer,
} from '../../../types/integrations';
import type { Project } from '../../../types/platform';
import { formatDateTime, labelize, relativeTime } from '../../../utils/format';
import { ActionError, STACKED_TABLE, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

export default function ConnectionDetail() {
  const { connectionId = '' } = useParams();
  useDocumentTitle('Connection');
  return (
    <IntegrationsPage title="Connection" breadcrumb={<Link to="/integrations">← Integrations</Link>}>
      <Body connectionId={connectionId} />
    </IntegrationsPage>
  );
}

function Body({ connectionId }: { connectionId: string }) {
  const api = useApi();
  const loader = useLoader((signal) => api.integrations.getConnection(connectionId, signal), connectionId);
  const { projects } = useQaProject();
  if (loader.loading) return <Loading label="Loading connection…" />;
  if (loader.error && !loader.data) {
    const notFound = loader.error instanceof ApiError && loader.error.status === 404;
    return (
      <ErrorState
        title={notFound ? 'Connection not found' : 'Could not load the connection'}
        message={errorMessage(loader.error)}
      />
    );
  }
  const c = loader.data;
  if (!c) return null;
  const active = c.status === 'active';
  return (
    <div className="flex flex-col gap-4">
      <Summary c={c} />
      {active && (
        <WriteAccess key={`w${c.version}`} c={c} onUpdated={loader.setData} onReload={loader.reload} />
      )}
      <BindingsSection c={c} projects={projects ?? []} />
      <SyncRuns connectionId={c.connection_id} />
      {c.status !== 'disconnected' && <Credentials c={c} onUpdated={loader.setData} />}
      {c.status !== 'disconnected' && <Disconnect c={c} onUpdated={loader.setData} />}
    </div>
  );
}

function Summary({ c }: { c: Connection }) {
  return (
    <section className="card" aria-labelledby="conn-name">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 id="conn-name" className="m-0 wrap-anywhere">
          {c.name}
        </h2>
        <ConnectionStatusBadge status={c.status} />
        <WriteStateBadge connection={c} />
      </div>
      {c.status === 'revoked' && (
        <Notice kind="error">
          Trello rejected the stored token, so synchronization has stopped. Rotate the credentials below to
          resume.
        </Notice>
      )}
      <dl className="kv">
        <dt>Provider</dt>
        <dd>{labelize(c.provider)}</dd>
        <dt>Account</dt>
        <dd className="wrap-anywhere">{c.external_account?.username || c.external_account?.id || '—'}</dd>
        <dt>Capabilities</dt>
        <dd>
          {c.capabilities.length === 0 ? (
            '—'
          ) : (
            <ul className="m-0 pl-5" aria-label="Discovered capabilities">
              {c.capabilities.map((cap) => (
                <li key={cap}>{CAPABILITY_LABELS[cap] ?? cap}</li>
              ))}
            </ul>
          )}
        </dd>
        <dt>Change notifications</dt>
        <dd>{c.webhooks_enabled ? 'Enabled' : 'Not enabled (scheduled and manual sync only)'}</dd>
        <dt>Automatic sync</dt>
        <dd>{c.auto_sync ? 'On' : 'Off'}</dd>
        {c.token_expires_at && (
          <>
            <dt>Token expires</dt>
            <dd>{formatDateTime(c.token_expires_at)}</dd>
          </>
        )}
        <dt>Last sync</dt>
        <dd title={formatDateTime(c.last_sync_at)}>
          {c.last_sync_at ? relativeTime(c.last_sync_at) : 'Never'}
        </dd>
        {c.last_error && (
          <>
            <dt>Last error</dt>
            <dd className="wrap-anywhere text-bad">
              {c.last_error.message} <span className="text-muted">({formatDateTime(c.last_error.at)})</span>
            </dd>
          </>
        )}
        <dt>Connected</dt>
        <dd>
          {formatDateTime(c.created_at)}
          {c.created_by && ` by ${c.created_by}`}
        </dd>
      </dl>
    </section>
  );
}

function WriteAccess({
  c,
  onUpdated,
  onReload,
}: {
  c: Connection;
  onUpdated: (c: Connection) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [enabled, setEnabled] = useState(c.write_enabled);
  const [perms, setPerms] = useState<Capability[]>(c.write_permissions);
  const [autoSync, setAutoSync] = useState(c.auto_sync);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const available = WRITE_CAPABILITIES.filter((cap) => c.capabilities.includes(cap));
  const expands =
    (enabled && !c.write_enabled) || (enabled && perms.some((p) => !c.write_permissions.includes(p)));
  const dirty =
    enabled !== c.write_enabled ||
    autoSync !== c.auto_sync ||
    perms.length !== c.write_permissions.length ||
    perms.some((p) => !c.write_permissions.includes(p));

  function toggle(cap: Capability, on: boolean) {
    setPerms((prev) => (on ? [...new Set([...prev, cap])] : prev.filter((p) => p !== cap)));
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      onUpdated(
        await api.integrations.updateConnection(c.connection_id, {
          write_enabled: enabled,
          write_permissions: enabled ? perms : [],
          auto_sync: autoSync,
          expected_version: c.version,
        }),
      );
    } catch (err) {
      setError(err);
      setBusy(false);
      setConfirming(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    if (expands) setConfirming(true);
    else void save();
  }

  return (
    <section className="card" aria-labelledby="write-heading">
      <h3 id="write-heading">Synchronization and write access</h3>
      <form onSubmit={submit}>
        <label className="mb-3 flex items-center gap-2">
          <input type="checkbox" checked={autoSync} onChange={(e) => setAutoSync(e.target.checked)} />
          Synchronize automatically (scheduled reconciliation and change notifications)
        </label>
        <p className="text-[0.88rem] text-muted">
          External writes are off by default. When on, Midnight Labs may change Trello only through the
          actions you tick below, only on bound boards, and never deletes, archives or closes cards.
        </p>
        <label className="mb-2 flex items-center gap-2 font-semibold">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Allow Midnight Labs to write to Trello
        </label>
        <fieldset className="mb-3 ml-6" disabled={!enabled}>
          <legend className="sr-only">Allowed write actions</legend>
          {WRITE_CAPABILITIES.map((cap) => {
            const supported = available.includes(cap);
            return (
              <label key={cap} className="flex items-center gap-2 text-[0.9rem]">
                <input
                  type="checkbox"
                  checked={perms.includes(cap)}
                  disabled={!supported}
                  onChange={(e) => toggle(cap, e.target.checked)}
                />
                {CAPABILITY_LABELS[cap]}
                {!supported && <span className="text-muted">(not allowed by this token)</span>}
              </label>
            );
          })}
          {available.length === 0 && (
            <p className="text-[0.85rem] text-muted">
              This token is read-only. Rotate the credentials with a token created with scope=read,write to
              allow writes.
            </p>
          )}
        </fieldset>
        <ActionError error={error} onReload={onReload} />
        <button type="submit" className="btn btn-primary" disabled={busy || !dirty}>
          Save
        </button>
      </form>
      {confirming && (
        <div className="mt-3">
          <ConfirmDialog
            title="Allow Midnight Labs to change Trello?"
            confirmLabel="Enable writes"
            busy={busy}
            onConfirm={() => void save()}
            onCancel={() => setConfirming(false)}
          >
            <p>Midnight Labs will be able to:</p>
            <ul className="pl-5">
              {perms.map((p) => (
                <li key={p}>{CAPABILITY_LABELS[p]}</li>
              ))}
              {perms.length === 0 && <li>Nothing yet: no write action is ticked.</li>}
            </ul>
            <p className="text-[0.9rem]">
              Changes made in Trello are visible to everyone with access to the board and may notify its
              members. Cards are never deleted, archived or closed, and cards are only moved to completion
              lists after a user verifies the task. Every change of this setting is recorded in the audit log;
              you can turn writes off again at any time.
            </p>
          </ConfirmDialog>
        </div>
      )}
    </section>
  );
}

function projectName(projects: Project[], id: string): string {
  return projects.find((p) => p.project_id === id)?.name ?? id;
}

function BindingsSection({ c, projects }: { c: Connection; projects: Project[] }) {
  const api = useApi();
  const bindings = useLoader(
    (signal) => api.integrations.listBindings(c.connection_id, signal),
    `bindings|${c.connection_id}`,
  );
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [unbinding, setUnbinding] = useState<Binding | null>(null);
  const [busy, setBusy] = useState(false);

  async function sync(b: Binding) {
    setError(null);
    setMessage(null);
    try {
      await api.integrations.syncBinding(c.connection_id, b.binding_id);
      setMessage(`Synchronization of “${b.container_name}” was queued.`);
    } catch (err) {
      setError(err);
    }
  }

  async function unbind() {
    if (!unbinding) return;
    setBusy(true);
    setError(null);
    try {
      await api.integrations.deleteBinding(c.connection_id, unbinding.binding_id);
      setMessage(`“${unbinding.container_name}” is no longer bound. Nothing was deleted in Trello.`);
      setUnbinding(null);
      bindings.reload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <section className="card" aria-labelledby="bindings-heading">
        <h3 id="bindings-heading">Bound boards</h3>
        {message && <Notice kind="success">{message}</Notice>}
        <ActionError error={error} />
        {bindings.loading && <Loading label="Loading bindings…" />}
        {bindings.error && !bindings.data && <Notice kind="error">{errorMessage(bindings.error)}</Notice>}
        {bindings.data &&
          (bindings.data.length === 0 ? (
            <p className="text-muted">No boards are bound to a project yet. Discover boards below.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Board</th>
                    <th>Project</th>
                    <th>Last sync</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {bindings.data.map((b) => (
                    <tr key={b.binding_id} data-testid="binding-row">
                      <td className="wrap-anywhere">
                        <Link to={`/integrations/${c.connection_id}/bindings/${b.binding_id}`}>
                          {b.container_name}
                        </Link>
                      </td>
                      <td className="wrap-anywhere">{projectName(projects, b.project_id)}</td>
                      <td>
                        {b.last_sync ? (
                          <>
                            <SyncRunStatusBadge status={b.last_sync.status} />{' '}
                            <span className="text-[0.82rem] text-muted">
                              {relativeTime(b.last_sync.started_at)}
                            </span>
                          </>
                        ) : (
                          <span className="text-muted">Never</span>
                        )}
                      </td>
                      <td>
                        <div className="flex flex-wrap gap-1.5">
                          <Link
                            className="btn btn-secondary btn-sm"
                            to={`/integrations/${c.connection_id}/bindings/${b.binding_id}`}
                          >
                            Configure
                          </Link>
                          {c.status === 'active' && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => void sync(b)}
                              aria-label={`Sync ${b.container_name} now`}
                            >
                              Sync now
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => setUnbinding(b)}
                            aria-label={`Unbind ${b.container_name}`}
                          >
                            Unbind
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        {unbinding && (
          <div className="mt-3">
            <ConfirmDialog
              title={`Unbind “${unbinding.container_name}”?`}
              confirmLabel="Unbind board"
              danger
              busy={busy}
              onConfirm={() => void unbind()}
              onCancel={() => setUnbinding(null)}
            >
              <p>
                Synchronization with this board stops. Imported tasks stay in the project and nothing is
                deleted or changed in Trello.
              </p>
            </ConfirmDialog>
          </div>
        )}
      </section>
      {c.status === 'active' && <BoardDiscovery c={c} projects={projects} onBound={bindings.reload} />}
    </>
  );
}

function BoardDiscovery({
  c,
  projects,
  onBound,
}: {
  c: Connection;
  projects: Project[];
  onBound: () => void;
}) {
  const api = useApi();
  const [boards, setBoards] = useState<ExternalContainer[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [bound, setBound] = useState<Binding | null>(null);
  const activeProjects = projects.filter((p) => p.status !== 'archived');

  async function discover() {
    setLoading(true);
    setError(null);
    try {
      setBoards(await api.integrations.listContainers(c.connection_id));
    } catch (err) {
      setError(err);
    } finally {
      setLoading(false);
    }
  }

  async function bind(board: ExternalContainer) {
    const projectId = choice[board.external_id] || activeProjects[0]?.project_id;
    if (!projectId) return;
    setError(null);
    try {
      const b = await api.integrations.createBinding(c.connection_id, {
        container_id: board.external_id,
        project_id: projectId,
      });
      setBound(b);
      setBoards(
        (prev) =>
          prev?.map((x) =>
            x.external_id === board.external_id ? { ...x, bound_project_id: projectId } : x,
          ) ?? null,
      );
      onBound();
    } catch (err) {
      setError(err);
    }
  }

  return (
    <section className="card" aria-labelledby="boards-heading">
      <h3 id="boards-heading">Boards</h3>
      <p className="text-[0.88rem] text-muted">
        Discover the boards this token can read and bind a board to a project. Binding starts an initial
        read-only import.
      </p>
      <button type="button" className="btn btn-secondary" onClick={() => void discover()} disabled={loading}>
        {loading ? 'Discovering…' : boards ? 'Refresh boards' : 'Discover boards'}
      </button>
      <ActionError error={error} />
      {bound && (
        <Notice kind="success">
          Bound “{bound.container_name}”.{' '}
          <Link to={`/integrations/${c.connection_id}/bindings/${bound.binding_id}`}>Configure mappings</Link>
        </Notice>
      )}
      {boards &&
        (boards.length === 0 ? (
          <EmptyState title="No boards found" />
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className={STACKED_TABLE}>
              <thead>
                <tr>
                  <th>Board</th>
                  <th>Project</th>
                </tr>
              </thead>
              <tbody>
                {boards.map((b) => (
                  <tr key={b.external_id} data-testid="board-row">
                    <td className="wrap-anywhere">
                      {b.name}
                      {b.closed && <span className="text-muted"> (closed)</span>}
                    </td>
                    <td>
                      {b.bound_project_id ? (
                        <span>Bound to {projectName(projects, b.bound_project_id)}</span>
                      ) : activeProjects.length === 0 ? (
                        <span className="text-muted">Create a project first</span>
                      ) : (
                        <div className="flex flex-wrap items-center gap-2">
                          <select
                            aria-label={`Project for ${b.name}`}
                            value={choice[b.external_id] ?? activeProjects[0]?.project_id}
                            onChange={(e) =>
                              setChoice((prev) => ({ ...prev, [b.external_id]: e.target.value }))
                            }
                          >
                            {activeProjects.map((p) => (
                              <option key={p.project_id} value={p.project_id}>
                                {p.name}
                              </option>
                            ))}
                          </select>
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() => void bind(b)}
                            aria-label={`Bind ${b.name}`}
                          >
                            Bind
                          </button>
                        </div>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ))}
    </section>
  );
}

function SyncRuns({ connectionId }: { connectionId: string }) {
  const api = useApi();
  const pager = useCursorPager(connectionId);
  const runs = useLoader(
    (signal) => api.integrations.listSyncRuns(connectionId, { limit: 25, cursor: pager.cursor }, signal),
    `${connectionId}|${pager.cursor ?? ''}`,
  );
  const data = runs.data;
  return (
    <section className="card" aria-labelledby="runs-heading">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 id="runs-heading" className="m-0">
          Synchronization history
        </h3>
        <button type="button" className="btn btn-secondary btn-sm" onClick={runs.reload}>
          Refresh
        </button>
      </div>
      {runs.loading && <Loading label="Loading synchronization history…" />}
      {runs.error && !data && <Notice kind="error">{errorMessage(runs.error)}</Notice>}
      {data &&
        (data.data.items.length === 0 ? (
          <p className="text-muted">No synchronization has run yet.</p>
        ) : (
          <>
            <div className="mt-2 overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Started</th>
                    <th>Type</th>
                    <th>Status</th>
                    <th>Changes</th>
                    <th>Errors</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((r) => (
                    <tr key={r.sync_id} data-testid="sync-run-row">
                      <td title={formatDateTime(r.started_at)}>{relativeTime(r.started_at)}</td>
                      <td>{labelize(r.type)}</td>
                      <td>
                        <SyncRunStatusBadge status={r.status} />
                      </td>
                      <td className="text-[0.85rem]">
                        {r.counts.created} created, {r.counts.updated} updated, {r.counts.unchanged}{' '}
                        unchanged, {r.counts.conflicts} conflicts
                      </td>
                      <td className="text-[0.85rem] wrap-anywhere">
                        {r.errors.length === 0
                          ? r.counts.errors || '—'
                          : r.errors.slice(0, 3).map((e, i) => (
                              <div key={i}>
                                {e.code}: {e.message}
                              </div>
                            ))}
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

function Credentials({ c, onUpdated }: { c: Connection; onUpdated: (c: Connection) => void }) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [apiKey, setApiKey] = useState('');
  const [token, setToken] = useState('');
  const [appSecret, setAppSecret] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!token.trim()) return;
    const input = {
      token: token.trim(),
      ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
      ...(appSecret.trim() ? { app_secret: appSecret.trim() } : {}),
    };
    setApiKey('');
    setToken('');
    setAppSecret('');
    setBusy(true);
    setError(null);
    setDone(false);
    try {
      onUpdated(await api.integrations.rotateCredentials(c.connection_id, input));
      setDone(true);
      setOpen(false);
    } catch (err) {
      setError(`${errorMessage(err)} The credentials were cleared; enter them again to retry.`);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="creds-heading">
      <h3 id="creds-heading">Credentials</h3>
      <p className="text-[0.88rem] text-muted">
        Stored encrypted on the server and never displayed. Rotating verifies the new credentials with Trello
        before replacing the old ones.
      </p>
      {done && <Notice kind="success">Credentials rotated.</Notice>}
      {!open ? (
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => setOpen(true)}>
          Rotate credentials
        </button>
      ) : (
        <form onSubmit={submit} autoComplete="off" className="max-w-[560px]">
          <SecretField
            label="New Trello token"
            value={token}
            required
            maxLength={512}
            onChange={(e) => setToken(e.target.value)}
          />
          <SecretField
            label="New API key (optional)"
            value={apiKey}
            maxLength={128}
            onChange={(e) => setApiKey(e.target.value)}
            hint="Leave empty to keep the current key."
          />
          <SecretField
            label="New application secret (optional)"
            value={appSecret}
            maxLength={256}
            onChange={(e) => setAppSecret(e.target.value)}
          />
          {error && <Notice kind="error">{error}</Notice>}
          <div className="flex gap-2">
            <button type="submit" className="btn btn-primary" disabled={busy || !token.trim()}>
              {busy ? 'Verifying…' : 'Rotate'}
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

function Disconnect({ c, onUpdated }: { c: Connection; onUpdated: (c: Connection) => void }) {
  const api = useApi();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function disconnect() {
    setBusy(true);
    setError(null);
    try {
      onUpdated(await api.integrations.disconnect(c.connection_id));
      setConfirming(false);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="disconnect-heading">
      <h3 id="disconnect-heading">Disconnect</h3>
      <p className="text-[0.88rem] text-muted">
        Stops synchronization, removes the change notifications Midnight Labs registered and deletes the
        stored credentials. Imported tasks stay. Nothing is deleted in Trello.
      </p>
      <ActionError error={error} />
      {confirming ? (
        <ConfirmDialog
          title={`Disconnect “${c.name}”?`}
          confirmLabel="Disconnect"
          danger
          busy={busy}
          onConfirm={() => void disconnect()}
          onCancel={() => setConfirming(false)}
        >
          <p>
            Synchronization stops and the credentials are deleted. To reconnect later you will need to enter
            credentials again.
          </p>
        </ConfirmDialog>
      ) : (
        <button type="button" className="btn btn-danger btn-sm" onClick={() => setConfirming(true)}>
          Disconnect
        </button>
      )}
    </section>
  );
}

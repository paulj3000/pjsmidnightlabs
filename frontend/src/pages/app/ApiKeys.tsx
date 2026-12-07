import { useState, type FormEvent } from 'react';
import { StatusBadge } from '../../components/Badges';
import { CopyButton } from '../../components/CopyButton';
import { Field } from '../../components/Form';
import { EmptyState, ErrorState, Loading, Notice } from '../../components/States';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { ApiKey, CreatedApiKey } from '../../types/api';
import { formatDateTime, relativeTime } from '../../utils/format';

type Pending = { kind: 'revoke' | 'rotate'; key: ApiKey } | null;

export default function ApiKeys() {
  useDocumentTitle('API Keys');
  const api = useApi();
  const keys = useAutoRefresh((signal) => api.listApiKeys(signal), 'api-keys');
  const [name, setName] = useState('');
  const [expires, setExpires] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<CreatedApiKey | null>(null);
  const [pending, setPending] = useState<Pending>(null);
  const [grace, setGrace] = useState(0);
  const [showRevoked, setShowRevoked] = useState(false);
  const [minDate] = useState(() => new Date(Date.now() + 86_400_000).toISOString().slice(0, 10));

  async function onCreate(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setBusy(true);
    try {
      const expiresAt = expires ? new Date(`${expires}T23:59:59`).toISOString() : undefined;
      const result = await api.createApiKey(name.trim(), expiresAt);
      setCreated(result);
      setName('');
      setExpires('');
      keys.refresh();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function confirmPending() {
    if (!pending) return;
    setBusy(true);
    setError(null);
    try {
      if (pending.kind === 'revoke') {
        await api.revokeApiKey(pending.key.key_id);
      } else {
        setCreated(await api.rotateApiKey(pending.key.key_id, grace));
      }
      setPending(null);
      setGrace(0);
      keys.refresh();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const list = keys.data ?? [];
  const visible = showRevoked ? list : list.filter((k) => k.status !== 'revoked');

  return (
    <div className="mx-auto max-w-[1280px]">
      <div className="mb-5 flex flex-col items-start justify-between gap-4 sm:flex-row sm:flex-wrap">
        <div>
          <h1>API Keys</h1>
          <p className="text-muted">
            Ingestion-only credentials for <code>POST /v1/report</code>. Keys cannot read dashboard data or
            manage your account.
          </p>
        </div>
      </div>

      {error && <Notice kind="error">{error}</Notice>}

      {created && (
        <section className="card border-warn!" role="alert" aria-labelledby="new-key-title">
          <h2 id="new-key-title">Copy your new API key now</h2>
          <p>
            This is the only time <strong>{created.name}</strong> will be shown. Store it in a secret manager
            or environment variable (<code>PML_API_KEY</code>). We only keep a hash.
          </p>
          <div className="my-3 flex flex-wrap items-center gap-2 [&_code]:px-[0.7rem] [&_code]:py-2 [&_code]:text-[0.9rem] [&_code]:select-all">
            <code data-testid="new-api-key">{created.api_key}</code>
            <CopyButton text={created.api_key} label="Copy key" />
          </div>
          {created.previous_key && (
            <p className="text-muted text-[0.82rem]">
              Previous key {created.previous_key.prefix}{' '}
              {created.previous_key.status === 'revoked'
                ? 'has been revoked.'
                : `keeps working until ${formatDateTime(created.previous_key.expires_at)}.`}
            </p>
          )}
          <button type="button" className="btn btn-secondary" onClick={() => setCreated(null)}>
            I have saved this key
          </button>
        </section>
      )}

      <section className="card">
        <h2>Generate a new key</h2>
        <form
          className="flex flex-wrap items-end gap-3 [&_.field]:m-0 [&_.field]:flex-[1_1_240px]"
          onSubmit={onCreate}
        >
          <Field
            label="Key name"
            placeholder="e.g. Learning Adventure Island Orchestrator"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={100}
            required
          />
          <Field
            label="Expiration date (optional)"
            type="date"
            min={minDate}
            value={expires}
            onChange={(e) => setExpires(e.target.value)}
          />
          <button type="submit" className="btn btn-primary" disabled={busy || !name.trim()}>
            {busy ? 'Working…' : 'Generate API key'}
          </button>
        </form>
      </section>

      {pending && (
        <section
          className="card border-line-strong!"
          role="alertdialog"
          aria-labelledby="confirm-title"
          aria-describedby="confirm-desc"
        >
          <h2 id="confirm-title">
            {pending.kind === 'revoke' ? 'Revoke' : 'Rotate'} “{pending.key.name}”?
          </h2>
          {pending.kind === 'revoke' ? (
            <p id="confirm-desc">
              Applications using this key will be rejected immediately. Reports already accepted will still be
              processed. This cannot be undone.
            </p>
          ) : (
            <div id="confirm-desc">
              <p>A new key with the same name will be generated and shown once.</p>
              <label className="inline-flex items-center gap-1.5 text-[0.85rem] text-muted">
                Old key keeps working for
                <select value={grace} onChange={(e) => setGrace(Number(e.target.value))}>
                  <option value={0}>0 minutes (revoke immediately)</option>
                  <option value={60}>1 hour</option>
                  <option value={1440}>24 hours</option>
                  <option value={10080}>7 days</option>
                </select>
              </label>
            </div>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              className={pending.kind === 'revoke' ? 'btn btn-danger' : 'btn btn-primary'}
              onClick={() => void confirmPending()}
              disabled={busy}
            >
              {pending.kind === 'revoke' ? 'Revoke key' : 'Rotate key'}
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setPending(null)}
              disabled={busy}
            >
              Cancel
            </button>
          </div>
        </section>
      )}

      <section className="card">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3 [&>.filters]:max-sm:w-full">
          <h2>Your keys</h2>
          <label className="inline-flex items-center gap-1.5 text-[0.88rem]">
            <input type="checkbox" checked={showRevoked} onChange={(e) => setShowRevoked(e.target.checked)} />{' '}
            Show revoked keys
          </label>
        </div>
        {keys.loading && <Loading label="Loading API keys…" />}
        {keys.error && !keys.data && <ErrorState message={errorMessage(keys.error)} />}
        {keys.data &&
          (visible.length === 0 ? (
            <EmptyState title="No API keys yet">Generate a key above to start reporting.</EmptyState>
          ) : (
            <div className="overflow-x-auto">
              <table className="table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Key</th>
                    <th>Status</th>
                    <th>Created</th>
                    <th>Last used</th>
                    <th>Expires</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {visible.map((k) => (
                    <tr key={k.key_id}>
                      <td>{k.name}</td>
                      <td>
                        <code className="text-[0.82rem]">{k.prefix}</code>
                      </td>
                      <td>
                        <StatusBadge status={k.status} />
                      </td>
                      <td title={formatDateTime(k.created_at, 'iso')}>{formatDateTime(k.created_at)}</td>
                      <td title={formatDateTime(k.last_used_at, 'iso')}>
                        {k.last_used_at ? relativeTime(k.last_used_at) : 'Never'}
                      </td>
                      <td>{k.expires_at ? formatDateTime(k.expires_at) : 'Never'}</td>
                      <td className="text-right whitespace-nowrap">
                        {k.status === 'active' && (
                          <>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => setPending({ kind: 'rotate', key: k })}
                            >
                              Rotate
                            </button>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm text-bad"
                              onClick={() => setPending({ kind: 'revoke', key: k })}
                            >
                              Revoke
                            </button>
                          </>
                        )}
                        {k.status === 'expired' && (
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm text-bad"
                            onClick={() => setPending({ kind: 'revoke', key: k })}
                          >
                            Revoke
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </section>
    </div>
  );
}

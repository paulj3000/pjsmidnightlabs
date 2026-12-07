import { useEffect, useState, type FormEvent } from 'react';
import { useNavigate } from 'react-router';
import { useAuth } from '../../auth/useAuth';
import { authErrorMessage } from '../../auth/types';
import { Field } from '../../components/Form';
import { PASSWORD_HINT, passwordProblem } from '../../utils/password';
import { ErrorState, Loading, Notice } from '../../components/States';
import { useDocumentTitle } from '../../hooks/useDocumentTitle';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import { Pager } from '../../components/Pager';
import { useAutoRefresh } from '../../hooks/useAutoRefresh';
import { useCursorPager } from '../../hooks/useCursorPager';
import type { Account } from '../../types/api';
import { formatDateTime, labelize, setDateStyle } from '../../utils/format';

export default function AccountSettings() {
  useDocumentTitle('Settings');
  const api = useApi();
  const { user, service, signOut } = useAuth();
  const navigate = useNavigate();
  const [account, setAccount] = useState<Account | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState('');
  const [freshness, setFreshness] = useState(15);
  const [hbWarn, setHbWarn] = useState(5);
  const [hbOffline, setHbOffline] = useState(15);
  const [dateFormat, setDateFormat] = useState<'locale' | 'iso'>('locale');
  const [saved, setSaved] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [oldPw, setOldPw] = useState('');
  const [newPw, setNewPw] = useState('');

  useEffect(() => {
    const ctrl = new AbortController();
    api
      .getAccount(ctrl.signal)
      .then((a) => {
        setAccount(a);
        setDisplayName(a.display_name ?? '');
        setFreshness(a.preferences.freshness_minutes);
        setDateFormat(a.preferences.date_format);
        setHbWarn(a.preferences.heartbeat_warning_minutes ?? 5);
        setHbOffline(a.preferences.heartbeat_offline_minutes ?? 15);
        setDateStyle(a.preferences.date_format);
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) setLoadError(errorMessage(err));
      });
    return () => ctrl.abort();
  }, [api]);

  async function saveProfile(e: FormEvent) {
    e.preventDefault();
    setSaved(null);
    setError(null);
    if (hbOffline < hbWarn) return setError('The offline threshold must be at least the delayed threshold.');
    try {
      const updated = await api.updateAccount({
        display_name: displayName.trim(),
        preferences: {
          freshness_minutes: freshness,
          date_format: dateFormat,
          heartbeat_warning_minutes: hbWarn,
          heartbeat_offline_minutes: hbOffline,
        },
      });
      setAccount(updated);
      setDateStyle(updated.preferences.date_format);
      setSaved('Settings saved.');
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function changePassword(e: FormEvent) {
    e.preventDefault();
    setSaved(null);
    setError(null);
    const problem = passwordProblem(newPw);
    if (problem) return setError(problem);
    try {
      await service.changePassword(oldPw, newPw);
      setOldPw('');
      setNewPw('');
      setSaved('Password changed.');
    } catch (err) {
      setError(authErrorMessage(err));
    }
  }

  if (loadError) return <ErrorState message={loadError} />;
  if (!account) return <Loading label="Loading account…" />;

  return (
    <div className="mx-auto max-w-[1280px]">
      <div className="mb-5 flex flex-col items-start justify-between gap-4 sm:flex-row sm:flex-wrap">
        <div>
          <h1>Settings</h1>
          <p className="text-muted">Your private Pjs Midnight Labs account.</p>
        </div>
      </div>
      {saved && <Notice kind="success">{saved}</Notice>}
      {error && <Notice kind="error">{error}</Notice>}

      <section className="card">
        <h2>Account</h2>
        <dl className="kv">
          <dt>Email</dt>
          <dd>{user?.email ?? account.email}</dd>
          <dt>Account ID</dt>
          <dd>
            <code>{account.account_id}</code>
          </dd>
          <dt>Status</dt>
          <dd>{account.status}</dd>
          <dt>Created</dt>
          <dd>{formatDateTime(account.created_at)}</dd>
          <dt>Agents</dt>
          <dd>
            {account.agent_count.toLocaleString()} of {account.usage_limits.max_agents.toLocaleString()}
          </dd>
        </dl>
      </section>

      <section className="card">
        <h2>Profile &amp; preferences</h2>
        <form onSubmit={saveProfile} className="max-w-[480px]">
          <Field
            label="Display name"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            maxLength={100}
            required
          />
          <Field
            label="Recent-report window (minutes)"
            type="number"
            min={1}
            max={10080}
            value={freshness}
            onChange={(e) => setFreshness(Number(e.target.value))}
            hint="Agents that reported within this window are shown as “Reported recently”. This does not indicate whether an agent is running."
          />
          <Field
            label="Heartbeat delayed after (minutes)"
            type="number"
            min={1}
            max={1440}
            value={hbWarn}
            onChange={(e) => setHbWarn(Number(e.target.value))}
            hint="Connectivity becomes “Delayed” when no report or heartbeat arrives for this long. Projects can override it."
          />
          <Field
            label="Heartbeat offline after (minutes)"
            type="number"
            min={1}
            max={10080}
            value={hbOffline}
            onChange={(e) => setHbOffline(Number(e.target.value))}
            hint="Connectivity becomes “Offline” after this long. An agent's reported status is never changed by this."
          />
          <div className="field">
            <label htmlFor="date-format">Date format</label>
            <select
              id="date-format"
              value={dateFormat}
              onChange={(e) => setDateFormat(e.target.value as 'locale' | 'iso')}
            >
              <option value="locale">Local (browser)</option>
              <option value="iso">ISO 8601 (UTC)</option>
            </select>
          </div>
          <button type="submit" className="btn btn-primary">
            Save settings
          </button>
        </form>
      </section>

      <section className="card">
        <h2>Usage limits</h2>
        <dl className="kv">
          <dt>Reports per minute</dt>
          <dd>{account.usage_limits.rate_limit_per_minute.toLocaleString()}</dd>
          <dt>Reports per day (UTC)</dt>
          <dd>{account.usage_limits.daily_message_quota.toLocaleString()}</dd>
          <dt>Maximum agents</dt>
          <dd>{account.usage_limits.max_agents.toLocaleString()}</dd>
          <dt>Maximum active API keys</dt>
          <dd>{account.usage_limits.max_api_keys.toLocaleString()}</dd>
        </dl>
      </section>

      <AuditLog />

      <section className="card">
        <h2>Change password</h2>
        <form onSubmit={changePassword} className="max-w-[480px]">
          <Field
            label="Current password"
            type="password"
            value={oldPw}
            onChange={(e) => setOldPw(e.target.value)}
            autoComplete="current-password"
            required
          />
          <Field
            label="New password"
            type="password"
            value={newPw}
            onChange={(e) => setNewPw(e.target.value)}
            autoComplete="new-password"
            hint={PASSWORD_HINT}
            required
          />
          <button type="submit" className="btn btn-secondary" disabled={!oldPw || !newPw}>
            Change password
          </button>
        </form>
      </section>

      <section className="card">
        <h2>Session</h2>
        <p className="text-muted">Your session refreshes automatically while you use the dashboard.</p>
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => void signOut().then(() => navigate('/signin', { replace: true }))}
        >
          Sign out
        </button>
      </section>
    </div>
  );
}

function AuditLog() {
  const api = useApi();
  const pager = useCursorPager('audit');
  const state = useAutoRefresh(
    (signal) => api.listAudit({ limit: 20, cursor: pager.cursor }, signal),
    `audit|${pager.cursor ?? ''}`,
    120_000,
  );
  const items = state.data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby="audit-heading">
      <h2 id="audit-heading">Audit log</h2>
      <p className="text-muted text-[0.85rem]">
        Changes to projects, GitHub connections and repository tracking made from this account.
      </p>
      {state.loading ? (
        <Loading />
      ) : state.error && !state.data ? (
        <ErrorState message={errorMessage(state.error)} />
      ) : items.length === 0 ? (
        <p className="text-muted">No audited changes yet.</p>
      ) : (
        <>
          <div className="overflow-x-auto">
            <table className="table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>Action</th>
                  <th>Target</th>
                  <th>By</th>
                </tr>
              </thead>
              <tbody>
                {items.map((e) => (
                  <tr key={e.event_id} data-testid="audit-row">
                    <td>{formatDateTime(e.occurred_at)}</td>
                    <td>{labelize(e.action)}</td>
                    <td className="wrap-anywhere">
                      {labelize(e.target_type)} <code>{e.target_id}</code>
                    </td>
                    <td className="wrap-anywhere">{e.actor ?? 'system'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <Pager
            page={pager.page}
            hasNext={!!state.data?.pagination?.next_cursor}
            onPrev={pager.prev}
            onNext={() => pager.next(state.data?.pagination?.next_cursor)}
          />
        </>
      )}
    </section>
  );
}

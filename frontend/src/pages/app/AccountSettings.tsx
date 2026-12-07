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
import type { Account } from '../../types/api';
import { formatDateTime, setDateStyle } from '../../utils/format';

export default function AccountSettings() {
  useDocumentTitle('Account Settings');
  const api = useApi();
  const { user, service, signOut } = useAuth();
  const navigate = useNavigate();
  const [account, setAccount] = useState<Account | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState('');
  const [freshness, setFreshness] = useState(15);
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
    try {
      const updated = await api.updateAccount({
        display_name: displayName.trim(),
        preferences: { freshness_minutes: freshness, date_format: dateFormat },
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
          <h1>Account Settings</h1>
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

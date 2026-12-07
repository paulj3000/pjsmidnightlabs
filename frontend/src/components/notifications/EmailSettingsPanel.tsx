import { useState } from 'react';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type {
  EmailDelivery,
  EmailMode,
  EmailProjectOverride,
  EmailSettings,
  EmailSeverity,
} from '../../types/notificationsEmail';
import { formatDateTime, labelize } from '../../utils/format';
import { NOTIFICATION_SEVERITIES } from '../orchestrator/constants';
import { useOrchestratorOptions } from '../orchestrator/useOrchestratorOptions';
import { Loading, Notice } from '../States';

const MODE_LABELS: Record<EmailMode, string> = {
  immediate: 'Immediately (one email per notification)',
  daily_summary: 'Daily summary (one email per day)',
};

const STATUS_TEXT: Record<EmailSettings['status'], string> = {
  not_configured:
    'Email delivery is not configured for this platform. The platform owner must verify an Amazon SES sending identity and configure it before email can be turned on. In-app notifications keep working.',
  disabled: 'Email notifications are off.',
  recipient_missing:
    'Your account has no verified email address yet. Verify your email, sign in again, then save these settings.',
  enabled: 'Email notifications are on.',
};

/**
 * Optional email notifications (Amazon SES): account settings, per-project overrides, test email and
 * delivery history. Off by default; unavailable until the owner configures SES. The recipient is always the
 * signed-in owner's verified account email, captured by the server; it cannot be typed here.
 */
export function EmailSettingsPanel() {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [settings, setSettings] = useState<EmailSettings | null>(null);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);

  function load() {
    setLoadError(null);
    api.orchestrator
      .getEmailSettings()
      .then(setSettings)
      .catch((err: unknown) => setLoadError(err));
  }

  async function run(action: () => Promise<EmailSettings | null>, done: string) {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const next = await action();
      if (next) setSettings(next);
      setMessage(done);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const save = (s: EmailSettings) =>
    run(
      () =>
        api.orchestrator.updateEmailSettings({
          enabled: s.enabled,
          min_severity: s.min_severity,
          mode: s.mode,
          types: s.types,
          expected_version: s.version,
        }),
      'Email settings saved.',
    );

  return (
    <details
      className="card"
      open={open}
      onToggle={(e) => {
        const isOpen = (e.currentTarget as HTMLDetailsElement).open;
        setOpen(isOpen);
        if (isOpen && !settings) load();
      }}
    >
      <summary className="cursor-pointer font-semibold">Email notifications</summary>
      {open && !settings && !loadError && <Loading label="Loading email settings…" />}
      {loadError ? (
        <Notice kind="error">
          Email settings could not be loaded: {errorMessage(loadError)}{' '}
          <button type="button" className="btn btn-secondary btn-sm" onClick={load}>
            Retry
          </button>
        </Notice>
      ) : null}
      {settings && (
        <EmailForm
          key={settings.version}
          settings={settings}
          busy={busy}
          onSave={(s) => void save(s)}
          onTest={() =>
            void run(async () => {
              await api.orchestrator.sendTestEmail();
              return null;
            }, 'Test email queued. It is sent within about a minute.')
          }
        />
      )}
      {error ? <Notice kind="error">{errorMessage(error)}</Notice> : null}
      {message && <Notice kind="success">{message}</Notice>}
      {settings && settings.configured && <ProjectOverrides settings={settings} onChange={setSettings} />}
      {settings && <DeliveryHistory />}
    </details>
  );
}

function EmailForm({
  settings,
  busy,
  onSave,
  onTest,
}: {
  settings: EmailSettings;
  busy: boolean;
  onSave: (s: EmailSettings) => void;
  onTest: () => void;
}) {
  const [draft, setDraft] = useState(settings);
  const configured = settings.configured;
  const toggleType = (type: string, on: boolean) =>
    setDraft((d) => ({
      ...d,
      types: on ? [...new Set([...d.types, type])] : d.types.filter((t) => t !== type),
    }));
  return (
    <form
      className="mt-3"
      aria-label="Email notification settings"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(draft);
      }}
    >
      <div data-testid="email-status">
        <Notice
          kind={
            settings.status === 'enabled' ? 'success' : settings.status === 'disabled' ? 'info' : 'warning'
          }
        >
          {STATUS_TEXT[settings.status]}
        </Notice>
      </div>
      {configured && (
        <p className="text-[0.88rem] text-muted">
          Emails go to your verified account email
          {settings.recipient_masked ? ` (${settings.recipient_masked})` : ''}, from {settings.sender}. At
          most {settings.limits.per_hour} per hour and {settings.limits.per_day} per day; repeats of the same
          notification within 6 hours are suppressed.
        </p>
      )}
      <label className="mb-3 flex items-center gap-1.5 text-[0.9rem]">
        <input
          type="checkbox"
          checked={draft.enabled}
          disabled={!configured}
          onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
        />
        Send email notifications
      </label>
      <div className="grid gap-x-4 sm:grid-cols-2">
        <div className="field">
          <label htmlFor="email-mode">Delivery</label>
          <select
            id="email-mode"
            value={draft.mode}
            onChange={(e) => setDraft({ ...draft, mode: e.target.value as EmailMode })}
          >
            {Object.entries(MODE_LABELS).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="email-min-severity">Minimum severity</label>
          <select
            id="email-min-severity"
            value={draft.min_severity}
            onChange={(e) => setDraft({ ...draft, min_severity: e.target.value as EmailSeverity })}
          >
            {Object.entries(NOTIFICATION_SEVERITIES).map(([v, l]) => (
              <option key={v} value={v}>
                {l} and above
              </option>
            ))}
          </select>
        </div>
      </div>
      <fieldset className="mb-3">
        <legend className="font-semibold">Email me about</legend>
        <div className="grid gap-x-4 gap-y-1 sm:grid-cols-2">
          {settings.available_types.map((t) => (
            <label key={t.type} className="flex items-center gap-1.5 text-[0.88rem]">
              <input
                type="checkbox"
                checked={draft.types.includes(t.type)}
                onChange={(e) => toggleType(t.type, e.target.checked)}
              />
              {t.label}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save email settings'}
        </button>
        {settings.status === 'enabled' && (
          <button type="button" className="btn btn-secondary" disabled={busy} onClick={onTest}>
            Send test email
          </button>
        )}
      </div>
    </form>
  );
}

function ProjectOverrides({
  settings,
  onChange,
}: {
  settings: EmailSettings;
  onChange: (s: EmailSettings) => void;
}) {
  const api = useApi();
  const { projects } = useOrchestratorOptions();
  const [projectId, setProjectId] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [minSeverity, setMinSeverity] = useState<'' | EmailSeverity>('');
  const [mode, setMode] = useState<'' | EmailMode>('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const name = (id: string) => projects.find((p) => p.project_id === id)?.name ?? id;
  const overrides = Object.entries(settings.projects ?? {});

  async function act(fn: () => Promise<EmailSettings>) {
    setBusy(true);
    setError(null);
    try {
      onChange(await fn());
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  function save() {
    if (!projectId) return;
    const input: Partial<EmailProjectOverride> = { enabled };
    if (minSeverity) input.min_severity = minSeverity;
    if (mode) input.mode = mode;
    void act(() => api.orchestrator.updateEmailProject(projectId, input));
  }

  return (
    <section className="mt-4" aria-labelledby="email-projects">
      <h3 id="email-projects" className="text-[0.95rem]">
        Per-project overrides
      </h3>
      {overrides.length === 0 ? (
        <p className="text-[0.88rem] text-muted">All projects use the account settings.</p>
      ) : (
        <ul className="m-0 mb-3 list-none p-0" aria-label="Project overrides">
          {overrides.map(([pid, o]) => (
            <li
              key={pid}
              className="flex flex-wrap items-center gap-2 py-1 text-[0.88rem]"
              data-testid="email-override"
            >
              <strong>{name(pid)}</strong>
              <span>
                {o.enabled ? 'Email on' : 'Email off'}
                {o.min_severity ? ` · ${labelize(o.min_severity)} and above` : ''}
                {o.mode ? ` · ${MODE_LABELS[o.mode]}` : ''}
              </span>
              <button
                type="button"
                className="btn btn-sm"
                disabled={busy}
                aria-label={`Reset override for ${name(pid)}`}
                onClick={() => void act(() => api.orchestrator.resetEmailProject(pid))}
              >
                Reset
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <select aria-label="Project" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
          <option value="">Choose a project…</option>
          {projects.map((p) => (
            <option key={p.project_id} value={p.project_id}>
              {p.name}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-1.5 text-[0.88rem]">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Email for this project
        </label>
        <select
          aria-label="Project minimum severity"
          value={minSeverity}
          onChange={(e) => setMinSeverity(e.target.value as '' | EmailSeverity)}
        >
          <option value="">Account severity</option>
          {Object.entries(NOTIFICATION_SEVERITIES).map(([v, l]) => (
            <option key={v} value={v}>
              {l} and above
            </option>
          ))}
        </select>
        <select
          aria-label="Project delivery"
          value={mode}
          onChange={(e) => setMode(e.target.value as '' | EmailMode)}
        >
          <option value="">Account delivery</option>
          {Object.entries(MODE_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        <button type="button" className="btn btn-secondary" disabled={busy || !projectId} onClick={save}>
          Save override
        </button>
      </div>
      {error ? <Notice kind="error">{errorMessage(error)}</Notice> : null}
    </section>
  );
}

function DeliveryHistory() {
  const api = useApi();
  const [items, setItems] = useState<EmailDelivery[] | null>(null);
  const [error, setError] = useState<unknown>(null);

  function load() {
    setError(null);
    api.orchestrator
      .listEmailDeliveries({ limit: 50 })
      .then((res) => setItems(res.data.items))
      .catch((err: unknown) => setError(err));
  }

  return (
    <section className="mt-4" aria-labelledby="email-history">
      <div className="flex flex-wrap items-center gap-2">
        <h3 id="email-history" className="m-0 text-[0.95rem]">
          Delivery history
        </h3>
        <button type="button" className="btn btn-secondary btn-sm" onClick={load}>
          {items ? 'Refresh' : 'Show history'}
        </button>
      </div>
      {error ? <Notice kind="error">{errorMessage(error)}</Notice> : null}
      {items &&
        (items.length === 0 ? (
          <p className="text-[0.88rem] text-muted">No emails yet.</p>
        ) : (
          <ul className="m-0 mt-2 flex list-none flex-col gap-1 p-0" aria-label="Email deliveries">
            {items.map((d) => (
              <li key={d.delivery_id} data-testid="email-delivery" className="text-[0.88rem] wrap-anywhere">
                <span
                  className={
                    d.status === 'sent'
                      ? 'badge badge-good'
                      : d.status === 'failed'
                        ? 'badge badge-bad'
                        : 'badge badge-neutral'
                  }
                >
                  {labelize(d.status)}
                </span>{' '}
                {formatDateTime(d.at)} · {labelize(d.kind)} · {d.subject ?? '—'}
                {d.count ? ` (${d.count} items)` : ''}
                {d.reason ? <span className="text-muted"> · {d.reason}</span> : null}
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}

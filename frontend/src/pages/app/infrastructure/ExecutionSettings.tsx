import { useId, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { ConfirmDialog, type ConfirmInput } from '../../../components/infrastructure/ConfirmDialog';
import { ExecutionStateBanner, InfraNav, YesNo } from '../../../components/infrastructure/InfraKit';
import { PageHeader } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type {
  ExecutionSettings as Settings,
  ProjectExecutionPolicy,
  ProviderId,
} from '../../../types/orchestrator';
import { formatDateTime } from '../../../utils/format';
import { ENABLE_EXECUTION_PHRASE, PROVIDERS, PROVIDER_LABELS } from '../../../utils/orchestratorLabels';
import { ActionError, TextAreaField, lines, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

type Pending =
  | { kind: 'enable'; field: 'remote_execution_enabled' | 'automatic_dispatch_enabled' }
  | { kind: 'stop' }
  | { kind: 'clear' }
  | null;

const FIELD_TEXT: Record<'remote_execution_enabled' | 'automatic_dispatch_enabled', string> = {
  remote_execution_enabled: 'remote execution',
  automatic_dispatch_enabled: 'automatic dispatch',
};

export default function ExecutionSettings() {
  useDocumentTitle('Execution settings');
  const api = useApi();
  const settings = useLoader((signal) => api.orchestrator.getSettings(signal), 'execution-settings');

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        title="Execution settings"
        description="Account-wide remote execution switches, the emergency stop and per-project execution policies."
        breadcrumb={<Link to="/infrastructure">Infrastructure</Link>}
      />
      <InfraNav />
      {settings.loading && <Loading label="Loading execution settings…" />}
      {settings.error && !settings.data && (
        <ErrorState title="Could not load execution settings" message={errorMessage(settings.error)} />
      )}
      {settings.data && (
        <AccountSettings settings={settings.data} onSaved={settings.setData} onReload={settings.reload} />
      )}
      <ProjectPolicySection />
    </div>
  );
}

function AccountSettings({
  settings,
  onSaved,
  onReload,
}: {
  settings: Settings;
  onSaved: (s: Settings) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [pending, setPending] = useState<Pending>(null);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState('');

  const update = async (patch: Partial<Settings> & { confirm?: string }, message: string) => {
    setError(null);
    setSaved('');
    try {
      const next = await api.orchestrator.updateSettings({ ...patch, expected_version: settings.version });
      onSaved(next);
      setSaved(message);
    } catch (err) {
      setError(err);
      throw err;
    }
  };

  const onToggle = (field: 'remote_execution_enabled' | 'automatic_dispatch_enabled') => {
    if (settings[field]) {
      void update({ [field]: false }, `Disabled ${FIELD_TEXT[field]}.`).catch(() => undefined);
    } else {
      setPending({ kind: 'enable', field });
    }
  };

  return (
    <>
      <ExecutionStateBanner
        remoteExecutionEnabled={settings.remote_execution_enabled}
        emergencyStop={settings.emergency_stop}
        emergencyStopReason={settings.emergency_stop_reason}
        settingsLink={false}
      />
      {saved && <Notice kind="success">{saved}</Notice>}
      <ActionError error={error} onReload={onReload} />

      {pending?.kind === 'enable' && (
        <ConfirmDialog
          title={`Enable ${FIELD_TEXT[pending.field]}?`}
          confirmLabel={`Enable ${FIELD_TEXT[pending.field]}`}
          phrase={ENABLE_EXECUTION_PHRASE}
          onCancel={() => setPending(null)}
          onConfirm={async ({ confirm }: ConfirmInput) => {
            await api.orchestrator
              .updateSettings({ [pending.field]: true, confirm, expected_version: settings.version })
              .then((next) => {
                setPending(null);
                onSaved(next);
              });
          }}
        >
          {pending.field === 'remote_execution_enabled' ? (
            <p>
              Approved development jobs will be allowed to run AI coding agents on your enrolled hosts. Each
              job still needs the project and the host to allow execution, and the host&apos;s local
              configuration must enable it too. Agents can modify code in the configured repositories.
            </p>
          ) : (
            <p>
              Approved jobs will be dispatched to eligible hosts automatically, without you choosing a host
              for each job. Jobs still need approval when approval is required.
            </p>
          )}
        </ConfirmDialog>
      )}

      <section className="card" aria-labelledby="account-exec-heading">
        <h2 id="account-exec-heading">Account execution</h2>
        <ul className="m-0 flex list-none flex-col gap-3 p-0">
          {(['remote_execution_enabled', 'automatic_dispatch_enabled'] as const).map((field) => (
            <li key={field} className="flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong className="capitalize">{FIELD_TEXT[field]}</strong>{' '}
                <YesNo value={settings[field]} yes="Enabled" no="Disabled" />
              </span>
              <button
                type="button"
                className={settings[field] ? 'btn btn-secondary btn-sm' : 'btn btn-primary btn-sm'}
                onClick={() => onToggle(field)}
              >
                {settings[field] ? `Disable ${FIELD_TEXT[field]}` : `Enable ${FIELD_TEXT[field]}…`}
              </button>
            </li>
          ))}
        </ul>
        {settings.updated_at && (
          <p className="mt-3 text-[0.8rem] text-muted">
            Last changed {formatDateTime(settings.updated_at)}
            {settings.updated_by ? ` by ${settings.updated_by}` : ''}.
          </p>
        )}
      </section>

      <EmergencyStopSection settings={settings} pending={pending} setPending={setPending} onSaved={onSaved} />

      <ThresholdsForm
        key={settings.version}
        settings={settings}
        onError={setError}
        onSubmit={(patch) => update(patch, 'Settings saved.')}
      />
    </>
  );
}

function EmergencyStopSection({
  settings,
  pending,
  setPending,
  onSaved,
}: {
  settings: Settings;
  pending: Pending;
  setPending: (p: Pending) => void;
  onSaved: (s: Settings) => void;
}) {
  const api = useApi();
  return (
    <section className="card" aria-labelledby="estop-heading">
      <h2 id="estop-heading">Emergency stop</h2>
      {settings.emergency_stop ? (
        <>
          <p>
            Emergency stop is <strong className="text-bad">active</strong>. Clearing it does not restart any
            job: held jobs return to the queue and interrupted jobs need to be retried or reconciled.
          </p>
          <button type="button" className="btn btn-secondary" onClick={() => setPending({ kind: 'clear' })}>
            Clear emergency stop…
          </button>
        </>
      ) : (
        <>
          <p>
            Immediately stops remote execution for the whole account: cancellation is requested for every
            running job, queued jobs are held and no host can claim new work.
          </p>
          <button type="button" className="btn btn-danger" onClick={() => setPending({ kind: 'stop' })}>
            Emergency stop
          </button>
        </>
      )}
      {pending?.kind === 'stop' && (
        <div className="mt-3">
          <ConfirmDialog
            title="Activate the emergency stop?"
            confirmLabel="Stop all execution"
            danger
            reasonLabel="Reason (recorded in the audit log)"
            onCancel={() => setPending(null)}
            onConfirm={async ({ reason }) => {
              const next = await api.orchestrator.emergencyStop({ reason });
              setPending(null);
              onSaved(next);
            }}
          >
            <p>
              Every running job is asked to cancel and every queued job is held. Work in progress may be left
              incomplete; its uncommitted changes stay on the host for you to review.
            </p>
          </ConfirmDialog>
        </div>
      )}
      {pending?.kind === 'clear' && (
        <div className="mt-3">
          <ConfirmDialog
            title="Clear the emergency stop?"
            confirmLabel="Clear emergency stop"
            phrase={ENABLE_EXECUTION_PHRASE}
            reasonLabel="Reason (recorded in the audit log)"
            onCancel={() => setPending(null)}
            onConfirm={async ({ reason, confirm }) => {
              const next = await api.orchestrator.clearEmergencyStop({ reason, confirm });
              setPending(null);
              onSaved(next);
            }}
          >
            <p>Hosts will be able to claim approved jobs again, subject to every other execution setting.</p>
          </ConfirmDialog>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- thresholds

function ThresholdsForm({
  settings,
  onSubmit,
  onError,
}: {
  settings: Settings;
  onSubmit: (patch: Partial<Settings>) => Promise<void>;
  onError: (err: unknown) => void;
}) {
  const [draft, setDraft] = useState(() => thresholdDraft(settings));
  const [busy, setBusy] = useState(false);
  const setNumber = (key: NumberKey, value: string) =>
    setDraft((d) => ({ ...d, numbers: { ...d.numbers, [key]: value } }));

  const onSave = async (e: FormEvent) => {
    e.preventDefault();
    const patch: Partial<Settings> = {
      require_approval: draft.require_approval,
      reapprove_on_prompt_change: draft.reapprove_on_prompt_change,
    };
    for (const [key, label] of NUMBER_FIELDS) {
      const n = Number(draft.numbers[key]);
      if (draft.numbers[key].trim() === '' || !Number.isInteger(n)) {
        onError(new Error(`${label} must be a whole number.`));
        return;
      }
      (patch as Record<string, number>)[key] = n;
    }
    setBusy(true);
    try {
      await onSubmit(patch);
    } catch {
      /* reported by the parent */
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card" aria-labelledby="thresholds-heading">
      <h2 id="thresholds-heading">Approval and thresholds</h2>
      <form onSubmit={(e) => void onSave(e)}>
        <div className="mb-3 flex flex-col gap-2">
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={draft.require_approval}
              onChange={(e) => setDraft((d) => ({ ...d, require_approval: e.target.checked }))}
            />
            Require approval before a job runs
          </label>
          <label className="inline-flex items-center gap-2">
            <input
              type="checkbox"
              checked={draft.reapprove_on_prompt_change}
              onChange={(e) => setDraft((d) => ({ ...d, reapprove_on_prompt_change: e.target.checked }))}
            />
            Require approval again when a prompt changes
          </label>
        </div>
        <div className="grid grid-cols-1 gap-x-4 sm:grid-cols-2 lg:grid-cols-3">
          {NUMBER_FIELDS.map(([key, label, min, max]) => (
            <NumberField
              key={key}
              label={label}
              min={min}
              max={max}
              value={draft.numbers[key]}
              onChange={(v) => setNumber(key, v)}
            />
          ))}
        </div>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save settings'}
        </button>
      </form>
    </section>
  );
}

type NumberKey =
  | 'heartbeat_interval_seconds'
  | 'delayed_after_seconds'
  | 'offline_after_seconds'
  | 'lease_seconds'
  | 'max_attempts'
  | 'cpu_warning_percent'
  | 'memory_warning_percent'
  | 'disk_warning_percent'
  | 'log_retention_days';

const NUMBER_FIELDS: Array<[NumberKey, string, number, number]> = [
  ['heartbeat_interval_seconds', 'Heartbeat interval (seconds)', 15, 600],
  ['delayed_after_seconds', 'Delayed after (seconds)', 30, 3600],
  ['offline_after_seconds', 'Offline after (seconds)', 60, 86400],
  ['lease_seconds', 'Job lease (seconds)', 60, 3600],
  ['max_attempts', 'Maximum attempts', 1, 10],
  ['cpu_warning_percent', 'CPU warning (%)', 1, 100],
  ['memory_warning_percent', 'Memory warning (%)', 1, 100],
  ['disk_warning_percent', 'Disk warning (%)', 1, 100],
  ['log_retention_days', 'Log retention (days)', 1, 365],
];

function thresholdDraft(s: Settings) {
  return {
    require_approval: s.require_approval,
    reapprove_on_prompt_change: s.reapprove_on_prompt_change,
    numbers: Object.fromEntries(NUMBER_FIELDS.map(([k]) => [k, String(s[k] ?? '')])) as Record<
      NumberKey,
      string
    >,
  };
}

function NumberField({
  label,
  value,
  onChange,
  min,
  max,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  min: number;
  max: number;
}) {
  const id = useId();
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        inputMode="numeric"
        min={min}
        max={max}
        step={1}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        required
      />
    </div>
  );
}

// ---------------------------------------------------------------- project policy

function ProjectPolicySection() {
  const api = useApi();
  const pickerId = useId();
  const { projectId, projects, setProjectId, loading, error } = useQaProject();
  const policy = useLoader(
    (signal) => (projectId ? api.orchestrator.getProjectPolicy(projectId, signal) : Promise.resolve(null)),
    `policy:${projectId}`,
  );

  return (
    <section className="card" aria-labelledby="policy-heading">
      <h2 id="policy-heading">Project execution policy</h2>
      {loading && <Loading label="Loading projects…" />}
      {error ? <ErrorState title="Could not load projects" message={errorMessage(error)} /> : null}
      {projects && projects.length === 0 && <p className="text-muted">No projects yet.</p>}
      {projects && projects.length > 0 && (
        <div className="field max-w-full sm:max-w-sm">
          <label htmlFor={pickerId}>Project</label>
          <select id={pickerId} value={projectId} onChange={(e) => setProjectId(e.target.value)}>
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
                {p.status === 'archived' ? ' (archived)' : ''}
              </option>
            ))}
          </select>
        </div>
      )}
      {projectId && policy.loading && <Loading label="Loading policy…" />}
      {policy.error && !policy.data && <ErrorState message={errorMessage(policy.error)} />}
      {policy.data && (
        <PolicyEditor
          key={projectId}
          policy={policy.data}
          onSaved={policy.setData}
          onReload={policy.reload}
        />
      )}
    </section>
  );
}

type PolicyPending = {
  field: 'execution_enabled' | 'automatic_dispatch_enabled' | 'kill_switch';
  value: boolean;
} | null;

const POLICY_TEXT: Record<'execution_enabled' | 'automatic_dispatch_enabled' | 'kill_switch', string> = {
  execution_enabled: 'execution for this project',
  automatic_dispatch_enabled: 'automatic dispatch for this project',
  kill_switch: 'the project kill switch',
};

function PolicyEditor({
  policy,
  onSaved,
  onReload,
}: {
  policy: ProjectExecutionPolicy;
  onSaved: (p: ProjectExecutionPolicy) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState('');
  const [pending, setPending] = useState<PolicyPending>(null);

  const send = (patch: Partial<ProjectExecutionPolicy> & { confirm?: string }) =>
    api.orchestrator.updateProjectPolicy(policy.project_id, { ...patch, expected_version: policy.version });

  /** Enabling, or clearing the kill switch, needs the confirmation phrase; the rest applies directly. */
  const needsConfirm = (field: NonNullable<PolicyPending>['field'], value: boolean) =>
    field === 'kill_switch' ? !value : value;

  const onToggle = async (field: NonNullable<PolicyPending>['field'], value: boolean) => {
    if (needsConfirm(field, value)) {
      setPending({ field, value });
      return;
    }
    setError(null);
    setSaved('');
    try {
      onSaved(await send({ [field]: value }));
    } catch (err) {
      setError(err);
    }
  };

  const toggles: Array<[NonNullable<PolicyPending>['field'], string]> = [
    ['execution_enabled', 'Execution'],
    ['automatic_dispatch_enabled', 'Automatic dispatch'],
    ['kill_switch', 'Kill switch'],
  ];

  return (
    <div className="mt-3" data-testid="policy-editor">
      {saved && <Notice kind="success">{saved}</Notice>}
      <ActionError error={error} onReload={onReload} />
      {policy.kill_switch && (
        <Notice kind="error">
          <strong>Kill switch active.</strong> No job for this project can be claimed; running jobs were asked
          to cancel.
        </Notice>
      )}
      <ul className="m-0 mb-4 flex list-none flex-col gap-3 p-0">
        {toggles.map(([field, label]) => {
          const on = policy[field];
          return (
            <li key={field} className="flex flex-wrap items-center justify-between gap-2">
              <span>
                <strong>{label}</strong>{' '}
                {field === 'kill_switch' ? (
                  <span className={`badge badge-${on ? 'bad' : 'neutral'}`}>{on ? 'Active' : 'Off'}</span>
                ) : (
                  <YesNo value={on} yes="Enabled" no="Disabled" />
                )}
              </span>
              <button
                type="button"
                className={
                  field === 'kill_switch' && !on
                    ? 'btn btn-danger btn-sm'
                    : on
                      ? 'btn btn-secondary btn-sm'
                      : 'btn btn-primary btn-sm'
                }
                onClick={() => void onToggle(field, !on)}
              >
                {field === 'kill_switch'
                  ? on
                    ? 'Clear kill switch…'
                    : 'Activate kill switch'
                  : on
                    ? `Disable ${label.toLowerCase()}`
                    : `Enable ${label.toLowerCase()}…`}
              </button>
            </li>
          );
        })}
      </ul>

      {pending && (
        <ConfirmDialog
          title={
            pending.field === 'kill_switch'
              ? 'Clear the project kill switch?'
              : `Enable ${POLICY_TEXT[pending.field]}?`
          }
          confirmLabel={pending.field === 'kill_switch' ? 'Clear kill switch' : 'Enable'}
          phrase={ENABLE_EXECUTION_PHRASE}
          onCancel={() => setPending(null)}
          onConfirm={async ({ confirm }) => {
            const next = await send({ [pending.field]: pending.value, confirm });
            setPending(null);
            onSaved(next);
          }}
        >
          <p>
            AI coding agents will be able to run approved jobs against this project&apos;s allowed
            repositories on enrolled hosts that also allow execution. Review the allowed repositories and
            providers below first.
          </p>
        </ConfirmDialog>
      )}

      <PolicyForm
        key={policy.version}
        policy={policy}
        onSubmit={async (patch) => {
          setError(null);
          setSaved('');
          try {
            onSaved(await send(patch));
            setSaved('Policy saved.');
          } catch (err) {
            setError(err);
          }
        }}
      />
    </div>
  );
}

function PolicyForm({
  policy,
  onSubmit,
}: {
  policy: ProjectExecutionPolicy;
  onSubmit: (patch: Partial<ProjectExecutionPolicy>) => Promise<void>;
}) {
  const [repos, setRepos] = useState(policy.allowed_repositories.join('\n'));
  const [providers, setProviders] = useState<ProviderId[]>(policy.allowed_providers);
  const [requireApproval, setRequireApproval] = useState(policy.require_approval);
  const [busy, setBusy] = useState(false);

  const onSave = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await onSubmit({
        allowed_repositories: lines(repos),
        allowed_providers: providers,
        require_approval: requireApproval,
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => void onSave(e)}>
      <TextAreaField
        label="Allowed repositories (owner/name, one per line)"
        hint="Jobs can only target repositories listed here."
        rows={4}
        value={repos}
        onChange={(e) => setRepos(e.target.value)}
      />
      <fieldset className="field">
        <legend>Allowed providers</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {PROVIDERS.map((p) => (
            <label key={p} className="inline-flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={providers.includes(p)}
                onChange={(e) =>
                  setProviders((prev) => (e.target.checked ? [...prev, p] : prev.filter((x) => x !== p)))
                }
              />
              {PROVIDER_LABELS[p]}
            </label>
          ))}
        </div>
      </fieldset>
      <label className="mb-3 inline-flex items-center gap-2">
        <input
          type="checkbox"
          checked={requireApproval}
          onChange={(e) => setRequireApproval(e.target.checked)}
        />
        Require approval for this project&apos;s jobs
      </label>
      <div>
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save policy'}
        </button>
      </div>
    </form>
  );
}

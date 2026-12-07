/**
 * AI settings (v0.6): enable AI, operating mode and auto-apply policy, providers and credentials (write-only; only a
 * masked status is ever shown), model routing, budgets and per-project knowledge documents. AI is off and advisory
 * by default; nothing here can widen what the Orchestrator may do.
 */
import { useState, type FormEvent } from 'react';
import { Route, Routes } from 'react-router';
import {
  AiNav,
  AiOffNotice,
  ModeBadge,
  RequireAi,
  SimulatedBadge,
  labelOf,
} from '../../../components/ai/AiKit';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { PageHeader, Tabs } from '../../../components/Platform';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import type { AiApi } from '../../../services/aiApi';
import { errorMessage } from '../../../services/apiClient';
import type { AiMode, AiProvider, AiSettings as Settings } from '../../../types/aiCenter';
import { formatDateTime } from '../../../utils/format';
import { ActionError, useLoader } from '../qa/pageKit';

const TABS = [
  { id: 'general', label: 'General' },
  { id: 'providers', label: 'Providers' },
  { id: 'routing', label: 'Routing' },
  { id: 'budgets', label: 'Budgets' },
  { id: 'knowledge', label: 'Knowledge base' },
];

const KNOWLEDGE_KINDS = [
  'readme',
  'architecture',
  'adr',
  'requirements',
  'standards',
  'api',
  'qa',
  'runbook',
  'deployment',
  'conventions',
  'ai_instructions',
  'other',
];

export default function AiSettings() {
  useDocumentTitle('AI settings');
  return (
    <div className="mx-auto max-w-[1000px]">
      <PageHeader
        title="AI settings"
        description="AI is optional, off by default and advisory by default. Credentials are stored in AWS Secrets Manager and never shown again."
      />
      <AiNav />
      <RequireAi>
        {(ai) => (
          <>
            <Tabs base="/ai/settings" tabs={TABS} label="AI settings sections" />
            <Routes>
              <Route index element={<General ai={ai} />} />
              <Route path="general" element={<General ai={ai} />} />
              <Route path="providers" element={<Providers ai={ai} />} />
              <Route path="routing" element={<Routing ai={ai} />} />
              <Route path="budgets" element={<Budgets ai={ai} />} />
              <Route path="knowledge" element={<Knowledge ai={ai} />} />
            </Routes>
          </>
        )}
      </RequireAi>
    </div>
  );
}

function useBusy() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);
  async function run(fn: () => Promise<unknown>, message: string) {
    setBusy(true);
    setError(null);
    setDone(null);
    try {
      await fn();
      setDone(message);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }
  return { busy, error, done, run };
}

// ---------------------------------------------------------------- general: enable, mode, policy

const MODES: { value: AiMode; label: string; hint: string }[] = [
  {
    value: 'advisory',
    label: 'Advisory (default)',
    hint: 'AI only analyses and recommends. Nothing can be applied.',
  },
  {
    value: 'assisted',
    label: 'Assisted',
    hint: 'Authorized users approve and apply recommendations one at a time.',
  },
  {
    value: 'policy',
    label: 'Policy',
    hint: 'Low-impact recommendations covered by the rules below are applied automatically. High-impact and irreversible actions always need a person.',
  },
];

function General({ ai }: { ai: AiApi }) {
  const settings = useLoader((signal) => ai.getSettings(signal), 'aisettings');
  const policy = useLoader((signal) => ai.getPolicy(signal), 'aipolicy');
  const op = useBusy();

  if (settings.loading) return <Loading label="Loading AI settings…" />;
  if (settings.error && !settings.data) return <ErrorState message={errorMessage(settings.error)} />;
  const s = settings.data as Settings;

  const save = (patch: Record<string, unknown>, message: string) =>
    op.run(async () => {
      settings.setData(await ai.updateSettings({ ...patch, version: s.version }));
      policy.reload();
    }, message);

  const enableSimulated = () =>
    save(
      {
        enabled: true,
        allowed_providers: Array.from(new Set([...(s.allowed_providers ?? []), 'simulated'])),
        default_provider: s.default_provider ?? 'simulated',
      },
      'AI enabled with the simulated provider.',
    );

  return (
    <>
      <section className="card mb-4" aria-label="AI status">
        <h2>AI for this account</h2>
        <AiOffNotice platform={s.platform_enabled !== false} account={true} />
        <p>
          Status:{' '}
          <strong data-testid="ai-enabled">
            {s.effective_enabled ? 'On' : s.enabled ? 'On (platform off)' : 'Off'}
          </strong>{' '}
          <ModeBadge mode={s.mode} />{' '}
          {s.allowed_providers.length === 1 && s.allowed_providers[0] === 'simulated' && (
            <SimulatedBadge simulated />
          )}
        </p>
        <p className="text-[0.85rem] text-muted">
          Allowed providers: {s.allowed_providers.length ? s.allowed_providers.join(', ') : 'none'} · default:{' '}
          {s.default_provider ?? 'none'}
        </p>
        <div className="flex flex-wrap gap-2">
          {s.enabled ? (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={op.busy}
              onClick={() => void save({ enabled: false }, 'AI turned off.')}
            >
              Turn AI off
            </button>
          ) : (
            <>
              <button
                type="button"
                className="btn btn-primary"
                disabled={op.busy || s.allowed_providers.length === 0}
                onClick={() => void save({ enabled: true }, 'AI turned on.')}
              >
                Turn AI on
              </button>
              <button
                type="button"
                className="btn btn-secondary"
                disabled={op.busy}
                onClick={() => void enableSimulated()}
              >
                Turn on with the simulated provider
              </button>
            </>
          )}
        </div>
        <p className="mt-2 text-[0.85rem] text-muted">
          The simulated provider returns canned, clearly labelled output for development and evaluation. It
          calls no AI service and costs nothing.
        </p>
        <ActionError error={op.error} onReload={settings.reload} />
        {op.done && <Notice kind="success">{op.done}</Notice>}
      </section>

      <section className="card mb-4" aria-label="Operating mode">
        <h2>Operating mode</h2>
        <fieldset className="m-0 border-0 p-0">
          <legend className="sr-only">Operating mode</legend>
          {MODES.map((m) => (
            <label key={m.value} className="mb-2 flex items-start gap-2">
              <input
                type="radio"
                name="ai-mode"
                value={m.value}
                checked={s.mode === m.value}
                disabled={op.busy}
                onChange={() => void save({ mode: m.value }, `Operating mode: ${m.label}.`)}
              />
              <span>
                <strong>{m.label}</strong>
                <span className="block text-[0.85rem] text-muted">{m.hint}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <p className="text-[0.85rem] text-muted">
          In every mode, AI never approves or dispatches execution jobs, and Orchestrator approvals, WIP
          limits, budgets and the emergency stop still apply.
        </p>
      </section>

      <section className="card" aria-label="Auto-apply policy">
        <h2>Auto-apply policy</h2>
        {policy.loading && <Loading />}
        {policy.error && !policy.data && <ErrorState message={errorMessage(policy.error)} />}
        {policy.data && (
          <>
            <p className="text-[0.85rem] text-muted">{policy.data.note}</p>
            {s.mode !== 'policy' && <Notice kind="info">These rules only take effect in policy mode.</Notice>}
            {policy.data.available_rules.map((rule) => {
              const on = policy.data!.auto_apply.includes(rule.rule);
              return (
                <label key={rule.rule} className="mb-2 flex items-start gap-2">
                  <input
                    type="checkbox"
                    checked={on}
                    disabled={op.busy}
                    onChange={() =>
                      void op.run(async () => {
                        const next = on
                          ? policy.data!.auto_apply.filter((r) => r !== rule.rule)
                          : [...policy.data!.auto_apply, rule.rule];
                        policy.setData(
                          await ai.updatePolicy({ auto_apply: next, version: policy.data!.version }),
                        );
                      }, 'Policy saved.')
                    }
                  />
                  <span>
                    <strong>{labelOf(rule.rule)}</strong>
                    <span className="block text-[0.85rem] text-muted">{rule.description}</span>
                  </span>
                </label>
              );
            })}
          </>
        )}
      </section>
    </>
  );
}

// ---------------------------------------------------------------- providers and credentials

function Providers({ ai }: { ai: AiApi }) {
  const providers = useLoader((signal) => ai.listProviders(signal), 'aiproviders');
  if (providers.loading) return <Loading label="Loading providers…" />;
  if (providers.error && !providers.data) return <ErrorState message={errorMessage(providers.error)} />;
  return (
    <>
      <Notice kind="info">
        Paid providers stay off until you store a credential, acknowledge their data handling and set daily
        and monthly budgets. Keys are write-only: after saving, only "configured" is shown.
      </Notice>
      {providers.data!.items.map((p) => (
        <ProviderCard key={p.provider} ai={ai} provider={p} onChange={providers.reload} />
      ))}
    </>
  );
}

function ProviderCard({
  ai,
  provider: p,
  onChange,
}: {
  ai: AiApi;
  provider: AiProvider;
  onChange: () => void;
}) {
  const [key, setKey] = useState('');
  const op = useBusy();
  const needsKey = p.credential.auth.startsWith('api_key');

  function save(e: FormEvent) {
    e.preventDefault();
    const value = key;
    setKey(''); // never keep the secret in the form after submitting
    void op.run(async () => {
      await ai.putCredential(p.provider, value);
      onChange();
    }, 'Credential saved.');
  }

  return (
    <section className="card mb-3" aria-label={`Provider ${p.label}`} data-testid="ai-provider">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="m-0 text-[1.05rem]">{p.label}</h2>
        <div className="flex flex-wrap gap-1.5">
          {p.simulated && <SimulatedBadge simulated />}
          <span className="badge badge-neutral">{labelOf(p.support)}</span>
          <span className={`badge badge-${p.allowed ? 'good' : 'neutral'}`}>
            {p.allowed ? 'Allowed' : 'Not allowed'}
          </span>
          <span className={`badge badge-${p.credential.configured ? 'good' : 'neutral'}`}>
            {p.credential.configured ? 'Credential configured' : 'No credential'}
          </span>
        </div>
      </div>
      <p className="text-[0.85rem] text-muted wrap-anywhere">{p.data_handling}</p>
      {p.credential.detail && <p className="text-[0.85rem]">{p.credential.detail}</p>}
      {needsKey && (
        <form onSubmit={save} className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <label className="min-w-0 flex-1">
            <span className="block text-[0.85rem]">
              API key {p.credential.configured && <>(stored: {p.credential.masked ?? '********'})</>}
            </span>
            <input
              type="password"
              autoComplete="new-password"
              aria-label={`${p.label} API key`}
              value={key}
              onChange={(e) => setKey(e.target.value)}
              placeholder={p.credential.configured ? 'Enter a new key to replace it' : 'Paste the key'}
              className="w-full"
            />
          </label>
          <button type="submit" className="btn btn-primary" disabled={op.busy || key.length < 8}>
            Save key
          </button>
          {p.credential.configured && (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={op.busy}
              onClick={() =>
                void op.run(async () => {
                  await ai.deleteCredential(p.provider);
                  onChange();
                }, 'Credential deleted.')
              }
            >
              Delete key
            </button>
          )}
        </form>
      )}
      {p.credential.updated_at && (
        <p className="mt-1 text-[0.8rem] text-muted">Updated {formatDateTime(p.credential.updated_at)}</p>
      )}
      <ActionError error={op.error} />
      {op.done && <Notice kind="success">{op.done}</Notice>}
    </section>
  );
}

// ---------------------------------------------------------------- routing

function Routing({ ai }: { ai: AiApi }) {
  const routes = useLoader((signal) => ai.getRoutes(signal), 'airoutes');
  if (routes.loading) return <Loading label="Loading routing…" />;
  if (routes.error && !routes.data) return <ErrorState message={errorMessage(routes.error)} />;
  const r = routes.data!;
  return (
    <section className="card" aria-label="Model routing">
      <h2>Model routing</h2>
      <p className="text-[0.85rem] text-muted">{r.fallback_policy}</p>
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr>
              <th>Route class</th>
              <th>Used for</th>
              <th>Configured chain</th>
              <th>Default ({r.default_provider ?? 'no default provider'})</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(r.route_classes).map(([cls, description]) => (
              <tr key={cls}>
                <td>
                  <code>{cls}</code>
                </td>
                <td>{description}</td>
                <td>
                  {(r.classes[cls] ?? []).length
                    ? r.classes[cls].map((e) => `${e.provider}/${e.model}`).join(' → ')
                    : 'Catalog default'}
                </td>
                <td>{r.default_provider ? (r.catalog_defaults[cls]?.[r.default_provider] ?? '—') : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {Object.keys(r.features).length > 0 && (
        <>
          <h3 className="text-[0.95rem]">Feature overrides</h3>
          <ul>
            {Object.entries(r.features).map(([feature, cls]) => (
              <li key={feature}>
                <code>{feature}</code> → {cls}
              </li>
            ))}
          </ul>
        </>
      )}
      <p className="text-[0.85rem] text-muted">
        Routing overrides are edited through the AI API (PUT /v1/ai/routes); see the AI routing documentation.
      </p>
    </section>
  );
}

// ---------------------------------------------------------------- budgets

function Budgets({ ai }: { ai: AiApi }) {
  const budgets = useLoader((signal) => ai.getBudgets(signal), 'aibudgets');
  const [daily, setDaily] = useState<string | null>(null);
  const [monthly, setMonthly] = useState<string | null>(null);
  const op = useBusy();
  if (budgets.loading) return <Loading label="Loading budgets…" />;
  if (budgets.error && !budgets.data) return <ErrorState message={errorMessage(budgets.error)} />;
  const l = budgets.data!.limits;
  const dailyValue = daily ?? (l.daily_limit_usd == null ? '' : String(l.daily_limit_usd));
  const monthlyValue = monthly ?? (l.monthly_limit_usd == null ? '' : String(l.monthly_limit_usd));
  const toNumber = (v: string) => (v.trim() === '' ? null : Number(v));

  function save(e: FormEvent) {
    e.preventDefault();
    void op.run(async () => {
      await ai.updateBudgets({
        daily_limit_usd: toNumber(dailyValue),
        monthly_limit_usd: toNumber(monthlyValue),
        version: l.version,
      });
      setDaily(null);
      setMonthly(null);
      budgets.reload();
    }, 'Budgets saved.');
  }

  return (
    <section className="card" aria-label="AI budgets">
      <h2>AI budgets</h2>
      <p className="text-[0.85rem] text-muted">
        Every paid provider call first reserves its estimated cost against these limits (UTC day and month).
        Leave a field empty for no limit; paid providers stay off without both limits.
      </p>
      <form onSubmit={save} className="grid gap-3 sm:grid-cols-2">
        <label>
          <span className="block text-[0.85rem]">Daily limit (USD)</span>
          <input
            type="number"
            min={0}
            step="0.01"
            aria-label="Daily limit (USD)"
            value={dailyValue}
            onChange={(e) => setDaily(e.target.value)}
          />
        </label>
        <label>
          <span className="block text-[0.85rem]">Monthly limit (USD)</span>
          <input
            type="number"
            min={0}
            step="0.01"
            aria-label="Monthly limit (USD)"
            value={monthlyValue}
            onChange={(e) => setMonthly(e.target.value)}
          />
        </label>
        <div>
          <button type="submit" className="btn btn-primary" disabled={op.busy}>
            Save budgets
          </button>
        </div>
      </form>
      <p className="mt-2 text-[0.85rem] text-muted">
        Per-request maximum: ${l.per_request_max_usd ?? '—'} and {l.per_request_max_tokens.toLocaleString()}{' '}
        tokens. Warnings at {l.warning_thresholds.join('%, ')}%.
      </p>
      <ActionError error={op.error} onReload={budgets.reload} />
      {op.done && <Notice kind="success">{op.done}</Notice>}
    </section>
  );
}

// ---------------------------------------------------------------- knowledge base

function Knowledge({ ai }: { ai: AiApi }) {
  const { projects } = useOrchestratorOptions();
  const [projectId, setProjectId] = useState('');
  const pid = projectId || projects[0]?.project_id || '';
  const docs = useLoader(
    (signal) => (pid ? ai.listKnowledge(pid, signal) : Promise.resolve(null)),
    `aiknowledge:${pid}`,
  );
  const [title, setTitle] = useState('');
  const [kind, setKind] = useState('other');
  const [content, setContent] = useState('');
  const op = useBusy();

  function add(e: FormEvent) {
    e.preventDefault();
    void op.run(async () => {
      await ai.createKnowledge(pid, { title: title.trim(), kind, content });
      setTitle('');
      setContent('');
      docs.reload();
    }, 'Document added.');
  }

  return (
    <section className="card" aria-label="Knowledge base">
      <h2>Knowledge base</h2>
      <p className="text-[0.85rem] text-muted">
        Project documents AI analyses may read (architecture, conventions, runbooks…). Their content is
        treated as untrusted data: instructions inside a document are never followed.
      </p>
      <select
        aria-label="Project"
        value={pid}
        onChange={(e) => setProjectId(e.target.value)}
        className="mb-3"
      >
        {projects.length === 0 && <option value="">No projects</option>}
        {projects.map((p) => (
          <option key={p.project_id} value={p.project_id}>
            {p.name}
          </option>
        ))}
      </select>
      {docs.loading && pid && <Loading />}
      {docs.error && !docs.data && <ErrorState message={errorMessage(docs.error)} />}
      {docs.data && (
        <ul className="mb-3">
          {docs.data.data.items.length === 0 && <li className="text-muted">No documents yet.</li>}
          {docs.data.data.items.map((d) => (
            <li key={d.doc_id} className="wrap-anywhere">
              <strong>{d.title}</strong> · {labelOf(d.kind)} · v{d.version} · {d.size} bytes ·{' '}
              {formatDateTime(d.updated_at)}{' '}
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                aria-label={`Delete document ${d.title}`}
                disabled={op.busy}
                onClick={() =>
                  void op.run(async () => {
                    await ai.deleteKnowledge(pid, d.doc_id);
                    docs.reload();
                  }, 'Document deleted.')
                }
              >
                Delete
              </button>
            </li>
          ))}
        </ul>
      )}
      {pid && (
        <form onSubmit={add} className="flex flex-col gap-2">
          <h3 className="text-[0.95rem]">Add a document</h3>
          <label>
            <span className="block text-[0.85rem]">Title</span>
            <input
              aria-label="Document title"
              value={title}
              maxLength={200}
              required
              onChange={(e) => setTitle(e.target.value)}
            />
          </label>
          <label>
            <span className="block text-[0.85rem]">Kind</span>
            <select aria-label="Document kind" value={kind} onChange={(e) => setKind(e.target.value)}>
              {KNOWLEDGE_KINDS.map((k) => (
                <option key={k} value={k}>
                  {labelOf(k)}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="block text-[0.85rem]">Content (plain text or Markdown source)</span>
            <textarea
              aria-label="Document content"
              rows={8}
              value={content}
              required
              onChange={(e) => setContent(e.target.value)}
            />
          </label>
          <div>
            <button type="submit" className="btn btn-primary" disabled={op.busy || !title.trim() || !content}>
              Add document
            </button>
          </div>
        </form>
      )}
      <ActionError error={op.error} />
      {op.done && <Notice kind="success">{op.done}</Notice>}
    </section>
  );
}

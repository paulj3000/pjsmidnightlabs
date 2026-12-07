import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { OrchestratorNav } from '../../../components/orchestrator/OrchestratorNav';
import { EXECUTION_STATE_LABELS } from '../../../components/orchestrator/constants';
import { RuleExecutionsTable } from '../../../components/orchestrator/RuleExecutionsTable';
import { RuleModeField } from '../../../components/orchestrator/RuleModeField';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { useRuleCatalogue, type RuleCatalogueView } from '../../../components/orchestrator/useRuleCatalogue';
import { FILTER_ROW, PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { RuleExecutionState } from '../../../types/orchestrator';
import { labelize } from '../../../utils/format';
import { ActionError, STACKED_TABLE, useLoader } from '../qa/pageKit';

export default function Rules() {
  useDocumentTitle('Rules');
  const api = useApi();
  const [creating, setCreating] = useState(false);
  const [f, setF] = useQueryParams(['project'] as const);
  const { projects } = useOrchestratorOptions();
  const catalogue = useRuleCatalogue();
  const triggerLabel = (t: string) => catalogue?.triggers[t]?.label ?? t;
  const actionLabel = (a: string) => catalogue?.actions[a]?.label ?? a;
  const rules = useLoader(
    (signal) => api.orchestrator.listRules({ project_id: f.project || undefined }, signal),
    `rules:${f.project}`,
  );
  const projectName = (id: string | null | undefined) =>
    id ? (projects.find((p) => p.project_id === id)?.name ?? id) : 'All projects';

  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        title="Workflow rules"
        description="When something happens (a trigger), do one action from a fixed catalogue. Rules never run code, never verify tasks and never trigger other rules."
        actions={
          <button type="button" className="btn btn-primary" onClick={() => setCreating((c) => !c)}>
            {creating ? 'Close' : 'New rule'}
          </button>
        }
      />
      <OrchestratorNav />
      {creating &&
        (catalogue ? (
          <RuleForm catalogue={catalogue} onCancel={() => setCreating(false)} />
        ) : (
          <Loading label="Loading the rule catalogue…" />
        ))}
      <section className="card" aria-label="Rules">
        <div className={FILTER_ROW} role="search">
          <select
            aria-label="Filter by project"
            value={f.project}
            onChange={(e) => setF({ project: e.target.value })}
          >
            <option value="">All rules</option>
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        {rules.loading && <Loading label="Loading rules…" />}
        {rules.error && !rules.data && <ErrorState message={errorMessage(rules.error)} />}
        {rules.data &&
          (rules.data.length === 0 ? (
            <EmptyState title="No rules yet" />
          ) : (
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Rule</th>
                    <th>When</th>
                    <th>Then</th>
                    <th>Mode</th>
                    <th>Scope</th>
                    <th>State</th>
                  </tr>
                </thead>
                <tbody>
                  {rules.data.map((r) => (
                    <tr key={r.rule_id} data-testid="rule-row">
                      <td>
                        <Link
                          to={`/orchestrator/rules/${encodeURIComponent(r.rule_id)}`}
                          className="font-semibold"
                        >
                          {r.name}
                        </Link>
                      </td>
                      <td>{triggerLabel(r.trigger)}</td>
                      <td>{actionLabel(r.action)}</td>
                      <td>{labelize(r.mode)}</td>
                      <td>{projectName(r.project_id)}</td>
                      <td>
                        <span className={r.enabled ? 'badge badge-good' : 'badge badge-neutral'}>
                          {r.enabled ? 'Enabled' : 'Disabled'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </section>
      <ExecutionHealth />
    </div>
  );
}

/** Failed and dead-lettered executions across all rules, with per-state counts and Retry. */
function ExecutionHealth() {
  const api = useApi();
  const [state, setState] = useState<'' | RuleExecutionState>('');
  const list = useLoader(
    (signal) => api.orchestrator.listAllRuleExecutions({ limit: 25, state: state || undefined }, signal),
    `rule-executions:${state}`,
  );
  const counts = list.data?.data.counts ?? {};
  const items = list.data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby="rule-execution-health">
      <h2 id="rule-execution-health">Rule executions</h2>
      <p className="text-[0.85rem] text-muted">
        Processing is at-least-once with idempotent actions: failed executions are retried with backoff, then
        dead-lettered with a notification. Retry a failed or dead-lettered execution once its cause is fixed.
      </p>
      <div className={FILTER_ROW} role="search">
        <select
          aria-label="Filter by execution state"
          value={state}
          onChange={(e) => setState(e.target.value as '' | RuleExecutionState)}
        >
          <option value="">All states</option>
          {Object.entries(EXECUTION_STATE_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
              {counts[v] ? ` (${counts[v]})` : ''}
            </option>
          ))}
        </select>
        {list.data && (
          <span className="text-[0.85rem] text-muted" data-testid="execution-counts">
            {Object.entries(EXECUTION_STATE_LABELS)
              .filter(([v]) => counts[v])
              .map(([v, l]) => `${l}: ${counts[v]}`)
              .join(' · ') || 'No executions yet'}
          </span>
        )}
      </div>
      {list.loading && <Loading label="Loading executions…" />}
      {list.error && !list.data && <ErrorState message={errorMessage(list.error)} />}
      {list.data &&
        (items.length === 0 ? (
          <p className="text-muted">No executions{state ? ' in this state' : ''}.</p>
        ) : (
          <RuleExecutionsTable items={items} showRule onRetried={() => list.reload()} />
        ))}
    </section>
  );
}

function defaultParameters(catalogue: RuleCatalogueView, action: string): Record<string, string> {
  const spec = catalogue.actions[action]?.parameters ?? {};
  return Object.fromEntries(Object.entries(spec).map(([k, p]) => [k, p.default ?? '']));
}

function RuleForm({ catalogue, onCancel }: { catalogue: RuleCatalogueView; onCancel: () => void }) {
  const { triggers: RULE_TRIGGERS, actions: RULE_ACTIONS } = catalogue;
  const api = useApi();
  const navigate = useNavigate();
  const { projects } = useOrchestratorOptions();
  const [name, setName] = useState('');
  const [projectId, setProjectId] = useState('');
  const [trigger, setTrigger] = useState('');
  const [action, setAction] = useState('');
  const [parameters, setParameters] = useState<Record<string, string>>({});
  const [conditions, setConditions] = useState<Record<string, string>>({});
  const [mode, setMode] = useState<'recommend' | 'automatic'>('recommend');
  const [enabled, setEnabled] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const actions = Object.entries(RULE_ACTIONS).filter(([, a]) => !trigger || a.triggers.includes(trigger));
  const paramSpec = RULE_ACTIONS[action]?.parameters ?? {};

  function chooseTrigger(value: string) {
    setTrigger(value);
    setConditions({});
    if (action && !RULE_ACTIONS[action]?.triggers.includes(value)) chooseAction('');
  }

  function chooseAction(value: string) {
    setAction(value);
    setParameters(defaultParameters(catalogue, value));
    if (!RULE_ACTIONS[value]?.automatic) setMode('recommend');
  }

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    const clean = (o: Record<string, string>) =>
      Object.fromEntries(
        Object.entries(o)
          .filter(([, v]) => v.trim() !== '')
          .map(([k, v]) => [k, v.trim()]),
      );
    try {
      const rule = await api.orchestrator.createRule({
        name: name.trim(),
        project_id: projectId || null,
        trigger,
        conditions: clean(conditions),
        action,
        parameters: clean(parameters),
        mode,
        enabled,
      });
      navigate(`/orchestrator/rules/${encodeURIComponent(rule.rule_id)}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <form className="card" aria-label="New rule" onSubmit={(e) => void save(e)}>
      <h2>New rule</h2>
      <div className="grid gap-x-4 sm:grid-cols-2">
        <div className="field">
          <label htmlFor="rule-name">Name</label>
          <input
            id="rule-name"
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="rule-project">Scope</label>
          <select id="rule-project" value={projectId} onChange={(e) => setProjectId(e.target.value)}>
            <option value="">All projects (account-wide)</option>
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="rule-trigger">When (trigger)</label>
          <select id="rule-trigger" required value={trigger} onChange={(e) => chooseTrigger(e.target.value)}>
            <option value="">Choose a trigger…</option>
            {Object.entries(RULE_TRIGGERS).map(([v, t]) => (
              <option key={v} value={v}>
                {t.label}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="rule-action">Then (action)</label>
          <select id="rule-action" required value={action} onChange={(e) => chooseAction(e.target.value)}>
            <option value="">Choose an action…</option>
            {actions.map(([v, a]) => (
              <option key={v} value={v}>
                {a.label}
              </option>
            ))}
          </select>
        </div>
      </div>

      {trigger && (RULE_TRIGGERS[trigger]?.conditions.length ?? 0) > 0 && (
        <fieldset className="mb-3">
          <legend className="font-semibold">Only when (optional, exact match)</legend>
          <div className="grid gap-x-4 sm:grid-cols-2">
            {RULE_TRIGGERS[trigger].conditions.map((c) => (
              <div className="field" key={c}>
                <label htmlFor={`rule-cond-${c}`}>{labelize(c)}</label>
                <input
                  id={`rule-cond-${c}`}
                  maxLength={255}
                  value={conditions[c] ?? ''}
                  onChange={(e) => setConditions((prev) => ({ ...prev, [c]: e.target.value }))}
                />
              </div>
            ))}
          </div>
        </fieldset>
      )}

      {Object.keys(paramSpec).length > 0 && (
        <fieldset className="mb-3">
          <legend className="font-semibold">Parameters</legend>
          <div className="grid gap-x-4 sm:grid-cols-2">
            {Object.entries(paramSpec).map(([key, p]) => (
              <div className="field" key={key}>
                <label htmlFor={`rule-param-${key}`}>
                  {labelize(key)}
                  {p.required ? '' : ' (optional)'}
                </label>
                {p.type === 'choice' ? (
                  <select
                    id={`rule-param-${key}`}
                    required={p.required}
                    value={parameters[key] ?? ''}
                    onChange={(e) => setParameters((prev) => ({ ...prev, [key]: e.target.value }))}
                  >
                    <option value="">{p.required ? 'Choose…' : 'Default'}</option>
                    {(p.values ?? []).map((v) => (
                      <option key={v} value={v}>
                        {labelize(v)}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    id={`rule-param-${key}`}
                    maxLength={p.max}
                    value={parameters[key] ?? ''}
                    onChange={(e) => setParameters((prev) => ({ ...prev, [key]: e.target.value }))}
                  />
                )}
              </div>
            ))}
          </div>
        </fieldset>
      )}

      {catalogue.source === 'fallback' && (
        <p className="text-muted" role="status">
          The rule catalogue could not be loaded; showing the built-in list. The server still validates every
          rule.
        </p>
      )}
      <RuleModeField
        action={action}
        mode={mode}
        onChange={setMode}
        automaticAllowed={!!RULE_ACTIONS[action]?.automatic}
      />
      <label className="mb-3 flex items-center gap-2">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        Enabled
      </label>
      <ActionError error={error} />
      <div className="flex gap-2">
        <button
          type="submit"
          className="btn btn-primary"
          disabled={busy || !name.trim() || !trigger || !action}
        >
          {busy ? 'Saving…' : 'Create rule'}
        </button>
        <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  );
}

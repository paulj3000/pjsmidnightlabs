import { useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { OrchestratorNav } from '../../../components/orchestrator/OrchestratorNav';
import { RuleModeField } from '../../../components/orchestrator/RuleModeField';
import { plainJson } from '../../../components/orchestrator/constants';
import { useRuleCatalogue } from '../../../components/orchestrator/useRuleCatalogue';
import { Pager } from '../../../components/Pager';
import { PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type { WorkflowRule } from '../../../types/orchestrator';
import { formatDateTime, labelize } from '../../../utils/format';
import { ActionError, STACKED_TABLE, useLoader } from '../qa/pageKit';

export default function RuleDetail() {
  const { ruleId = '' } = useParams();
  const api = useApi();
  const state = useLoader((signal) => api.orchestrator.getRule(ruleId, signal), `rule:${ruleId}`);
  useDocumentTitle(state.data?.name ?? 'Rule');
  if (state.loading) return <Loading label="Loading rule…" />;
  if (!state.data) {
    if (state.error instanceof ApiError && state.error.status === 404) {
      return (
        <EmptyState title="Rule not found">
          <Link to="/orchestrator/rules">Back to rules</Link>
        </EmptyState>
      );
    }
    return <ErrorState message={errorMessage(state.error)} />;
  }
  const r = state.data;
  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/orchestrator">Orchestrator</Link> / <Link to="/orchestrator/rules">Rules</Link> /{' '}
            <span>{r.name}</span>
          </>
        }
        title={
          <span className="flex flex-wrap items-center gap-3">
            {r.name}{' '}
            <span className={r.enabled ? 'badge badge-good' : 'badge badge-neutral'}>
              {r.enabled ? 'Enabled' : 'Disabled'}
            </span>
          </span>
        }
        description={r.description ?? undefined}
      />
      <OrchestratorNav />
      <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-2">
        <RuleSettings key={r.version} rule={r} onSaved={state.setData} onReload={state.reload} />
        <DryRun rule={r} />
      </div>
      <Executions rule={r} />
    </div>
  );
}

function RuleSettings({
  rule: r,
  onSaved,
  onReload,
}: {
  rule: WorkflowRule;
  onSaved: (r: WorkflowRule) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const catalogue = useRuleCatalogue();
  const [mode, setMode] = useState(r.mode);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function update(patch: Partial<WorkflowRule>) {
    setBusy(true);
    setError(null);
    try {
      onSaved(await api.orchestrator.updateRule(r.rule_id, { ...patch, expected_version: r.version }));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  const params = Object.entries(r.parameters ?? {});
  const conditions = Object.entries(r.conditions ?? {});
  return (
    <section className="card" aria-labelledby="rule-settings">
      <h2 id="rule-settings">Rule</h2>
      <dl className="grid grid-cols-[minmax(110px,auto)_1fr] gap-x-4 gap-y-1.5 text-[0.9rem]">
        <dt className="text-muted">When</dt>
        <dd className="m-0">{catalogue?.triggers[r.trigger]?.label ?? r.trigger}</dd>
        {conditions.length > 0 && (
          <>
            <dt className="text-muted">Only when</dt>
            <dd className="m-0 wrap-anywhere">
              {conditions.map(([k, v]) => `${labelize(k)} = ${v}`).join(', ')}
            </dd>
          </>
        )}
        <dt className="text-muted">Then</dt>
        <dd className="m-0">{catalogue?.actions[r.action]?.label ?? r.action}</dd>
        <dt className="text-muted">Parameters</dt>
        <dd className="m-0 wrap-anywhere">
          {params.length === 0 ? '—' : params.map(([k, v]) => `${labelize(k)}: ${String(v)}`).join(', ')}
        </dd>
        <dt className="text-muted">Scope</dt>
        <dd className="m-0">{r.project_id ? r.project_id : 'All projects'}</dd>
        <dt className="text-muted">Created</dt>
        <dd className="m-0">{formatDateTime(r.created_at)}</dd>
      </dl>
      <div className="mt-4">
        <RuleModeField
          action={r.action}
          mode={mode}
          onChange={setMode}
          disabled={busy || !catalogue}
          automaticAllowed={!!catalogue?.actions[r.action]?.automatic}
        />
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="btn btn-secondary"
            disabled={busy || mode === r.mode}
            onClick={() => void update({ mode })}
          >
            Save mode
          </button>
          <button
            type="button"
            className={r.enabled ? 'btn btn-secondary' : 'btn btn-primary'}
            disabled={busy}
            onClick={() => void update({ enabled: !r.enabled })}
          >
            {r.enabled ? 'Disable rule' : 'Enable rule'}
          </button>
        </div>
      </div>
      <ActionError error={error} onReload={onReload} />
    </section>
  );
}

const SAMPLE_EVENT = (r: WorkflowRule) =>
  plainJson({
    type: r.trigger,
    event_id: 'sample-event',
    project_id: r.project_id ?? undefined,
    details: {},
  });

function DryRun({ rule: r }: { rule: WorkflowRule }) {
  const api = useApi();
  const [text, setText] = useState(() => SAMPLE_EVENT(r));
  const [parseError, setParseError] = useState<string | null>(null);
  const [result, setResult] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function run(e: FormEvent) {
    e.preventDefault();
    setParseError(null);
    setError(null);
    setResult(null);
    let event: unknown;
    try {
      event = JSON.parse(text);
    } catch {
      setParseError('The sample event is not valid JSON.');
      return;
    }
    if (!event || typeof event !== 'object' || Array.isArray(event)) {
      setParseError('The sample event must be a JSON object.');
      return;
    }
    setBusy(true);
    try {
      const res = await api.orchestrator.dryRunRule(r.rule_id, { event: event as Record<string, unknown> });
      setResult(res.would);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" aria-labelledby="rule-dry-run" onSubmit={(e) => void run(e)}>
      <h2 id="rule-dry-run">Dry run</h2>
      <p className="text-[0.85rem] text-muted">
        Shows what this rule would do for a sample event. Nothing is changed and no notification is sent.
      </p>
      <div className="field">
        <label htmlFor="dry-run-event">Sample event (JSON)</label>
        <textarea
          id="dry-run-event"
          rows={10}
          className="font-mono"
          spellCheck={false}
          value={text}
          onChange={(e) => setText(e.target.value)}
        />
      </div>
      {parseError && <Notice kind="error">{parseError}</Notice>}
      <ActionError error={error} />
      <button type="submit" className="btn btn-secondary" disabled={busy}>
        {busy ? 'Running…' : 'Run dry run'}
      </button>
      {result && (
        <div className="mt-3" data-testid="dry-run-result">
          <h3 className="text-[0.95rem]">Result</h3>
          {result.length === 0 ? (
            <p className="text-muted">The rule would do nothing for this event.</p>
          ) : (
            <ul className="m-0 pl-5">
              {result.map((w, i) => (
                <li key={i} className="wrap-anywhere">
                  {w}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </form>
  );
}

function Executions({ rule: r }: { rule: WorkflowRule }) {
  const api = useApi();
  const pager = useCursorPager(r.rule_id);
  const state = useLoader(
    (signal) => api.orchestrator.listRuleExecutions(r.rule_id, { limit: 25, cursor: pager.cursor }, signal),
    `rule-exec:${r.rule_id}:${pager.cursor ?? ''}`,
  );
  const items = state.data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby="rule-executions">
      <h2 id="rule-executions">Executions</h2>
      {state.loading && <Loading label="Loading executions…" />}
      {state.error && !state.data && <ErrorState message={errorMessage(state.error)} />}
      {state.data &&
        (items.length === 0 ? (
          <p className="text-muted">This rule has not run yet.</p>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>When</th>
                    <th>Event</th>
                    <th>Outcome</th>
                    <th>Details</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((x) => (
                    <tr key={x.execution_id} data-testid="rule-execution">
                      <td>{formatDateTime(x.at)}</td>
                      <td className="wrap-anywhere">{x.event_type ?? x.event_id}</td>
                      <td>{labelize(x.outcome)}</td>
                      <td className="wrap-anywhere">{x.details ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager
              page={pager.page}
              hasNext={!!state.data.pagination?.next_cursor}
              onPrev={pager.prev}
              onNext={() => pager.next(state.data?.pagination?.next_cursor)}
            />
          </>
        ))}
    </section>
  );
}

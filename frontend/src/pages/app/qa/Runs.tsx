import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { Field } from '../../../components/Form';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW, ShortSha } from '../../../components/Platform';
import { RunStatusBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ResultCountsBar } from '../../../components/qa/ResultCounts';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { QaEnvironment } from '../../../types/qa';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { ENVIRONMENT_LABELS, RUN_STATUS_LABELS } from '../../../utils/qaLabels';
import { optionsFrom, SelectField, STACKED_TABLE, TextAreaField, isSha, useLoader } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

const PAGE_SIZE = 25;

export default function Runs() {
  useDocumentTitle('Test runs');
  const [params] = useSearchParams();
  const [creating, setCreating] = useState(params.get('new') === '1');
  return (
    <QaPage
      title="Test runs"
      description="Manual executions of a test plan against a specific commit and environment."
      actions={
        <button type="button" className="btn btn-primary" onClick={() => setCreating((c) => !c)}>
          {creating ? 'Close' : 'New run'}
        </button>
      }
    >
      {creating && (
        <CreateRun initialPlanId={params.get('plan_id') ?? ''} onCancel={() => setCreating(false)} />
      )}
      <RunList />
    </QaPage>
  );
}

function usePlans(projectId: string) {
  const api = useApi();
  return useLoader(
    async (signal) => (await api.qa.listPlans(projectId, { limit: 100, sort: 'name' }, signal)).data.items,
    `plans|${projectId}`,
  );
}

function RunList() {
  const api = useApi();
  const { projectId } = useQaProject();
  const [f, setF] = useQueryParams(['plan_id', 'status', 'environment', 'commit_sha'] as const);
  const plans = usePlans(projectId);
  const filterKey = JSON.stringify([projectId, f]);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.qa.listRuns(
        projectId,
        {
          plan_id: f.plan_id || undefined,
          status: f.status || undefined,
          environment: f.environment || undefined,
          commit_sha: f.commit_sha.trim() || undefined,
          limit: PAGE_SIZE,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  const filtered = !!(f.plan_id || f.status || f.environment || f.commit_sha);

  return (
    <section className="card" aria-label="Runs">
      <div className={FILTER_ROW} role="search">
        <select
          aria-label="Filter by plan"
          value={f.plan_id}
          onChange={(e) => setF({ plan_id: e.target.value })}
        >
          <option value="">Any plan</option>
          {(plans.data ?? []).map((p) => (
            <option key={p.plan_id} value={p.plan_id}>
              {p.name}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by status"
          value={f.status}
          onChange={(e) => setF({ status: e.target.value })}
        >
          <option value="">Any status</option>
          {Object.entries(RUN_STATUS_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by environment"
          value={f.environment}
          onChange={(e) => setF({ environment: e.target.value })}
        >
          <option value="">Any environment</option>
          {Object.entries(ENVIRONMENT_LABELS).map(([v, l]) => (
            <option key={v} value={v}>
              {l}
            </option>
          ))}
        </select>
        <input
          type="search"
          aria-label="Filter by commit SHA"
          placeholder="Commit SHA…"
          value={f.commit_sha}
          onChange={(e) => setF({ commit_sha: e.target.value })}
        />
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>

      {loading && <Loading label="Loading runs…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title={filtered ? 'No runs match these filters' : 'No runs yet'}>
            {!filtered && 'Start a run from a test plan to record manual results for a commit.'}
          </EmptyState>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Run</th>
                    <th>Status</th>
                    <th>Commit</th>
                    <th>Environment</th>
                    <th>Results</th>
                    <th>Started</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((r) => (
                    <tr key={r.run_id} data-testid="run-row">
                      <td>
                        <Link
                          to={qaLink(`/qa/runs/${r.run_id}`, projectId)}
                          className="font-semibold wrap-anywhere"
                        >
                          {r.name || r.plan_name}
                        </Link>
                        {r.name && (
                          <div className="text-[0.82rem] text-muted wrap-anywhere">{r.plan_name}</div>
                        )}
                      </td>
                      <td>
                        <RunStatusBadge status={r.status} />
                      </td>
                      <td>
                        <ShortSha sha={r.commit_sha} />
                        {r.branch && (
                          <div className="text-[0.82rem] text-muted wrap-anywhere">{r.branch}</div>
                        )}
                      </td>
                      <td>{ENVIRONMENT_LABELS[r.environment] ?? r.environment}</td>
                      <td className="min-w-[220px]">
                        <ResultCountsBar counts={r.counts} label={`Results of ${r.name || r.plan_name}`} />
                      </td>
                      <td title={formatDateTime(r.started_at)}>{relativeTime(r.started_at)}</td>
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

function CreateRun({ initialPlanId, onCancel }: { initialPlanId: string; onCancel: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const { projectId } = useQaProject();
  const plans = usePlans(projectId);
  const [planId, setPlanId] = useState(initialPlanId);
  const [environment, setEnvironment] = useState<QaEnvironment | ''>('');
  const [repository, setRepository] = useState('');
  const [branch, setBranch] = useState('');
  const [commit, setCommit] = useState('');
  const [buildId, setBuildId] = useState('');
  const [tester, setTester] = useState('');
  const [name, setName] = useState('');
  const [notes, setNotes] = useState('');
  const [subset, setSubset] = useState(false);
  const [selected, setSelected] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const plan = useLoader(
    async (signal) => (planId ? api.qa.getPlan(projectId, planId, signal) : null),
    `plan|${projectId}|${planId}`,
  );
  const planDetail = plan.data ?? null;
  const [prefilledFor, setPrefilledFor] = useState('');
  if (planDetail && prefilledFor !== planDetail.plan_id) {
    // Prefill from the plan once per selected plan (state derived during render, not in an effect).
    setPrefilledFor(planDetail.plan_id);
    setSelected(planDetail.cases.map((c) => c.case_id));
    if (planDetail.environment && !environment) setEnvironment(planDetail.environment);
    if (planDetail.repository && !repository) setRepository(planDetail.repository);
    if (planDetail.target_branch && !branch) setBranch(planDetail.target_branch);
  }

  const commitInvalid = commit.trim() !== '' && !isSha(commit);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!planId || !environment || commitInvalid) return;
    setBusy(true);
    setError(null);
    const opt = (v: string) => (v.trim() ? v.trim() : undefined);
    try {
      const run = await api.qa.createRun(projectId, {
        plan_id: planId,
        environment,
        name: opt(name),
        repository: opt(repository),
        branch: opt(branch),
        commit_sha: opt(commit)?.toLowerCase(),
        build_id: opt(buildId),
        tester: opt(tester),
        notes: opt(notes),
        ...(subset ? { case_ids: selected } : {}),
      });
      navigate(qaLink(`/qa/runs/${run.run_id}`, projectId));
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="new-run-heading">
      <h2 id="new-run-heading">New run</h2>
      <Notice kind="info">
        Results apply only to the recorded commit. Record the exact commit SHA you are testing so the results
        can be used for release readiness.
      </Notice>
      {error && <Notice kind="error">{error}</Notice>}
      <form onSubmit={submit} className="grid max-w-[820px] gap-x-4 sm:grid-cols-2">
        <SelectField
          label="Test plan"
          value={planId}
          required
          onChange={(e) => {
            setPlanId(e.target.value);
            setSubset(false);
          }}
          options={[
            { value: '', label: plans.loading ? 'Loading plans…' : 'Select a plan' },
            ...(plans.data ?? [])
              .filter((p) => p.status !== 'archived' || p.plan_id === planId)
              .map((p) => ({ value: p.plan_id, label: p.name })),
          ]}
        />
        <SelectField
          label="Environment"
          value={environment}
          required
          onChange={(e) => setEnvironment(e.target.value as QaEnvironment | '')}
          options={optionsFrom(ENVIRONMENT_LABELS, 'Select an environment')}
        />
        <Field
          label="Run name (optional)"
          value={name}
          maxLength={200}
          onChange={(e) => setName(e.target.value)}
        />
        <Field
          label="Repository"
          placeholder="owner/name"
          value={repository}
          maxLength={200}
          onChange={(e) => setRepository(e.target.value)}
        />
        <Field label="Branch" value={branch} maxLength={255} onChange={(e) => setBranch(e.target.value)} />
        <Field
          label="Commit SHA"
          value={commit}
          maxLength={40}
          onChange={(e) => setCommit(e.target.value)}
          aria-invalid={commitInvalid || undefined}
          hint={commitInvalid ? 'Enter 7–40 hexadecimal characters.' : 'Results apply only to this commit.'}
        />
        <Field
          label="Build ID"
          value={buildId}
          maxLength={200}
          onChange={(e) => setBuildId(e.target.value)}
        />
        <Field label="Tester" value={tester} maxLength={200} onChange={(e) => setTester(e.target.value)} />
        <div className="sm:col-span-2">
          <TextAreaField
            label="Notes"
            value={notes}
            maxLength={4000}
            onChange={(e) => setNotes(e.target.value)}
          />
        </div>
        {planDetail && (
          <fieldset className="mb-4 sm:col-span-2">
            <legend className="font-semibold">Cases</legend>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={subset} onChange={(e) => setSubset(e.target.checked)} />
              Run only a subset of the plan's {planDetail.cases.length} cases
            </label>
            {subset && (
              <ul className="m-0 mt-2 flex max-h-64 list-none flex-col gap-1 overflow-y-auto p-0">
                {planDetail.cases.map((c) => (
                  <li key={c.case_id}>
                    <label className="flex items-start gap-2">
                      <input
                        type="checkbox"
                        checked={selected.includes(c.case_id)}
                        onChange={(e) =>
                          setSelected((s) =>
                            e.target.checked ? [...s, c.case_id] : s.filter((id) => id !== c.case_id),
                          )
                        }
                      />
                      <span className="wrap-anywhere">{c.case.title}</span>
                    </label>
                  </li>
                ))}
              </ul>
            )}
          </fieldset>
        )}
        <div className="flex gap-2 sm:col-span-2">
          <button
            type="submit"
            className="btn btn-primary"
            disabled={busy || !planId || !environment || commitInvalid || (subset && selected.length === 0)}
          >
            Start run
          </button>
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

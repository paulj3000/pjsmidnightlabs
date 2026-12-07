import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { Dash, ShortSha } from '../../../components/Platform';
import {
  PlanStatusBadge,
  PriorityBadge,
  ResultBadge,
  RunStatusBadge,
  TestTypeLabel,
} from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ResultCountsBar } from '../../../components/qa/ResultCounts';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh, type AutoRefreshState } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError } from '../../../services/apiClient';
import type { TestCase, TestPlanDetail as PlanDetail } from '../../../types/qa';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { ENVIRONMENT_LABELS, formatPassRate, qaErrorMessage } from '../../../utils/qaLabels';
import { PlanForm } from './PlanForm';
import { qaLink, useQaProject } from './useQaProject';

export default function TestPlanDetail() {
  const [title, setTitle] = useState('Test plan');
  useDocumentTitle(title);
  const { projectId } = useQaProject();
  return (
    <QaPage
      title={title}
      breadcrumb={
        <>
          <Link to={qaLink('/qa/plans', projectId)}>Test Plans</Link> / <span>{title}</span>
        </>
      }
    >
      <PlanBody onTitle={setTitle} />
    </QaPage>
  );
}

function PlanBody({ onTitle }: { onTitle: (t: string) => void }) {
  const api = useApi();
  const { planId = '' } = useParams();
  const { projectId } = useQaProject();
  const state = useAutoRefresh(
    (signal) => api.qa.getPlan(projectId, planId, signal),
    `plan:${projectId}:${planId}`,
  );
  const name = state.data?.name;
  useEffect(() => {
    if (name) onTitle(name);
  }, [name, onTitle]);

  if (state.loading) return <Loading label="Loading test plan…" />;
  if (!state.data) {
    if (state.error instanceof ApiError && state.error.status === 404) {
      return (
        <EmptyState title="Test plan not found">
          <Link to={qaLink('/qa/plans', projectId)}>Back to test plans</Link>
        </EmptyState>
      );
    }
    return <ErrorState title="Could not load the test plan" message={qaErrorMessage(state.error)} />;
  }
  return <PlanView plan={state.data} projectId={projectId} refresh={state.refresh} refreshState={state} />;
}

function PlanView({
  plan,
  projectId,
  refresh,
  refreshState,
}: {
  plan: PlanDetail;
  projectId: string;
  refresh: () => void;
  refreshState: AutoRefreshState<PlanDetail>;
}) {
  const api = useApi();
  const navigate = useNavigate();
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const archived = plan.status === 'archived';
  const startRun = `/qa/runs?project=${encodeURIComponent(projectId)}&new=1&plan_id=${encodeURIComponent(plan.plan_id)}`;

  async function duplicate() {
    setNotice(null);
    try {
      const copy = await api.qa.duplicatePlan(projectId, plan.plan_id);
      navigate(qaLink(`/qa/plans/${encodeURIComponent(copy.plan_id)}`, projectId));
    } catch (err) {
      setNotice({ kind: 'error', text: qaErrorMessage(err) });
    }
  }

  async function archive() {
    if (!window.confirm(`Archive the plan "${plan.name}"? Its runs and results are kept.`)) return;
    setNotice(null);
    try {
      await api.qa.archivePlan(projectId, plan.plan_id);
      setNotice({ kind: 'success', text: 'Plan archived.' });
      refresh();
    } catch (err) {
      setNotice({ kind: 'error', text: qaErrorMessage(err) });
    }
  }

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {!archived && plan.case_count > 0 && (
            <Link to={startRun} className="btn btn-primary">
              Start a test run
            </Link>
          )}
          {!archived && (
            <button type="button" className="btn btn-secondary" onClick={() => setEditing((v) => !v)}>
              {editing ? 'Close editor' : 'Edit plan'}
            </button>
          )}
          <button type="button" className="btn btn-secondary" onClick={() => void duplicate()}>
            Duplicate
          </button>
          {!archived && (
            <button type="button" className="btn btn-secondary" onClick={() => void archive()}>
              Archive
            </button>
          )}
        </div>
        <RefreshBar {...refreshState} onRefresh={refresh} />
      </div>
      {notice && <Notice kind={notice.kind}>{notice.text}</Notice>}
      {archived && (
        <Notice kind="info">
          This plan is archived {formatDateTime(plan.archived_at)}. It is read-only.
        </Notice>
      )}

      {editing ? (
        <section className="card" aria-labelledby="edit-plan-heading">
          <h2 id="edit-plan-heading">Edit plan</h2>
          <PlanForm
            key={plan.version}
            plan={plan}
            submitLabel="Save plan"
            onCancel={() => setEditing(false)}
            onSubmit={async (input) => {
              await api.qa.updatePlan(projectId, plan.plan_id, input);
              setEditing(false);
              setNotice({ kind: 'success', text: 'Plan saved.' });
              refresh();
            }}
          />
        </section>
      ) : (
        <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-[3fr_2fr]">
          <section className="card min-w-0" aria-labelledby="plan-details-heading">
            <h2 id="plan-details-heading">Details</h2>
            <dl className="kv">
              <dt>Status</dt>
              <dd>
                <PlanStatusBadge status={plan.status} />
              </dd>
              <dt>Priority</dt>
              <dd>
                <PriorityBadge priority={plan.priority} />
              </dd>
              <dt>Description</dt>
              <dd className="whitespace-pre-wrap">{plan.description || <Dash />}</dd>
              <dt>Subsystem</dt>
              <dd>{plan.subsystem || <Dash />}</dd>
              <dt>Feature</dt>
              <dd>{plan.feature || <Dash />}</dd>
              <dt>Owner</dt>
              <dd>{plan.owner || <Dash />}</dd>
              <dt>Assigned testers</dt>
              <dd>
                {plan.assigned_testers.length ? (
                  plan.assigned_testers.map((t, i) => (
                    <span key={t}>
                      {i > 0 && ', '}
                      {t.startsWith('agt_') ? <Link to={`/agents/${encodeURIComponent(t)}`}>{t}</Link> : t}
                    </span>
                  ))
                ) : (
                  <Dash />
                )}
              </dd>
              <dt>Target release</dt>
              <dd>{plan.target_release || <Dash />}</dd>
              <dt>Repository</dt>
              <dd>{plan.repository || <Dash />}</dd>
              <dt>Target branch</dt>
              <dd>{plan.target_branch ? <code>{plan.target_branch}</code> : <Dash />}</dd>
              <dt>Environment</dt>
              <dd>{plan.environment ? ENVIRONMENT_LABELS[plan.environment] : <Dash />}</dd>
              <dt>Prerequisites</dt>
              <dd className="whitespace-pre-wrap">{plan.prerequisites || <Dash />}</dd>
              <dt>Acceptance criteria</dt>
              <dd className="whitespace-pre-wrap">{plan.acceptance_criteria || <Dash />}</dd>
              {plan.source_plan_id && (
                <>
                  <dt>Duplicated from</dt>
                  <dd>
                    <Link to={qaLink(`/qa/plans/${encodeURIComponent(plan.source_plan_id)}`, projectId)}>
                      Source plan
                    </Link>
                  </dd>
                </>
              )}
              {Object.entries(plan.metadata ?? {}).map(([k, v]) => (
                <MetaRow key={k} k={k} v={v} />
              ))}
              <dt>Updated</dt>
              <dd>{formatDateTime(plan.updated_at)}</dd>
              <dt>Version</dt>
              <dd>{plan.version}</dd>
            </dl>
          </section>
          <section className="card min-w-0" aria-labelledby="plan-progress-heading">
            <h2 id="plan-progress-heading">Progress</h2>
            <p className="text-[0.85rem] text-muted">
              Latest finalized result of each case across {plan.progress.run_count} run(s).
            </p>
            <ResultCountsBar counts={plan.progress} label="Plan progress" />
          </section>
        </div>
      )}

      <PlanCases plan={plan} projectId={projectId} onSaved={refresh} readOnly={archived} />
      <PlanRuns planId={plan.plan_id} projectId={projectId} />
    </>
  );
}

function MetaRow({ k, v }: { k: string; v: string }) {
  return (
    <>
      <dt>{k}</dt>
      <dd>{v}</dd>
    </>
  );
}

interface EditableCase {
  case_id: string;
  title: string;
  current_version: number;
  pinned: string;
}

function PlanCases({
  plan,
  projectId,
  onSaved,
  readOnly,
}: {
  plan: PlanDetail;
  projectId: string;
  onSaved: () => void;
  readOnly: boolean;
}) {
  const api = useApi();
  const [draft, setDraft] = useState<EditableCase[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [search, setSearch] = useState('');
  const [results, setResults] = useState<TestCase[] | null>(null);
  const cases = [...plan.cases].sort((a, b) => a.position - b.position);

  function startEditing() {
    setError(null);
    setDraft(
      cases.map((c) => ({
        case_id: c.case_id,
        title: c.case.title,
        current_version: c.case.current_version,
        pinned: c.pinned_version ? String(c.pinned_version) : '',
      })),
    );
  }

  function move(index: number, delta: number) {
    setDraft((d) => {
      if (!d) return d;
      const next = [...d];
      const target = index + delta;
      if (target < 0 || target >= next.length) return d;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
  }

  async function find() {
    setError(null);
    try {
      const res = await api.qa.listCases(projectId, { q: search.trim() || undefined, limit: 25 });
      setResults(res.data.items);
    } catch (err) {
      setError(qaErrorMessage(err));
    }
  }

  async function save() {
    if (!draft) return;
    setError(null);
    const pinned: Record<string, number> = {};
    for (const c of draft) {
      if (!c.pinned.trim()) continue;
      const v = Number(c.pinned);
      if (!Number.isInteger(v) || v < 1 || v > c.current_version) {
        setError(`Pinned version of "${c.title}" must be between 1 and ${c.current_version}.`);
        return;
      }
      pinned[c.case_id] = v;
    }
    setSaving(true);
    try {
      await api.qa.setPlanCases(projectId, plan.plan_id, {
        case_ids: draft.map((c) => c.case_id),
        pinned_versions: pinned,
        expected_version: plan.version,
      });
      setDraft(null);
      setResults(null);
      onSaved();
    } catch (err) {
      setError(qaErrorMessage(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="card" aria-labelledby="plan-cases-heading">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 id="plan-cases-heading" className="m-0">
          Test cases ({plan.cases.length})
        </h2>
        {!readOnly && !draft && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={startEditing}>
            Manage cases
          </button>
        )}
      </div>
      {error && <Notice kind="error">{error}</Notice>}
      {draft ? (
        <>
          {draft.length === 0 ? (
            <p className="text-muted">No cases in this plan. Add some below.</p>
          ) : (
            <ol className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Cases in plan order">
              {draft.map((c, i) => (
                <li
                  key={c.case_id}
                  className="flex flex-col gap-2 rounded-control border border-line bg-elev px-3 py-2 sm:flex-row sm:items-center"
                >
                  <span className="min-w-0 flex-1 wrap-anywhere">
                    <span className="text-muted">{i + 1}. </span>
                    {c.title}
                  </span>
                  <label className="flex items-center gap-1.5 text-[0.8rem] text-muted">
                    Pin version
                    <input
                      type="number"
                      min={1}
                      max={c.current_version}
                      className="w-20"
                      placeholder={`current (${c.current_version})`}
                      aria-label={`Pinned version for ${c.title}`}
                      value={c.pinned}
                      onChange={(e) =>
                        setDraft(
                          (d) =>
                            d &&
                            d.map((x) => (x.case_id === c.case_id ? { ...x, pinned: e.target.value } : x)),
                        )
                      }
                    />
                  </label>
                  <span className="flex gap-1">
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      aria-label={`Move ${c.title} up`}
                      disabled={i === 0}
                      onClick={() => move(i, -1)}
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      aria-label={`Move ${c.title} down`}
                      disabled={i === draft.length - 1}
                      onClick={() => move(i, 1)}
                    >
                      ↓
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      aria-label={`Remove ${c.title}`}
                      onClick={() => setDraft((d) => d && d.filter((x) => x.case_id !== c.case_id))}
                    >
                      Remove
                    </button>
                  </span>
                </li>
              ))}
            </ol>
          )}
          <div className="mt-4">
            <h3>Add cases</h3>
            <form
              className="flex flex-col gap-2 sm:flex-row"
              role="search"
              onSubmit={(e) => {
                e.preventDefault();
                void find();
              }}
            >
              <input
                type="search"
                aria-label="Search test cases to add"
                placeholder="Search test cases…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                className="min-w-0 flex-1"
              />
              <button type="submit" className="btn btn-secondary">
                Search
              </button>
            </form>
            {results && (
              <ul className="mt-2 flex list-none flex-col gap-1.5 p-0" aria-label="Search results">
                {results.length === 0 && <li className="text-muted">No matching cases.</li>}
                {results.map((r) => {
                  const added = draft.some((d) => d.case_id === r.case_id);
                  return (
                    <li key={r.case_id} className="flex flex-wrap items-center justify-between gap-2">
                      <span className="wrap-anywhere">
                        {r.title} <TestTypeLabel type={r.test_type} />
                      </span>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={added}
                        aria-label={`Add ${r.title}`}
                        onClick={() =>
                          setDraft((d) =>
                            d
                              ? [
                                  ...d,
                                  {
                                    case_id: r.case_id,
                                    title: r.title,
                                    current_version: r.current_version,
                                    pinned: '',
                                  },
                                ]
                              : d,
                          )
                        }
                      >
                        {added ? 'Added' : 'Add'}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <button type="button" className="btn btn-primary" disabled={saving} onClick={() => void save()}>
              Save cases
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setDraft(null)}>
              Cancel
            </button>
          </div>
        </>
      ) : cases.length === 0 ? (
        <EmptyState title="No cases in this plan">
          {readOnly ? 'This plan is archived.' : 'Use “Manage cases” to add test cases.'}
        </EmptyState>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Plan cases">
          {cases.map((c, i) => (
            <li
              key={c.case_id}
              className="flex flex-col gap-1 rounded-control border border-line bg-elev px-3 py-2 sm:flex-row sm:items-center sm:justify-between"
            >
              <span className="min-w-0 wrap-anywhere">
                <span className="text-muted">{i + 1}. </span>
                <Link to={qaLink(`/qa/cases/${encodeURIComponent(c.case_id)}`, projectId)}>
                  {c.case.title}
                </Link>{' '}
                <TestTypeLabel type={c.case.test_type} />{' '}
                <span className="text-[0.8rem] text-muted">
                  {c.pinned_version ? `pinned to v${c.pinned_version}` : `current v${c.case.current_version}`}
                </span>
              </span>
              <span className="flex flex-wrap items-center gap-1.5">
                <PriorityBadge priority={c.case.priority} />
                <ResultBadge result={c.latest_result} />
              </span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function PlanRuns({ planId, projectId }: { planId: string; projectId: string }) {
  const api = useApi();
  const state = useAutoRefresh(
    (signal) => api.qa.listRuns(projectId, { plan_id: planId, limit: 20 }, signal),
    `plan-runs:${projectId}:${planId}`,
  );
  const runs = state.data?.data.items ?? [];
  return (
    <section className="card" aria-labelledby="plan-runs-heading">
      <h2 id="plan-runs-heading">Test runs</h2>
      {state.loading ? (
        <Loading label="Loading runs…" />
      ) : !state.data ? (
        <p className="text-muted">Runs could not be loaded: {qaErrorMessage(state.error)}</p>
      ) : runs.length === 0 ? (
        <p className="text-muted">No runs of this plan yet.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {runs.map((r) => (
            <li key={r.run_id} className="rounded-control border border-line bg-elev px-3 py-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <Link
                  to={qaLink(`/qa/runs/${encodeURIComponent(r.run_id)}`, projectId)}
                  className="font-semibold wrap-anywhere"
                >
                  {r.name || `Run ${relativeTime(r.started_at)}`}
                </Link>
                <RunStatusBadge status={r.status} />
              </div>
              <div className="text-[0.8rem] text-muted">
                {ENVIRONMENT_LABELS[r.environment] ?? r.environment} · <ShortSha sha={r.commit_sha} /> ·{' '}
                {r.counts.passed} passed, {r.counts.failed} failed, {r.counts.blocked} blocked,{' '}
                {r.counts.not_run} not run · pass rate {formatPassRate(r.counts.pass_rate)} · started{' '}
                {formatDateTime(r.started_at)}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

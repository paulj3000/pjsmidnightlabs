/**
 * Manual execution of one case of a run: step by step, with results, actual results, notes and
 * evidence. Progress is saved (and resumable) until the execution is finalized; after that the result
 * can only change through an explicit, reasoned correction.
 */
import { useId, useState, type FormEvent, type KeyboardEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { ShortSha } from '../../../components/Platform';
import { EvidencePanel } from '../../../components/qa/EvidencePanel';
import { PriorityBadge, ResultBadge, TestTypeLabel } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type {
  DefectSeverity,
  ExecutionSaveInput,
  TestExecution,
  TestResult,
  TestRunDetail,
} from '../../../types/qa';
import { formatDateTime } from '../../../utils/format';
import { ENVIRONMENT_LABELS, RESULT_LABELS, SEVERITY_LABELS } from '../../../utils/qaLabels';
import { ActionError, SelectField, TextAreaField, TextBlock, optionsFrom, useLoader } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

/** Order of the result choices (radio group). */
const RESULT_CHOICES: TestResult[] = ['passed', 'failed', 'blocked', 'skipped', 'not_applicable', 'not_run'];

interface StepDraft {
  index: number;
  result: TestResult;
  actual_result: string;
  notes: string;
  evidence_ids: string[];
}

/**
 * Overall result suggested from the step results. Conservative: anything failed/blocked/not run wins,
 * and "passed" is only suggested when every applicable step passed.
 */
function deriveResult(steps: Array<{ result: TestResult }>): TestResult {
  const results = steps.map((s) => s.result);
  if (results.length === 0) return 'not_run';
  if (results.includes('failed')) return 'failed';
  if (results.includes('blocked')) return 'blocked';
  if (results.includes('not_run')) return 'not_run';
  if (results.includes('skipped')) return 'skipped';
  if (results.every((r) => r === 'not_applicable')) return 'not_applicable';
  return 'passed';
}

export default function ExecuteRun() {
  const { runId = '', caseId = '' } = useParams();
  const { projectId } = useQaProject();
  useDocumentTitle('Execute test case');
  return (
    <QaPage
      title="Execute test case"
      breadcrumb={<Link to={qaLink(`/qa/runs/${runId}`, projectId)}>← Back to run</Link>}
    >
      <ExecuteBody runId={runId} caseId={caseId} />
    </QaPage>
  );
}

function ExecuteBody({ runId, caseId }: { runId: string; caseId: string }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const execution = useLoader(
    (signal) => api.qa.getExecution(projectId, runId, caseId, signal),
    `${projectId}|${runId}|${caseId}`,
  );
  const run = useLoader((signal) => api.qa.getRun(projectId, runId, signal), `${projectId}|${runId}`);
  // Lives here so it survives the executor remounting with the newly saved version.
  const [savedNotice, setSavedNotice] = useState<{ caseId: string; text: string } | null>(null);

  if (execution.loading) return <Loading label="Loading execution…" />;
  if (execution.error && !execution.data) {
    const notFound = execution.error instanceof ApiError && execution.error.status === 404;
    return (
      <ErrorState
        title={notFound ? 'Execution not found' : 'Could not load the execution'}
        message={errorMessage(execution.error)}
      />
    );
  }
  const ex = execution.data;
  if (!ex) return null;
  const reload = () => {
    execution.reload();
    run.reload();
  };
  return (
    <div className="flex flex-col gap-4 pb-4">
      <CaseNav run={run.data} caseId={caseId} projectId={projectId} />
      {ex.finalized || (run.data && run.data.status !== 'in_progress') ? (
        <FinalizedView
          key={`${ex.case_id}:${ex.version}`}
          execution={ex}
          run={run.data}
          projectId={projectId}
          onUpdated={(next) => {
            execution.setData(next);
            run.reload();
          }}
          onReload={reload}
        />
      ) : (
        <Executor
          key={`${ex.case_id}:${ex.version}`}
          execution={ex}
          run={run.data}
          projectId={projectId}
          saved={savedNotice?.caseId === caseId ? savedNotice.text : null}
          setSaved={(text) => setSavedNotice(text ? { caseId, text } : null)}
          onUpdated={(next) => {
            execution.setData(next);
            run.reload();
          }}
          onReload={reload}
        />
      )}
    </div>
  );
}

function CaseNav({ run, caseId, projectId }: { run?: TestRunDetail; caseId: string; projectId: string }) {
  if (!run) return null;
  const ordered = [...run.executions].sort((a, b) => a.position - b.position);
  const i = ordered.findIndex((e) => e.case_id === caseId);
  const prev = i > 0 ? ordered[i - 1] : undefined;
  const next = i >= 0 && i < ordered.length - 1 ? ordered[i + 1] : undefined;
  const link = (id: string) => qaLink(`/qa/runs/${run.run_id}/execute/${id}`, projectId);
  return (
    <nav aria-label="Cases in this run" className="flex flex-wrap items-center justify-between gap-2">
      {prev ? (
        <Link
          className="btn btn-secondary btn-sm"
          to={link(prev.case_id)}
          aria-label={`Previous case: ${prev.title}`}
        >
          ← Previous case
        </Link>
      ) : (
        <span />
      )}
      <span className="text-[0.85rem] text-muted">
        Case {i + 1} of {ordered.length} · {run.name || run.plan_name}
      </span>
      {next ? (
        <Link
          className="btn btn-secondary btn-sm"
          to={link(next.case_id)}
          aria-label={`Next case: ${next.title}`}
        >
          Next case →
        </Link>
      ) : (
        <span />
      )}
    </nav>
  );
}

function CaseHeader({ execution, run }: { execution: TestExecution; run?: TestRunDetail }) {
  const snap = execution.case_snapshot;
  return (
    <section className="card" aria-labelledby="case-heading">
      <h2 id="case-heading" className="mb-1 wrap-anywhere">
        {snap.title}
      </h2>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-[0.85rem]">
        <span className="badge badge-info" data-testid="case-version">
          Executing version {snap.version}
        </span>
        <TestTypeLabel type={snap.test_type} />
        <PriorityBadge priority={snap.priority} />
        {snap.feature && <span className="text-muted wrap-anywhere">{snap.feature}</span>}
      </div>
      {run && (
        <p className="text-[0.85rem] text-muted">
          {ENVIRONMENT_LABELS[run.environment] ?? run.environment}
          {run.branch && <> · {run.branch}</>} ·{' '}
          {run.commit_sha ? (
            <>
              commit <ShortSha sha={run.commit_sha} /> — results apply only to this commit.
            </>
          ) : (
            'no commit recorded'
          )}
        </p>
      )}
      {snap.description && (
        <div className="mb-3">
          <h3 className="mb-1 text-[0.95rem]">Description</h3>
          <TextBlock>{snap.description}</TextBlock>
        </div>
      )}
      <div className="mb-3">
        <h3 className="mb-1 text-[0.95rem]">Preconditions</h3>
        <TextBlock>{snap.preconditions}</TextBlock>
      </div>
      {snap.expected_result && (
        <div>
          <h3 className="mb-1 text-[0.95rem]">Overall expected result</h3>
          <TextBlock>{snap.expected_result}</TextBlock>
        </div>
      )}
    </section>
  );
}

function initialSteps(ex: TestExecution): StepDraft[] {
  return ex.case_snapshot.steps.map((s) => {
    const saved = ex.steps.find((r) => r.index === s.index);
    return {
      index: s.index,
      result: saved?.result ?? 'not_run',
      actual_result: saved?.actual_result ?? '',
      notes: saved?.notes ?? '',
      evidence_ids: saved?.evidence_ids ?? [],
    };
  });
}

function Executor({
  execution,
  run,
  projectId,
  onUpdated,
  onReload,
  saved,
  setSaved,
}: {
  execution: TestExecution;
  run?: TestRunDetail;
  projectId: string;
  onUpdated: (ex: TestExecution) => void;
  onReload: () => void;
  saved: string | null;
  setSaved: (text: string | null) => void;
}) {
  const api = useApi();
  const [steps, setSteps] = useState<StepDraft[]>(() => initialSteps(execution));
  const [notes, setNotes] = useState(execution.notes ?? '');
  const [evidenceIds, setEvidenceIds] = useState<string[]>(execution.evidence_ids ?? []);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [finalizing, setFinalizing] = useState(false);
  const derived = deriveResult(steps);
  const [overall, setOverall] = useState<TestResult | ''>('');
  const overallId = useId();

  function update(index: number, patch: Partial<StepDraft>) {
    setDirty(true);
    setSaved(null);
    setSteps((all) => all.map((s) => (s.index === index ? { ...s, ...patch } : s)));
  }

  function payload(extra: Partial<ExecutionSaveInput> = {}): ExecutionSaveInput {
    return {
      steps: steps.map((s) => ({
        index: s.index,
        result: s.result,
        actual_result: s.actual_result,
        notes: s.notes,
        evidence_ids: s.evidence_ids,
      })),
      notes,
      evidence_ids: evidenceIds,
      expected_version: execution.version,
      ...extra,
    };
  }

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const next = await api.qa.saveExecution(projectId, execution.run_id, execution.case_id, payload());
      setDirty(false);
      setSaved(`Progress saved at ${new Date().toLocaleTimeString()}. You can resume later.`);
      onUpdated(next);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  async function finalize(e: FormEvent) {
    e.preventDefault();
    const result = overall || derived;
    setBusy(true);
    setError(null);
    try {
      const next = await api.qa.finalizeExecution(
        projectId,
        execution.run_id,
        execution.case_id,
        payload({ result }),
      );
      onUpdated(next);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  function onKeyDown(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (!busy) void save();
    }
  }

  const total = steps.length;
  const recorded = steps.filter((s) => s.result !== 'not_run').length;

  return (
    <div className="flex flex-col gap-4" onKeyDown={onKeyDown}>
      <CaseHeader execution={execution} run={run} />
      <p className="m-0 text-[0.85rem] text-muted" aria-live="polite">
        {recorded} of {total} steps have a result. Save progress at any time (Ctrl+S) and resume later;
        nothing counts until you finalize.
      </p>
      <ol className="m-0 flex list-none flex-col gap-4 p-0" aria-label="Steps">
        {execution.case_snapshot.steps.map((step) => {
          const draft = steps.find((s) => s.index === step.index)!;
          return (
            <StepCard
              key={step.index}
              total={total}
              instruction={step.instruction}
              expected={step.expected_result}
              draft={draft}
              onChange={(patch) => update(step.index, patch)}
              projectId={projectId}
              runId={execution.run_id}
              caseId={execution.case_id}
            />
          );
        })}
      </ol>
      {total === 0 && (
        <Notice kind="info">This case version has no steps. Record the overall result below.</Notice>
      )}

      <section className="card" aria-labelledby="overall-heading">
        <h3 id="overall-heading">Execution notes</h3>
        <TextAreaField
          label="Notes for this execution"
          value={notes}
          maxLength={4000}
          onChange={(e) => {
            setNotes(e.target.value);
            setDirty(true);
          }}
        />
        <EvidenceToggle
          label="Case evidence"
          count={evidenceIds.length}
          projectId={projectId}
          scope={{ run_id: execution.run_id, case_id: execution.case_id }}
          onUploaded={(id) => {
            setEvidenceIds((ids) => [...ids, id]);
            setDirty(true);
          }}
        />
      </section>

      {finalizing && (
        <section className="card" aria-labelledby={`${overallId}-h`}>
          <h3 id={`${overallId}-h`}>Finalize execution</h3>
          <form onSubmit={finalize}>
            <fieldset className="mb-3">
              <legend className="font-semibold">Overall result</legend>
              <p className="m-0 mb-2 text-[0.85rem] text-muted">
                Suggested from the steps: <ResultBadge result={derived} />. Skipped, blocked and not run are
                never counted as passed.
              </p>
              <div className="flex flex-wrap gap-x-4 gap-y-2">
                {RESULT_CHOICES.map((r) => (
                  <label key={r} className="flex items-center gap-1.5">
                    <input
                      type="radio"
                      name={`${overallId}-overall`}
                      value={r}
                      checked={(overall || derived) === r}
                      onChange={() => setOverall(r)}
                    />
                    {RESULT_LABELS[r]}
                  </label>
                ))}
              </div>
            </fieldset>
            <p className="text-[0.85rem] text-muted">
              After finalizing, the result can only be changed with a correction that records a reason.
            </p>
            <div className="flex gap-2">
              <button type="submit" className="btn btn-primary" disabled={busy}>
                Finalize as {RESULT_LABELS[overall || derived]}
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => setFinalizing(false)}>
                Cancel
              </button>
            </div>
          </form>
        </section>
      )}

      <div
        className="sticky bottom-0 z-10 -mx-1 flex flex-col gap-2 rounded-card border border-line bg-card p-3 shadow-card sm:flex-row sm:items-center"
        role="region"
        aria-label="Execution actions"
      >
        <div className="min-w-0 flex-1 text-[0.85rem]" aria-live="polite">
          <ActionError error={error} onReload={onReload} />
          {saved && !error && <span className="text-good">{saved}</span>}
          {!saved && !error && dirty && <span className="text-warn">Unsaved changes</span>}
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            className="btn btn-secondary flex-1"
            onClick={() => void save()}
            disabled={busy}
          >
            {busy ? 'Saving…' : 'Save progress'}
          </button>
          <button
            type="button"
            className="btn btn-primary flex-1"
            onClick={() => setFinalizing(true)}
            disabled={busy || finalizing}
          >
            Finalize…
          </button>
        </div>
      </div>
    </div>
  );
}

function StepCard({
  total,
  instruction,
  expected,
  draft,
  onChange,
  projectId,
  runId,
  caseId,
}: {
  total: number;
  instruction: string;
  expected?: string;
  draft: StepDraft;
  onChange: (patch: Partial<StepDraft>) => void;
  projectId: string;
  runId: string;
  caseId: string;
}) {
  const id = useId();
  const n = draft.index;
  return (
    <li className="card mb-0!" aria-labelledby={`${id}-h`} data-testid="step-card">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h3 id={`${id}-h`} className="m-0 text-[1rem]">
          Step {n} of {total}
        </h3>
        <ResultBadge result={draft.result} />
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <div>
          <h4 className="mb-1 text-[0.85rem] text-muted">Instruction</h4>
          <TextBlock>{instruction}</TextBlock>
        </div>
        <div>
          <h4 className="mb-1 text-[0.85rem] text-muted">Expected result</h4>
          <TextBlock>{expected}</TextBlock>
        </div>
      </div>
      <fieldset className="my-3">
        <legend className="font-semibold">Result for step {n}</legend>
        <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:gap-x-4">
          {RESULT_CHOICES.map((r) => (
            <label key={r} className="flex min-h-[2.2rem] items-center gap-1.5">
              <input
                type="radio"
                name={`${id}-result`}
                value={r}
                checked={draft.result === r}
                onChange={() => onChange({ result: r })}
              />
              {RESULT_LABELS[r]}
            </label>
          ))}
        </div>
      </fieldset>
      <TextAreaField
        label={`Actual result for step ${n}`}
        value={draft.actual_result}
        maxLength={4000}
        onChange={(e) => onChange({ actual_result: e.target.value })}
      />
      <TextAreaField
        label={`Notes for step ${n}`}
        value={draft.notes}
        rows={2}
        maxLength={4000}
        onChange={(e) => onChange({ notes: e.target.value })}
      />
      <EvidenceToggle
        label={`Evidence for step ${n}`}
        count={draft.evidence_ids.length}
        projectId={projectId}
        scope={{ run_id: runId, case_id: caseId, step_index: n }}
        onUploaded={(evidenceId) => onChange({ evidence_ids: [...draft.evidence_ids, evidenceId] })}
      />
    </li>
  );
}

/** Evidence panels load on demand so a long case does not fetch evidence for every step at once. */
function EvidenceToggle({
  label,
  count,
  projectId,
  scope,
  onUploaded,
  readOnly = false,
}: {
  label: string;
  count: number;
  projectId: string;
  scope: { run_id: string; case_id: string; step_index?: number };
  onUploaded?: (evidenceId: string) => void;
  readOnly?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div>
      <button
        type="button"
        className="btn btn-ghost btn-sm"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        {open ? `Hide ${label.toLowerCase()}` : `${label} (${count})`}
      </button>
      {open && (
        <EvidencePanel
          compact
          title={label}
          projectId={projectId}
          scope={scope}
          readOnly={readOnly}
          onUploaded={onUploaded ? (ev) => onUploaded(ev.evidence_id) : undefined}
        />
      )}
    </div>
  );
}

function FinalizedView({
  execution,
  run,
  projectId,
  onUpdated,
  onReload,
}: {
  execution: TestExecution;
  run?: TestRunDetail;
  projectId: string;
  onUpdated: (ex: TestExecution) => void;
  onReload: () => void;
}) {
  const snap = execution.case_snapshot;
  const canFollowUp =
    execution.finalized && (execution.result === 'failed' || execution.result === 'blocked');
  return (
    <div className="flex flex-col gap-4">
      <CaseHeader execution={execution} run={run} />
      <section className="card" aria-labelledby="final-heading">
        <h3 id="final-heading">Result</h3>
        {!execution.finalized && (
          <Notice kind="warning">
            This run is no longer in progress and this case was never finalized. It is recorded as "Not run"
            and does not count as passed.
          </Notice>
        )}
        <dl className="kv">
          <dt>Overall result</dt>
          <dd data-testid="overall-result">
            <ResultBadge result={execution.finalized ? execution.result : 'not_run'} />
          </dd>
          <dt>Case version</dt>
          <dd>Version {execution.case_version}</dd>
          <dt>Executed by</dt>
          <dd className="wrap-anywhere">{execution.executed_by || <span className="text-muted">—</span>}</dd>
          <dt>Finalized</dt>
          <dd>{formatDateTime(execution.finalized_at)}</dd>
        </dl>
        {execution.notes && (
          <div className="mt-2">
            <h4 className="mb-1 text-[0.85rem] text-muted">Notes</h4>
            <TextBlock>{execution.notes}</TextBlock>
          </div>
        )}
        {execution.defect_ids.length > 0 && (
          <div className="mt-2">
            <h4 className="mb-1 text-[0.85rem] text-muted">Linked defects</h4>
            <ul className="m-0 pl-5">
              {execution.defect_ids.map((id) => (
                <li key={id}>
                  <Link to={qaLink(`/qa/defects/${id}`, projectId)}>{id}</Link>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>

      <section className="card" aria-labelledby="steps-heading">
        <h3 id="steps-heading">Steps</h3>
        <ol className="m-0 flex list-none flex-col gap-3 p-0">
          {snap.steps.map((s) => {
            const r = execution.steps.find((x) => x.index === s.index);
            return (
              <li key={s.index} className="rounded-control border border-line p-3" data-testid="step-result">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <strong>Step {s.index}</strong>
                  <ResultBadge result={r?.result ?? 'not_run'} />
                </div>
                <TextBlock>{s.instruction}</TextBlock>
                {s.expected_result && (
                  <div className="mt-1 text-[0.88rem]">
                    <span className="text-muted">Expected: </span>
                    <span className="whitespace-pre-wrap wrap-anywhere">{s.expected_result}</span>
                  </div>
                )}
                {r?.actual_result && (
                  <div className="mt-1 text-[0.88rem]">
                    <span className="text-muted">Actual: </span>
                    <span className="whitespace-pre-wrap wrap-anywhere">{r.actual_result}</span>
                  </div>
                )}
                {r?.notes && (
                  <div className="mt-1 text-[0.88rem]">
                    <span className="text-muted">Notes: </span>
                    <span className="whitespace-pre-wrap wrap-anywhere">{r.notes}</span>
                  </div>
                )}
              </li>
            );
          })}
        </ol>
        <div className="mt-3">
          <EvidenceToggle
            label="Case evidence"
            count={execution.evidence_ids.length}
            projectId={projectId}
            scope={{ run_id: execution.run_id, case_id: execution.case_id }}
            readOnly
          />
        </div>
      </section>

      {execution.finalized && (
        <Correction execution={execution} projectId={projectId} onUpdated={onUpdated} onReload={onReload} />
      )}
      {canFollowUp && <CreateDefect execution={execution} projectId={projectId} />}
    </div>
  );
}

function Correction({
  execution,
  projectId,
  onUpdated,
  onReload,
}: {
  execution: TestExecution;
  projectId: string;
  onUpdated: (ex: TestExecution) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [result, setResult] = useState<TestResult>(execution.result === 'passed' ? 'failed' : 'passed');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!reason.trim()) {
      setError(new Error('A reason is required to correct a finalized result.'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const next = await api.qa.correctExecution(projectId, execution.run_id, execution.case_id, {
        result,
        reason: reason.trim(),
      });
      onUpdated(next);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="corrections-heading">
      <h3 id="corrections-heading">Corrections</h3>
      {execution.corrections.length === 0 ? (
        <p className="text-muted text-[0.88rem]">No corrections.</p>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Correction history">
          {execution.corrections.map((c) => (
            <li key={c.correction_id} className="rounded-control border border-line p-2 text-[0.88rem]">
              <ResultBadge result={c.from_result} /> → <ResultBadge result={c.to_result} />{' '}
              <span className="text-muted">
                by {c.actor} · {formatDateTime(c.at)}
              </span>
              <div className="whitespace-pre-wrap wrap-anywhere">{c.reason}</div>
            </li>
          ))}
        </ol>
      )}
      {!open ? (
        <button type="button" className="btn btn-secondary btn-sm mt-2" onClick={() => setOpen(true)}>
          Correct result
        </button>
      ) : (
        <form onSubmit={submit} className="mt-3 max-w-[560px]" noValidate>
          <SelectField
            label="Corrected result"
            value={result}
            onChange={(e) => setResult(e.target.value as TestResult)}
            options={RESULT_CHOICES.filter((r) => r !== execution.result).map((r) => ({
              value: r,
              label: RESULT_LABELS[r],
            }))}
          />
          <TextAreaField
            label="Reason for correction"
            value={reason}
            required
            maxLength={2000}
            onChange={(e) => setReason(e.target.value)}
            hint="Required. Recorded in the history with your name; the original result is kept."
          />
          <ActionError error={error} onReload={onReload} />
          <div className="flex gap-2">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              Save correction
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

function CreateDefect({ execution, projectId }: { execution: TestExecution; projectId: string }) {
  const api = useApi();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState(
    `${execution.result === 'blocked' ? 'Blocked' : 'Failed'}: ${execution.case_snapshot.title}`.slice(
      0,
      200,
    ),
  );
  const [severity, setSeverity] = useState<DefectSeverity>(execution.result === 'failed' ? 'high' : 'medium');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const defect = await api.qa.createDefect(projectId, {
        run_id: execution.run_id,
        case_id: execution.case_id,
        severity,
        title: title.trim(),
      });
      navigate(qaLink(`/qa/defects/${defect.defect_id}`, projectId));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="defect-heading">
      <h3 id="defect-heading">Follow up</h3>
      {!open ? (
        <button type="button" className="btn btn-primary" onClick={() => setOpen(true)}>
          Create defect
        </button>
      ) : (
        <form onSubmit={submit} className="max-w-[560px]">
          <p className="text-[0.85rem] text-muted">
            The defect is linked to this run and case; environment, commit and steps are copied from the run.
          </p>
          <div className="field">
            <label htmlFor="defect-title">Defect title</label>
            <input
              id="defect-title"
              value={title}
              required
              maxLength={200}
              onChange={(e) => setTitle(e.target.value)}
            />
          </div>
          <SelectField
            label="Severity"
            value={severity}
            onChange={(e) => setSeverity(e.target.value as DefectSeverity)}
            options={optionsFrom(SEVERITY_LABELS)}
          />
          <ActionError error={error} />
          <div className="flex gap-2">
            <button type="submit" className="btn btn-primary" disabled={busy || !title.trim()}>
              Create defect
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}
    </section>
  );
}

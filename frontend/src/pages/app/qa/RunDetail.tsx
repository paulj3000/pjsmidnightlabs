import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { ShortSha } from '../../../components/Platform';
import { ResultBadge, RunStatusBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ResultCountsBar } from '../../../components/qa/ResultCounts';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh, type AutoRefreshState } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type { ExecutionSummary, TestRunDetail } from '../../../types/qa';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { ENVIRONMENT_LABELS } from '../../../utils/qaLabels';
import { ActionError, STACKED_TABLE, TextAreaField, TextBlock } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

export default function RunDetail() {
  const { runId = '' } = useParams();
  const { projectId } = useQaProject();
  useDocumentTitle('Test run');
  return (
    <QaPage
      title="Test run"
      breadcrumb={<Link to={qaLink('/qa/runs', projectId)}>← Test runs</Link>}
      description="Results apply only to the recorded commit."
    >
      <RunBody runId={runId} />
    </QaPage>
  );
}

function executionAction(run: { status: string }, ex: ExecutionSummary): 'Execute' | 'Resume' | 'View' {
  if (ex.finalized || run.status !== 'in_progress') return 'View';
  // updated_at is set when the run creates the execution; executed_by only once progress is saved.
  return ex.executed_by || ex.result !== 'not_run' ? 'Resume' : 'Execute';
}

function RunBody({ runId }: { runId: string }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const state = useAutoRefresh((signal) => api.qa.getRun(projectId, runId, signal), `${projectId}|${runId}`);
  const { data: run, error, loading } = state;

  if (loading) return <Loading label="Loading run…" />;
  if (error && !run) {
    return (
      <ErrorState
        title={error instanceof ApiError && error.status === 404 ? 'Run not found' : 'Could not load the run'}
        message={errorMessage(error)}
      />
    );
  }
  if (!run) return null;
  return <RunView run={run} projectId={projectId} onChanged={state.refresh} refreshState={state} />;
}

function RunView({
  run,
  projectId,
  onChanged,
  refreshState,
}: {
  run: TestRunDetail;
  projectId: string;
  onChanged: () => void;
  refreshState: AutoRefreshState<TestRunDetail>;
}) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [editingNotes, setEditingNotes] = useState(false);
  const [notes, setNotes] = useState('');
  const active = run.status === 'in_progress';
  const unfinished = run.executions.filter((e) => !e.finalized).length;

  async function act(fn: () => Promise<unknown>, done: string) {
    setBusy(true);
    setActionError(null);
    setMessage(null);
    try {
      await fn();
      setMessage(done);
      onChanged();
    } catch (err) {
      setActionError(err);
    } finally {
      setBusy(false);
    }
  }

  function complete() {
    const warning =
      unfinished > 0
        ? `${unfinished} of ${run.executions.length} cases have not been finalized. They will be recorded as "Not run" — never counted as passed.\n\n`
        : '';
    if (!window.confirm(`${warning}Complete this run? Results can no longer be executed afterwards.`)) return;
    void act(() => api.qa.completeRun(projectId, run.run_id), 'Run completed.');
  }

  function abort() {
    if (!window.confirm('Abort this run? Unfinished cases stay "Not run".')) return;
    void act(
      () => api.qa.updateRun(projectId, run.run_id, { status: 'aborted', expected_version: run.version }),
      'Run aborted.',
    );
  }

  async function saveNotes() {
    await act(
      () => api.qa.updateRun(projectId, run.run_id, { notes: notes.trim(), expected_version: run.version }),
      'Notes saved.',
    );
    setEditingNotes(false);
  }

  return (
    <div className="flex flex-col gap-4">
      <section className="card" aria-labelledby="run-heading">
        <div className="mb-3 flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div className="min-w-0">
            <h2 id="run-heading" className="mb-1 wrap-anywhere">
              {run.name || run.plan_name}
            </h2>
            <div className="text-[0.85rem] text-muted">
              Plan <Link to={qaLink(`/qa/plans/${run.plan_id}`, projectId)}>{run.plan_name}</Link>
            </div>
          </div>
          <RefreshBar {...refreshState} onRefresh={onChanged} />
        </div>
        <dl className="kv">
          <dt>Status</dt>
          <dd>
            <RunStatusBadge status={run.status} />
          </dd>
          <dt>Commit</dt>
          <dd>
            {run.commit_sha ? (
              <>
                <ShortSha sha={run.commit_sha} />{' '}
                <span className="text-[0.8rem] text-muted">Results apply only to this commit.</span>
              </>
            ) : (
              <span className="text-muted">Not recorded — these results cannot be tied to a commit.</span>
            )}
          </dd>
          <dt>Repository</dt>
          <dd className="wrap-anywhere">{run.repository || <span className="text-muted">—</span>}</dd>
          <dt>Branch</dt>
          <dd className="wrap-anywhere">{run.branch || <span className="text-muted">—</span>}</dd>
          <dt>Environment</dt>
          <dd>{ENVIRONMENT_LABELS[run.environment] ?? run.environment}</dd>
          <dt>Build</dt>
          <dd className="wrap-anywhere">{run.build_id || <span className="text-muted">—</span>}</dd>
          <dt>Tester</dt>
          <dd className="wrap-anywhere">{run.tester || <span className="text-muted">—</span>}</dd>
          <dt>Started</dt>
          <dd>{formatDateTime(run.started_at)}</dd>
          {run.completed_at && (
            <>
              <dt>Finished</dt>
              <dd>{formatDateTime(run.completed_at)}</dd>
            </>
          )}
        </dl>
        <div className="mt-3">
          <ResultCountsBar counts={run.counts} label="Run results" />
        </div>
        {message && <Notice kind="success">{message}</Notice>}
        <ActionError error={actionError} onReload={onChanged} />
        {active && (
          <div className="mt-3 flex flex-wrap gap-2">
            <button type="button" className="btn btn-primary" onClick={complete} disabled={busy}>
              Complete run
            </button>
            <button type="button" className="btn btn-secondary" onClick={abort} disabled={busy}>
              Abort run
            </button>
          </div>
        )}
        {active && unfinished > 0 && (
          <p className="mt-2 text-[0.85rem] text-muted">
            {unfinished} case{unfinished === 1 ? '' : 's'} not finalized yet. Unfinished cases are recorded as
            "Not run" when the run is completed and never count as passed.
          </p>
        )}
      </section>

      <section className="card" aria-labelledby="notes-heading">
        <h2 id="notes-heading">Notes</h2>
        {editingNotes ? (
          <>
            <TextAreaField
              label="Run notes"
              value={notes}
              maxLength={4000}
              onChange={(e) => setNotes(e.target.value)}
            />
            <div className="flex gap-2">
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => void saveNotes()}
                disabled={busy}
              >
                Save notes
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setEditingNotes(false)}
              >
                Cancel
              </button>
            </div>
          </>
        ) : (
          <>
            <TextBlock>{run.notes}</TextBlock>
            <button
              type="button"
              className="btn btn-ghost btn-sm mt-2"
              onClick={() => {
                setNotes(run.notes ?? '');
                setEditingNotes(true);
              }}
            >
              Edit notes
            </button>
          </>
        )}
      </section>

      <section className="card" aria-labelledby="executions-heading">
        <h2 id="executions-heading">Cases</h2>
        {run.executions.length === 0 ? (
          <EmptyState title="This run has no cases" />
        ) : (
          <div className="overflow-x-auto">
            <table className={STACKED_TABLE}>
              <thead>
                <tr>
                  <th>#</th>
                  <th>Case</th>
                  <th>Result</th>
                  <th>Executed by</th>
                  <th>Updated</th>
                  <th>
                    <span className="sr-only">Action</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {[...run.executions]
                  .sort((a, b) => a.position - b.position)
                  .map((ex) => {
                    const action = executionAction(run, ex);
                    return (
                      <tr key={ex.case_id} data-testid="execution-row">
                        <td className="tabular-nums">{ex.position}</td>
                        <td>
                          <span className="font-semibold wrap-anywhere">{ex.title}</span>
                          <div className="text-[0.8rem] text-muted">Version {ex.case_version}</div>
                        </td>
                        <td>
                          <ResultBadge result={ex.result} />{' '}
                          {!ex.finalized && ex.result !== 'not_run' && (
                            <span className="text-[0.8rem] text-muted">(draft)</span>
                          )}
                          {ex.defect_ids.length > 0 && (
                            <div className="text-[0.8rem] text-muted">
                              {ex.defect_ids.length} defect{ex.defect_ids.length === 1 ? '' : 's'}
                            </div>
                          )}
                        </td>
                        <td className="wrap-anywhere">
                          {ex.executed_by || <span className="text-muted">—</span>}
                        </td>
                        <td title={formatDateTime(ex.updated_at)}>
                          {ex.updated_at ? relativeTime(ex.updated_at) : '—'}
                        </td>
                        <td>
                          <Link
                            className={`btn btn-sm ${action === 'View' ? 'btn-secondary' : 'btn-primary'}`}
                            to={qaLink(`/qa/runs/${run.run_id}/execute/${ex.case_id}`, projectId)}
                            aria-label={`${action} ${ex.title}`}
                          >
                            {action}
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

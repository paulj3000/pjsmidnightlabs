import { useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { CopyButton } from '../../../components/CopyButton';
import { ExternalLink, ShortSha } from '../../../components/Platform';
import { EvidencePanel } from '../../../components/qa/EvidencePanel';
import {
  DefectStatusBadge,
  PriorityBadge,
  ResultBadge,
  SeverityBadge,
} from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type { ExternalActionResult } from '../../../types/integrations';
import type { DefectDetail as DefectDetailType, DefectStatus, IssueDraft } from '../../../types/qa';
import type { CorrectiveTaskResult } from '../../../types/work';
import { formatDateTime, labelize } from '../../../utils/format';
import { DEFECT_STATUS_LABELS, ENVIRONMENT_LABELS } from '../../../utils/qaLabels';
import { DefectFields, defectInput, type DefectFormValues } from './defectForm';
import { ActionError, SelectField, TextAreaField, TextBlock, useLoader } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

export default function DefectDetail() {
  const { defectId = '' } = useParams();
  const { projectId } = useQaProject();
  useDocumentTitle('Defect');
  return (
    <QaPage title="Defect" breadcrumb={<Link to={qaLink('/qa/defects', projectId)}>← Defects</Link>}>
      <DefectBody defectId={defectId} />
    </QaPage>
  );
}

function DefectBody({ defectId }: { defectId: string }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const loader = useLoader(
    (signal) => api.qa.getDefect(projectId, defectId, signal),
    `${projectId}|${defectId}`,
  );
  if (loader.loading) return <Loading label="Loading defect…" />;
  if (loader.error && !loader.data) {
    const notFound = loader.error instanceof ApiError && loader.error.status === 404;
    return (
      <ErrorState
        title={notFound ? 'Defect not found' : 'Could not load the defect'}
        message={errorMessage(loader.error)}
      />
    );
  }
  const d = loader.data;
  if (!d) return null;
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-4">
        <Summary defect={d} projectId={projectId} />
        <StatusControl
          key={`s${d.version}`}
          defect={d}
          projectId={projectId}
          onUpdated={loader.setData}
          onReload={loader.reload}
        />
        <EditDefect
          key={`e${d.version}`}
          defect={d}
          projectId={projectId}
          onUpdated={loader.setData}
          onReload={loader.reload}
        />
        <Retest defect={d} projectId={projectId} onUpdated={loader.setData} />
        <section className="card">
          <EvidencePanel projectId={projectId} scope={{ defect_id: d.defect_id }} />
        </section>
        <History defect={d} />
      </div>
      <div className="flex min-w-0 flex-col gap-4">
        <CorrectiveTaskCard defect={d} projectId={projectId} />
        <TrelloCardAction defect={d} projectId={projectId} />
        <GitHubCard defect={d} projectId={projectId} />
        <IssueDraftCard defect={d} projectId={projectId} />
      </div>
    </div>
  );
}

function Summary({ defect: d, projectId }: { defect: DefectDetailType; projectId: string }) {
  const dash = <span className="text-muted">—</span>;
  return (
    <section className="card" aria-labelledby="defect-title">
      <div className="mb-1 text-[0.85rem] text-muted">{d.key}</div>
      <h2 id="defect-title" className="mb-2 wrap-anywhere">
        {d.title}
      </h2>
      <div className="mb-3 flex flex-wrap gap-2">
        <DefectStatusBadge status={d.status} />
        <SeverityBadge severity={d.severity} />
        <PriorityBadge priority={d.priority} />
      </div>
      <dl className="kv">
        <dt>Assignee</dt>
        <dd className="wrap-anywhere">
          {d.assignee ? (
            <>
              {d.assignee_type === 'agent' ? (
                <Link to={`/agents/${encodeURIComponent(d.assignee)}`}>{d.assignee}</Link>
              ) : (
                d.assignee
              )}{' '}
              {d.assignee_type && <span className="text-muted">({labelize(d.assignee_type)})</span>}
            </>
          ) : (
            dash
          )}
        </dd>
        <dt>Environment</dt>
        <dd>{d.environment ? ENVIRONMENT_LABELS[d.environment] : dash}</dd>
        <dt>Repository</dt>
        <dd className="wrap-anywhere">{d.repository || dash}</dd>
        <dt>Affected version</dt>
        <dd className="wrap-anywhere">{d.affected_version || dash}</dd>
        <dt>Affected commit</dt>
        <dd>
          <ShortSha sha={d.affected_commit} />
        </dd>
        <dt>Fix commit</dt>
        <dd>
          <ShortSha sha={d.fix_commit} />
        </dd>
        <dt>Found in</dt>
        <dd>
          {d.run_id && d.case_id ? (
            <Link to={qaLink(`/qa/runs/${d.run_id}/execute/${d.case_id}`, projectId)}>
              Run execution{d.case_version ? ` (case version ${d.case_version})` : ''}
            </Link>
          ) : d.run_id ? (
            <Link to={qaLink(`/qa/runs/${d.run_id}`, projectId)}>Run</Link>
          ) : (
            dash
          )}
        </dd>
        <dt>Last retest</dt>
        <dd>{d.retest_result ? <ResultBadge result={d.retest_result} /> : dash}</dd>
        <dt>GitHub issue</dt>
        <dd className="wrap-anywhere">{d.github_issue || dash}</dd>
        <dt>Pull requests</dt>
        <dd className="wrap-anywhere">{d.pull_requests.length ? d.pull_requests.join(', ') : dash}</dd>
        <dt>Duplicate of</dt>
        <dd className="wrap-anywhere">{d.duplicate_of || dash}</dd>
        <dt>Tags</dt>
        <dd className="wrap-anywhere">{d.tags.length ? d.tags.join(', ') : dash}</dd>
        <dt>Created</dt>
        <dd>
          {formatDateTime(d.created_at)}
          {d.created_by && ` by ${d.created_by}`}
        </dd>
        {d.closed_at && (
          <>
            <dt>Closed</dt>
            <dd>{formatDateTime(d.closed_at)}</dd>
          </>
        )}
      </dl>
      {(
        [
          ['Description', d.description],
          ['Reproduction steps', d.reproduction_steps],
          ['Expected behavior', d.expected_behavior],
          ['Actual behavior', d.actual_behavior],
          ['Resolution notes', d.resolution_notes],
        ] as const
      ).map(([label, value]) =>
        value ? (
          <div key={label} className="mt-3">
            <h3 className="mb-1 text-[0.95rem]">{label}</h3>
            <TextBlock>{value}</TextBlock>
          </div>
        ) : null,
      )}
    </section>
  );
}

function StatusControl({
  defect,
  projectId,
  onUpdated,
  onReload,
}: {
  defect: DefectDetailType;
  projectId: string;
  onUpdated: (d: DefectDetailType) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const allowed = defect.allowed_transitions;
  const [status, setStatus] = useState<DefectStatus | ''>(allowed[0] ?? '');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const noteRequired = status === 'reopened';

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!status) return;
    if (noteRequired && !note.trim()) {
      setError(new Error('A note is required to reopen a defect.'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onUpdated(
        await api.qa.updateDefect(projectId, defect.defect_id, {
          status,
          ...(note.trim() ? { note: note.trim() } : {}),
          expected_version: defect.version,
        }),
      );
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="status-heading">
      <h3 id="status-heading">Status</h3>
      <p className="text-[0.85rem] text-muted">
        Current status: <DefectStatusBadge status={defect.status} />. Only the transitions allowed by the
        project's QA policy are offered. Closing a defect may require it to be verified first (per project
        policy), and defects are never closed automatically.
      </p>
      {allowed.length === 0 ? (
        <p className="text-muted">
          No status changes are available from {DEFECT_STATUS_LABELS[defect.status]}.
        </p>
      ) : (
        <form onSubmit={submit} className="max-w-[560px]" noValidate>
          <SelectField
            label="New status"
            value={status}
            onChange={(e) => setStatus(e.target.value as DefectStatus)}
            options={allowed.map((s) => ({ value: s, label: DEFECT_STATUS_LABELS[s] ?? s }))}
          />
          <TextAreaField
            label={noteRequired ? 'Note (required to reopen)' : 'Note (optional)'}
            value={note}
            required={noteRequired}
            maxLength={2000}
            onChange={(e) => setNote(e.target.value)}
          />
          <ActionError error={error} onReload={onReload} />
          <button type="submit" className="btn btn-primary" disabled={busy || !status}>
            Change status
          </button>
        </form>
      )}
    </section>
  );
}

function formValues(d: DefectDetailType): DefectFormValues {
  return {
    title: d.title,
    description: d.description ?? '',
    severity: d.severity,
    priority: d.priority,
    environment: d.environment ?? '',
    reproduction_steps: d.reproduction_steps ?? '',
    expected_behavior: d.expected_behavior ?? '',
    actual_behavior: d.actual_behavior ?? '',
    affected_version: d.affected_version ?? '',
    affected_commit: d.affected_commit ?? '',
    repository: d.repository ?? '',
    github_issue: d.github_issue ?? '',
    pull_requests: d.pull_requests.join('\n'),
    assignee: d.assignee ?? '',
    resolution_notes: d.resolution_notes ?? '',
    fix_commit: d.fix_commit ?? '',
    duplicate_of: d.duplicate_of ?? '',
    tags: d.tags.join(', '),
  };
}

function EditDefect({
  defect,
  projectId,
  onUpdated,
  onReload,
}: {
  defect: DefectDetailType;
  projectId: string;
  onUpdated: (d: DefectDetailType) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [values, setValues] = useState<DefectFormValues>(() => formValues(defect));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      onUpdated(
        await api.qa.updateDefect(projectId, defect.defect_id, {
          ...defectInput(values, true),
          expected_version: defect.version,
        }),
      );
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="edit-heading">
      <div className="flex items-center justify-between gap-2">
        <h3 id="edit-heading" className="m-0">
          Details
        </h3>
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => setOpen((o) => !o)}>
          {open ? 'Close editor' : 'Edit defect'}
        </button>
      </div>
      {open && (
        <form onSubmit={submit} className="mt-3">
          <DefectFields values={values} onChange={(p) => setValues((v) => ({ ...v, ...p }))} />
          <ActionError error={error} onReload={onReload} />
          <button type="submit" className="btn btn-primary" disabled={busy || !values.title.trim()}>
            Save changes
          </button>
        </form>
      )}
    </section>
  );
}

function Retest({
  defect,
  projectId,
  onUpdated,
}: {
  defect: DefectDetailType;
  projectId: string;
  onUpdated: (d: DefectDetailType) => void;
}) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [runId, setRunId] = useState('');
  const [caseId, setCaseId] = useState(defect.case_id ?? '');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [message, setMessage] = useState<string | null>(null);
  const runs = useLoader(
    async (signal) => (open ? (await api.qa.listRuns(projectId, { limit: 50 }, signal)).data.items : []),
    `runs|${projectId}|${open}`,
  );
  const run = useLoader(
    async (signal) => (runId ? api.qa.getRun(projectId, runId, signal) : null),
    `run|${projectId}|${runId}`,
  );
  const executions = (run.data?.executions ?? []).filter((e) => e.finalized);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!runId || !caseId) return;
    setBusy(true);
    setError(null);
    try {
      const next = await api.qa.recordRetest(projectId, defect.defect_id, {
        run_id: runId,
        case_id: caseId,
        ...(note.trim() ? { note: note.trim() } : {}),
      });
      setMessage('Retest recorded. The defect status is not changed automatically.');
      setOpen(false);
      onUpdated(next);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="retest-heading">
      <h3 id="retest-heading">Retest</h3>
      <p className="text-[0.85rem] text-muted">
        Link a finalized execution that retested this defect. Its result is recorded on the defect; changing
        the status remains your decision.
      </p>
      {defect.retest_result && (
        <p>
          Last retest: <ResultBadge result={defect.retest_result} />
          {defect.retest_run_id && (
            <>
              {' '}
              <Link to={qaLink(`/qa/runs/${defect.retest_run_id}`, projectId)}>View run</Link>
            </>
          )}
        </p>
      )}
      {message && <Notice kind="success">{message}</Notice>}
      {!open ? (
        <button type="button" className="btn btn-secondary btn-sm" onClick={() => setOpen(true)}>
          Record retest
        </button>
      ) : (
        <form onSubmit={submit} className="max-w-[560px]">
          <SelectField
            label="Retest run"
            value={runId}
            onChange={(e) => setRunId(e.target.value)}
            options={[
              { value: '', label: runs.loading ? 'Loading runs…' : 'Select a run' },
              ...(runs.data ?? []).map((r) => ({
                value: r.run_id,
                label: `${r.name || r.plan_name} · ${formatDateTime(r.started_at)}`,
              })),
            ]}
          />
          <SelectField
            label="Retest case"
            value={caseId}
            onChange={(e) => setCaseId(e.target.value)}
            disabled={!runId}
            options={[
              { value: '', label: runId && run.loading ? 'Loading cases…' : 'Select a finalized case' },
              ...executions.map((x) => ({
                value: x.case_id,
                label: `${x.title} (${x.result.replace(/_/g, ' ')})`,
              })),
            ]}
          />
          {runId && run.data && executions.length === 0 && (
            <Notice kind="warning">This run has no finalized executions yet.</Notice>
          )}
          <TextAreaField
            label="Retest note"
            value={note}
            maxLength={2000}
            onChange={(e) => setNote(e.target.value)}
          />
          <ActionError error={error} />
          <div className="flex gap-2">
            <button type="submit" className="btn btn-primary" disabled={busy || !runId || !caseId}>
              Save retest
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

function History({ defect }: { defect: DefectDetailType }) {
  return (
    <section className="card" aria-labelledby="history-heading">
      <h3 id="history-heading">History</h3>
      {defect.history.length === 0 ? (
        <p className="text-muted">No history.</p>
      ) : (
        <ol
          className="m-0 flex list-none flex-col gap-2 border-l border-line p-0 pl-3"
          aria-label="Defect history"
        >
          {[...defect.history]
            .sort((a, b) => b.at.localeCompare(a.at))
            .map((h, i) => (
              <li key={`${h.at}-${i}`} className="text-[0.88rem]" data-testid="history-entry">
                <div>
                  <strong>{labelize(h.action)}</strong>
                  {h.from_status && h.to_status && (
                    <>
                      {' '}
                      {DEFECT_STATUS_LABELS[h.from_status]} → {DEFECT_STATUS_LABELS[h.to_status]}
                    </>
                  )}
                  {!h.from_status && h.to_status && <> → {DEFECT_STATUS_LABELS[h.to_status]}</>}
                  {h.fields && h.fields.length > 0 && (
                    <span className="text-muted"> ({h.fields.join(', ')})</span>
                  )}
                </div>
                <div className="text-[0.8rem] text-muted">
                  {h.actor} · {formatDateTime(h.at)}
                </div>
                {h.note && <div className="whitespace-pre-wrap wrap-anywhere">{h.note}</div>}
              </li>
            ))}
        </ol>
      )}
    </section>
  );
}

function GitHubCard({ defect, projectId }: { defect: DefectDetailType; projectId: string }) {
  const api = useApi();
  const gh = useLoader(
    (signal) => api.qa.getDefectGitHub(projectId, defect.defect_id, signal),
    `${projectId}|${defect.defect_id}|${defect.version}`,
  );
  const c = gh.data;
  return (
    <section className="card" aria-labelledby="gh-heading">
      <h3 id="gh-heading">GitHub correlation</h3>
      <p className="text-[0.8rem] text-muted">Read-only. Midnight Labs never writes to GitHub.</p>
      {gh.loading && <Loading label="Loading GitHub data…" />}
      {gh.error && !c && <Notice kind="error">{errorMessage(gh.error)}</Notice>}
      {c && (
        <>
          {c.possible_retest_ready && (
            <Notice kind="info">
              <strong>Hint: possibly ready for retest.</strong> This is a hint only; the defect status is not
              changed.
              {c.signals.length > 0 && (
                <ul className="m-0 mt-1 pl-5">
                  {c.signals.map((s, i) => (
                    <li key={i} className="wrap-anywhere">
                      {s}
                    </li>
                  ))}
                </ul>
              )}
            </Notice>
          )}
          {!c.possible_retest_ready && c.signals.length > 0 && (
            <ul className="pl-5 text-[0.88rem]">
              {c.signals.map((s, i) => (
                <li key={i}>{s}</li>
              ))}
            </ul>
          )}
          {c.links.length === 0 ? (
            <p className="text-muted text-[0.88rem]">No linked GitHub items.</p>
          ) : (
            <ul className="m-0 flex list-none flex-col gap-1.5 p-0" aria-label="GitHub links">
              {c.links.map((l, i) => (
                <li key={`${l.url}-${i}`} className="text-[0.88rem]">
                  <span className="text-muted">{labelize(l.kind)}: </span>
                  {/^https:\/\//i.test(l.url) ? (
                    <a href={l.url} target="_blank" rel="noopener noreferrer" className="wrap-anywhere">
                      {l.label}
                      <span className="sr-only"> (opens in a new tab)</span>
                    </a>
                  ) : (
                    <span className="wrap-anywhere">{l.label}</span>
                  )}
                  {(l.state || l.conclusion) && (
                    <span className="text-muted">
                      {' '}
                      · {[l.state, l.conclusion].filter(Boolean).join(' / ')}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
          {!c.repository_tracked && (
            <p className="text-[0.85rem] text-warn">
              The defect's repository is not tracked in GitHub integration.
            </p>
          )}
          {c.notes.length > 0 && (
            <ul className="mt-2 pl-5 text-[0.82rem] text-muted" aria-label="Correlation notes">
              {c.notes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

function IssueDraftCard({ defect, projectId }: { defect: DefectDetailType; projectId: string }) {
  const api = useApi();
  const [draft, setDraft] = useState<IssueDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    setBusy(true);
    setError(null);
    try {
      setDraft(await api.qa.getIssueDraft(projectId, defect.defect_id));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="draft-heading">
      <h3 id="draft-heading">GitHub issue draft</h3>
      <p className="text-[0.85rem] text-muted">
        Midnight Labs never writes to GitHub. Copy the draft and create the issue yourself.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
      {!draft ? (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => void load()}
          disabled={busy}
        >
          {busy ? 'Preparing…' : 'Prepare issue draft'}
        </button>
      ) : (
        <>
          <div className="field">
            <label htmlFor="draft-title">Issue title</label>
            <input id="draft-title" readOnly value={draft.title} />
            <CopyButton text={draft.title} label="Copy title" className="self-start" />
          </div>
          <div className="field">
            <label htmlFor="draft-body">Issue body</label>
            <textarea
              id="draft-body"
              readOnly
              rows={10}
              value={draft.body}
              className="font-mono text-[0.82rem]"
            />
            <CopyButton text={draft.body} label="Copy body" className="self-start" />
          </div>
          {draft.new_issue_url && (
            <ExternalLink href={draft.new_issue_url}>Open new issue on GitHub</ExternalLink>
          )}
        </>
      )}
    </section>
  );
}

/** v0.4: one corrective task per defect (the API deduplicates and reports created vs existing). */
function CorrectiveTaskCard({ defect, projectId }: { defect: DefectDetailType; projectId: string }) {
  const api = useApi();
  const [result, setResult] = useState<CorrectiveTaskResult | null>(null);
  const [agentId, setAgentId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const existingId = result?.task.task_id ?? defect.corrective_task_id ?? null;

  async function create(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setResult(
        await api.work.createCorrectiveTask(
          projectId,
          defect.defect_id,
          agentId.trim() ? { assigned_agent_id: agentId.trim() } : {},
        ),
      );
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="corrective-heading">
      <h3 id="corrective-heading">Corrective task</h3>
      <p className="text-[0.85rem] text-muted">
        Creates a development task to fix this defect, with its reproduction steps and a retest acceptance
        criterion. There is at most one corrective task per defect, and fixing it does not close this defect.
      </p>
      {result && (
        <Notice kind={result.created ? 'success' : 'info'}>
          {result.created ? 'Created corrective task ' : 'A corrective task already exists: '}
          <Link to={qaLink(`/tasks/${result.task.task_id}`, projectId)}>{result.task.key}</Link>
          {result.created ? '.' : ' (no new task was created).'}
        </Notice>
      )}
      {!result && existingId && (
        <p className="text-[0.88rem]">
          <Link to={qaLink(`/tasks/${existingId}`, projectId)}>Open the corrective task</Link>
        </p>
      )}
      {!existingId && (
        <form onSubmit={create}>
          <div className="field">
            <label htmlFor="corrective-agent">Assign to agent (optional)</label>
            <input
              id="corrective-agent"
              value={agentId}
              maxLength={64}
              placeholder="agt_…"
              onChange={(e) => setAgentId(e.target.value)}
            />
          </div>
          <ActionError error={error} />
          <button type="submit" className="btn btn-secondary btn-sm" disabled={busy}>
            {busy ? 'Creating…' : 'Create corrective task'}
          </button>
        </form>
      )}
    </section>
  );
}

/**
 * v0.4: offered only when a Trello connection has writes enabled with "Create cards" and the project
 * has a bound board. Anything else (including a failed lookup) renders nothing.
 */
function TrelloCardAction({ defect, projectId }: { defect: DefectDetailType; projectId: string }) {
  const api = useApi();
  const target = useLoader(async (signal) => {
    const connections = await api.integrations.listConnections(signal);
    const writable = connections.filter(
      (c) =>
        c.provider === 'trello' &&
        c.status === 'active' &&
        c.write_enabled &&
        c.write_permissions.includes('create_item') &&
        c.capabilities.includes('create_item'),
    );
    for (const c of writable) {
      const binding = (await api.integrations.listBindings(c.connection_id, signal)).find(
        (b) => b.project_id === projectId,
      );
      if (binding) return { connection: c, binding };
    }
    return null;
  }, `trello|${projectId}`);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [created, setCreated] = useState<ExternalActionResult | null>(null);
  const t = target.data;
  if (!t) return null;

  async function createCard() {
    if (!t) return;
    setBusy(true);
    setError(null);
    try {
      setCreated(
        await api.integrations.defectExternalAction(projectId, defect.defect_id, {
          connection_id: t.connection.connection_id,
          action: 'create_card',
          binding_id: t.binding.binding_id,
        }),
      );
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="trello-heading">
      <h3 id="trello-heading">Trello</h3>
      <p className="text-[0.85rem] text-muted">
        {`Writes are enabled on the Trello connection “${t.connection.name}”. The card is created on the board “${t.binding.container_name}”, bound to this project.`}
      </p>
      {created ? (
        <Notice kind="success">
          Trello card created. {created.url && <ExternalLink href={created.url}>Open the card</ExternalLink>}
        </Notice>
      ) : (
        <>
          <ActionError error={error} />
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            disabled={busy}
            onClick={() => void createCard()}
          >
            {busy ? 'Creating…' : 'Create Trello card'}
          </button>
        </>
      )}
    </section>
  );
}

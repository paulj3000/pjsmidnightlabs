import { useState, type FormEvent } from 'react';
import { Link, useParams } from 'react-router';
import { RequirementStatusBadge, TaskStatusPill } from '../../../components/requirements/RequirementBadges';
import { RequirementsPage } from '../../../components/requirements/RequirementsPage';
import { TraceChain } from '../../../components/requirements/TraceChain';
import { diffVersions, versionText } from '../../../components/requirements/versionDiff';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type {
  RequirementDetail as RequirementDetailType,
  RequirementStatus,
  RequirementVersion,
} from '../../../types/work';
import { formatDateTime, labelize } from '../../../utils/format';
import { ActionError, STACKED_TABLE, SelectField, TextAreaField, TextBlock, useLoader } from '../qa/pageKit';
import { qaLink, useQaProject } from '../qa/useQaProject';

/**
 * Status changes that must carry a reason (kept in the requirement's history): rejecting, deferring,
 * archiving, and reopening a verified requirement. The API accepts a reason on every transition.
 */
const REASON_REQUIRED: RequirementStatus[] = ['rejected', 'deferred', 'archived'];

export default function RequirementDetail() {
  const { requirementId = '' } = useParams();
  const { projectId } = useQaProject();
  useDocumentTitle('Requirement');
  return (
    <RequirementsPage
      title="Requirement"
      breadcrumb={<Link to={qaLink('/requirements', projectId)}>← Requirements</Link>}
    >
      <Body requirementId={requirementId} />
    </RequirementsPage>
  );
}

function Body({ requirementId }: { requirementId: string }) {
  const api = useApi();
  const { projectId } = useQaProject();
  const loader = useLoader(
    (signal) => api.work.getRequirement(projectId, requirementId, signal),
    `${projectId}|${requirementId}`,
  );
  if (loader.loading) return <Loading label="Loading requirement…" />;
  if (loader.error && !loader.data) {
    const notFound = loader.error instanceof ApiError && loader.error.status === 404;
    return (
      <ErrorState
        title={notFound ? 'Requirement not found' : 'Could not load the requirement'}
        message={errorMessage(loader.error)}
      />
    );
  }
  const r = loader.data;
  if (!r) return null;
  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
      <div className="flex min-w-0 flex-col gap-4">
        <Summary r={r} projectId={projectId} />
        <TraceSection r={r} projectId={projectId} />
        <Versions r={r} projectId={projectId} />
      </div>
      <div className="flex min-w-0 flex-col gap-4">
        <StatusControl
          key={`${r.status}-${r.version}`}
          r={r}
          projectId={projectId}
          onUpdated={loader.setData}
          onReload={loader.reload}
        />
        <LinkedTasks r={r} projectId={projectId} />
        <LinkedItems r={r} projectId={projectId} />
      </div>
    </div>
  );
}

function Summary({ r, projectId }: { r: RequirementDetailType; projectId: string }) {
  return (
    <section className="card" aria-labelledby="req-title">
      <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
        <span className="text-[0.85rem] text-muted">
          {r.key} · version {r.version}
        </span>
        <Link
          className="btn btn-secondary btn-sm"
          to={qaLink(`/requirements/${r.requirement_id}/edit`, projectId)}
        >
          Edit
        </Link>
      </div>
      <h2 id="req-title" className="mb-2 wrap-anywhere">
        {r.title}
      </h2>
      <div className="mb-3 flex flex-wrap gap-2">
        <RequirementStatusBadge status={r.status} />
        <span className="badge badge-neutral">{labelize(r.type)}</span>
        <span className="badge badge-neutral">Priority: {labelize(r.priority)}</span>
      </div>
      <h3 className="mb-1 text-[0.95rem]">Description</h3>
      <TextBlock>{r.description}</TextBlock>
      <h3 className="mt-3 mb-1 text-[0.95rem]">Business justification</h3>
      <TextBlock>{r.business_justification}</TextBlock>
      <h3 className="mt-3 mb-1 text-[0.95rem]">Acceptance criteria</h3>
      {r.acceptance_criteria.length === 0 ? (
        <p className="text-muted">None defined.</p>
      ) : (
        <ol className="pl-5" aria-label="Acceptance criteria">
          {r.acceptance_criteria.map((c) => (
            <li key={c.id} className="whitespace-pre-wrap wrap-anywhere">
              {c.text}
            </li>
          ))}
        </ol>
      )}
      <dl className="kv mt-3">
        <dt>Repositories</dt>
        <dd className="wrap-anywhere">{r.repositories.length ? r.repositories.join(', ') : '—'}</dd>
        <dt>Created</dt>
        <dd>
          {formatDateTime(r.created_at)}
          {r.created_by && ` by ${r.created_by}`}
        </dd>
        <dt>Updated</dt>
        <dd>
          {formatDateTime(r.updated_at)}
          {r.updated_by && ` by ${r.updated_by}`}
        </dd>
      </dl>
    </section>
  );
}

function StatusControl({
  r,
  projectId,
  onUpdated,
  onReload,
}: {
  r: RequirementDetailType;
  projectId: string;
  onUpdated: (r: RequirementDetailType) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const allowed = r.allowed_transitions.filter((t) => t.allowed);
  const blocked = r.allowed_transitions.filter((t) => !t.allowed);
  const [to, setTo] = useState<RequirementStatus | ''>(allowed[0]?.to ?? '');
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const reasonRequired = !!to && (REASON_REQUIRED.includes(to) || r.status === 'verified');

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!to) return;
    if (reasonRequired && !reason.trim()) {
      setError(new Error('Please give a reason for this status change.'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      onUpdated(
        await api.work.transitionRequirement(projectId, r.requirement_id, {
          to,
          ...(reason.trim() ? { reason: reason.trim() } : {}),
          expected_version: r.version,
        }),
      );
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="req-status-heading">
      <h3 id="req-status-heading">Status</h3>
      <p className="text-[0.85rem] text-muted">
        Verified requires linked tasks that are all verified or completed by a user and passing linked QA.
        Merged code alone never verifies a requirement.
      </p>
      {allowed.length === 0 ? (
        <p className="text-muted">No status changes are available right now.</p>
      ) : (
        <form onSubmit={submit} noValidate>
          <SelectField
            label="New status"
            value={to}
            onChange={(e) => setTo(e.target.value as RequirementStatus)}
            options={allowed.map((t) => ({ value: t.to, label: labelize(t.to) }))}
          />
          <TextAreaField
            label={reasonRequired ? 'Reason (required)' : 'Reason (optional)'}
            value={reason}
            maxLength={2000}
            required={reasonRequired}
            onChange={(e) => setReason(e.target.value)}
          />
          <ActionError error={error} onReload={onReload} />
          <button type="submit" className="btn btn-primary" disabled={busy || !to}>
            Change status
          </button>
        </form>
      )}
      {blocked.length > 0 && (
        <div className="mt-3">
          <h4 className="mb-1 text-[0.88rem]">Not available yet</h4>
          <ul className="m-0 pl-5 text-[0.85rem]" aria-label="Unavailable transitions">
            {blocked.map((t) => (
              <li key={t.to} className="wrap-anywhere">
                {labelize(t.to)}
                {t.reason && <span className="text-muted">: {t.reason}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function LinkedTasks({ r, projectId }: { r: RequirementDetailType; projectId: string }) {
  return (
    <section className="card" aria-labelledby="req-tasks-heading">
      <h3 id="req-tasks-heading">Linked tasks</h3>
      {r.tasks.length === 0 ? (
        <p className="text-[0.88rem] text-muted">
          No tasks reference this requirement yet. Link a task by adding this requirement on the task.
        </p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Linked tasks">
          {r.tasks.map((t) => (
            <li key={t.task_id} className="text-[0.88rem]">
              <Link to={qaLink(`/tasks/${t.task_id}`, projectId)} className="wrap-anywhere">
                <span className="mr-1 text-muted">{t.key}</span>
                {t.title}
              </Link>{' '}
              <TaskStatusPill status={t.status} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function LinkedItems({ r, projectId }: { r: RequirementDetailType; projectId: string }) {
  return (
    <section className="card" aria-labelledby="req-links-heading">
      <h3 id="req-links-heading">Test cases and defects</h3>
      <dl className="kv">
        <dt>Test cases</dt>
        <dd>
          {r.test_case_ids.length === 0
            ? '—'
            : r.test_case_ids.map((id) => (
                <div key={id}>
                  <Link
                    to={qaLink(`/qa/cases/${encodeURIComponent(id)}`, projectId)}
                    className="wrap-anywhere"
                  >
                    {id}
                  </Link>
                </div>
              ))}
        </dd>
        <dt>Defects</dt>
        <dd>
          {r.defect_ids.length === 0
            ? '—'
            : r.defect_ids.map((id) => (
                <div key={id}>
                  <Link
                    to={qaLink(`/qa/defects/${encodeURIComponent(id)}`, projectId)}
                    className="wrap-anywhere"
                  >
                    {id}
                  </Link>
                </div>
              ))}
        </dd>
      </dl>
    </section>
  );
}

function TraceSection({ r, projectId }: { r: RequirementDetailType; projectId: string }) {
  const api = useApi();
  const trace = useLoader(
    (signal) => api.work.getRequirementTrace(projectId, r.requirement_id, signal),
    `${projectId}|${r.requirement_id}|${r.version}|${r.status}`,
  );
  return (
    <section className="card" aria-labelledby="req-trace-heading">
      <h3 id="req-trace-heading">Traceability</h3>
      <p className="text-[0.85rem] text-muted">
        Requirement → tasks → pull requests → automated tests → manual QA → verification.
      </p>
      {trace.loading && <Loading label="Loading traceability…" />}
      {trace.error && !trace.data && <Notice kind="error">{errorMessage(trace.error)}</Notice>}
      {trace.data && <TraceChain trace={trace.data} projectId={projectId} />}
    </section>
  );
}

function VersionView({ v }: { v: RequirementVersion }) {
  return (
    <div className="mt-3 rounded border border-line p-3" data-testid="version-view">
      <h4 className="mb-2">
        Version {v.version}{' '}
        <span className="text-[0.8rem] font-normal text-muted">
          {formatDateTime(v.created_at)}
          {v.created_by && ` by ${v.created_by}`}
        </span>
      </h4>
      <dl className="kv">
        {(
          [
            'title',
            'type',
            'priority',
            'description',
            'business_justification',
            'acceptance_criteria',
          ] as const
        ).map((field) => (
          <div key={field} className="contents">
            <dt>{labelize(field)}</dt>
            <dd>
              <TextBlock>{versionText(v, field)}</TextBlock>
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function Versions({ r, projectId }: { r: RequirementDetailType; projectId: string }) {
  const api = useApi();
  const versions = useLoader(
    (signal) => api.work.listRequirementVersions(projectId, r.requirement_id, signal),
    `${projectId}|${r.requirement_id}|${r.version}`,
  );
  const [viewing, setViewing] = useState<RequirementVersion | null>(null);
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [diff, setDiff] = useState<{ a: RequirementVersion; b: RequirementVersion } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const list = [...(versions.data ?? [])].sort((a, b) => b.version - a.version);
  const fromValue = from || (list[1] ? String(list[1].version) : '');
  const toValue = to || (list[0] ? String(list[0].version) : '');

  async function view(version: number) {
    setError(null);
    try {
      setViewing(await api.work.getRequirementVersion(projectId, r.requirement_id, version));
    } catch (err) {
      setError(err);
    }
  }

  async function compare(e: FormEvent) {
    e.preventDefault();
    if (!fromValue || !toValue || fromValue === toValue) return;
    setBusy(true);
    setError(null);
    try {
      const [a, b] = await Promise.all([
        api.work.getRequirementVersion(projectId, r.requirement_id, Number(fromValue)),
        api.work.getRequirementVersion(projectId, r.requirement_id, Number(toValue)),
      ]);
      setDiff({ a, b });
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const options = list.map((v) => ({ value: String(v.version), label: `Version ${v.version}` }));
  return (
    <section className="card" aria-labelledby="req-versions-heading">
      <h3 id="req-versions-heading">Versions</h3>
      <p className="text-[0.85rem] text-muted">
        Each content change creates an immutable version. Status changes do not create versions.
      </p>
      {versions.loading && <Loading label="Loading versions…" />}
      {versions.error && !versions.data && <Notice kind="error">{errorMessage(versions.error)}</Notice>}
      {list.length > 0 && (
        <div className="overflow-x-auto">
          <table className={STACKED_TABLE}>
            <thead>
              <tr>
                <th>Version</th>
                <th>Title</th>
                <th>Created</th>
                <th>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {list.map((v) => (
                <tr key={v.version} data-testid="version-row">
                  <td>v{v.version}</td>
                  <td className="wrap-anywhere">{v.title}</td>
                  <td>
                    {formatDateTime(v.created_at)}
                    {v.created_by && <span className="text-muted"> by {v.created_by}</span>}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => void view(v.version)}
                      aria-label={`View version ${v.version}`}
                    >
                      View
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {viewing && <VersionView v={viewing} />}
      {list.length > 1 && (
        <form
          onSubmit={compare}
          className="mt-4 flex flex-wrap items-end gap-3 [&_.field]:mb-0"
          aria-label="Compare versions"
        >
          <SelectField
            label="Compare from"
            value={fromValue}
            onChange={(e) => setFrom(e.target.value)}
            options={options}
          />
          <SelectField label="to" value={toValue} onChange={(e) => setTo(e.target.value)} options={options} />
          <button type="submit" className="btn btn-secondary" disabled={busy || fromValue === toValue}>
            Compare
          </button>
        </form>
      )}
      <ActionError error={error} />
      {diff && (
        <div className="mt-3 overflow-x-auto">
          <table className="table" aria-label={`Changes from version ${diff.a.version} to ${diff.b.version}`}>
            <thead>
              <tr>
                <th>Field</th>
                <th>Version {diff.a.version}</th>
                <th>Version {diff.b.version}</th>
              </tr>
            </thead>
            <tbody>
              {diffVersions(diff.a, diff.b).map((d) => (
                <tr key={d.field} data-testid="diff-row" data-changed={d.changed ? 'true' : 'false'}>
                  <th scope="row" className="font-semibold">
                    {d.label}
                    {d.changed ? (
                      <span className="badge badge-warn ml-2">Changed</span>
                    ) : (
                      <span className="sr-only"> (unchanged)</span>
                    )}
                  </th>
                  <td>
                    <TextBlock>{d.from}</TextBlock>
                  </td>
                  <td>
                    <TextBlock>{d.to}</TextBlock>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

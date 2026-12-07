import { useEffect, useId, useState, type FormEvent } from 'react';
import { Link } from 'react-router';
import { CopyButton } from '../../../components/CopyButton';
import { Field } from '../../../components/Form';
import { ConfirmDialog } from '../../../components/infrastructure/ConfirmDialog';
import { InfraNav } from '../../../components/infrastructure/InfraKit';
import { PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { EnrollmentToken, EnrollmentTokenCreated } from '../../../types/orchestrator';
import type { Project } from '../../../types/platform';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { STACKED_TABLE, useLoader } from '../qa/pageKit';

const TTL_OPTIONS: Array<{ value: number; label: string }> = [
  { value: 900, label: '15 minutes' },
  { value: 3600, label: '1 hour' },
  { value: 4 * 3600, label: '4 hours' },
  { value: 12 * 3600, label: '12 hours' },
  { value: 24 * 3600, label: '24 hours (maximum)' },
];

const VENV = '~/.pml-orchestrator';
const DEFAULT_REGISTER = 'pml-orchestrator register --token-stdin';

export default function EnrollHost() {
  useDocumentTitle('Enroll a host');
  const api = useApi();
  const ttlId = useId();
  const [name, setName] = useState('');
  const [ttl, setTtl] = useState(3600);
  const [projectIds, setProjectIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // The plaintext token lives only in this component's state: it disappears on navigation or dismissal.
  const [created, setCreated] = useState<EnrollmentTokenCreated | null>(null);
  const [revoking, setRevoking] = useState<EnrollmentToken | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);

  const tokens = useLoader((signal) => api.orchestrator.listEnrollmentTokens(signal), 'enrollment-tokens');

  useEffect(() => {
    const controller = new AbortController();
    api
      .listProjects({ limit: 100, sort: 'name' }, controller.signal)
      .then((res) => setProjects(res.data.items.filter((p) => p.status !== 'archived')))
      .catch(() => {
        /* project restriction is optional; the list stays empty */
      });
    return () => controller.abort();
  }, [api]);

  const onCreate = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api.orchestrator.createEnrollmentToken({
        name: name.trim() || undefined,
        ttl_seconds: ttl,
        project_ids: projectIds.length ? projectIds : undefined,
      });
      setCreated(result);
      setName('');
      setProjectIds([]);
      tokens.reload();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  const toggleProject = (id: string, on: boolean) =>
    setProjectIds((prev) => (on ? [...prev, id] : prev.filter((p) => p !== id)));

  const register = created?.install_command || DEFAULT_REGISTER;
  const projectName = (id: string) => projects.find((p) => p.project_id === id)?.name ?? id;

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        title="Enroll a host"
        description="Create a short-lived, single-use enrollment token and register the Orchestrator on a development machine."
        breadcrumb={<Link to="/infrastructure">Infrastructure</Link>}
      />
      <InfraNav />

      {created && (
        <section className="card border-accent!" aria-labelledby="token-heading" data-testid="created-token">
          <h2 id="token-heading">Enrollment token created</h2>
          <Notice kind="warning">
            <strong>Copy this token now — it is shown only once.</strong> It expires{' '}
            {formatDateTime(created.expires_at)} and can register exactly one host. Treat it like a password:
            never paste it into tickets, chats or shell history.
          </Notice>
          <div className="my-3 flex flex-wrap items-center gap-2">
            <code
              className="min-w-0 flex-1 rounded-control bg-code px-3 py-2 break-all"
              data-testid="token-value"
            >
              {created.token}
            </code>
            <CopyButton text={created.token} label="Copy token" />
          </div>
          <h3>Install and register</h3>
          <ol className="flex flex-col gap-2 pl-5">
            <li>
              Create a virtual environment and install the Orchestrator (Python 3.11+, Linux or WSL):
              <pre className="mt-1 overflow-x-auto rounded-control bg-code p-3 text-[0.85rem]">
                {`python3 -m venv ${VENV}\n${VENV}/bin/pip install pjsmidnightlabs-orchestrator`}
              </pre>
            </li>
            <li>
              Register the host. The token is read from standard input, so it never appears on the command
              line or in your shell history — paste it when prompted:
              <div className="mt-1 flex flex-wrap items-center gap-2">
                <pre className="m-0 min-w-0 flex-1 overflow-x-auto rounded-control bg-code p-3 text-[0.85rem]">
                  {`${VENV}/bin/${register}`}
                </pre>
                <CopyButton text={`${VENV}/bin/${register}`} label="Copy command" />
              </div>
            </li>
            <li>
              The host appears on the Infrastructure page. Remote execution stays <strong>disabled</strong>{' '}
              until you enable it for the account, the project and the host, and in the host&apos;s local
              configuration.
            </li>
          </ol>
          <button type="button" className="btn btn-secondary mt-3" onClick={() => setCreated(null)}>
            I have copied the token
          </button>
        </section>
      )}

      <section className="card" aria-labelledby="new-token-heading">
        <h2 id="new-token-heading">New enrollment token</h2>
        <form onSubmit={(e) => void onCreate(e)} className="flex flex-col gap-1">
          <Field
            label="Name (optional)"
            placeholder="e.g. Studio workstation"
            maxLength={100}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <div className="field">
            <label htmlFor={ttlId}>Expires after</label>
            <select id={ttlId} value={ttl} onChange={(e) => setTtl(Number(e.target.value))}>
              {TTL_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
          {projects.length > 0 && (
            <fieldset className="field">
              <legend>Restrict to projects (optional)</legend>
              <p className="text-[0.85rem] text-muted">
                When none is selected the host may serve any project you later allow.
              </p>
              <div className="flex flex-wrap gap-x-4 gap-y-1">
                {projects.map((p) => (
                  <label key={p.project_id} className="inline-flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={projectIds.includes(p.project_id)}
                      onChange={(e) => toggleProject(p.project_id, e.target.checked)}
                    />
                    <span className="wrap-anywhere">{p.name}</span>
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          {error ? <Notice kind="error">{errorMessage(error)}</Notice> : null}
          <div>
            <button type="submit" className="btn btn-primary" disabled={busy}>
              {busy ? 'Creating…' : 'Create enrollment token'}
            </button>
          </div>
        </form>
      </section>

      {revoking && (
        <ConfirmDialog
          title="Revoke enrollment token?"
          confirmLabel="Revoke token"
          danger
          onCancel={() => setRevoking(null)}
          onConfirm={async () => {
            await api.orchestrator.revokeEnrollmentToken(revoking.token_id);
            setRevoking(null);
            tokens.reload();
          }}
        >
          <p>
            The token “{revoking.name || revoking.token_id}” will stop working immediately. Hosts already
            registered are not affected.
          </p>
        </ConfirmDialog>
      )}

      <section className="card" aria-labelledby="active-tokens-heading">
        <h2 id="active-tokens-heading">Active tokens</h2>
        {tokens.loading && <Loading label="Loading tokens…" />}
        {tokens.error && !tokens.data && <ErrorState message={errorMessage(tokens.error)} />}
        {tokens.data &&
          (tokens.data.length === 0 ? (
            <EmptyState title="No active enrollment tokens" />
          ) : (
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Projects</th>
                    <th>Created</th>
                    <th>Expires</th>
                    <th>
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {tokens.data.map((t) => (
                    <tr key={t.token_id} data-testid="token-row">
                      <td className="wrap-anywhere">
                        {t.name || <span className="text-muted">Unnamed</span>}
                      </td>
                      <td className="wrap-anywhere">
                        {t.project_ids.length ? t.project_ids.map(projectName).join(', ') : 'Any'}
                      </td>
                      <td title={formatDateTime(t.created_at, 'iso')}>{relativeTime(t.created_at)}</td>
                      <td title={formatDateTime(t.expires_at, 'iso')}>{formatDateTime(t.expires_at)}</td>
                      <td className="text-right">
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          onClick={() => setRevoking(t)}
                          aria-label={`Revoke ${t.name || t.token_id}`}
                        >
                          Revoke
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </section>
    </div>
  );
}

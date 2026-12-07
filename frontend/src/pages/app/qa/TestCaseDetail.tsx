import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router';
import { Dash } from '../../../components/Platform';
import { PriorityBadge, TestTypeLabel } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError } from '../../../services/apiClient';
import type { TestCase, TestCaseVersion, TestStep } from '../../../types/qa';
import { formatDateTime } from '../../../utils/format';
import { qaErrorMessage } from '../../../utils/qaLabels';
import { CaseForm } from './CaseForm';
import { qaLink, useQaProject } from './useQaProject';

export default function TestCaseDetail() {
  const [title, setTitle] = useState('Test case');
  useDocumentTitle(title);
  const { projectId } = useQaProject();
  return (
    <QaPage
      title={title}
      breadcrumb={
        <>
          <Link to={qaLink('/qa/cases', projectId)}>Test Cases</Link> / <span>{title}</span>
        </>
      }
    >
      <CaseBody onTitle={setTitle} />
    </QaPage>
  );
}

function CaseBody({ onTitle }: { onTitle: (t: string) => void }) {
  const api = useApi();
  const { caseId = '' } = useParams();
  const { projectId } = useQaProject();
  const state = useAutoRefresh(
    (signal) => api.qa.getCase(projectId, caseId, signal),
    `case:${projectId}:${caseId}`,
  );
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const [versionsKey, setVersionsKey] = useState(0);
  const name = state.data?.title;
  useEffect(() => {
    if (name) onTitle(name);
  }, [name, onTitle]);

  if (state.loading) return <Loading label="Loading test case…" />;
  if (!state.data) {
    if (state.error instanceof ApiError && state.error.status === 404) {
      return (
        <EmptyState title="Test case not found">
          <Link to={qaLink('/qa/cases', projectId)}>Back to test cases</Link>
        </EmptyState>
      );
    }
    return <ErrorState title="Could not load the test case" message={qaErrorMessage(state.error)} />;
  }
  const c = state.data;
  const archived = c.status === 'archived';

  async function archive() {
    if (!window.confirm(`Archive "${c.title}"? Past runs keep their recorded versions.`)) return;
    setNotice(null);
    try {
      await api.qa.archiveCase(projectId, c.case_id);
      setNotice({ kind: 'success', text: 'Test case archived.' });
      state.refresh();
    } catch (err) {
      setNotice({ kind: 'error', text: qaErrorMessage(err) });
    }
  }

  return (
    <>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-2">
          {!archived && (
            <button type="button" className="btn btn-secondary" onClick={() => setEditing((v) => !v)}>
              {editing ? 'Close editor' : 'Edit test case'}
            </button>
          )}
          {!archived && (
            <button type="button" className="btn btn-secondary" onClick={() => void archive()}>
              Archive
            </button>
          )}
        </div>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      {notice && <Notice kind={notice.kind}>{notice.text}</Notice>}
      {archived && <Notice kind="info">This test case is archived and read-only.</Notice>}

      {editing ? (
        <section className="card" aria-labelledby="edit-case-heading">
          <h2 id="edit-case-heading">Edit test case</h2>
          <p className="text-[0.85rem] text-muted">
            Changing the content creates version {c.current_version + 1}. Runs already started keep the
            version they recorded.
          </p>
          <CaseForm
            key={c.version}
            testCase={c}
            submitLabel="Save new version"
            onCancel={() => setEditing(false)}
            onSubmit={async (input) => {
              const saved = await api.qa.updateCase(projectId, c.case_id, input);
              setEditing(false);
              setNotice({ kind: 'success', text: `Saved. Current version is v${saved.current_version}.` });
              setVersionsKey((k) => k + 1);
              state.refresh();
            }}
          />
        </section>
      ) : (
        <CaseView testCase={c} projectId={projectId} />
      )}
      <VersionHistory
        projectId={projectId}
        caseId={c.case_id}
        currentVersion={c.current_version}
        reloadKey={`${versionsKey}:${c.current_version}`}
      />
    </>
  );
}

function CaseView({ testCase: c, projectId }: { testCase: TestCase; projectId: string }) {
  return (
    <div className="grid grid-cols-1 gap-x-5 xl:grid-cols-[3fr_2fr]">
      <section className="card min-w-0" aria-labelledby="case-content-heading">
        <h2 id="case-content-heading">Current version (v{c.current_version})</h2>
        <ContentView
          description={c.description}
          preconditions={c.preconditions}
          steps={c.steps}
          expected={c.expected_result}
        />
      </section>
      <section className="card min-w-0" aria-labelledby="case-details-heading">
        <h2 id="case-details-heading">Details</h2>
        <dl className="kv">
          <dt>Type</dt>
          <dd>
            <TestTypeLabel type={c.test_type} />
          </dd>
          <dt>Priority</dt>
          <dd>
            <PriorityBadge priority={c.priority} />
          </dd>
          <dt>Feature</dt>
          <dd>{c.feature || <Dash />}</dd>
          <dt>Tags</dt>
          <dd>{c.tags.length ? c.tags.join(', ') : <Dash />}</dd>
          <dt>Estimated</dt>
          <dd>{c.estimated_minutes ? `${c.estimated_minutes} min` : <Dash />}</dd>
          <dt>Requirements</dt>
          <dd>{c.requirements.length ? c.requirements.join(', ') : <Dash />}</dd>
          <dt>GitHub issues</dt>
          <dd>{c.github_issues.length ? c.github_issues.join(', ') : <Dash />}</dd>
          <dt>Repositories</dt>
          <dd>{c.repositories.length ? c.repositories.join(', ') : <Dash />}</dd>
          <dt>Source paths</dt>
          <dd>
            {c.source_paths.length ? (
              c.source_paths.map((p) => (
                <code key={p} className="mr-2 inline-block">
                  {p}
                </code>
              ))
            ) : (
              <Dash />
            )}
          </dd>
          <dt>Automated test</dt>
          <dd>
            {c.automated_test_id ? (
              <>
                <code className="wrap-anywhere">{c.automated_test_id}</code>{' '}
                <Link to={qaLink('/qa/automated', projectId)}>Automated results</Link>
              </>
            ) : (
              <Dash />
            )}
          </dd>
          <dt>Created</dt>
          <dd>
            {formatDateTime(c.created_at)}
            {c.created_by && ` by ${c.created_by}`}
          </dd>
          <dt>Updated</dt>
          <dd>{formatDateTime(c.updated_at)}</dd>
        </dl>
      </section>
    </div>
  );
}

function ContentView({
  description,
  preconditions,
  steps,
  expected,
}: {
  description?: string;
  preconditions?: string;
  steps: TestStep[];
  expected?: string;
}) {
  return (
    <>
      {description && <p className="whitespace-pre-wrap wrap-anywhere">{description}</p>}
      {preconditions && (
        <>
          <h3>Preconditions</h3>
          <p className="whitespace-pre-wrap wrap-anywhere">{preconditions}</p>
        </>
      )}
      <h3>Steps</h3>
      {steps.length === 0 ? (
        <p className="text-muted">No steps.</p>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-2 p-0" aria-label="Steps">
          {[...steps]
            .sort((a, b) => a.index - b.index)
            .map((s) => (
              <li key={s.index} className="rounded-control border border-line bg-elev px-3 py-2">
                <div className="whitespace-pre-wrap wrap-anywhere">
                  <strong>{s.index}.</strong> {s.instruction}
                </div>
                {s.expected_result && (
                  <div className="mt-1 text-[0.85rem] whitespace-pre-wrap text-muted wrap-anywhere">
                    Expected: {s.expected_result}
                  </div>
                )}
              </li>
            ))}
        </ol>
      )}
      {expected && (
        <>
          <h3 className="mt-3">Expected result</h3>
          <p className="whitespace-pre-wrap wrap-anywhere">{expected}</p>
        </>
      )}
    </>
  );
}

function VersionHistory({
  projectId,
  caseId,
  currentVersion,
  reloadKey,
}: {
  projectId: string;
  caseId: string;
  currentVersion: number;
  reloadKey: string;
}) {
  const api = useApi();
  const versions = useAutoRefresh(
    (signal) => api.qa.listCaseVersions(projectId, caseId, signal),
    `case-versions:${projectId}:${caseId}:${reloadKey}`,
    300_000,
  );
  const [selected, setSelected] = useState<TestCaseVersion | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function view(version: number) {
    setError(null);
    try {
      setSelected(await api.qa.getCaseVersion(projectId, caseId, version));
    } catch (err) {
      setError(qaErrorMessage(err));
    }
  }

  const list = [...(versions.data ?? [])].sort((a, b) => b.version - a.version);
  return (
    <section className="card" aria-labelledby="versions-heading">
      <h2 id="versions-heading">Version history</h2>
      {error && <Notice kind="error">{error}</Notice>}
      {versions.loading ? (
        <Loading label="Loading versions…" />
      ) : !versions.data ? (
        <p className="text-muted">Versions could not be loaded: {qaErrorMessage(versions.error)}</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-1.5 p-0" aria-label="Versions">
          {list.map((v) => (
            <li key={v.version} className="flex flex-wrap items-center justify-between gap-2">
              <span className="wrap-anywhere">
                <strong>v{v.version}</strong>
                {v.version === currentVersion && <span className="badge badge-info ml-1">Current</span>}{' '}
                <span className="text-[0.85rem] text-muted">
                  {formatDateTime(v.created_at)}
                  {v.created_by && ` by ${v.created_by}`}
                  {v.change_note && ` — ${v.change_note}`}
                </span>
              </span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                aria-label={`View version ${v.version}`}
                onClick={() => void view(v.version)}
              >
                View
              </button>
            </li>
          ))}
        </ul>
      )}
      {selected && (
        <div className="mt-4 rounded-card border border-line p-4" data-testid="version-view">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <h3 className="m-0">
              v{selected.version}: {selected.title}
            </h3>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => setSelected(null)}>
              Close
            </button>
          </div>
          <div className="mb-2 flex flex-wrap gap-1.5">
            <TestTypeLabel type={selected.test_type} />
            <PriorityBadge priority={selected.priority} />
          </div>
          <ContentView
            description={selected.description}
            preconditions={selected.preconditions}
            steps={selected.steps}
            expected={selected.expected_result}
          />
        </div>
      )}
    </section>
  );
}

import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useParams } from 'react-router';
import { OrchestratorNav } from '../../../components/orchestrator/OrchestratorNav';
import { PromptBodyEditor } from '../../../components/orchestrator/PromptBodyEditor';
import { PROMPT_KINDS } from '../../../components/orchestrator/constants';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { PageHeader } from '../../../components/Platform';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { ApiError, errorMessage } from '../../../services/apiClient';
import type { PromptTemplate, RenderedPrompt } from '../../../types/orchestrator';
import { formatDateTime, labelize } from '../../../utils/format';
import { ActionError, useLoader } from '../qa/pageKit';

export default function PromptTemplateDetail() {
  const { templateId = '' } = useParams();
  const api = useApi();
  const state = useLoader(
    (signal) => api.orchestrator.getPromptTemplate(templateId, signal),
    `tpl:${templateId}`,
  );
  useDocumentTitle(state.data?.name ?? 'Prompt template');

  if (state.loading) return <Loading label="Loading template…" />;
  if (!state.data) {
    if (state.error instanceof ApiError && state.error.status === 404) {
      return (
        <EmptyState title="Template not found">
          <Link to="/orchestrator/prompts">Back to templates</Link>
        </EmptyState>
      );
    }
    return <ErrorState message={errorMessage(state.error)} />;
  }
  const t = state.data;
  return (
    <div className="mx-auto max-w-[1280px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/orchestrator">Orchestrator</Link> /{' '}
            <Link to="/orchestrator/prompts">Prompt templates</Link> / <span>{t.name}</span>
          </>
        }
        title={
          <span className="flex flex-wrap items-center gap-3">
            {t.name} {t.builtin && <span className="badge badge-neutral">Built-in · read-only</span>}
          </span>
        }
        description={`${PROMPT_KINDS[t.kind as keyof typeof PROMPT_KINDS] ?? labelize(t.kind)} · version ${t.version}`}
      />
      <OrchestratorNav />
      {t.builtin ? (
        <BuiltinView template={t} />
      ) : (
        <Editor key={t.version} template={t} onSaved={state.setData} onReload={state.reload} />
      )}
      <RenderPreview template={t} />
      <Versions template={t} />
    </div>
  );
}

function BuiltinView({ template: t }: { template: PromptTemplate }) {
  const api = useApi();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  async function copy() {
    setBusy(true);
    setError(null);
    try {
      const created = await api.orchestrator.createPromptTemplate({
        name: `${t.name} (copy)`.slice(0, 200),
        kind: t.kind,
        body: t.body,
      });
      navigate(`/orchestrator/prompts/${encodeURIComponent(created.template_id)}`);
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }
  return (
    <section className="card" aria-labelledby="tpl-body">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="tpl-body" className="m-0">
          Body
        </h2>
        <button type="button" className="btn btn-primary" onClick={() => void copy()} disabled={busy}>
          {busy ? 'Copying…' : 'Copy to new'}
        </button>
      </div>
      <p className="text-[0.85rem] text-muted">
        Built-in templates cannot be edited. Copy it to make your own version.
      </p>
      <ActionError error={error} />
      <pre className="overflow-auto rounded-control border border-line p-3 text-[0.85rem] whitespace-pre-wrap wrap-anywhere">
        {t.body}
      </pre>
    </section>
  );
}

function Editor({
  template: t,
  onSaved,
  onReload,
}: {
  template: PromptTemplate;
  onSaved: (t: PromptTemplate) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [name, setName] = useState(t.name);
  const [body, setBody] = useState(t.body);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const dirty = name !== t.name || body !== t.body;

  async function save(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      const next = await api.orchestrator.updatePromptTemplate(t.template_id, {
        name: name.trim(),
        body,
        expected_version: t.version,
      });
      onSaved(next);
      setSaved(true);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="card" aria-label="Edit template" onSubmit={(e) => void save(e)}>
      <h2>Edit</h2>
      <div className="field">
        <label htmlFor="tpl-edit-name">Name</label>
        <input
          id="tpl-edit-name"
          required
          maxLength={200}
          value={name}
          onChange={(e) => setName(e.target.value)}
        />
      </div>
      <PromptBodyEditor value={body} onChange={setBody} />
      <ActionError error={error} onReload={onReload} />
      {saved && !dirty && <Notice kind="success">Saved as a new version.</Notice>}
      <button
        type="submit"
        className="btn btn-primary"
        disabled={busy || !dirty || !name.trim() || !body.trim()}
      >
        {busy ? 'Saving…' : 'Save new version'}
      </button>
    </form>
  );
}

function RenderPreview({ template: t }: { template: PromptTemplate }) {
  const api = useApi();
  const { projects } = useOrchestratorOptions();
  const [projectId, setProjectId] = useState('');
  const [taskId, setTaskId] = useState('');
  const tasks = useLoader(
    (signal) =>
      projectId
        ? api.work.listTasks(projectId, { limit: 100 }, signal).then((r) => r.data.items)
        : Promise.resolve([]),
    `preview-tasks:${projectId}`,
  );
  const [result, setResult] = useState<RenderedPrompt | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function preview(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      setResult(
        await api.orchestrator.renderPrompt(t.template_id, { project_id: projectId, task_id: taskId }),
      );
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="tpl-preview">
      <h2 id="tpl-preview">Preview against a task</h2>
      <p className="text-[0.85rem] text-muted">Renders the saved version of this template.</p>
      <form
        className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-end"
        onSubmit={(e) => void preview(e)}
      >
        <div className="field sm:min-w-[220px]">
          <label htmlFor="preview-project">Project</label>
          <select
            id="preview-project"
            required
            value={projectId}
            onChange={(e) => {
              setProjectId(e.target.value);
              setTaskId('');
            }}
          >
            <option value="">Choose…</option>
            {projects.map((p) => (
              <option key={p.project_id} value={p.project_id}>
                {p.name}
              </option>
            ))}
          </select>
        </div>
        <div className="field sm:min-w-[260px]">
          <label htmlFor="preview-task">Task</label>
          <select
            id="preview-task"
            required
            value={taskId}
            onChange={(e) => setTaskId(e.target.value)}
            disabled={!projectId}
          >
            <option value="">Choose…</option>
            {(tasks.data ?? []).map((task) => (
              <option key={task.task_id} value={task.task_id}>
                {task.key} — {task.title}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <button type="submit" className="btn btn-secondary" disabled={busy || !projectId || !taskId}>
            {busy ? 'Rendering…' : 'Render preview'}
          </button>
        </div>
      </form>
      <ActionError error={error} />
      {result && (
        <>
          {result.missing.length > 0 && (
            <div data-testid="missing-variables">
              <Notice kind="warning">
                <strong>Missing variables:</strong> {result.missing.map((m) => `{{${m}}}`).join(', ')}
              </Notice>
            </div>
          )}
          <pre
            data-testid="rendered-prompt"
            className="mt-2 max-h-[60vh] overflow-auto rounded-control border border-line p-3 text-[0.85rem] whitespace-pre-wrap wrap-anywhere"
          >
            {result.prompt}
          </pre>
        </>
      )}
    </section>
  );
}

function Versions({ template: t }: { template: PromptTemplate }) {
  const api = useApi();
  const versions = useLoader(
    (signal) => api.orchestrator.listPromptVersions(t.template_id, signal),
    `tpl-versions:${t.template_id}:${t.version}`,
  );
  return (
    <section className="card" aria-labelledby="tpl-versions">
      <h2 id="tpl-versions">Versions</h2>
      {versions.loading && <Loading label="Loading versions…" />}
      {versions.error && !versions.data && (
        <Notice kind="error">Versions could not be loaded: {errorMessage(versions.error)}</Notice>
      )}
      {versions.data &&
        (versions.data.length === 0 ? (
          <p className="text-muted">No earlier versions.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {versions.data.map((v) => (
              <li key={v.version} data-testid="template-version">
                <details>
                  <summary className="cursor-pointer">
                    Version {v.version} · {formatDateTime(v.updated_at)}
                    {v.version === t.version ? ' (current)' : ''}
                  </summary>
                  <pre className="mt-2 overflow-auto rounded-control border border-line p-3 text-[0.8rem] whitespace-pre-wrap wrap-anywhere">
                    {v.body}
                  </pre>
                </details>
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}

import { useState, type FormEvent } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { ExecutionBanners } from '../../../components/orchestrator/ExecutionBanners';
import { OrchestratorNav } from '../../../components/orchestrator/OrchestratorNav';
import { useOrchestratorOptions } from '../../../components/orchestrator/useOrchestratorOptions';
import { PageHeader } from '../../../components/Platform';
import { Notice } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { ExecutionJob, RenderedPrompt } from '../../../types/orchestrator';
import { localInputToIso } from '../../../utils/format';
import { providerLabel, roleLabel } from '../../../utils/orchestratorLabels';
import { ActionError, useLoader } from '../qa/pageKit';

export default function NewJob() {
  useDocumentTitle('New job');
  const api = useApi();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const projectId = params.get('project') ?? '';
  const taskId = params.get('task') ?? '';
  const options = useOrchestratorOptions({ profiles: true });
  const tasks = useLoader(
    (signal) =>
      projectId
        ? api.work.listTasks(projectId, { limit: 100 }, signal).then((r) => r.data.items)
        : Promise.resolve([]),
    `tasks:${projectId}`,
  );
  const templates = useLoader((signal) => api.orchestrator.listPromptTemplates(signal), 'prompt-templates');

  const [profileId, setProfileId] = useState('');
  const [templateId, setTemplateId] = useState('');
  const [constraints, setConstraints] = useState('');
  const [prompt, setPrompt] = useState('');
  const [rendered, setRendered] = useState<RenderedPrompt | null>(null);
  const [baseBranch, setBaseBranch] = useState('');
  const [targetBranch, setTargetBranch] = useState('');
  const [scheduledAt, setScheduledAt] = useState('');
  const [busy, setBusy] = useState<'render' | 'create' | 'submit' | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [draft, setDraft] = useState<ExecutionJob | null>(null);

  const setParam = (key: 'project' | 'task', value: string) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value) next.set(key, value);
        else next.delete(key);
        if (key === 'project') next.delete('task');
        return next;
      },
      { replace: true },
    );

  const profiles = options.profiles.filter(
    (p) => p.enabled && (p.project_ids.length === 0 || !projectId || p.project_ids.includes(projectId)),
  );
  const taskList = tasks.data ?? [];

  async function render() {
    if (!templateId || !projectId || !taskId) return;
    setBusy('render');
    setError(null);
    try {
      const res = await api.orchestrator.renderPrompt(templateId, {
        project_id: projectId,
        task_id: taskId,
        agent_profile_id: profileId || undefined,
        constraints: constraints.trim() || undefined,
      });
      setRendered(res);
      setPrompt(res.prompt);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  }

  async function create(e: FormEvent) {
    e.preventDefault();
    setBusy('create');
    setError(null);
    try {
      const job = await api.orchestrator.createJob(projectId, taskId, {
        agent_profile_id: profileId,
        template_id: templateId || undefined,
        prompt,
        base_branch: baseBranch.trim() || undefined,
        target_branch: targetBranch.trim() || undefined,
        scheduled_at: localInputToIso(scheduledAt),
      });
      setDraft(job);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(null);
    }
  }

  async function submit() {
    if (!draft) return;
    setBusy('submit');
    setError(null);
    try {
      const job = await api.orchestrator.submitJob(draft.job_id);
      navigate(`/orchestrator/jobs/${encodeURIComponent(job.job_id)}`);
    } catch (err) {
      setError(err);
      setBusy(null);
    }
  }

  const canRender = !!(projectId && taskId && templateId) && !draft;
  const canCreate = !!(projectId && taskId && profileId && prompt.trim()) && !draft;

  return (
    <div className="mx-auto max-w-[1100px]">
      <PageHeader
        breadcrumb={
          <>
            <Link to="/orchestrator">Orchestrator</Link> / <span>New job</span>
          </>
        }
        title="New job"
        description="Choose a task and an agent profile, render a prompt from a template, review and edit it, then save a draft and submit it for approval."
      />
      <OrchestratorNav />
      <ExecutionBanners />
      <form className="card" onSubmit={(e) => void create(e)} aria-label="New job">
        <fieldset disabled={!!draft} className="m-0 border-0 p-0">
          <div className="grid gap-x-4 sm:grid-cols-2">
            <div className="field">
              <label htmlFor="job-project">Project</label>
              <select
                id="job-project"
                required
                value={projectId}
                onChange={(e) => setParam('project', e.target.value)}
              >
                <option value="">Choose a project…</option>
                {options.projects.map((p) => (
                  <option key={p.project_id} value={p.project_id}>
                    {p.name}
                  </option>
                ))}
                {projectId && !options.projects.some((p) => p.project_id === projectId) && (
                  <option value={projectId}>{projectId}</option>
                )}
              </select>
            </div>
            <div className="field">
              <label htmlFor="job-task">Task</label>
              <select
                id="job-task"
                required
                value={taskId}
                onChange={(e) => setParam('task', e.target.value)}
                disabled={!projectId}
              >
                <option value="">{tasks.loading && projectId ? 'Loading tasks…' : 'Choose a task…'}</option>
                {taskList.map((t) => (
                  <option key={t.task_id} value={t.task_id}>
                    {t.key} — {t.title}
                  </option>
                ))}
                {taskId && !taskList.some((t) => t.task_id === taskId) && (
                  <option value={taskId}>{taskId}</option>
                )}
              </select>
              {tasks.error && (
                <small className="text-bad">Tasks could not be loaded: {errorMessage(tasks.error)}</small>
              )}
            </div>
            <div className="field">
              <label htmlFor="job-profile">Agent profile</label>
              <select
                id="job-profile"
                required
                value={profileId}
                onChange={(e) => setProfileId(e.target.value)}
              >
                <option value="">Choose an agent profile…</option>
                {profiles.map((p) => (
                  <option key={p.agent_profile_id} value={p.agent_profile_id}>
                    {p.name} — {roleLabel(p.role)}, {providerLabel(p.provider)}
                  </option>
                ))}
              </select>
              {options.profiles.length === 0 && (
                <small className="text-muted">
                  No agent profiles yet. <Link to="/agents/profiles">Create one</Link>.
                </small>
              )}
            </div>
            <div className="field">
              <label htmlFor="job-template">Prompt template</label>
              <select id="job-template" value={templateId} onChange={(e) => setTemplateId(e.target.value)}>
                <option value="">Choose a template…</option>
                {(templates.data ?? []).map((t) => (
                  <option key={t.template_id} value={t.template_id}>
                    {t.name}
                    {/* Built-in names already end with "(built-in)"; never show it twice. */}
                    {t.builtin && !t.name.endsWith('(built-in)') ? ' (built-in)' : ''}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="field">
            <label htmlFor="job-constraints">Additional constraints (optional)</label>
            <textarea
              id="job-constraints"
              rows={2}
              maxLength={2000}
              value={constraints}
              onChange={(e) => setConstraints(e.target.value)}
            />
          </div>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => void render()}
            disabled={!canRender || busy !== null}
          >
            {busy === 'render' ? 'Rendering…' : 'Render prompt'}
          </button>

          {rendered && rendered.missing.length > 0 && (
            <div className="mt-3" data-testid="missing-variables">
              <Notice kind="warning">
                <strong>Missing variables:</strong> {rendered.missing.map((m) => `{{${m}}}`).join(', ')}. They
                have no value for this task and were left empty. Fill in the task or edit the prompt below.
              </Notice>
            </div>
          )}

          <div className="field mt-3">
            <label htmlFor="job-prompt">Prompt (plain text, sent exactly as written)</label>
            <textarea
              id="job-prompt"
              rows={16}
              className="font-mono"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              spellCheck={false}
            />
          </div>

          <div className="grid gap-x-4 sm:grid-cols-3">
            <div className="field">
              <label htmlFor="job-base">Base branch (optional)</label>
              <input
                id="job-base"
                maxLength={255}
                value={baseBranch}
                onChange={(e) => setBaseBranch(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="job-target">Target branch (optional)</label>
              <input
                id="job-target"
                maxLength={255}
                value={targetBranch}
                onChange={(e) => setTargetBranch(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="job-schedule">Run not before (optional)</label>
              <input
                id="job-schedule"
                type="datetime-local"
                value={scheduledAt}
                onChange={(e) => setScheduledAt(e.target.value)}
              />
            </div>
          </div>
          <button type="submit" className="btn btn-primary" disabled={!canCreate || busy !== null}>
            {busy === 'create' ? 'Saving…' : 'Create draft'}
          </button>
        </fieldset>
        <ActionError error={error} />
        {draft && (
          <div className="mt-4" data-testid="draft-created">
            <Notice kind="success">
              Draft saved.{' '}
              <Link to={`/orchestrator/jobs/${encodeURIComponent(draft.job_id)}`}>Open the draft</Link> or
              submit it for approval now.
            </Notice>
            <button
              type="button"
              className="btn btn-primary mt-2"
              onClick={() => void submit()}
              disabled={busy !== null}
            >
              {busy === 'submit' ? 'Submitting…' : 'Submit for approval'}
            </button>
          </div>
        )}
      </form>
    </div>
  );
}

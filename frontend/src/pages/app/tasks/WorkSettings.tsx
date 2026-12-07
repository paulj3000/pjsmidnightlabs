/**
 * Project workflow policy. A policy can only remove transitions from the default workflow (or let
 * completion skip verification); it can never add arbitrary edges. Verification and completion always
 * need an authenticated user request.
 */
import { useState, type FormEvent } from 'react';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { TaskActionError } from '../../../components/tasks/TaskError';
import {
  AccountWipLimits,
  CapabilityGroupsEditor,
  fromGroupDrafts,
  isLimit,
  toGroupDrafts,
} from '../../../components/tasks/WipSettingsSections';
import { TaskPage } from '../../../components/tasks/TaskPage';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { TaskStatus, WorkSettings as Settings } from '../../../types/work';
import { formatDateTime } from '../../../utils/format';
import { DEFAULT_TRANSITIONS, TASK_STATUS_LABELS } from '../../../utils/taskLabels';
import { TextAreaField, lines, useLoader } from '../qa/pageKit';
import { useQaProject } from '../qa/useQaProject';

const WIP_STATUSES: TaskStatus[] = (Object.keys(TASK_STATUS_LABELS) as TaskStatus[]).filter(
  (s) => !['backlog', 'completed', 'cancelled', 'archived'].includes(s),
);

export default function WorkSettings() {
  useDocumentTitle('Workflow settings');
  const { projectId } = useQaProject();
  return (
    <TaskPage
      title="Workflow settings"
      description="Project policy for task status changes, dependencies and work-in-progress limits."
    >
      <SettingsBody key={projectId} projectId={projectId} />
    </TaskPage>
  );
}

function SettingsBody({ projectId }: { projectId: string }) {
  const api = useApi();
  const { data, error, loading, reload, setData } = useLoader(
    (signal) => api.work.getSettings(projectId, signal),
    projectId,
  );
  const [saved, setSaved] = useState(false);
  if (loading) return <Loading label="Loading workflow settings…" />;
  if (error && !data) return <ErrorState title="Could not load settings" message={errorMessage(error)} />;
  if (!data) return null;
  return (
    <>
      <SettingsForm
        key={data.version}
        projectId={projectId}
        settings={data}
        saved={saved}
        onSaved={(s) => {
          setSaved(true);
          setData(s);
        }}
        onReload={reload}
      />
      <div className="mt-4 max-w-[960px]">
        <AccountWipLimits />
      </div>
    </>
  );
}

function SettingsForm({
  projectId,
  settings,
  saved,
  onSaved,
  onReload,
}: {
  projectId: string;
  settings: Settings;
  saved: boolean;
  onSaved: (s: Settings) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const [requireVerification, setRequireVerification] = useState(
    settings.require_verification_before_completion,
  );
  const [allowOverride, setAllowOverride] = useState(settings.allow_dependency_override);
  const [requireCriteria, setRequireCriteria] = useState(settings.require_acceptance_criteria_for_qa);
  const [disabled, setDisabled] = useState<Set<string>>(
    new Set((settings.disabled_transitions ?? []).map(([a, b]) => `${a}>${b}`)),
  );
  const [wip, setWip] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(settings.wip_limits ?? {}).map(([k, v]) => [k, String(v)])),
  );
  const [projectWip, setProjectWip] = useState(
    settings.project_wip_limit ? String(settings.project_wip_limit) : '',
  );
  const [allowWipOverride, setAllowWipOverride] = useState(!!settings.allow_wip_override);
  const [groups, setGroups] = useState(() => toGroupDrafts(settings.capability_groups));
  const [subsystems, setSubsystems] = useState((settings.subsystems ?? []).join('\n'));
  const [components, setComponents] = useState((settings.components ?? []).join('\n'));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const wipInvalid =
    Object.values(wip).some((v) => !isLimit(v)) ||
    !isLimit(projectWip) ||
    groups.some(
      (g) => !isLimit(g.limit) || (g.name.trim() !== '' && !g.capability.trim() && !g.agents.trim()),
    );

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (wipInvalid) return;
    setBusy(true);
    setError(null);
    try {
      const wipLimits: Partial<Record<TaskStatus, number>> = {};
      for (const [k, v] of Object.entries(wip)) if (v.trim() !== '') wipLimits[k as TaskStatus] = Number(v);
      const result = await api.work.updateSettings(projectId, {
        require_verification_before_completion: requireVerification,
        allow_dependency_override: allowOverride,
        require_acceptance_criteria_for_qa: requireCriteria,
        disabled_transitions: [...disabled].map((k) => k.split('>') as [TaskStatus, TaskStatus]),
        wip_limits: wipLimits,
        project_wip_limit: projectWip.trim() ? Number(projectWip) : null,
        allow_wip_override: allowWipOverride,
        capability_groups: fromGroupDrafts(groups),
        subsystems: lines(subsystems),
        components: lines(components),
        expected_version: settings.version,
      });
      onSaved(result);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  const toggleEdge = (key: string, allowed: boolean) =>
    setDisabled((prev) => {
      const next = new Set(prev);
      if (allowed) next.delete(key);
      else next.add(key);
      return next;
    });

  return (
    <form onSubmit={submit} className="flex max-w-[960px] flex-col gap-4">
      <section className="card" aria-labelledby="policy-h">
        <h2 id="policy-h">Policy</h2>
        <label className="mb-2 flex items-start gap-2">
          <input
            type="checkbox"
            checked={requireVerification}
            onChange={(e) => setRequireVerification(e.target.checked)}
          />
          <span>
            Require QA verification before completion
            <small className="block text-muted">
              When off, a task can also be completed straight from “Ready for QA”. Completion still needs a
              user.
            </small>
          </span>
        </label>
        <label className="mb-2 flex items-start gap-2">
          <input
            type="checkbox"
            checked={requireCriteria}
            onChange={(e) => setRequireCriteria(e.target.checked)}
          />
          <span>Require at least one acceptance criterion before “Ready for QA”</span>
        </label>
        <label className="mb-2 flex items-start gap-2">
          <input
            type="checkbox"
            checked={allowOverride}
            onChange={(e) => setAllowOverride(e.target.checked)}
          />
          <span>
            Allow overriding incomplete prerequisites
            <small className="block text-muted">
              Every override needs a reason and is recorded in the audit log.
            </small>
          </span>
        </label>
      </section>

      <section className="card" aria-labelledby="transitions-h">
        <h2 id="transitions-h">Allowed status changes</h2>
        <p className="text-[0.88rem] text-muted">
          Untick a change to remove it from this project’s workflow. Changes outside the default workflow
          cannot be added.
        </p>
        <div className="grid gap-3 md:grid-cols-2">
          {(Object.keys(DEFAULT_TRANSITIONS) as TaskStatus[]).map((from) => (
            <fieldset key={from} className="rounded-control border border-line p-2">
              <legend className="px-1 font-semibold">From {TASK_STATUS_LABELS[from]}</legend>
              <div className="flex flex-col gap-0.5">
                {DEFAULT_TRANSITIONS[from].map((to) => {
                  const key = `${from}>${to}`;
                  return (
                    <label key={key} className="flex items-center gap-2 text-[0.88rem]">
                      <input
                        type="checkbox"
                        checked={!disabled.has(key)}
                        aria-label={`Allow ${TASK_STATUS_LABELS[from]} to ${TASK_STATUS_LABELS[to]}`}
                        onChange={(e) => toggleEdge(key, e.target.checked)}
                      />
                      {TASK_STATUS_LABELS[to]}
                    </label>
                  );
                })}
              </div>
            </fieldset>
          ))}
        </div>
      </section>

      <section className="card" aria-labelledby="wip-h">
        <h2 id="wip-h">Work-in-progress limits</h2>
        <p className="text-[0.88rem] text-muted">
          Enforced when a task changes status, is created or is assigned, and when a job is dispatched. A
          request over a limit is refused with the limit and the current count. Leave empty for no limit.
        </p>
        <h3 className="text-[1rem]">Kanban stages</h3>
        <div className="grid gap-x-4 sm:grid-cols-3">
          {WIP_STATUSES.map((s) => (
            <div className="field" key={s}>
              <label htmlFor={`wip-${s}`}>{TASK_STATUS_LABELS[s]}</label>
              <input
                id={`wip-${s}`}
                type="number"
                min={1}
                step={1}
                value={wip[s] ?? ''}
                onChange={(e) => setWip((prev) => ({ ...prev, [s]: e.target.value }))}
              />
            </div>
          ))}
        </div>
        <h3 className="text-[1rem]">Project and groups</h3>
        <div className="grid gap-x-4 sm:grid-cols-3">
          <div className="field">
            <label htmlFor="wip-project">Tasks in progress in the project</label>
            <input
              id="wip-project"
              type="number"
              min={1}
              step={1}
              value={projectWip}
              onChange={(e) => setProjectWip(e.target.value)}
            />
          </div>
        </div>
        <label className="mb-2 flex items-start gap-2">
          <input
            type="checkbox"
            checked={allowWipOverride}
            onChange={(e) => setAllowWipOverride(e.target.checked)}
          />
          <span>
            Allow users to override WIP limits
            <small className="block text-muted">
              An override needs a reason and is recorded in the task history and the audit log. Agents, GitHub
              events and automatic dispatch never override.
            </small>
          </span>
        </label>
        <CapabilityGroupsEditor groups={groups} onChange={setGroups} />
        {wipInvalid && (
          <p className="text-bad">
            Limits must be whole numbers of 1 or more, and every capability group needs a tag or an agent.
          </p>
        )}
      </section>

      <section className="card" aria-labelledby="taxonomy-h">
        <h2 id="taxonomy-h">Subsystems and components</h2>
        <div className="grid gap-x-4 sm:grid-cols-2">
          <TextAreaField
            label="Subsystems"
            hint="One per line."
            value={subsystems}
            onChange={(e) => setSubsystems(e.target.value)}
          />
          <TextAreaField
            label="Components"
            hint="One per line."
            value={components}
            onChange={(e) => setComponents(e.target.value)}
          />
        </div>
      </section>

      <TaskActionError error={error} onReload={onReload} />
      {saved && <Notice kind="success">Workflow settings saved.</Notice>}
      <div className="flex flex-wrap items-center gap-3">
        <button type="submit" className="btn btn-primary" disabled={busy || wipInvalid}>
          Save settings
        </button>
        <span className="text-[0.85rem] text-muted">
          Version {settings.version}
          {settings.updated_at ? ` · updated ${formatDateTime(settings.updated_at)}` : ''}
          {settings.updated_by ? ` by ${settings.updated_by}` : ''}
        </span>
      </div>
    </form>
  );
}

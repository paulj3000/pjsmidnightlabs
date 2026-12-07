/**
 * Create/edit forms for agent profiles and execution profiles. The website never sends command strings:
 * an execution profile names one of the fixed COMMAND_TEMPLATES and only the parameters that template
 * accepts. Permission-bypass options do not exist in the schema.
 */
import { useEffect, useId, useState, type FormEvent, type ReactNode } from 'react';
import { useApi } from '../../services/ApiContext';
import {
  AGENT_ROLES,
  COMMAND_TEMPLATES,
  MODEL_PROVIDERS,
  type AgentProfile,
  type AgentProfileInput,
  type ExecutionProfile,
  type ExecutionProfileInput,
  type Host,
  type ModelProvider,
  type ProviderId,
} from '../../types/orchestrator';
import type { Project } from '../../types/platform';
import {
  APPROVAL_POLICY_LABELS,
  BRANCH_STRATEGY_LABELS,
  COMMAND_TEMPLATE_LABELS,
  MODEL_PROVIDER_LABELS,
  PROVIDERS,
  PROVIDER_LABELS,
  ROLE_LABELS,
} from '../../utils/orchestratorLabels';
import { Field } from '../Form';
import { Notice } from '../States';
import { ActionError, SelectField, TextAreaField, lines } from '../../pages/app/qa/pageKit';

/** Environment variable *names* only (values never leave the host). */
export const ENV_NAME_RE = /^[A-Z][A-Z0-9_]{0,63}$/;
const ENV_DENYLIST = new Set([
  'AWS_ACCESS_KEY_ID',
  'AWS_SECRET_ACCESS_KEY',
  'AWS_SESSION_TOKEN',
  'PML_HOST_CREDENTIAL',
]);
const REPO_RE = /^[A-Za-z0-9_.-]{1,100}\/[A-Za-z0-9_.-]{1,100}$/;
/** OpenCode shell command patterns (mirrors backend SHELL_PATTERN_RE: no shell metacharacters). */
const SHELL_PATTERN_RE = /^[A-Za-z0-9][A-Za-z0-9 ._:/=@*+,-]{0,199}$/;
const TOOL_RE = /^[A-Za-z][A-Za-z0-9_]{0,63}(?:\([A-Za-z0-9 _.:*/=@-]{1,120}\))?$/;

// eslint-disable-next-line react-refresh/only-export-components
export function envNameErrors(names: string[]): string[] {
  const errors: string[] = [];
  for (const name of names) {
    if (!ENV_NAME_RE.test(name))
      errors.push(`“${name}” is not a valid variable name (use A–Z, 0–9 and _; start with a letter).`);
    else if (ENV_DENYLIST.has(name)) errors.push(`“${name}” can never be passed to an agent.`);
  }
  return errors;
}

const csv = (value: string) => [
  ...new Set(
    value
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean),
  ),
];

function useReferenceData() {
  const api = useApi();
  const [hosts, setHosts] = useState<Host[]>([]);
  const [execProfiles, setExecProfiles] = useState<ExecutionProfile[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    const s = controller.signal;
    api.orchestrator.listHosts(s).then(setHosts, () => undefined);
    api.orchestrator.listExecutionProfiles(s).then(setExecProfiles, () => undefined);
    api.listProjects({ limit: 100, sort: 'name' }, s).then(
      (r) => setProjects(r.data.items),
      () => undefined,
    );
    return () => controller.abort();
  }, [api]);
  return { hosts, execProfiles, projects };
}

function Checkboxes({
  legend,
  hint,
  options,
  value,
  onChange,
}: {
  legend: string;
  hint?: ReactNode;
  options: Array<{ value: string; label: string }>;
  value: string[];
  onChange: (v: string[]) => void;
}) {
  return (
    <fieldset className="field">
      <legend>{legend}</legend>
      {hint && <p className="text-[0.85rem] text-muted">{hint}</p>}
      {options.length === 0 ? (
        <p className="text-muted">None available.</p>
      ) : (
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {options.map((o) => (
            <label key={o.value} className="inline-flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={value.includes(o.value)}
                onChange={(e) =>
                  onChange(e.target.checked ? [...value, o.value] : value.filter((x) => x !== o.value))
                }
              />
              <span className="wrap-anywhere">{o.label}</span>
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}

// ---------------------------------------------------------------- agent profile

interface AgentDraft {
  name: string;
  description: string;
  role: string;
  provider: ProviderId;
  host_id: string;
  execution_profile_id: string;
  model: string;
  /** '' = derive from the runtime and model. */
  model_provider: '' | ModelProvider;
  project_ids: string[];
  repositories: string;
  languages: string;
  capabilities: string;
  max_duration_seconds: string;
  max_concurrent: string;
  max_cost_usd: string;
  branch_strategy: AgentProfile['branch_strategy'];
  env_refs: string;
  approval_policy: AgentProfile['approval_policy'];
  reporting_agent_id: string;
  enabled: boolean;
}

function agentDraft(p?: AgentProfile): AgentDraft {
  return {
    name: p?.name ?? '',
    description: p?.description ?? '',
    role: p?.role ?? 'general_purpose',
    provider: p?.provider ?? 'simulated',
    host_id: p?.host_id ?? '',
    execution_profile_id: p?.execution_profile_id ?? '',
    model: p?.model ?? '',
    model_provider: p?.model_provider_source === 'configured' && p.model_provider ? p.model_provider : '',
    project_ids: p?.project_ids ?? [],
    repositories: (p?.repositories ?? []).join('\n'),
    languages: (p?.languages ?? []).join(', '),
    capabilities: (p?.capabilities ?? []).join(', '),
    max_duration_seconds: String(p?.max_duration_seconds ?? 3600),
    max_concurrent: String(p?.max_concurrent ?? 1),
    max_cost_usd: p?.max_cost_usd != null ? String(p.max_cost_usd) : '',
    branch_strategy: p?.branch_strategy ?? 'task_branch',
    env_refs: (p?.env_refs ?? []).join('\n'),
    approval_policy: p?.approval_policy ?? 'always',
    reporting_agent_id: p?.reporting_agent_id ?? '',
    enabled: p?.enabled ?? true,
  };
}

export function AgentProfileForm({
  profile,
  submitLabel,
  onSubmit,
  onReload,
  onCancel,
}: {
  profile?: AgentProfile;
  submitLabel: string;
  onSubmit: (input: AgentProfileInput) => Promise<unknown>;
  onReload?: () => void;
  onCancel?: () => void;
}) {
  const { hosts, execProfiles, projects } = useReferenceData();
  const [d, setD] = useState<AgentDraft>(() => agentDraft(profile));
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof AgentDraft>(key: K, value: AgentDraft[K]) =>
    setD((prev) => ({ ...prev, [key]: value }));

  const envNames = lines(d.env_refs);
  const envErrors = envNameErrors(envNames);
  const matchingExec = execProfiles.filter((e) => e.provider === d.provider);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const issues: string[] = [];
    if (!d.name.trim()) issues.push('Name is required.');
    issues.push(...envErrors);
    if (d.provider === 'opencode' && d.model.trim() && !d.model.includes('/'))
      issues.push(
        'OpenCode models must be given as provider/model, for example anthropic/claude-sonnet-5-5.',
      );
    const repos = lines(d.repositories);
    for (const r of repos) if (!REPO_RE.test(r)) issues.push(`“${r}” is not an owner/name repository.`);
    const duration = Number(d.max_duration_seconds);
    if (!Number.isInteger(duration) || duration < 60)
      issues.push('Maximum duration must be at least 60 seconds.');
    const concurrent = Number(d.max_concurrent);
    if (!Number.isInteger(concurrent) || concurrent < 1 || concurrent > 32)
      issues.push('Concurrent executions must be between 1 and 32.');
    let cost: number | null = null;
    if (d.max_cost_usd.trim()) {
      cost = Number(d.max_cost_usd);
      if (!Number.isFinite(cost) || cost <= 0 || cost > 10000)
        issues.push('Cost limit must be between 0 and 10000.');
    }
    setProblems(issues);
    if (issues.length) return;
    const input: AgentProfileInput = {
      name: d.name.trim(),
      description: d.description.trim() || null,
      role: d.role as AgentProfile['role'],
      provider: d.provider,
      host_id: d.host_id || null,
      execution_profile_id: d.execution_profile_id || null,
      model: d.model.trim() || null,
      project_ids: d.project_ids,
      repositories: repos,
      languages: csv(d.languages),
      capabilities: csv(d.capabilities),
      max_duration_seconds: duration,
      max_concurrent: concurrent,
      max_cost_usd: cost,
      branch_strategy: d.branch_strategy,
      env_refs: envNames,
      approval_policy: d.approval_policy,
      reporting_agent_id: d.reporting_agent_id.trim() || null,
      enabled: d.enabled,
    };
    // Sent only when chosen (or cleared after being configured), so older payloads stay unchanged.
    if (d.model_provider || profile?.model_provider_source === 'configured')
      input.model_provider = d.model_provider || null;
    if (profile) input.expected_version = profile.version;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(input);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} noValidate data-testid="agent-profile-form">
      <ActionError error={error} onReload={onReload} />
      {problems.length > 0 && (
        <Notice kind="error">
          <ul className="m-0 pl-4">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Notice>
      )}
      <div className="grid grid-cols-1 gap-x-4 md:grid-cols-2">
        <Field
          label="Name"
          value={d.name}
          maxLength={120}
          required
          onChange={(e) => set('name', e.target.value)}
        />
        <SelectField
          label="Role"
          value={d.role}
          onChange={(e) => set('role', e.target.value)}
          options={AGENT_ROLES.map((r) => ({ value: r, label: ROLE_LABELS[r] }))}
        />
        <SelectField
          label="Runtime (coding agent)"
          value={d.provider}
          onChange={(e) => {
            set('provider', e.target.value as ProviderId);
            set('execution_profile_id', '');
          }}
          options={PROVIDERS.map((p) => ({ value: p, label: PROVIDER_LABELS[p] }))}
        />
        <SelectField
          label="Execution profile"
          value={d.execution_profile_id}
          onChange={(e) => set('execution_profile_id', e.target.value)}
          hint="Only profiles for the selected runtime are listed."
          options={[
            { value: '', label: 'None' },
            ...matchingExec.map((x) => ({ value: x.execution_profile_id, label: x.name })),
            ...(d.execution_profile_id &&
            !matchingExec.some((x) => x.execution_profile_id === d.execution_profile_id)
              ? [{ value: d.execution_profile_id, label: d.execution_profile_id }]
              : []),
          ]}
        />
        <SelectField
          label="Host"
          value={d.host_id}
          onChange={(e) => set('host_id', e.target.value)}
          options={[
            { value: '', label: 'Any eligible host' },
            ...hosts.map((h) => ({ value: h.host_id, label: h.display_name })),
            ...(d.host_id && !hosts.some((h) => h.host_id === d.host_id)
              ? [{ value: d.host_id, label: d.host_id }]
              : []),
          ]}
        />
        <Field
          label="Model (optional)"
          value={d.model}
          maxLength={100}
          hint={
            d.provider === 'opencode'
              ? 'provider/model, for example anthropic/claude-sonnet-5-5. Overrides the execution profile.'
              : "Overrides the execution profile's model."
          }
          onChange={(e) => set('model', e.target.value)}
        />
        <SelectField
          label="Model provider"
          value={d.model_provider}
          onChange={(e) => set('model_provider', e.target.value as AgentDraft['model_provider'])}
          hint="The AI model provider, separate from the runtime. Derived from the runtime and model when not set."
          options={[
            {
              value: '',
              label:
                profile?.model_provider_source === 'derived' && profile.model_provider
                  ? `Derived (${MODEL_PROVIDER_LABELS[profile.model_provider]})`
                  : 'Derived',
            },
            ...MODEL_PROVIDERS.map((m) => ({ value: m, label: MODEL_PROVIDER_LABELS[m] })),
          ]}
        />
      </div>
      {d.provider === 'opencode' && <OpenCodeNotice />}
      <TextAreaField
        label="Description"
        value={d.description}
        maxLength={2000}
        onChange={(e) => set('description', e.target.value)}
      />
      <Checkboxes
        legend="Projects"
        hint="Projects this agent may work on."
        options={projects.map((p) => ({ value: p.project_id, label: p.name }))}
        value={d.project_ids}
        onChange={(v) => set('project_ids', v)}
      />
      <div className="grid grid-cols-1 gap-x-4 md:grid-cols-2">
        <TextAreaField
          label="Repositories (owner/name, one per line)"
          value={d.repositories}
          onChange={(e) => set('repositories', e.target.value)}
        />
        <TextAreaField
          label="Environment variable names (one per line)"
          hint="Names only, e.g. GITHUB_TOKEN. Values stay on the host and are never sent to Midnight Labs."
          value={d.env_refs}
          aria-invalid={envErrors.length > 0}
          onChange={(e) => set('env_refs', e.target.value)}
        />
        <Field
          label="Languages"
          hint="Comma-separated"
          value={d.languages}
          onChange={(e) => set('languages', e.target.value)}
        />
        <Field
          label="Capabilities"
          hint="Comma-separated"
          value={d.capabilities}
          onChange={(e) => set('capabilities', e.target.value)}
        />
        <Field
          label="Maximum duration (seconds)"
          type="number"
          min={60}
          value={d.max_duration_seconds}
          onChange={(e) => set('max_duration_seconds', e.target.value)}
        />
        <Field
          label="Concurrent executions"
          type="number"
          min={1}
          max={32}
          value={d.max_concurrent}
          onChange={(e) => set('max_concurrent', e.target.value)}
        />
        <Field
          label="Cost limit in USD (optional)"
          type="number"
          min={0}
          step="0.01"
          value={d.max_cost_usd}
          onChange={(e) => set('max_cost_usd', e.target.value)}
        />
        <SelectField
          label="Branch strategy"
          value={d.branch_strategy}
          onChange={(e) => set('branch_strategy', e.target.value as AgentDraft['branch_strategy'])}
          options={Object.entries(BRANCH_STRATEGY_LABELS).map(([value, label]) => ({ value, label }))}
        />
        <SelectField
          label="Approval policy"
          value={d.approval_policy}
          onChange={(e) => set('approval_policy', e.target.value as AgentDraft['approval_policy'])}
          options={Object.entries(APPROVAL_POLICY_LABELS).map(([value, label]) => ({ value, label }))}
        />
        <Field
          label="Reporting agent ID (optional)"
          hint="Links this profile to an existing monitoring agent (agt_…)."
          value={d.reporting_agent_id}
          onChange={(e) => set('reporting_agent_id', e.target.value)}
        />
      </div>
      <label className="mb-3 inline-flex items-center gap-2">
        <input type="checkbox" checked={d.enabled} onChange={(e) => set('enabled', e.target.checked)} />
        Enabled
      </label>
      <div className="flex flex-wrap gap-2">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? 'Saving…' : submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

// ---------------------------------------------------------------- execution profile

interface ExecDraft {
  name: string;
  provider: ProviderId;
  command_template: string;
  model: string;
  max_turns: string;
  sandbox: 'read-only' | 'workspace-write';
  allowed_tools: string;
  /** opencode_run */
  agent: 'build' | 'plan';
  shell_commands: string;
  web_fetch: boolean;
  web_search: boolean;
  edit: boolean;
  env_allowlist: string;
  max_duration_seconds: string;
  max_output_bytes: string;
  acknowledge_unverified: boolean;
  /** v0.5.1 budgets: per-job limits; cost kind only for the custom provider. */
  max_cost_usd: string;
  max_tokens: string;
  cost_kind: string;
}

/** Parameters accepted by each command template (mirrors the backend schema). */
type TemplateParam =
  | 'model'
  | 'max_turns'
  | 'sandbox'
  | 'allowed_tools'
  | 'agent'
  | 'shell_commands'
  | 'web_fetch'
  | 'web_search'
  | 'edit';
const TEMPLATE_PARAMS: Record<string, TemplateParam[]> = {
  claude_code_print: ['model', 'max_turns', 'allowed_tools'],
  codex_exec: ['model', 'sandbox'],
  copilot_prompt: ['model'],
  opencode_run: ['model', 'agent', 'shell_commands', 'web_fetch', 'web_search', 'edit'],
};

function execDraft(p?: ExecutionProfile): ExecDraft {
  const provider = p?.provider ?? 'simulated';
  return {
    name: p?.name ?? '',
    provider,
    command_template: p?.command_template ?? COMMAND_TEMPLATES[provider][0],
    model: p?.parameters.model ?? '',
    max_turns: p?.parameters.max_turns != null ? String(p.parameters.max_turns) : '',
    sandbox: p?.parameters.sandbox ?? 'read-only',
    allowed_tools: (p?.parameters.allowed_tools ?? []).join('\n'),
    agent: p?.parameters.agent ?? 'build',
    shell_commands: (p?.parameters.shell_commands ?? []).join('\n'),
    web_fetch: p?.parameters.web_fetch ?? false,
    web_search: p?.parameters.web_search ?? false,
    edit: p?.parameters.edit ?? true,
    env_allowlist: (p?.env_allowlist ?? []).join('\n'),
    max_duration_seconds: String(p?.max_duration_seconds ?? 3600),
    max_output_bytes: String(p?.max_output_bytes ?? 5_000_000),
    acknowledge_unverified: p?.acknowledge_unverified ?? false,
    max_cost_usd: p?.max_cost_usd != null ? String(p.max_cost_usd) : '',
    max_tokens: p?.max_tokens != null ? String(p.max_tokens) : '',
    cost_kind: p?.cost_kind ?? '',
  };
}

export function ExecutionProfileForm({
  profile,
  submitLabel,
  onSubmit,
  onReload,
  onCancel,
}: {
  profile?: ExecutionProfile;
  submitLabel: string;
  onSubmit: (input: ExecutionProfileInput) => Promise<unknown>;
  onReload?: () => void;
  onCancel?: () => void;
}) {
  const ackId = useId();
  const [d, setD] = useState<ExecDraft>(() => execDraft(profile));
  const [problems, setProblems] = useState<string[]>([]);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const set = <K extends keyof ExecDraft>(key: K, value: ExecDraft[K]) =>
    setD((prev) => ({ ...prev, [key]: value }));
  const params = TEMPLATE_PARAMS[d.command_template] ?? [];
  const envNames = lines(d.env_allowlist);
  const unverified = d.provider === 'copilot_cli';
  const blocked = unverified && !d.acknowledge_unverified;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const issues: string[] = [];
    if (!d.name.trim()) issues.push('Name is required.');
    issues.push(...envNameErrors(envNames));
    const parameters: ExecutionProfile['parameters'] = {};
    if (params.includes('model') && d.model.trim()) parameters.model = d.model.trim();
    if (params.includes('max_turns') && d.max_turns.trim()) {
      const n = Number(d.max_turns);
      if (!Number.isInteger(n) || n < 1 || n > 500) issues.push('Maximum turns must be between 1 and 500.');
      else parameters.max_turns = n;
    }
    if (params.includes('sandbox')) parameters.sandbox = d.sandbox;
    if (params.includes('allowed_tools')) {
      const tools = lines(d.allowed_tools);
      for (const t of tools)
        if (!TOOL_RE.test(t)) issues.push(`“${t}” is not a tool name such as Read or Bash(git:*).`);
      if (tools.length) parameters.allowed_tools = tools;
    }
    if (params.includes('model') && d.provider === 'opencode' && d.model.trim() && !d.model.includes('/'))
      issues.push(
        'OpenCode models must be given as provider/model, for example anthropic/claude-sonnet-5-5.',
      );
    if (params.includes('agent')) parameters.agent = d.agent;
    if (params.includes('shell_commands')) {
      const commands = lines(d.shell_commands);
      if (commands.length > 50) issues.push('At most 50 shell command patterns are allowed.');
      for (const c of commands)
        if (!SHELL_PATTERN_RE.test(c))
          issues.push(`“${c}” is not a command pattern such as git status * (no shell metacharacters).`);
      if (commands.length) parameters.shell_commands = commands;
    }
    if (params.includes('web_fetch')) parameters.web_fetch = d.web_fetch;
    if (params.includes('web_search')) parameters.web_search = d.web_search;
    if (params.includes('edit')) parameters.edit = d.edit;
    const duration = Number(d.max_duration_seconds);
    if (!Number.isInteger(duration) || duration < 60)
      issues.push('Maximum duration must be at least 60 seconds.');
    const output = Number(d.max_output_bytes);
    if (!Number.isInteger(output) || output < 1)
      issues.push('Maximum output must be a positive number of bytes.');
    if (blocked) issues.push('Acknowledge that the Copilot CLI integration is unverified.');
    let maxCost: number | null = null;
    if (d.max_cost_usd.trim()) {
      maxCost = Number(d.max_cost_usd);
      if (!Number.isFinite(maxCost) || maxCost <= 0 || maxCost > 10000)
        issues.push('Maximum cost per job must be between 0 and 10,000 USD.');
    }
    let maxTokens: number | null = null;
    if (d.max_tokens.trim()) {
      maxTokens = Number(d.max_tokens);
      if (!Number.isInteger(maxTokens) || maxTokens < 1 || maxTokens > 100_000_000)
        issues.push('Maximum tokens per job must be a whole number between 1 and 100,000,000.');
    }
    setProblems(issues);
    if (issues.length) return;
    const input: ExecutionProfileInput = {
      name: d.name.trim(),
      provider: d.provider,
      command_template: d.command_template,
      parameters,
      env_allowlist: envNames,
      max_duration_seconds: duration,
      max_output_bytes: output,
    };
    if (unverified) input.acknowledge_unverified = true;
    // Budget fields are sent only when set (or cleared after being set), so older payloads stay unchanged.
    if (maxCost != null || profile?.max_cost_usd != null) input.max_cost_usd = maxCost;
    if (maxTokens != null || profile?.max_tokens != null) input.max_tokens = maxTokens;
    if (d.provider === 'custom' && (d.cost_kind || profile?.cost_kind))
      input.cost_kind = (d.cost_kind || null) as ExecutionProfile['cost_kind'];
    if (profile) input.expected_version = profile.version;
    setBusy(true);
    setError(null);
    try {
      await onSubmit(input);
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={(e) => void submit(e)} noValidate data-testid="execution-profile-form">
      <ActionError error={error} onReload={onReload} />
      {problems.length > 0 && (
        <Notice kind="error">
          <ul className="m-0 pl-4">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Notice>
      )}
      <Notice kind="info">
        Execution profiles choose a fixed command template; Midnight Labs never sends a command line to a
        host. Options that bypass a provider&apos;s permission checks or sandbox are not available by design.
      </Notice>
      <div className="mt-3 grid grid-cols-1 gap-x-4 md:grid-cols-2">
        <Field
          label="Name"
          value={d.name}
          maxLength={120}
          required
          onChange={(e) => set('name', e.target.value)}
        />
        <SelectField
          label="Runtime (coding agent)"
          value={d.provider}
          onChange={(e) => {
            const provider = e.target.value as ProviderId;
            setD((prev) => ({
              ...prev,
              provider,
              command_template: COMMAND_TEMPLATES[provider][0],
              acknowledge_unverified: false,
            }));
          }}
          options={PROVIDERS.map((p) => ({ value: p, label: PROVIDER_LABELS[p] }))}
        />
        <SelectField
          label="Command template"
          value={d.command_template}
          onChange={(e) => set('command_template', e.target.value)}
          options={COMMAND_TEMPLATES[d.provider].map((t) => ({
            value: t,
            label: COMMAND_TEMPLATE_LABELS[t] ?? t,
          }))}
        />
      </div>
      {d.provider === 'simulated' && (
        <Notice kind="info">
          <strong>Simulated (testing only).</strong> No AI agent runs: the Orchestrator produces scripted
          output for demonstrations and automated tests.
        </Notice>
      )}
      {d.provider === 'opencode' && <OpenCodeNotice />}
      {d.provider === 'custom' && (
        <Notice kind="info">
          The custom adapter runs only the command configured locally in the host&apos;s Orchestrator config;
          it accepts no parameters from the website.
        </Notice>
      )}
      {unverified && (
        <div className="my-3">
          <Notice kind="warning">
            <strong>Unverified provider.</strong> The GitHub Copilot CLI&apos;s non-interactive behaviour has
            not been verified for unattended use. It must also be explicitly configured on each host.
          </Notice>
          <label htmlFor={ackId} className="mt-2 inline-flex items-center gap-2">
            <input
              id={ackId}
              type="checkbox"
              checked={d.acknowledge_unverified}
              onChange={(e) => set('acknowledge_unverified', e.target.checked)}
            />
            I understand this provider is unverified
          </label>
        </div>
      )}
      {params.length > 0 && (
        <fieldset className="field">
          <legend>Template parameters</legend>
          <div className="grid grid-cols-1 gap-x-4 md:grid-cols-2">
            {params.includes('model') && (
              <Field
                label="Model"
                value={d.model}
                maxLength={100}
                onChange={(e) => set('model', e.target.value)}
              />
            )}
            {params.includes('max_turns') && (
              <Field
                label="Maximum turns"
                type="number"
                min={1}
                max={500}
                value={d.max_turns}
                onChange={(e) => set('max_turns', e.target.value)}
              />
            )}
            {params.includes('sandbox') && (
              <SelectField
                label="Sandbox"
                value={d.sandbox}
                onChange={(e) => set('sandbox', e.target.value as ExecDraft['sandbox'])}
                hint="Full-access sandbox modes are not offered."
                options={[
                  { value: 'read-only', label: 'Read-only' },
                  { value: 'workspace-write', label: 'Workspace write' },
                ]}
              />
            )}
            {params.includes('agent') && (
              <SelectField
                label="OpenCode agent"
                value={d.agent}
                onChange={(e) => set('agent', e.target.value as ExecDraft['agent'])}
                hint="Built-in agents only; the host's configuration limits which are allowed."
                options={[
                  { value: 'build', label: 'build (can edit)' },
                  { value: 'plan', label: 'plan (read-only)' },
                ]}
              />
            )}
            {params.includes('shell_commands') && (
              <TextAreaField
                label="Allowed shell commands (one pattern per line)"
                hint="Every other shell command is denied. The host's allow-list must also include each pattern."
                value={d.shell_commands}
                onChange={(e) => set('shell_commands', e.target.value)}
              />
            )}
            {(params.includes('edit') || params.includes('web_fetch') || params.includes('web_search')) && (
              <div className="flex flex-col gap-1">
                {params.includes('edit') && (
                  <label className="inline-flex items-center gap-2">
                    <input type="checkbox" checked={d.edit} onChange={(e) => set('edit', e.target.checked)} />
                    Allow file edits inside the job worktree
                  </label>
                )}
                {params.includes('web_fetch') && (
                  <label className="inline-flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={d.web_fetch}
                      onChange={(e) => set('web_fetch', e.target.checked)}
                    />
                    Allow web fetch (also needs host opt-in)
                  </label>
                )}
                {params.includes('web_search') && (
                  <label className="inline-flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={d.web_search}
                      onChange={(e) => set('web_search', e.target.checked)}
                    />
                    Allow web search (also needs host opt-in)
                  </label>
                )}
              </div>
            )}
            {params.includes('allowed_tools') && (
              <TextAreaField
                label="Allowed tools (one per line)"
                hint="Tools the agent may use without asking, e.g. Read, Edit, Bash(git:*)."
                value={d.allowed_tools}
                onChange={(e) => set('allowed_tools', e.target.value)}
              />
            )}
          </div>
        </fieldset>
      )}
      <div className="grid grid-cols-1 gap-x-4 md:grid-cols-2">
        <TextAreaField
          label="Environment allowlist (variable names, one per line)"
          hint="Only these variables from the host's environment are passed to the agent."
          value={d.env_allowlist}
          onChange={(e) => set('env_allowlist', e.target.value)}
        />
        <div>
          <Field
            label="Maximum duration (seconds)"
            type="number"
            min={60}
            value={d.max_duration_seconds}
            onChange={(e) => set('max_duration_seconds', e.target.value)}
          />
          <Field
            label="Maximum output (bytes)"
            type="number"
            min={1}
            value={d.max_output_bytes}
            onChange={(e) => set('max_output_bytes', e.target.value)}
          />
          <Field
            label="Maximum cost per job (USD)"
            hint="Optional. Enforced only when the provider reports cost; otherwise reserved as an estimate."
            inputMode="decimal"
            value={d.max_cost_usd}
            onChange={(e) => set('max_cost_usd', e.target.value)}
          />
          <Field
            label="Maximum tokens per job"
            hint="Optional. Enforced only when the provider reports tokens while running."
            type="number"
            min={1}
            value={d.max_tokens}
            onChange={(e) => set('max_tokens', e.target.value)}
          />
          {d.provider === 'custom' && (
            <SelectField
              label="Cost reported by the local command"
              value={d.cost_kind}
              onChange={(e) => set('cost_kind', e.target.value)}
              hint="Declare only what the command really reports; the server cannot verify it."
              options={[
                { value: '', label: 'Unknown (default)' },
                { value: 'provider_reported', label: 'Provider reported' },
                { value: 'estimated', label: 'Estimated' },
                { value: 'subscription', label: 'Subscription' },
              ]}
            />
          )}
        </div>
      </div>
      <div className="flex flex-wrap gap-2">
        <button type="submit" className="btn btn-primary" disabled={busy || blocked}>
          {busy ? 'Saving…' : submitLabel}
        </button>
        {onCancel && (
          <button type="button" className="btn btn-secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

/** Shown wherever OpenCode is selected: what runs, what is locked down, and what is not verified. */
function OpenCodeNotice() {
  return (
    <Notice kind="info">
      <strong>OpenCode runs locked down.</strong> It is disabled on every host until the owner enables it in
      the host&apos;s local Orchestrator config. Each job gets an isolated home and a generated
      deny-by-default configuration; repository configuration, plugins, MCP servers and sharing are disabled.
      Cost is estimated from models.dev pricing and budgets are enforced by the Orchestrator, not by OpenCode.
      Real OpenCode runs against a real model have not been verified.
    </Notice>
  );
}

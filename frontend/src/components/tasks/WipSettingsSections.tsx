/**
 * v0.5.1 WIP-limit settings: capability groups of a project (edited inside the workflow settings form) and
 * the account-wide limits for hosts, v0.4 agents and v0.5 agent profiles (saved separately to
 * `/v1/wip/settings`). Limits are whole numbers from 1; an empty value means no limit.
 */
import { useId, useState } from 'react';
import { useLoader } from '../../pages/app/qa/pageKit';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { AccountWipSettings, CapabilityGroup } from '../../types/branches';
import { Notice } from '../States';
import { TaskActionError } from './TaskError';
import { wipRowLabel } from './WipStatusPanel';

export interface GroupDraft {
  name: string;
  capability: string;
  agents: string;
  limit: string;
}

// eslint-disable-next-line react-refresh/only-export-components
export function toGroupDrafts(groups: CapabilityGroup[] | undefined): GroupDraft[] {
  return (groups ?? []).map((g) => ({
    name: g.name,
    capability: g.capability ?? '',
    agents: (g.agent_ids ?? []).join(', '),
    limit: g.wip_limit ? String(g.wip_limit) : '',
  }));
}

// eslint-disable-next-line react-refresh/only-export-components
export function fromGroupDrafts(drafts: GroupDraft[]): CapabilityGroup[] {
  return drafts
    .filter((d) => d.name.trim())
    .map((d) => ({
      name: d.name.trim(),
      capability: d.capability.trim() || null,
      agent_ids: d.agents
        .split(/[\s,]+/)
        .map((a) => a.trim())
        .filter(Boolean),
      wip_limit: d.limit.trim() ? Number(d.limit) : null,
    }));
}

// eslint-disable-next-line react-refresh/only-export-components
export const isLimit = (value: string) =>
  value.trim() === '' || (Number.isInteger(Number(value)) && Number(value) >= 1);

export function CapabilityGroupsEditor({
  groups,
  onChange,
}: {
  groups: GroupDraft[];
  onChange: (groups: GroupDraft[]) => void;
}) {
  const id = useId();
  const update = (index: number, patch: Partial<GroupDraft>) =>
    onChange(groups.map((g, i) => (i === index ? { ...g, ...patch } : g)));
  return (
    <fieldset className="rounded-control border border-line p-2" aria-describedby={`${id}-hint`}>
      <legend className="px-1 font-semibold">Capability groups</legend>
      <p id={`${id}-hint`} className="text-[0.85rem] text-muted">
        A group contains the agent profiles whose capabilities include the tag, and the listed agents. Its
        limit applies to the group’s tasks in progress (tasks assigned to the group or to a listed agent) and,
        separately, to its active jobs.
      </p>
      {groups.length === 0 && <p className="text-muted">No capability groups.</p>}
      {groups.map((g, i) => (
        <div
          key={i}
          className="grid gap-x-3 sm:grid-cols-[1fr_1fr_2fr_7rem_auto]"
          data-testid="capability-group"
        >
          <div className="field">
            <label htmlFor={`${id}-name-${i}`}>Group name</label>
            <input
              id={`${id}-name-${i}`}
              value={g.name}
              onChange={(e) => update(i, { name: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor={`${id}-cap-${i}`}>Capability tag</label>
            <input
              id={`${id}-cap-${i}`}
              value={g.capability}
              onChange={(e) => update(i, { capability: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor={`${id}-agents-${i}`}>Agent ids (optional)</label>
            <input
              id={`${id}-agents-${i}`}
              value={g.agents}
              placeholder="agt_…, agt_…"
              onChange={(e) => update(i, { agents: e.target.value })}
            />
          </div>
          <div className="field">
            <label htmlFor={`${id}-limit-${i}`}>WIP limit</label>
            <input
              id={`${id}-limit-${i}`}
              type="number"
              min={1}
              step={1}
              value={g.limit}
              aria-invalid={!isLimit(g.limit) || undefined}
              onChange={(e) => update(i, { limit: e.target.value })}
            />
          </div>
          <div className="flex items-end pb-3">
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => onChange(groups.filter((_, j) => j !== i))}
              aria-label={`Remove group ${g.name || i + 1}`}
            >
              Remove
            </button>
          </div>
        </div>
      ))}
      <button
        type="button"
        className="btn btn-secondary btn-sm"
        onClick={() => onChange([...groups, { name: '', capability: '', agents: '', limit: '' }])}
      >
        Add capability group
      </button>
    </fieldset>
  );
}

type AccountKind = 'hosts' | 'agents' | 'agent_profiles';
const KIND_LABELS: Record<AccountKind, string> = {
  hosts: 'Host',
  agents: 'Agent',
  agent_profiles: 'Agent profile',
};
const KIND_HINTS: Record<AccountKind, string> = {
  hosts: 'hst_…',
  agents: 'agt_…',
  agent_profiles: 'agp_…',
};

interface Row {
  kind: AccountKind;
  ref: string;
  limit: string;
}

function toRows(s: AccountWipSettings): Row[] {
  return (['hosts', 'agents', 'agent_profiles'] as AccountKind[]).flatMap((kind) =>
    Object.entries(s[kind] ?? {}).map(([ref, limit]) => ({ kind, ref, limit: String(limit) })),
  );
}

/** Account-wide limits (hosts: active jobs; agents: tasks in progress; agent profiles: active jobs). */
export function AccountWipLimits() {
  const api = useApi();
  const id = useId();
  const status = useLoader((signal) => api.work.getAccountWip(signal), 'account-wip');
  if (status.loading) return null;
  if (status.error || !status.data) {
    return (
      <section className="card" aria-labelledby={`${id}-h`}>
        <h2 id={`${id}-h`}>Account-wide WIP limits</h2>
        <p className="text-muted">
          Account-wide limits could not be loaded: {errorMessage(status.error ?? new Error('unavailable'))}
        </p>
      </section>
    );
  }
  return (
    <AccountWipForm
      key={status.data.settings.version}
      settings={status.data.settings}
      usage={Object.fromEntries(
        status.data.limits.map((r) => [
          `${r.scope}|${r.ref}`,
          `${wipRowLabel(r)}: ${r.current} / ${r.limit}`,
        ]),
      )}
      onSaved={status.reload}
    />
  );
}

function AccountWipForm({
  settings,
  usage,
  onSaved,
}: {
  settings: AccountWipSettings;
  usage: Record<string, string>;
  onSaved: () => void;
}) {
  const api = useApi();
  const id = useId();
  const [rows, setRows] = useState<Row[]>(() => toRows(settings));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  const invalid = rows.some((r) => !r.ref.trim() || !isLimit(r.limit) || !r.limit.trim());
  const scopeOf: Record<AccountKind, string> = {
    hosts: 'host',
    agents: 'agent',
    agent_profiles: 'agent_profile',
  };

  async function save() {
    if (invalid) return;
    setBusy(true);
    setError(null);
    setSaved(false);
    const patch: Record<AccountKind, Record<string, number>> = { hosts: {}, agents: {}, agent_profiles: {} };
    for (const r of rows) patch[r.kind][r.ref.trim()] = Number(r.limit);
    try {
      await api.work.updateWipSettings({ ...patch, expected_version: settings.version });
      setSaved(true);
      onSaved();
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby={`${id}-h`} data-testid="account-wip">
      <h2 id={`${id}-h`}>Account-wide WIP limits</h2>
      <p className="text-[0.88rem] text-muted">
        These apply to every project. A host or agent profile limit counts its active jobs (dispatched or
        running); an agent limit counts the tasks assigned to it that are in progress.
      </p>
      {rows.length === 0 && <p className="text-muted">No account-wide limits.</p>}
      {rows.map((r, i) => (
        <div
          key={i}
          className="grid gap-x-3 sm:grid-cols-[10rem_2fr_7rem_auto]"
          data-testid="account-wip-row"
        >
          <div className="field">
            <label htmlFor={`${id}-kind-${i}`}>Applies to</label>
            <select
              id={`${id}-kind-${i}`}
              value={r.kind}
              onChange={(e) =>
                setRows(rows.map((x, j) => (j === i ? { ...x, kind: e.target.value as AccountKind } : x)))
              }
            >
              {(Object.keys(KIND_LABELS) as AccountKind[]).map((k) => (
                <option key={k} value={k}>
                  {KIND_LABELS[k]}
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${id}-ref-${i}`}>Id</label>
            <input
              id={`${id}-ref-${i}`}
              value={r.ref}
              placeholder={KIND_HINTS[r.kind]}
              onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, ref: e.target.value } : x)))}
            />
            {usage[`${scopeOf[r.kind]}|${r.ref}`] && (
              <small className="text-muted">{usage[`${scopeOf[r.kind]}|${r.ref}`]}</small>
            )}
          </div>
          <div className="field">
            <label htmlFor={`${id}-limit-${i}`}>Limit</label>
            <input
              id={`${id}-limit-${i}`}
              type="number"
              min={1}
              step={1}
              value={r.limit}
              onChange={(e) => setRows(rows.map((x, j) => (j === i ? { ...x, limit: e.target.value } : x)))}
            />
          </div>
          <div className="flex items-end pb-3">
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setRows(rows.filter((_, j) => j !== i))}
            >
              Remove
            </button>
          </div>
        </div>
      ))}
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => setRows([...rows, { kind: 'hosts', ref: '', limit: '' }])}
        >
          Add limit
        </button>
        <button type="button" className="btn btn-primary btn-sm" disabled={busy || invalid} onClick={save}>
          Save account limits
        </button>
      </div>
      {invalid && <p className="text-bad">Every row needs an id and a whole-number limit of 1 or more.</p>}
      <TaskActionError error={error} />
      {saved && <Notice kind="success">Account-wide WIP limits saved.</Notice>}
    </section>
  );
}

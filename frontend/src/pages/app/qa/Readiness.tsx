import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { Field } from '../../../components/Form';
import { Pager } from '../../../components/Pager';
import { ReadinessBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { GateType, QaEnvironment, QualityGate, ReleaseCommit } from '../../../types/qa';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { ENVIRONMENT_LABELS, GATE_TYPE_LABELS } from '../../../utils/qaLabels';
import {
  ActionError,
  SelectField,
  STACKED_TABLE,
  TextAreaField,
  lines,
  optionsFrom,
  useLoader,
} from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

const PAGE_SIZE = 25;
const FULL_SHA = /^[0-9a-f]{40}$/i;

export default function Readiness() {
  useDocumentTitle('Release readiness');
  const [creating, setCreating] = useState(false);
  return (
    <QaPage
      title="Release readiness"
      description="Assess release candidates against quality gates. Approval records a decision only. Nothing is deployed or merged."
      actions={
        <button type="button" className="btn btn-primary" onClick={() => setCreating((c) => !c)}>
          {creating ? 'Close' : 'New release candidate'}
        </button>
      }
    >
      {creating && <CreateRelease onCancel={() => setCreating(false)} />}
      <ReleaseList />
    </QaPage>
  );
}

function ReleaseList() {
  const api = useApi();
  const { projectId } = useQaProject();
  const pager = useCursorPager(projectId);
  const state = useAutoRefresh(
    (signal) => api.qa.listReleases(projectId, { limit: PAGE_SIZE, cursor: pager.cursor }, signal),
    `${projectId}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  return (
    <section className="card" aria-label="Release candidates">
      <div className="mb-3 flex justify-end">
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      {loading && <Loading label="Loading release candidates…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title="No release candidates yet">
            Create a release candidate with the commits you intend to release, then run an assessment.
          </EmptyState>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Release candidate</th>
                    <th>Status</th>
                    <th>Environment</th>
                    <th>Commits</th>
                    <th>Gates</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((rc) => (
                    <tr key={rc.rc_id} data-testid="release-row">
                      <td>
                        <Link
                          to={qaLink(`/qa/readiness/${rc.rc_id}`, projectId)}
                          className="font-semibold wrap-anywhere"
                        >
                          {rc.name}
                        </Link>
                        {rc.version_label && (
                          <div className="text-[0.8rem] text-muted">{rc.version_label}</div>
                        )}
                      </td>
                      <td>
                        <ReadinessBadge status={rc.status} />
                      </td>
                      <td>{ENVIRONMENT_LABELS[rc.environment] ?? rc.environment}</td>
                      <td className="tabular-nums">{rc.commits.length}</td>
                      <td className="tabular-nums">{rc.gates.length}</td>
                      <td title={formatDateTime(rc.updated_at)}>{relativeTime(rc.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pager
              page={pager.page}
              hasNext={!!data.pagination?.next_cursor}
              onPrev={pager.prev}
              onNext={() => pager.next(data.pagination?.next_cursor)}
            />
          </>
        ))}
    </section>
  );
}

interface CommitDraft {
  repository: string;
  commit_sha: string;
  pull_number: string;
}

type GateDraft = Omit<QualityGate, 'gate_id'> & { gate_id?: string; key: string };

let gateSeq = 0;
const newKey = () => `g${++gateSeq}`;

function CreateRelease({ onCancel }: { onCancel: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const { projectId } = useQaProject();
  const [name, setName] = useState('');
  const [versionLabel, setVersionLabel] = useState('');
  const [environment, setEnvironment] = useState<QaEnvironment>('staging');
  const [notes, setNotes] = useState('');
  const [commits, setCommits] = useState<CommitDraft[]>([
    { repository: '', commit_sha: '', pull_number: '' },
  ]);
  const [gates, setGates] = useState<GateDraft[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  const settings = useLoader((signal) => api.qa.getSettings(projectId, signal), `settings|${projectId}`);
  if (gates === null && (settings.data || settings.error)) {
    // Seed the editable gates from the project's default gates once they are loaded.
    setGates((settings.data?.default_gates ?? []).map((g) => ({ ...g, key: newKey() })));
  }

  const commitProblems = commits.map((c) => {
    if (!c.repository.trim() && !c.commit_sha.trim()) return null;
    if (!/^[\w.-]+\/[\w.-]+$/.test(c.repository.trim())) return 'Repository must be owner/name.';
    if (!FULL_SHA.test(c.commit_sha.trim())) return 'Commit SHA must be the full 40 hexadecimal characters.';
    if (c.pull_number.trim() && !/^\d+$/.test(c.pull_number.trim())) return 'Pull request must be a number.';
    return null;
  });
  const filled = commits.filter((c) => c.repository.trim() || c.commit_sha.trim());
  const valid = !!name.trim() && filled.length > 0 && commitProblems.every((p) => !p);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!valid) return;
    setBusy(true);
    setError(null);
    const releaseCommits: ReleaseCommit[] = filled.map((c) => ({
      repository: c.repository.trim(),
      commit_sha: c.commit_sha.trim().toLowerCase(),
      ...(c.pull_number.trim() ? { pull_number: Number(c.pull_number) } : {}),
    }));
    try {
      const rc = await api.qa.createRelease(projectId, {
        name: name.trim(),
        environment,
        commits: releaseCommits,
        gates: (gates ?? []).map((g) => ({
          gate_id: g.gate_id,
          type: g.type,
          label: g.label,
          required: g.required,
          config: g.config,
        })),
        ...(versionLabel.trim() ? { version_label: versionLabel.trim() } : {}),
        ...(notes.trim() ? { notes: notes.trim() } : {}),
      });
      navigate(qaLink(`/qa/readiness/${rc.rc_id}`, projectId));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  const setCommit = (i: number, patch: Partial<CommitDraft>) =>
    setCommits((all) => all.map((c, j) => (j === i ? { ...c, ...patch } : c)));

  return (
    <section className="card" aria-labelledby="new-rc-heading">
      <h2 id="new-rc-heading">New release candidate</h2>
      <form onSubmit={submit} className="max-w-[900px]">
        <div className="grid gap-x-4 sm:grid-cols-3">
          <Field
            label="Name"
            required
            maxLength={200}
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <Field
            label="Version label"
            maxLength={100}
            value={versionLabel}
            onChange={(e) => setVersionLabel(e.target.value)}
          />
          <SelectField
            label="Environment"
            value={environment}
            onChange={(e) => setEnvironment(e.target.value as QaEnvironment)}
            options={optionsFrom(ENVIRONMENT_LABELS)}
          />
        </div>

        <fieldset className="mb-4">
          <legend className="font-semibold">Commits</legend>
          <p className="m-0 mb-2 text-[0.85rem] text-muted">
            Results are only used for exactly these commits. Use full 40-character SHAs.
          </p>
          {commits.map((c, i) => (
            <div key={i} className="mb-2 rounded-control border border-line p-2" data-testid="commit-row">
              <div className="grid gap-x-3 sm:grid-cols-[2fr_3fr_1fr_auto] sm:items-end">
                <Field
                  label={`Repository ${i + 1}`}
                  placeholder="owner/name"
                  value={c.repository}
                  onChange={(e) => setCommit(i, { repository: e.target.value })}
                />
                <Field
                  label={`Commit SHA ${i + 1}`}
                  maxLength={40}
                  value={c.commit_sha}
                  onChange={(e) => setCommit(i, { commit_sha: e.target.value })}
                />
                <Field
                  label={`Pull request ${i + 1}`}
                  inputMode="numeric"
                  value={c.pull_number}
                  onChange={(e) => setCommit(i, { pull_number: e.target.value })}
                />
                <button
                  type="button"
                  className="btn btn-ghost btn-sm mb-[0.9rem]"
                  onClick={() => setCommits((all) => all.filter((_, j) => j !== i))}
                  disabled={commits.length === 1}
                  aria-label={`Remove commit ${i + 1}`}
                >
                  Remove
                </button>
              </div>
              {commitProblems[i] && <p className="m-0 text-[0.85rem] text-bad">{commitProblems[i]}</p>}
            </div>
          ))}
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => setCommits((all) => [...all, { repository: '', commit_sha: '', pull_number: '' }])}
          >
            Add commit
          </button>
        </fieldset>

        <fieldset className="mb-4">
          <legend className="font-semibold">Quality gates</legend>
          <p className="m-0 mb-2 text-[0.85rem] text-muted">
            Copied from the project's default gates. Missing or unknown evidence never satisfies a gate.
          </p>
          {gates === null ? (
            <Loading label="Loading default gates…" />
          ) : (
            <GateEditor gates={gates} onChange={setGates} />
          )}
          {settings.error && (
            <Notice kind="warning">
              Default gates could not be loaded ({errorMessage(settings.error)}).
            </Notice>
          )}
        </fieldset>

        <TextAreaField
          label="Notes"
          maxLength={4000}
          value={notes}
          onChange={(e) => setNotes(e.target.value)}
        />
        <ActionError error={error} />
        <div className="flex gap-2">
          <button type="submit" className="btn btn-primary" disabled={busy || !valid}>
            Create release candidate
          </button>
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

const LIST_CONFIG: Partial<Record<GateType, { key: string; label: string }[]>> = {
  manual_plans: [{ key: 'plan_ids', label: 'Plan ids (one per line)' }],
  automated_suites: [{ key: 'suites', label: 'Suites (one per line; empty = every suite for the commits)' }],
  github_checks: [{ key: 'check_names', label: 'Check names (one per line; empty = all checks)' }],
  security: [
    { key: 'suites', label: 'Suites (one per line)' },
    { key: 'plan_ids', label: 'Plan ids (one per line)' },
  ],
  performance: [
    { key: 'suites', label: 'Suites (one per line)' },
    { key: 'plan_ids', label: 'Plan ids (one per line)' },
  ],
};
const NUMBER_CONFIG: Partial<Record<GateType, { key: string; label: string }[]>> = {
  code_review: [{ key: 'min_approvals', label: 'Minimum approvals' }],
  defect_threshold: [
    { key: 'max_critical', label: 'Max open critical defects' },
    { key: 'max_high', label: 'Max open high defects' },
  ],
};

function GateEditor({ gates, onChange }: { gates: GateDraft[]; onChange: (g: GateDraft[]) => void }) {
  const update = (key: string, patch: Partial<GateDraft>) =>
    onChange(gates.map((g) => (g.key === key ? { ...g, ...patch } : g)));
  const setConfig = (g: GateDraft, k: string, v: unknown) =>
    update(g.key, { config: { ...g.config, [k]: v } });
  return (
    <div className="flex flex-col gap-2">
      {gates.length === 0 && (
        <p className="m-0 text-[0.85rem] text-muted">No gates. Add at least one gate to assess.</p>
      )}
      {gates.map((g, i) => (
        <div key={g.key} className="rounded-control border border-line p-2" data-testid="gate-editor">
          <div className="grid gap-x-3 sm:grid-cols-[2fr_2fr_auto_auto] sm:items-end">
            <Field
              label={`Gate ${i + 1} label`}
              value={g.label}
              maxLength={200}
              onChange={(e) => update(g.key, { label: e.target.value })}
            />
            <SelectField
              label={`Gate ${i + 1} type`}
              value={g.type}
              onChange={(e) => update(g.key, { type: e.target.value as GateType, config: {} })}
              options={optionsFrom(GATE_TYPE_LABELS)}
            />
            <label className="mb-[0.9rem] flex items-center gap-1.5 text-[0.88rem]">
              <input
                type="checkbox"
                checked={g.required}
                onChange={(e) => update(g.key, { required: e.target.checked })}
              />
              Required
            </label>
            <button
              type="button"
              className="btn btn-ghost btn-sm mb-[0.9rem]"
              onClick={() => onChange(gates.filter((x) => x.key !== g.key))}
              aria-label={`Remove gate ${g.label || i + 1}`}
            >
              Remove
            </button>
          </div>
          <div className="grid gap-x-3 sm:grid-cols-2">
            {(LIST_CONFIG[g.type] ?? []).map((c) => (
              <TextAreaField
                key={c.key}
                label={`${g.label || `Gate ${i + 1}`}: ${c.label}`}
                rows={2}
                value={Array.isArray(g.config[c.key]) ? (g.config[c.key] as string[]).join('\n') : ''}
                onChange={(e) => setConfig(g, c.key, lines(e.target.value))}
              />
            ))}
            {(NUMBER_CONFIG[g.type] ?? []).map((c) => (
              <Field
                key={c.key}
                type="number"
                min={0}
                label={`${g.label || `Gate ${i + 1}`}: ${c.label}`}
                value={typeof g.config[c.key] === 'number' ? String(g.config[c.key]) : ''}
                onChange={(e) =>
                  setConfig(g, c.key, e.target.value === '' ? undefined : Number(e.target.value))
                }
              />
            ))}
            {g.type === 'regression' && (
              <Field
                label={`${g.label || `Gate ${i + 1}`}: Recommendation id (optional)`}
                value={typeof g.config.recommendation_id === 'string' ? g.config.recommendation_id : ''}
                onChange={(e) => setConfig(g, 'recommendation_id', e.target.value.trim() || undefined)}
              />
            )}
          </div>
        </div>
      ))}
      <div>
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() =>
            onChange([
              ...gates,
              { key: newKey(), type: 'manual_plans', label: 'Manual test plans', required: true, config: {} },
            ])
          }
        >
          Add gate
        </button>
      </div>
    </div>
  );
}

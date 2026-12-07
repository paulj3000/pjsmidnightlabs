import { useId, useState, type FormEvent } from 'react';
import { QaPage } from '../../../components/qa/QaPage';
import { ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import type { GateType, QaSettings as Settings, QualityGate } from '../../../types/qa';
import { formatDateTime } from '../../../utils/format';
import { GATE_TYPES, GATE_TYPE_LABELS, isConflict, qaErrorMessage, splitList } from '../../../utils/qaLabels';
import { useQaProject } from './useQaProject';

export default function QaSettings() {
  useDocumentTitle('QA Settings');
  return (
    <QaPage
      title="QA Settings"
      description="Defect workflow policy, evidence retention and default release gates."
    >
      <SettingsBody />
    </QaPage>
  );
}

function SettingsBody() {
  const api = useApi();
  const { projectId } = useQaProject();
  const state = useAutoRefresh(
    (signal) => api.qa.getSettings(projectId, signal),
    `qa-settings:${projectId}`,
    300_000,
  );
  // The notice lives here so it survives the form being reset to a newly loaded version.
  const [notice, setNotice] = useState<NoticeState>(null);
  if (state.loading) return <Loading label="Loading QA settings…" />;
  if (!state.data)
    return <ErrorState title="Could not load QA settings" message={qaErrorMessage(state.error)} />;
  return (
    <SettingsForm
      key={`${projectId}:${state.data.version}`}
      settings={state.data}
      onReload={state.refresh}
      notice={notice}
      setNotice={setNotice}
    />
  );
}

/** Config fields per gate type: [key, label, kind]. */
const CONFIG_FIELDS: Record<GateType, Array<[string, string, 'list' | 'int' | 'text']>> = {
  manual_plans: [['plan_ids', 'Plan ids (one per line)', 'list']],
  automated_suites: [
    ['suites', 'Suites (one per line; empty = every suite reported for the commit)', 'list'],
  ],
  github_checks: [['check_names', 'Check names (one per line; empty = all check runs)', 'list']],
  code_review: [['min_approvals', 'Minimum approvals', 'int']],
  defect_threshold: [
    ['max_critical', 'Max open critical defects', 'int'],
    ['max_high', 'Max open high defects', 'int'],
  ],
  regression: [['recommendation_id', 'Regression recommendation id (optional)', 'text']],
  security: [
    ['suites', 'Security suites (one per line)', 'list'],
    ['plan_ids', 'Security plan ids (one per line)', 'list'],
  ],
  performance: [
    ['suites', 'Performance suites (one per line)', 'list'],
    ['plan_ids', 'Performance plan ids (one per line)', 'list'],
  ],
  owner_approval: [],
};

interface GateDraft {
  key: number;
  gate_id: string;
  type: GateType;
  label: string;
  required: boolean;
  /** Config values as edited text. */
  config: Record<string, string>;
}

let gateKey = 0;

function toDraft(g: QualityGate): GateDraft {
  const config: Record<string, string> = {};
  for (const [k, , kind] of CONFIG_FIELDS[g.type] ?? []) {
    const v = g.config?.[k];
    if (v === undefined || v === null) config[k] = '';
    else if (kind === 'list') config[k] = Array.isArray(v) ? v.map(String).join('\n') : String(v);
    else config[k] = String(v);
  }
  return { key: ++gateKey, gate_id: g.gate_id, type: g.type, label: g.label, required: g.required, config };
}

function fromDraft(g: GateDraft): QualityGate | string {
  const config: Record<string, unknown> = {};
  for (const [k, label, kind] of CONFIG_FIELDS[g.type]) {
    const raw = (g.config[k] ?? '').trim();
    if (kind === 'list') config[k] = splitList(raw);
    else if (kind === 'int') {
      if (!raw) continue;
      const n = Number(raw);
      if (!Number.isInteger(n) || n < 0) return `${g.label || 'Gate'}: ${label} must be a whole number.`;
      config[k] = n;
    } else if (raw) config[k] = raw;
  }
  if (!g.label.trim()) return 'Every gate needs a label.';
  // An empty gate_id asks the API to assign one.
  return { gate_id: g.gate_id, type: g.type, label: g.label.trim(), required: g.required, config };
}

type NoticeState = { kind: 'success' | 'error'; text: string; conflict?: boolean } | null;

function SettingsForm({
  settings,
  onReload,
  notice,
  setNotice,
}: {
  settings: Settings;
  onReload: () => void;
  notice: NoticeState;
  setNotice: (n: NoticeState) => void;
}) {
  const api = useApi();
  const id = useId();
  const [requireVerification, setRequireVerification] = useState(settings.require_verification_to_close);
  const [retention, setRetention] = useState(String(settings.evidence_retention_days));
  const [gates, setGates] = useState<GateDraft[]>(() => settings.default_gates.map(toDraft));
  const [busy, setBusy] = useState(false);

  const update = (key: number, patch: Partial<GateDraft>) =>
    setGates((gs) => gs.map((g) => (g.key === key ? { ...g, ...patch } : g)));

  async function submit(e: FormEvent) {
    e.preventDefault();
    setNotice(null);
    const days = Number(retention);
    if (!Number.isInteger(days) || days < 1) {
      setNotice({ kind: 'error', text: 'Evidence retention must be a whole number of days (at least 1).' });
      return;
    }
    const out: QualityGate[] = [];
    for (const g of gates) {
      const r = fromDraft(g);
      if (typeof r === 'string') {
        setNotice({ kind: 'error', text: r });
        return;
      }
      out.push(r);
    }
    setBusy(true);
    try {
      await api.qa.updateSettings(settings.project_id, {
        require_verification_to_close: requireVerification,
        evidence_retention_days: days,
        default_gates: out,
        expected_version: settings.version,
      });
      setNotice({ kind: 'success', text: 'QA settings saved.' });
      onReload();
    } catch (err) {
      setNotice({ kind: 'error', text: qaErrorMessage(err), conflict: isConflict(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} aria-label="QA settings">
      {notice && (
        <Notice kind={notice.kind}>
          {notice.text}{' '}
          {notice.conflict && (
            <button type="button" className="btn btn-secondary btn-sm" onClick={onReload}>
              Reload latest
            </button>
          )}
        </Notice>
      )}
      <section className="card" aria-labelledby={`${id}-policy`}>
        <h2 id={`${id}-policy`}>Defect workflow</h2>
        <label className="flex items-start gap-2">
          <input
            type="checkbox"
            className="mt-1"
            checked={requireVerification}
            onChange={(e) => setRequireVerification(e.target.checked)}
          />
          <span>
            Require verification before closing defects
            <span className="block text-[0.85rem] text-muted">
              When on, a defect can only be closed from Verified, Deferred or Duplicate.
            </span>
          </span>
        </label>
      </section>

      <section className="card" aria-labelledby={`${id}-evidence`}>
        <h2 id={`${id}-evidence`}>Evidence</h2>
        <div className="field max-w-[260px]">
          <label htmlFor={`${id}-retention`}>Evidence retention (days)</label>
          <input
            id={`${id}-retention`}
            type="number"
            min={1}
            value={retention}
            onChange={(e) => setRetention(e.target.value)}
          />
        </div>
      </section>

      <section className="card" aria-labelledby={`${id}-gates`}>
        <h2 id={`${id}-gates`}>Default release gates</h2>
        <p className="text-[0.85rem] text-muted">
          Copied into new release candidates. Unknown or incomplete results never satisfy a gate.
        </p>
        {gates.length === 0 && <p className="text-muted">No default gates.</p>}
        <ol className="m-0 flex list-none flex-col gap-3 p-0" aria-label="Default gates">
          {gates.map((g, i) => (
            <li
              key={g.key}
              className="rounded-control border border-line bg-elev p-3"
              data-testid="gate-editor"
            >
              <div className="grid grid-cols-1 gap-x-4 md:grid-cols-2">
                <div className="field">
                  <label htmlFor={`${id}-g${g.key}-type`}>Gate {i + 1} type</label>
                  <select
                    id={`${id}-g${g.key}-type`}
                    value={g.type}
                    onChange={(e) => {
                      const type = e.target.value as GateType;
                      update(g.key, {
                        type,
                        config: Object.fromEntries(CONFIG_FIELDS[type].map(([k]) => [k, ''])),
                        label:
                          !g.label || g.label === GATE_TYPE_LABELS[g.type] ? GATE_TYPE_LABELS[type] : g.label,
                      });
                    }}
                  >
                    {GATE_TYPES.map((t) => (
                      <option key={t} value={t}>
                        {GATE_TYPE_LABELS[t]}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor={`${id}-g${g.key}-label`}>Gate {i + 1} label</label>
                  <input
                    id={`${id}-g${g.key}-label`}
                    value={g.label}
                    maxLength={200}
                    onChange={(e) => update(g.key, { label: e.target.value })}
                  />
                </div>
                {CONFIG_FIELDS[g.type].map(([k, label, kind]) => (
                  <div className="field" key={k}>
                    <label htmlFor={`${id}-g${g.key}-${k}`}>{label}</label>
                    {kind === 'list' ? (
                      <textarea
                        id={`${id}-g${g.key}-${k}`}
                        rows={2}
                        value={g.config[k] ?? ''}
                        onChange={(e) => update(g.key, { config: { ...g.config, [k]: e.target.value } })}
                      />
                    ) : (
                      <input
                        id={`${id}-g${g.key}-${k}`}
                        type={kind === 'int' ? 'number' : 'text'}
                        min={kind === 'int' ? 0 : undefined}
                        value={g.config[k] ?? ''}
                        onChange={(e) => update(g.key, { config: { ...g.config, [k]: e.target.value } })}
                      />
                    )}
                  </div>
                ))}
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={g.required}
                    onChange={(e) => update(g.key, { required: e.target.checked })}
                  />
                  Required (gate {i + 1})
                </label>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  aria-label={`Remove gate ${i + 1}`}
                  onClick={() => setGates((gs) => gs.filter((x) => x.key !== g.key))}
                >
                  Remove
                </button>
              </div>
            </li>
          ))}
        </ol>
        <button
          type="button"
          className="btn btn-secondary btn-sm mt-3"
          onClick={() =>
            setGates((gs) => [
              ...gs,
              {
                key: ++gateKey,
                gate_id: '',
                type: 'manual_plans',
                label: GATE_TYPE_LABELS.manual_plans,
                required: true,
                config: { plan_ids: '' },
              },
            ])
          }
        >
          Add gate
        </button>
      </section>

      <div className="mb-5 flex flex-wrap items-center gap-3">
        <button type="submit" className="btn btn-primary" disabled={busy}>
          Save settings
        </button>
        {settings.updated_at && (
          <span className="text-[0.85rem] text-muted">Last saved {formatDateTime(settings.updated_at)}</span>
        )}
      </div>
    </form>
  );
}

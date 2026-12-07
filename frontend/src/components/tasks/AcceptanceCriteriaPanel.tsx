/**
 * Acceptance criteria with met/evidence editing. Marking a criterion met requires evidence (a QA
 * execution, run, automated report or a note); the server stamps who recorded it and when. Saves send
 * the whole list with the task version, so a concurrent change is reported instead of overwritten.
 */
import { useId, useState, type FormEvent } from 'react';
import { useApi } from '../../services/ApiContext';
import type { AcceptanceCriterion, AcceptanceEvidence, TaskDetail } from '../../types/work';
import { formatDateTime } from '../../utils/format';
import { TaskActionError } from './TaskError';

const EVIDENCE_KINDS: Array<{ value: AcceptanceEvidence['kind']; label: string }> = [
  { value: 'qa_execution', label: 'QA execution' },
  { value: 'qa_run', label: 'QA run' },
  { value: 'automated_report', label: 'Automated test report' },
  { value: 'note', label: 'Note' },
];
const MAX_CRITERIA = 50;

type CriterionInput = Pick<AcceptanceCriterion, 'text'> & Partial<AcceptanceCriterion>;

export function AcceptanceCriteriaPanel({
  task,
  projectId,
  onChanged,
  onReload,
}: {
  task: TaskDetail;
  projectId: string;
  onChanged: (task: TaskDetail) => void;
  onReload: () => void;
}) {
  const api = useApi();
  const id = useId();
  const [editing, setEditing] = useState<string | null>(null);
  const [newText, setNewText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const criteria = task.acceptance_criteria ?? [];

  async function save(next: CriterionInput[]) {
    setBusy(true);
    setError(null);
    try {
      const updated = await api.work.updateTask(projectId, task.task_id, {
        acceptance_criteria: next,
        expected_version: task.version,
      });
      setEditing(null);
      onChanged(updated);
      return true;
    } catch (err) {
      setError(err);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function add(e: FormEvent) {
    e.preventDefault();
    const text = newText.trim();
    if (!text) return;
    if (await save([...criteria, { text, met: false, evidence: null }])) setNewText('');
  }

  const met = criteria.filter((c) => c.met).length;

  return (
    <section className="card" aria-labelledby={`${id}-h`}>
      <h2 id={`${id}-h`}>
        Acceptance criteria{' '}
        <span className="text-[0.85rem] font-normal text-muted">
          ({met} of {criteria.length} met)
        </span>
      </h2>
      <p className="text-[0.88rem] text-muted">
        A task can be verified only when every criterion is met with evidence. Agents, GitHub activity and
        synchronization never mark criteria met.
      </p>
      {criteria.length === 0 ? (
        <p className="text-muted">No acceptance criteria yet.</p>
      ) : (
        <ol className="flex flex-col gap-2 pl-5">
          {criteria.map((c) => (
            <li key={c.id} data-testid="criterion">
              {editing === c.id ? (
                <CriterionEditor
                  criterion={c}
                  busy={busy}
                  onCancel={() => setEditing(null)}
                  onSave={(patch) => void save(criteria.map((x) => (x.id === c.id ? { ...x, ...patch } : x)))}
                />
              ) : (
                <div className="flex flex-col gap-1">
                  <div className="flex flex-wrap items-start gap-2">
                    <span className={`badge ${c.met ? 'badge-good' : 'badge-neutral'}`}>
                      {c.met ? 'Met' : 'Not met'}
                    </span>
                    <span className="min-w-0 flex-1 whitespace-pre-wrap wrap-anywhere">{c.text}</span>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      aria-label={`Edit criterion: ${c.text}`}
                      onClick={() => setEditing(c.id)}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm text-bad"
                      aria-label={`Remove criterion: ${c.text}`}
                      disabled={busy}
                      onClick={() => void save(criteria.filter((x) => x.id !== c.id))}
                    >
                      Remove
                    </button>
                  </div>
                  {c.evidence && <EvidenceLine evidence={c.evidence} />}
                </div>
              )}
            </li>
          ))}
        </ol>
      )}
      {criteria.length < MAX_CRITERIA && (
        <form onSubmit={add} className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="field mb-0! flex-1">
            <label htmlFor={`${id}-new`}>New criterion</label>
            <input
              id={`${id}-new`}
              value={newText}
              maxLength={1000}
              onChange={(e) => setNewText(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-secondary" disabled={busy || !newText.trim()}>
            Add criterion
          </button>
        </form>
      )}
      <TaskActionError error={error} onReload={onReload} />
    </section>
  );
}

function EvidenceLine({ evidence }: { evidence: AcceptanceEvidence }) {
  const kind = EVIDENCE_KINDS.find((k) => k.value === evidence.kind)?.label ?? evidence.kind;
  return (
    <div className="text-[0.85rem] text-muted wrap-anywhere" data-testid="criterion-evidence">
      Evidence: {kind}
      {evidence.ref ? ` · ${evidence.ref}` : ''}
      {evidence.note ? ` · ${evidence.note}` : ''}
      {evidence.by ? ` · recorded by ${evidence.by}` : ''}
      {evidence.at ? ` · ${formatDateTime(evidence.at)}` : ''}
    </div>
  );
}

function CriterionEditor({
  criterion,
  busy,
  onSave,
  onCancel,
}: {
  criterion: AcceptanceCriterion;
  busy: boolean;
  onSave: (patch: Partial<AcceptanceCriterion>) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [text, setText] = useState(criterion.text);
  const [met, setMet] = useState(criterion.met);
  const [kind, setKind] = useState<AcceptanceEvidence['kind'] | ''>(criterion.evidence?.kind ?? '');
  const [ref, setRef] = useState(criterion.evidence?.ref ?? '');
  const [note, setNote] = useState(criterion.evidence?.note ?? '');
  const evidenceMissing = met && !kind;
  const noteMissing = kind === 'note' && !note.trim();
  const refMissing = !!kind && kind !== 'note' && !ref.trim();

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!text.trim() || evidenceMissing || noteMissing || refMissing) return;
    const old = criterion.evidence;
    const same =
      !!old && old.kind === kind && (old.ref ?? '') === ref.trim() && (old.note ?? '') === note.trim();
    // The server records who supplied new evidence and when (by/at); unchanged evidence is kept as is.
    const evidence: AcceptanceEvidence | null = !kind
      ? null
      : same
        ? old
        : ({ kind, ref: ref.trim() || null, note: note.trim() || null } as AcceptanceEvidence);
    onSave({ text: text.trim(), met, evidence });
  }

  return (
    <form onSubmit={submit} className="rounded-control border border-line p-3" aria-label="Edit criterion">
      <div className="field">
        <label htmlFor={`${id}-text`}>Criterion</label>
        <input id={`${id}-text`} value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} />
      </div>
      <label className="mb-2 flex items-center gap-2">
        <input type="checkbox" checked={met} onChange={(e) => setMet(e.target.checked)} />
        Met
      </label>
      <div className="grid gap-2 sm:grid-cols-2">
        <div className="field">
          <label htmlFor={`${id}-kind`}>Evidence{met ? ' (required)' : ''}</label>
          <select
            id={`${id}-kind`}
            value={kind}
            aria-invalid={evidenceMissing || undefined}
            onChange={(e) => setKind(e.target.value as AcceptanceEvidence['kind'] | '')}
          >
            <option value="">No evidence</option>
            {EVIDENCE_KINDS.map((k) => (
              <option key={k.value} value={k.value}>
                {k.label}
              </option>
            ))}
          </select>
        </div>
        {kind && kind !== 'note' && (
          <div className="field">
            <label htmlFor={`${id}-ref`}>Evidence id</label>
            <input
              id={`${id}-ref`}
              value={ref}
              maxLength={200}
              placeholder="Execution, run or report id"
              onChange={(e) => setRef(e.target.value)}
            />
          </div>
        )}
      </div>
      {kind && (
        <div className="field">
          <label htmlFor={`${id}-note`}>Evidence note{kind === 'note' ? ' (required)' : ''}</label>
          <textarea
            id={`${id}-note`}
            rows={2}
            maxLength={2000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
        </div>
      )}
      {evidenceMissing && <p className="text-warn">Add evidence before marking this criterion met.</p>}
      <div className="flex gap-2">
        <button
          type="submit"
          className="btn btn-primary btn-sm"
          disabled={busy || !text.trim() || evidenceMissing || noteMissing || refMissing}
        >
          Save criterion
        </button>
        <button type="button" className="btn btn-secondary btn-sm" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

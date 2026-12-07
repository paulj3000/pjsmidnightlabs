/**
 * Evidence attached to a run, a case execution step or a defect. Files are never rendered inline
 * (downloads are served as attachments through short-lived links); only names, types and sizes show.
 */
import { useId, useRef, useState, type FormEvent } from 'react';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { EvidenceAttachment } from '../../types/qa';
import {
  checkEvidenceFile,
  formatBytes,
  uploadEvidence,
  type EvidenceScope,
} from '../../utils/evidenceUpload';
import { formatDateTime, labelize } from '../../utils/format';
import { useLoader } from '../../pages/app/qa/pageKit';
import { Loading, Notice } from '../States';

export function EvidencePanel({
  projectId,
  scope,
  title = 'Evidence',
  readOnly = false,
  onUploaded,
  compact = false,
}: {
  projectId: string;
  scope: EvidenceScope;
  title?: string;
  readOnly?: boolean;
  /** Called with each newly available attachment (e.g. to link it to an execution step). */
  onUploaded?: (evidence: EvidenceAttachment) => void;
  compact?: boolean;
}) {
  const api = useApi();
  const headingId = useId();
  const fileId = useId();
  const fileRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [description, setDescription] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const key = JSON.stringify([projectId, scope]);
  const list = useLoader(async (signal) => {
    const res = await api.qa.listEvidence(
      projectId,
      { run_id: scope.run_id, case_id: scope.case_id, defect_id: scope.defect_id, limit: 100 },
      signal,
    );
    return res.data.items.filter((e) => scope.step_index === undefined || e.step_index === scope.step_index);
  }, key);

  function pick(f: File | null) {
    setMessage(null);
    setFile(f);
    setProblem(f ? checkEvidenceFile(f) : null);
  }

  async function upload(e: FormEvent) {
    e.preventDefault();
    if (!file || problem) return;
    setBusy(true);
    setMessage(null);
    try {
      const evidence = await uploadEvidence(api.qa, projectId, file, scope, description.trim() || undefined);
      if (evidence.status === 'rejected') {
        setProblem(
          `${evidence.filename} was rejected: ${evidence.rejection_reason ?? 'the file failed validation.'}`,
        );
      } else {
        setMessage(`${evidence.filename} uploaded.`);
        onUploaded?.(evidence);
      }
      setFile(null);
      setDescription('');
      if (fileRef.current) fileRef.current.value = '';
      list.reload();
    } catch (err) {
      setProblem(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function download(ev: EvidenceAttachment) {
    try {
      const { url } = await api.qa.getEvidenceDownload(projectId, ev.evidence_id);
      window.open(url, '_blank', 'noopener');
    } catch (err) {
      setProblem(errorMessage(err));
    }
  }

  async function remove(ev: EvidenceAttachment) {
    if (!window.confirm(`Delete ${ev.filename}? This cannot be undone.`)) return;
    try {
      await api.qa.deleteEvidence(projectId, ev.evidence_id);
      setMessage(`${ev.filename} deleted.`);
      list.reload();
    } catch (err) {
      setProblem(errorMessage(err));
    }
  }

  const items = list.data ?? [];
  const HeadingTag = compact ? 'h4' : 'h3';

  return (
    <section aria-labelledby={headingId} className={compact ? 'mt-3' : ''} data-testid="evidence-panel">
      <HeadingTag id={headingId} className="mb-2">
        {title}
      </HeadingTag>
      {list.loading && <Loading label="Loading evidence…" />}
      {list.error && !list.data && <Notice kind="error">{errorMessage(list.error)}</Notice>}
      {list.data &&
        (items.length === 0 ? (
          <p className="text-muted text-[0.88rem]">No evidence attached.</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-2 p-0" aria-label={`${title} files`}>
            {items.map((ev) => (
              <li
                key={ev.evidence_id}
                data-testid="evidence-item"
                className="flex flex-col gap-1 rounded-control border border-line px-3 py-2 sm:flex-row sm:items-center"
              >
                <div className="min-w-0 flex-1">
                  <span className="font-semibold wrap-anywhere">{ev.filename}</span>
                  <div className="text-[0.8rem] text-muted">
                    {labelize(ev.kind)} · {ev.content_type} · {formatBytes(ev.size)} ·{' '}
                    {formatDateTime(ev.created_at)}
                    {ev.step_index !== undefined && ` · step ${ev.step_index}`}
                  </div>
                  {ev.description && <div className="text-[0.85rem] wrap-anywhere">{ev.description}</div>}
                  {ev.status === 'rejected' && (
                    <div className="text-[0.85rem] text-bad">
                      Rejected: {ev.rejection_reason ?? 'the file failed validation.'}
                    </div>
                  )}
                  {ev.status === 'pending' && (
                    <div className="text-[0.85rem] text-muted">Upload not completed.</div>
                  )}
                </div>
                <div className="flex gap-2">
                  {ev.status === 'available' && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => void download(ev)}
                      aria-label={`Download ${ev.filename}`}
                    >
                      Download
                    </button>
                  )}
                  {!readOnly && (
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => void remove(ev)}
                      aria-label={`Delete ${ev.filename}`}
                    >
                      Delete
                    </button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        ))}

      {message && <Notice kind="success">{message}</Notice>}
      {problem && <Notice kind="error">{problem}</Notice>}

      {!readOnly && (
        <form onSubmit={upload} className="mt-2 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-end">
          <div className="field mb-0!">
            <label htmlFor={fileId}>Attach file</label>
            <input
              id={fileId}
              ref={fileRef}
              type="file"
              onChange={(e) => pick(e.target.files?.[0] ?? null)}
              aria-describedby={`${fileId}-hint`}
            />
            <small id={`${fileId}-hint`} className="text-muted">
              Up to 25 MiB. Images, videos, logs, JSON, XML, CSV, PDF or ZIP. SVG and HTML are not accepted.
            </small>
          </div>
          <div className="field mb-0! sm:flex-1">
            <label htmlFor={`${fileId}-desc`}>Description (optional)</label>
            <input
              id={`${fileId}-desc`}
              value={description}
              maxLength={500}
              onChange={(e) => setDescription(e.target.value)}
            />
          </div>
          <button type="submit" className="btn btn-secondary" disabled={!file || !!problem || busy}>
            {busy ? 'Uploading…' : 'Upload'}
          </button>
        </form>
      )}
    </section>
  );
}

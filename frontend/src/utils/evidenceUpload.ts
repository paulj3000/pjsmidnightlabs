/**
 * Client-side evidence upload: validate the file, ask the API for a pre-signed S3 POST, send the
 * multipart form straight to S3 (no Authorization header: the pre-signed fields are the credential),
 * then tell the API the upload is complete so it can verify the object.
 *
 * The client checks are a convenience only; the API and the bucket policy enforce the same limits.
 */
import type { QaApi } from '../services/qaApi';
import type { EvidenceAttachment, EvidenceKind, EvidenceUpload } from '../types/qa';

export const MAX_EVIDENCE_BYTES = 25 * 1024 * 1024;

/**
 * Content types accepted as evidence; must match CONTENT_TYPES in backend/qa/evidence.py.
 * Active content (SVG, HTML, XHTML, XML) is never accepted.
 */
export const ALLOWED_EVIDENCE_TYPES: Record<string, EvidenceKind> = {
  'image/png': 'screenshot',
  'image/jpeg': 'screenshot',
  'image/gif': 'screenshot',
  'image/webp': 'screenshot',
  'video/mp4': 'video',
  'video/webm': 'video',
  'text/plain': 'log',
  'text/csv': 'artifact',
  'application/json': 'json',
  'application/x-ndjson': 'log',
  'application/pdf': 'artifact',
  'application/zip': 'artifact',
  'application/gzip': 'artifact',
};

const BLOCKED_EXTENSIONS = /\.(svg|svgz|html?|xhtml|xht|mht|mhtml|js|mjs)$/i;

/** Types inferred from the extension when the browser reports none (common for .log files). */
const EXTENSION_TYPES: Record<string, string> = {
  log: 'text/plain',
  txt: 'text/plain',
  json: 'application/json',
  csv: 'text/csv',
  ndjson: 'application/x-ndjson',
  jsonl: 'application/x-ndjson',
  tgz: 'application/gzip',
  zip: 'application/zip',
  gz: 'application/gzip',
  png: 'image/png',
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  webp: 'image/webp',
  gif: 'image/gif',
  mp4: 'video/mp4',
  webm: 'video/webm',
  pdf: 'application/pdf',
};

export function evidenceContentType(file: { name: string; type: string }): string {
  const declared = (file.type || '').split(';')[0].trim().toLowerCase();
  if (declared) return declared;
  const ext = file.name.toLowerCase().split('.').pop() ?? '';
  return EXTENSION_TYPES[ext] ?? 'application/octet-stream';
}

/** Returns a human-readable reason the file cannot be uploaded, or null when it is acceptable. */
export function checkEvidenceFile(file: { name: string; type: string; size: number }): string | null {
  if (file.size <= 0) return `${file.name} is empty.`;
  if (file.size > MAX_EVIDENCE_BYTES) return `${file.name} is larger than the 25 MiB limit.`;
  const type = evidenceContentType(file);
  if (BLOCKED_EXTENSIONS.test(file.name) || /svg|html|javascript/.test(type)) {
    return `${file.name} was rejected: SVG, HTML and script files can contain active content and are not accepted as evidence.`;
  }
  if (!(type in ALLOWED_EVIDENCE_TYPES)) {
    return `${file.name} was rejected: ${type} files are not accepted. Use images, videos, logs, JSON, XML, CSV, PDF or ZIP.`;
  }
  return null;
}

export function evidenceKind(contentType: string): EvidenceKind {
  return ALLOWED_EVIDENCE_TYPES[contentType] ?? 'other';
}

/** POSTs the file to the pre-signed S3 URL: every signed field first, the file last. */
export async function postPresignedUpload(
  upload: EvidenceUpload['upload'],
  file: Blob,
  fetchImpl: typeof fetch = fetch,
): Promise<void> {
  if (!/^https:\/\//i.test(upload.url) && !/^http:\/\/(localhost|127\.0\.0\.1)(:\d+)?\//i.test(upload.url)) {
    throw new Error('The upload URL returned by the API is not allowed.');
  }
  const form = new FormData();
  for (const [name, value] of Object.entries(upload.fields)) form.append(name, value);
  form.append('file', file);
  const res = await fetchImpl(upload.url, { method: 'POST', body: form, credentials: 'omit' });
  if (!res.ok) throw new Error(`The file could not be uploaded (storage responded ${res.status}).`);
}

export interface EvidenceScope {
  run_id?: string;
  case_id?: string;
  step_index?: number;
  defect_id?: string;
}

export async function uploadEvidence(
  qa: QaApi,
  projectId: string,
  file: File,
  scope: EvidenceScope,
  description?: string,
  fetchImpl: typeof fetch = fetch,
): Promise<EvidenceAttachment> {
  const problem = checkEvidenceFile(file);
  if (problem) throw new Error(problem);
  const contentType = evidenceContentType(file);
  const { evidence, upload } = await qa.requestEvidenceUpload(projectId, {
    filename: file.name,
    content_type: contentType,
    size: file.size,
    kind: evidenceKind(contentType),
    ...scope,
    ...(description ? { description } : {}),
  });
  await postPresignedUpload(upload, file, fetchImpl);
  return qa.completeEvidenceUpload(projectId, evidence.evidence_id);
}

export function formatBytes(size: number): string {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KiB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MiB`;
}

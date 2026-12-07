/**
 * Small building blocks shared by the QA run/defect/automated/regression/readiness pages. Everything
 * renders submitted data as plain text.
 */
import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
} from 'react';
import { Notice } from '../../../components/States';
import { ApiError, errorMessage } from '../../../services/apiClient';

/** True for the API's optimistic-concurrency rejection (409 version_conflict). */
// eslint-disable-next-line react-refresh/only-export-components
export function isVersionConflict(err: unknown): boolean {
  return err instanceof ApiError && err.status === 409;
}

/** Error notice that explains version conflicts and offers a reload. */
export function ActionError({ error, onReload }: { error: unknown; onReload?: () => void }) {
  if (!error) return null;
  if (isVersionConflict(error)) {
    return (
      <Notice kind="error">
        <strong>Someone else changed this while you were editing.</strong> Your changes were not saved. Reload
        to see the latest version, then apply your changes again.{' '}
        {onReload && (
          <button type="button" className="btn btn-secondary btn-sm" onClick={onReload}>
            Reload latest
          </button>
        )}
      </Notice>
    );
  }
  return <Notice kind="error">{errorMessage(error)}</Notice>;
}

interface LoaderState<T> {
  key: string;
  data: T | undefined;
  error: Error | null;
}

/**
 * Loads data once per `key` (and on `reload()`), without periodic refreshes, so pages with forms never
 * have a draft replaced underneath the user. Old data stays visible while a reload is in flight.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function useLoader<T>(fetcher: (signal: AbortSignal) => Promise<T>, key: string) {
  const [nonce, setNonce] = useState(0);
  const [state, setState] = useState<LoaderState<T>>({ key, data: undefined, error: null });
  const fetcherRef = useRef(fetcher);
  useEffect(() => {
    fetcherRef.current = fetcher;
  });
  useEffect(() => {
    const controller = new AbortController();
    fetcherRef.current(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ key, data, error: null });
      },
      (err: unknown) => {
        if (controller.signal.aborted) return;
        const error = err instanceof Error ? err : new Error(String(err));
        setState((prev) => (prev.key === key ? { ...prev, error } : { key, data: undefined, error }));
      },
    );
    return () => controller.abort();
  }, [key, nonce]);
  const reload = useCallback(() => setNonce((n) => n + 1), []);
  const setData = useCallback((data: T) => setState({ key, data, error: null }), [key]);
  const current = state.key === key ? state : { key, data: undefined, error: null };
  return {
    data: current.data,
    error: current.error,
    loading: current.data === undefined && current.error === null,
    reload,
    setData,
  };
}

export function TextAreaField({
  label,
  hint,
  ...props
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; hint?: ReactNode }) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <textarea id={id} aria-describedby={hintId} rows={3} {...props} />
      {hint && (
        <small id={hintId} className="text-muted">
          {hint}
        </small>
      )}
    </div>
  );
}

export function SelectField({
  label,
  hint,
  options,
  ...props
}: SelectHTMLAttributes<HTMLSelectElement> & {
  label: string;
  hint?: ReactNode;
  options: Array<{ value: string; label: string }>;
}) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <select id={id} aria-describedby={hintId} {...props}>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
      {hint && (
        <small id={hintId} className="text-muted">
          {hint}
        </small>
      )}
    </div>
  );
}

/** Splits a one-entry-per-line textarea value into a trimmed, de-duplicated list. */
// eslint-disable-next-line react-refresh/only-export-components
export function lines(value: string): string[] {
  return [
    ...new Set(
      value
        .split(/\r?\n/)
        .map((s) => s.trim())
        .filter(Boolean),
    ),
  ];
}

/** Options built from a label map, preserving its key order. */
// eslint-disable-next-line react-refresh/only-export-components
export function optionsFrom(labels: Record<string, string>, empty?: string) {
  const opts = Object.entries(labels).map(([value, label]) => ({ value, label }));
  return empty !== undefined ? [{ value: '', label: empty }, ...opts] : opts;
}

export function Muted({ children }: { children: ReactNode }) {
  return <span className="text-muted">{children}</span>;
}

/** Plain-text block that preserves line breaks and wraps long tokens. */
export function TextBlock({ children }: { children: string | null | undefined }) {
  if (!children) return <span className="text-muted">—</span>;
  return <div className="whitespace-pre-wrap wrap-anywhere">{children}</div>;
}

/** Table that becomes stacked cards on narrow screens (header hidden visually, cells as blocks). */
export const STACKED_TABLE =
  'table table-hover max-md:[&_thead]:sr-only max-md:[&_tr]:block max-md:[&_tr]:border-b max-md:[&_tr]:border-line max-md:[&_tr]:py-2 max-md:[&_td]:block max-md:[&_td]:border-0 max-md:[&_td]:py-0.5';

/** True for a full or abbreviated (7-40 hex) commit SHA. */
// eslint-disable-next-line react-refresh/only-export-components
export function isSha(value: string): boolean {
  return /^[0-9a-f]{7,40}$/i.test(value.trim());
}

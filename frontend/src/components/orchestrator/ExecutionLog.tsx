/**
 * Execution log viewer. While the job is active it polls `GET /v1/jobs/{id}/events` with the `after`
 * cursor from the previous page and appends new events (never reloading what it already has). It stops
 * when the server reports the log complete or the job is no longer active. Every message, stage and data
 * value is rendered as plain text.
 */
import { useEffect, useId, useRef, useState, type FormEvent } from 'react';
import { useApi } from '../../services/ApiContext';
import { errorMessage } from '../../services/apiClient';
import type { JobEvent } from '../../types/orchestrator';
import { formatDateTime } from '../../utils/format';
import { Notice, Spinner } from '../States';
import { plainJson } from './constants';

const LOG_PAGE_SIZE = 500;
/** Events kept in the browser; older ones are dropped from view (the download has everything). */
const MAX_LOG_EVENTS = 10_000;
const MAX_LOG_MB_PER_ATTEMPT = 5;

interface Filters {
  q: string;
  level: string;
  stream: string;
  attempt: string;
}

const EMPTY: Filters = { q: '', level: '', stream: '', attempt: '' };

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

export function ExecutionLog({
  jobId,
  active,
  status,
  attempts,
  pollMs = 3000,
}: {
  jobId: string;
  /** The job may still produce events (claimed/starting/running/cancelling). */
  active: boolean;
  /**
   * The job's status. Any change re-checks once, so a job that went from queued to finished between two
   * page refreshes (never seen as active) still shows its log.
   */
  status?: string;
  /** Number of attempts (sessions) so far, for the attempt filter. */
  attempts: number;
  pollMs?: number;
}) {
  const api = useApi();
  const id = useId();
  const [filters, setFilters] = useState<Filters>(EMPTY);
  const [search, setSearch] = useState('');
  const [items, setItems] = useState<JobEvent[]>([]);
  const [complete, setComplete] = useState(false);
  const [polling, setPolling] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [autoScroll, setAutoScroll] = useState(true);
  const [download, setDownload] = useState<{ busy: boolean; error: unknown; expiresAt?: string }>({
    busy: false,
    error: null,
  });
  const scrollRef = useRef<HTMLOListElement>(null);
  const activeRef = useRef(active);
  const wakeRef = useRef<() => void>(() => undefined);

  useEffect(() => {
    activeRef.current = active;
    // A change in either direction re-checks once: a final fetch after the job stops, or a restart.
    wakeRef.current();
  }, [active, status]);

  useEffect(() => {
    const controller = new AbortController();
    let disposed = false;
    let timer: number | undefined;
    let running = false;
    let cursor: string | undefined;
    let done = false;

    const schedule = (ms: number) => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => void tick(), ms);
    };

    const tick = async () => {
      if (disposed || running) return;
      running = true;
      timer = undefined;
      setPolling(true);
      try {
        const page = await api.orchestrator.listJobEvents(
          jobId,
          {
            after: cursor,
            attempt: filters.attempt || undefined,
            stream: filters.stream || undefined,
            level: filters.level || undefined,
            q: filters.q || undefined,
            limit: LOG_PAGE_SIZE,
          },
          controller.signal,
        );
        if (disposed) return;
        setError(null);
        if (page.items.length) {
          setItems((prev) => {
            const next = prev.concat(page.items);
            return next.length > MAX_LOG_EVENTS ? next.slice(next.length - MAX_LOG_EVENTS) : next;
          });
        }
        if (page.after) cursor = page.after;
        done = page.complete;
        setComplete(page.complete);
        if (page.items.length >= LOG_PAGE_SIZE && page.after) schedule(0);
        else if (!done && activeRef.current) schedule(pollMs);
      } catch (err) {
        if (disposed) return;
        setError(err);
        if (activeRef.current) schedule(pollMs * 2);
      } finally {
        running = false;
        if (!disposed) setPolling(false);
      }
    };

    wakeRef.current = () => {
      if (!disposed && !running && timer === undefined && !done) void tick();
    };
    void tick();
    return () => {
      disposed = true;
      controller.abort();
      window.clearTimeout(timer);
      wakeRef.current = () => undefined;
    };
  }, [api, jobId, filters, pollMs]);

  useEffect(() => {
    const el = scrollRef.current;
    if (autoScroll && el) el.scrollTop = el.scrollHeight;
  }, [items, autoScroll]);

  /** New filters start a fresh read from the beginning of the log. */
  function changeFilters(patch: Partial<Filters>) {
    setItems([]);
    setComplete(false);
    setError(null);
    setFilters((f) => ({ ...f, ...patch }));
  }

  function applySearch(e: FormEvent) {
    e.preventDefault();
    changeFilters({ q: search.trim() });
  }

  async function openDownload() {
    setDownload({ busy: true, error: null });
    try {
      const res = await api.orchestrator.getJobLogDownload(jobId);
      if (!/^https:\/\//i.test(res.url)) throw new Error('The download link is not a secure URL.');
      window.open(res.url, '_blank', 'noopener,noreferrer');
      setDownload({ busy: false, error: null, expiresAt: res.expires_at });
    } catch (err) {
      setDownload({ busy: false, error: err });
    }
  }

  const bytes = items.reduce((sum, e) => sum + e.message.length, 0);
  const filtered = filters.q || filters.level || filters.stream || filters.attempt;

  return (
    <section className="card" aria-labelledby={`${id}-heading`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id={`${id}-heading`} className="m-0">
          Execution log
        </h2>
        <div className="flex flex-wrap items-center gap-3 text-[0.85rem]">
          <span data-testid="log-state" className="inline-flex items-center gap-1.5 text-muted">
            {polling && <Spinner small />}
            {complete ? 'Log complete' : active ? 'Live — updating' : 'Not running'}
          </span>
          <label className="flex items-center gap-1.5">
            <input type="checkbox" checked={autoScroll} onChange={(e) => setAutoScroll(e.target.checked)} />
            Auto-scroll
          </label>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => void openDownload()}
            disabled={download.busy}
          >
            {download.busy ? 'Preparing…' : 'Download'}
          </button>
        </div>
      </div>
      {download.error ? <Notice kind="error">Download failed: {errorMessage(download.error)}</Notice> : null}
      {download.expiresAt && (
        <p className="text-[0.8rem] text-muted">
          The download link opened in a new tab and expires at {formatDateTime(download.expiresAt)}.
        </p>
      )}

      <form
        className="my-3 flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center"
        onSubmit={applySearch}
      >
        <input
          type="search"
          aria-label="Search log"
          placeholder="Search log…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="sm:min-w-[220px] sm:flex-1"
        />
        <button type="submit" className="btn btn-secondary btn-sm">
          Search
        </button>
        <select
          aria-label="Filter by severity"
          value={filters.level}
          onChange={(e) => changeFilters({ level: e.target.value })}
        >
          <option value="">All severities</option>
          <option value="debug">Debug</option>
          <option value="info">Info</option>
          <option value="warning">Warning</option>
          <option value="error">Error</option>
        </select>
        <select
          aria-label="Filter by stream"
          value={filters.stream}
          onChange={(e) => changeFilters({ stream: e.target.value })}
        >
          <option value="">All streams</option>
          <option value="stdout">stdout</option>
          <option value="stderr">stderr</option>
          <option value="event">Events</option>
        </select>
        <select
          aria-label="Filter by attempt"
          value={filters.attempt}
          onChange={(e) => changeFilters({ attempt: e.target.value })}
        >
          <option value="">All attempts</option>
          {Array.from({ length: Math.max(attempts, 1) }, (_, i) => String(i + 1)).map((a) => (
            <option key={a} value={a}>
              Attempt {a}
            </option>
          ))}
        </select>
        {filtered && (
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => {
              setSearch('');
              changeFilters(EMPTY);
            }}
          >
            Clear
          </button>
        )}
      </form>

      {error ? <Notice kind="error">Could not load log events: {errorMessage(error)}</Notice> : null}

      <ol
        ref={scrollRef}
        aria-label="Log events"
        tabIndex={0}
        className="m-0 max-h-[60vh] list-none overflow-y-auto rounded-control border border-line bg-black/20 p-2 font-mono text-[0.8rem]"
      >
        {items.length === 0 ? (
          <li className="text-muted">
            {polling ? 'Loading…' : filtered ? 'No events match.' : 'No events yet.'}
          </li>
        ) : (
          items.map((e) => <LogLine key={`${e.attempt}-${e.seq}`} event={e} />)
        )}
      </ol>
      <p className="mt-2 text-[0.8rem] text-muted" data-testid="log-size">
        Showing {items.length.toLocaleString()} event(s), about {formatBytes(bytes)}
        {items.length >= MAX_LOG_EVENTS
          ? ` (only the latest ${MAX_LOG_EVENTS.toLocaleString()} are kept here)`
          : ''}
        . Each attempt&apos;s log is capped at {MAX_LOG_MB_PER_ATTEMPT} MB on the server (larger output ends
        with a &ldquo;truncated&rdquo; event); use Download for the full plain-text export.
      </p>
    </section>
  );
}

function LogLine({ event: e }: { event: JobEvent }) {
  const bad = e.stream === 'stderr' || e.level === 'error';
  const warn = !bad && e.level === 'warning';
  return (
    <li
      data-testid="log-line"
      data-stream={e.stream}
      data-level={e.level}
      className={`flex flex-wrap gap-x-2 border-b border-line/40 py-0.5 ${
        bad ? 'bg-bad/10 text-bad' : warn ? 'text-warn' : ''
      }`}
    >
      <time dateTime={e.at} className="flex-none text-muted">
        {formatDateTime(e.at)}
      </time>
      <span className="flex-none text-muted">#{e.attempt}</span>
      <span className="flex-none uppercase">{e.stream}</span>
      {e.level !== 'info' && <span className="flex-none font-semibold uppercase">{e.level}</span>}
      {e.stage && <span className="flex-none badge badge-neutral">{e.stage}</span>}
      <span className="min-w-0 flex-[1_1_100%] whitespace-pre-wrap wrap-anywhere sm:flex-1">{e.message}</span>
      {e.data && Object.keys(e.data).length > 0 && (
        <pre className="m-0 w-full overflow-x-auto whitespace-pre-wrap text-muted">{plainJson(e.data)}</pre>
      )}
    </li>
  );
}

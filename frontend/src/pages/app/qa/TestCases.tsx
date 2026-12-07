import { useId, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW } from '../../../components/Platform';
import { PriorityBadge, ResultBadge, TestTypeLabel } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading, Notice } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import type { CaseImportResult, TestCase, TestResult } from '../../../types/qa';
import { relativeTime } from '../../../utils/format';
import {
  PRIORITIES,
  PRIORITY_LABELS,
  qaErrorMessage,
  TEST_TYPES,
  TEST_TYPE_LABELS,
} from '../../../utils/qaLabels';
import { CaseForm } from './CaseForm';
import { qaLink, useQaProject } from './useQaProject';

const FILTER_KEYS = ['q', 'test_type', 'priority', 'tag', 'feature', 'status', 'sort'] as const;

/** Cases carry the latest result maintained by the runs module (not part of the public type). */
type CaseWithLatest = TestCase & { latest_result?: TestResult };

export default function TestCases() {
  useDocumentTitle('Test Cases');
  return (
    <QaPage
      title="Test Cases"
      description="Reusable, versioned test cases. Runs record the exact version executed."
    >
      <CasesBody />
    </QaPage>
  );
}

function CasesBody() {
  const api = useApi();
  const navigate = useNavigate();
  const { projectId } = useQaProject();
  const [f, setF] = useQueryParams(FILTER_KEYS);
  const [panel, setPanel] = useState<'none' | 'create' | 'import'>('none');
  const query = {
    q: f.q.trim() || undefined,
    test_type: f.test_type || undefined,
    priority: f.priority || undefined,
    tag: f.tag.trim() || undefined,
    feature: f.feature.trim() || undefined,
    status: f.status || undefined,
    sort: f.sort || undefined,
  };
  const filterKey = `${projectId}|${JSON.stringify(query)}`;
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) => api.qa.listCases(projectId, { ...query, limit: 50, cursor: pager.cursor }, signal),
    `cases:${filterKey}|${pager.cursor ?? ''}`,
  );
  const items = (state.data?.data.items ?? []) as CaseWithLatest[];
  const filtered = FILTER_KEYS.some((k) => k !== 'sort' && f[k]);
  const link = (c: TestCase) => qaLink(`/qa/cases/${encodeURIComponent(c.case_id)}`, projectId);

  return (
    <>
      <div className="mb-4 flex flex-wrap gap-2">
        <button
          type="button"
          className="btn btn-primary"
          aria-expanded={panel === 'create'}
          onClick={() => setPanel(panel === 'create' ? 'none' : 'create')}
        >
          New test case
        </button>
        <button
          type="button"
          className="btn btn-secondary"
          aria-expanded={panel === 'import'}
          onClick={() => setPanel(panel === 'import' ? 'none' : 'import')}
        >
          Import
        </button>
        <ExportButtons projectId={projectId} />
      </div>

      {panel === 'create' && (
        <section className="card" aria-labelledby="new-case-heading">
          <h2 id="new-case-heading">New test case</h2>
          <CaseForm
            submitLabel="Create test case"
            onCancel={() => setPanel('none')}
            onSubmit={async (input) => {
              const created = await api.qa.createCase(projectId, input);
              navigate(link(created));
            }}
          />
        </section>
      )}
      {panel === 'import' && <ImportPanel projectId={projectId} onImported={state.refresh} />}

      <section className="card">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <h2 className="m-0">Cases</h2>
          <RefreshBar {...state} onRefresh={state.refresh} />
        </div>
        <div className={FILTER_ROW} role="search" aria-label="Case filters">
          <input
            type="search"
            aria-label="Search test cases"
            placeholder="Search test cases…"
            value={f.q}
            onChange={(e) => setF({ q: e.target.value })}
          />
          <select
            aria-label="Test type"
            value={f.test_type}
            onChange={(e) => setF({ test_type: e.target.value })}
          >
            <option value="">All types</option>
            {TEST_TYPES.map((t) => (
              <option key={t} value={t}>
                {TEST_TYPE_LABELS[t]}
              </option>
            ))}
          </select>
          <select
            aria-label="Priority"
            value={f.priority}
            onChange={(e) => setF({ priority: e.target.value })}
          >
            <option value="">All priorities</option>
            {PRIORITIES.map((p) => (
              <option key={p} value={p}>
                {PRIORITY_LABELS[p]}
              </option>
            ))}
          </select>
          <input
            type="search"
            aria-label="Tag"
            placeholder="Tag"
            value={f.tag}
            onChange={(e) => setF({ tag: e.target.value })}
          />
          <input
            type="search"
            aria-label="Feature"
            placeholder="Feature"
            value={f.feature}
            onChange={(e) => setF({ feature: e.target.value })}
          />
          <select
            aria-label="Case status"
            value={f.status}
            onChange={(e) => setF({ status: e.target.value })}
          >
            <option value="">Active</option>
            <option value="archived">Archived</option>
            <option value="all">All</option>
          </select>
          <select aria-label="Sort" value={f.sort} onChange={(e) => setF({ sort: e.target.value })}>
            <option value="">Recently updated</option>
            <option value="title">Title</option>
            <option value="priority">Priority</option>
            <option value="created">Created</option>
          </select>
        </div>
        {state.loading ? (
          <Loading label="Loading test cases…" />
        ) : !state.data ? (
          <ErrorState title="Could not load test cases" message={qaErrorMessage(state.error)} />
        ) : items.length === 0 ? (
          <EmptyState title={filtered ? 'No cases match these filters' : 'No test cases yet'}>
            {!filtered && 'Create a test case or import them from JSON or CSV.'}
          </EmptyState>
        ) : (
          <>
            <div className="hidden overflow-x-auto md:block">
              <table className="table table-hover">
                <thead>
                  <tr>
                    <th>Title</th>
                    <th>Type</th>
                    <th>Priority</th>
                    <th>Feature</th>
                    <th>Tags</th>
                    <th>Latest result</th>
                    <th>Version</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {items.map((c) => (
                    <tr key={c.case_id} data-testid="case-row">
                      <td className="max-w-[360px]">
                        <Link to={link(c)} className="font-semibold wrap-anywhere">
                          {c.title}
                        </Link>
                        {c.status === 'archived' && (
                          <span className="badge badge-neutral ml-1">Archived</span>
                        )}
                      </td>
                      <td>
                        <TestTypeLabel type={c.test_type} />
                      </td>
                      <td>
                        <PriorityBadge priority={c.priority} />
                      </td>
                      <td className="wrap-anywhere">{c.feature ?? ''}</td>
                      <td className="wrap-anywhere">{c.tags.join(', ')}</td>
                      <td>
                        <ResultBadge result={c.latest_result} />
                      </td>
                      <td>v{c.current_version}</td>
                      <td>{relativeTime(c.updated_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <ul className="m-0 flex list-none flex-col gap-2 p-0 md:hidden" aria-label="Test cases">
              {items.map((c) => (
                <li key={c.case_id} className="rounded-control border border-line bg-elev px-3 py-2">
                  <Link to={link(c)} className="font-semibold wrap-anywhere">
                    {c.title}
                  </Link>
                  <div className="mt-1 flex flex-wrap items-center gap-1.5">
                    <TestTypeLabel type={c.test_type} />
                    <PriorityBadge priority={c.priority} />
                    <ResultBadge result={c.latest_result} />
                    {c.status === 'archived' && <span className="badge badge-neutral">Archived</span>}
                  </div>
                  <div className="mt-1 text-[0.8rem] text-muted wrap-anywhere">
                    {[c.feature, c.tags.join(', '), `v${c.current_version}`, relativeTime(c.updated_at)]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                </li>
              ))}
            </ul>
          </>
        )}
        <Pager
          page={pager.page}
          hasNext={!!state.data?.pagination?.next_cursor}
          onPrev={pager.prev}
          onNext={() => pager.next(state.data?.pagination?.next_cursor)}
          disabled={state.refreshing}
        />
      </section>
    </>
  );
}

function ExportButtons({ projectId }: { projectId: string }) {
  const api = useApi();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function download(format: 'json' | 'csv') {
    setError(null);
    setBusy(true);
    try {
      const exp = await api.qa.exportCases(projectId, format);
      const blob = new Blob([exp.content], { type: format === 'csv' ? 'text/csv' : 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = exp.filename || `test-cases.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 0);
    } catch (err) {
      setError(qaErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <button
        type="button"
        className="btn btn-secondary"
        disabled={busy}
        onClick={() => void download('json')}
      >
        Export JSON
      </button>
      <button
        type="button"
        className="btn btn-secondary"
        disabled={busy}
        onClick={() => void download('csv')}
      >
        Export CSV
      </button>
      {error && (
        <div className="w-full">
          <Notice kind="error">Export failed: {error}</Notice>
        </div>
      )}
    </>
  );
}

const MAX_IMPORT_BYTES = 1024 * 1024;

function ImportPanel({ projectId, onImported }: { projectId: string; onImported: () => void }) {
  const api = useApi();
  const id = useId();
  const [format, setFormat] = useState<'json' | 'csv'>('json');
  const [content, setContent] = useState('');
  const [result, setResult] = useState<CaseImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onFile(file: File | undefined) {
    setError(null);
    if (!file) return;
    if (file.size > MAX_IMPORT_BYTES) {
      setError('The file is larger than 1 MiB.');
      return;
    }
    if (/\.csv$/i.test(file.name)) setFormat('csv');
    else if (/\.json$/i.test(file.name)) setFormat('json');
    setContent(await file.text());
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setResult(null);
    if (!content.trim()) {
      setError('Choose a file or paste content to import.');
      return;
    }
    if (new Blob([content]).size > MAX_IMPORT_BYTES) {
      setError('The content is larger than 1 MiB.');
      return;
    }
    setBusy(true);
    try {
      const res = await api.qa.importCases(projectId, { format, content });
      setResult(res);
      if (res.created || res.updated) onImported();
    } catch (err) {
      setError(qaErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby={`${id}-heading`}>
      <h2 id={`${id}-heading`}>Import test cases</h2>
      <p className="text-[0.85rem] text-muted">
        JSON: an array of case objects (or <code>{'{ "cases": [...] }'}</code>). CSV: a header row with at
        least a <code>title</code> column; list columns use <code>;</code> and steps are one per line as{' '}
        <code>instruction =&gt; expected result</code>. Rows with a <code>case_id</code> update that case.
      </p>
      <form onSubmit={submit}>
        <div className="grid grid-cols-1 gap-x-5 md:grid-cols-2">
          <div className="field">
            <label htmlFor={`${id}-format`}>Format</label>
            <select
              id={`${id}-format`}
              value={format}
              onChange={(e) => setFormat(e.target.value as 'json' | 'csv')}
            >
              <option value="json">JSON</option>
              <option value="csv">CSV</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor={`${id}-file`}>File</label>
            <input
              id={`${id}-file`}
              type="file"
              accept=".json,.csv,application/json,text/csv"
              onChange={(e) => void onFile(e.target.files?.[0])}
            />
          </div>
          <div className="field md:col-span-2">
            <label htmlFor={`${id}-content`}>Or paste content</label>
            <textarea
              id={`${id}-content`}
              rows={6}
              className="font-mono text-[0.85rem]"
              value={content}
              onChange={(e) => setContent(e.target.value)}
            />
          </div>
        </div>
        {error && <Notice kind="error">{error}</Notice>}
        <button type="submit" className="btn btn-primary" disabled={busy}>
          Import
        </button>
      </form>
      {result && (
        <div className="mt-4" data-testid="import-result">
          <Notice kind={result.errors.length ? 'warning' : 'success'}>
            {result.created} created, {result.updated} updated, {result.skipped} skipped
            {result.errors.length ? `, ${result.errors.length} error(s)` : ''}.
          </Notice>
          {result.errors.length > 0 && (
            <div className="overflow-x-auto">
              <table className="table" aria-label="Import errors">
                <thead>
                  <tr>
                    <th>Row</th>
                    <th>Field</th>
                    <th>Issue</th>
                  </tr>
                </thead>
                <tbody>
                  {result.errors.map((er, i) => (
                    <tr key={`${er.row}-${er.field ?? ''}-${i}`}>
                      <td>{er.row}</td>
                      <td>{er.field ? <code>{er.field}</code> : '—'}</td>
                      <td className="wrap-anywhere">{er.issue}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

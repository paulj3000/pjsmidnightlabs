import { useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW } from '../../../components/Platform';
import { DefectStatusBadge, PriorityBadge, SeverityBadge } from '../../../components/qa/QaBadges';
import { QaPage } from '../../../components/qa/QaPage';
import { RefreshBar } from '../../../components/RefreshBar';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useAutoRefresh } from '../../../hooks/useAutoRefresh';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import { formatDateTime, relativeTime } from '../../../utils/format';
import { DEFECT_STATUS_LABELS, SEVERITY_LABELS } from '../../../utils/qaLabels';
import { DefectFields, EMPTY_DEFECT, defectInput, type DefectFormValues } from './defectForm';
import { ActionError, STACKED_TABLE } from './pageKit';
import { qaLink, useQaProject } from './useQaProject';

const PAGE_SIZE = 25;

export default function Defects() {
  useDocumentTitle('Defects');
  const [creating, setCreating] = useState(false);
  return (
    <QaPage
      title="Defects"
      description="Problems found while testing. Defects are never closed automatically."
      actions={
        <button type="button" className="btn btn-primary" onClick={() => setCreating((c) => !c)}>
          {creating ? 'Close' : 'New defect'}
        </button>
      }
    >
      {creating && <CreateDefect onCancel={() => setCreating(false)} />}
      <DefectList />
    </QaPage>
  );
}

function toggleCsv(csv: string, value: string, on: boolean): string {
  const set = new Set(csv ? csv.split(',') : []);
  if (on) set.add(value);
  else set.delete(value);
  return [...set].join(',');
}

function DefectList() {
  const api = useApi();
  const { projectId } = useQaProject();
  const [f, setF] = useQueryParams(['status', 'severity', 'assignee', 'q', 'open', 'sort'] as const);
  const filterKey = JSON.stringify([projectId, f]);
  const pager = useCursorPager(filterKey);
  const state = useAutoRefresh(
    (signal) =>
      api.qa.listDefects(
        projectId,
        {
          status: f.status || undefined,
          severity: f.severity || undefined,
          assignee: f.assignee.trim() || undefined,
          q: f.q.trim() || undefined,
          open: f.open === '1' ? 'true' : undefined,
          sort: f.sort || undefined,
          limit: PAGE_SIZE,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const { data, error, loading } = state;
  const filtered = !!(f.status || f.severity || f.assignee || f.q || f.open);
  const statuses = f.status ? f.status.split(',') : [];
  const severities = f.severity ? f.severity.split(',') : [];

  return (
    <section className="card" aria-label="Defect list">
      <div className={FILTER_ROW} role="search">
        <input
          type="search"
          aria-label="Search defects"
          placeholder="Search defects…"
          value={f.q}
          onChange={(e) => setF({ q: e.target.value })}
        />
        <input
          aria-label="Filter by assignee"
          placeholder="Assignee…"
          value={f.assignee}
          onChange={(e) => setF({ assignee: e.target.value })}
        />
        <select aria-label="Sort defects" value={f.sort} onChange={(e) => setF({ sort: e.target.value })}>
          <option value="">Recently updated</option>
          <option value="created">Recently created</option>
          <option value="severity">Severity</option>
          <option value="priority">Priority</option>
        </select>
        <label className="flex items-center gap-1.5 text-[0.85rem]">
          <input
            type="checkbox"
            checked={f.open === '1'}
            onChange={(e) => setF({ open: e.target.checked ? '1' : '' })}
          />
          Open only
        </label>
        <RefreshBar {...state} onRefresh={state.refresh} />
      </div>
      <details className="mb-4">
        <summary className="cursor-pointer text-[0.9rem]">
          Status and severity filters
          {statuses.length + severities.length > 0 && ` (${statuses.length + severities.length} selected)`}
        </summary>
        <div className="mt-2 grid gap-3 sm:grid-cols-2">
          <fieldset>
            <legend className="font-semibold">Status</legend>
            <div className="flex flex-wrap gap-x-3 gap-y-1">
              {Object.entries(DEFECT_STATUS_LABELS).map(([v, l]) => (
                <label key={v} className="flex items-center gap-1 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={statuses.includes(v)}
                    onChange={(e) => setF({ status: toggleCsv(f.status, v, e.target.checked) })}
                  />
                  {l}
                </label>
              ))}
            </div>
          </fieldset>
          <fieldset>
            <legend className="font-semibold">Severity</legend>
            <div className="flex flex-wrap gap-x-3 gap-y-1">
              {Object.entries(SEVERITY_LABELS).map(([v, l]) => (
                <label key={v} className="flex items-center gap-1 text-[0.88rem]">
                  <input
                    type="checkbox"
                    checked={severities.includes(v)}
                    onChange={(e) => setF({ severity: toggleCsv(f.severity, v, e.target.checked) })}
                  />
                  {l}
                </label>
              ))}
            </div>
          </fieldset>
        </div>
      </details>

      {loading && <Loading label="Loading defects…" />}
      {error && !data && <ErrorState message={errorMessage(error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title={filtered ? 'No defects match these filters' : 'No defects yet'} />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Defect</th>
                    <th>Status</th>
                    <th>Severity</th>
                    <th>Priority</th>
                    <th>Assignee</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((d) => (
                    <tr key={d.defect_id} data-testid="defect-row">
                      <td>
                        <span className="mr-2 text-[0.8rem] text-muted">{d.key}</span>
                        <Link
                          to={qaLink(`/qa/defects/${d.defect_id}`, projectId)}
                          className="font-semibold wrap-anywhere"
                        >
                          {d.title}
                        </Link>
                      </td>
                      <td>
                        <DefectStatusBadge status={d.status} />
                      </td>
                      <td>
                        <SeverityBadge severity={d.severity} />
                      </td>
                      <td>
                        <PriorityBadge priority={d.priority} />
                      </td>
                      <td className="wrap-anywhere">{d.assignee || <span className="text-muted">—</span>}</td>
                      <td title={formatDateTime(d.updated_at)}>{relativeTime(d.updated_at)}</td>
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

function CreateDefect({ onCancel }: { onCancel: () => void }) {
  const api = useApi();
  const navigate = useNavigate();
  const { projectId } = useQaProject();
  const [values, setValues] = useState<DefectFormValues>(EMPTY_DEFECT);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const defect = await api.qa.createDefect(projectId, defectInput(values, false));
      navigate(qaLink(`/qa/defects/${defect.defect_id}`, projectId));
    } catch (err) {
      setError(err);
      setBusy(false);
    }
  }

  return (
    <section className="card" aria-labelledby="new-defect-heading">
      <h2 id="new-defect-heading">New defect</h2>
      <form onSubmit={submit} className="max-w-[900px]">
        <DefectFields values={values} onChange={(p) => setValues((v) => ({ ...v, ...p }))} />
        <ActionError error={error} />
        <div className="flex gap-2">
          <button type="submit" className="btn btn-primary" disabled={busy || !values.title.trim()}>
            Create defect
          </button>
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            Cancel
          </button>
        </div>
      </form>
    </section>
  );
}

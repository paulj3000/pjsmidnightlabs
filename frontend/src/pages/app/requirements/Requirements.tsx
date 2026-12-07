import { Link } from 'react-router';
import { Pager } from '../../../components/Pager';
import { FILTER_ROW } from '../../../components/Platform';
import { RequirementStatusBadge } from '../../../components/requirements/RequirementBadges';
import { RequirementsPage } from '../../../components/requirements/RequirementsPage';
import { REQUIREMENT_PRIORITIES } from '../../../components/requirements/requirementOptions';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useCursorPager } from '../../../hooks/useCursorPager';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useQueryParams } from '../../../hooks/useQueryParams';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import { REQUIREMENT_STATUSES, REQUIREMENT_TYPES } from '../../../types/work';
import { formatDateTime, labelize, relativeTime } from '../../../utils/format';
import { STACKED_TABLE, useLoader } from '../qa/pageKit';
import { qaLink, useQaProject } from '../qa/useQaProject';

const PAGE_SIZE = 25;

export default function Requirements() {
  useDocumentTitle('Requirements');
  const { projectId } = useQaProject();
  return (
    <RequirementsPage
      title="Requirements"
      description="What the project must do, versioned and traced through tasks, pull requests and QA. Code alone never verifies a requirement."
      actions={
        <Link className="btn btn-primary" to={qaLink('/requirements/new', projectId)}>
          New requirement
        </Link>
      }
    >
      <RequirementList />
    </RequirementsPage>
  );
}

function RequirementList() {
  const api = useApi();
  const { projectId } = useQaProject();
  const [f, setF] = useQueryParams(['status', 'type', 'priority', 'q'] as const);
  const filterKey = JSON.stringify([projectId, f]);
  const pager = useCursorPager(filterKey);
  const list = useLoader(
    (signal) =>
      api.work.listRequirements(
        projectId,
        {
          status: f.status || undefined,
          type: f.type || undefined,
          priority: f.priority || undefined,
          q: f.q.trim() || undefined,
          limit: PAGE_SIZE,
          cursor: pager.cursor,
        },
        signal,
      ),
    `${filterKey}|${pager.cursor ?? ''}`,
  );
  const filtered = !!(f.status || f.type || f.priority || f.q);
  const data = list.data;

  return (
    <section className="card" aria-label="Requirement list">
      <div className={FILTER_ROW} role="search">
        <input
          type="search"
          aria-label="Search requirements"
          placeholder="Search title or number…"
          value={f.q}
          onChange={(e) => setF({ q: e.target.value })}
        />
        <select
          aria-label="Filter by status"
          value={f.status}
          onChange={(e) => setF({ status: e.target.value })}
        >
          <option value="">All statuses</option>
          {REQUIREMENT_STATUSES.map((s) => (
            <option key={s} value={s}>
              {labelize(s)}
            </option>
          ))}
        </select>
        <select aria-label="Filter by type" value={f.type} onChange={(e) => setF({ type: e.target.value })}>
          <option value="">All types</option>
          {REQUIREMENT_TYPES.map((s) => (
            <option key={s} value={s}>
              {labelize(s)}
            </option>
          ))}
        </select>
        <select
          aria-label="Filter by priority"
          value={f.priority}
          onChange={(e) => setF({ priority: e.target.value })}
        >
          <option value="">All priorities</option>
          {REQUIREMENT_PRIORITIES.map((s) => (
            <option key={s} value={s}>
              {labelize(s)}
            </option>
          ))}
        </select>
      </div>
      {list.loading && <Loading label="Loading requirements…" />}
      {list.error && !data && <ErrorState message={errorMessage(list.error)} />}
      {data &&
        (data.data.items.length === 0 ? (
          <EmptyState title={filtered ? 'No requirements match these filters' : 'No requirements yet'} />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className={STACKED_TABLE}>
                <thead>
                  <tr>
                    <th>Requirement</th>
                    <th>Type</th>
                    <th>Priority</th>
                    <th>Status</th>
                    <th>Version</th>
                    <th>Updated</th>
                  </tr>
                </thead>
                <tbody>
                  {data.data.items.map((r) => (
                    <tr key={r.requirement_id} data-testid="requirement-row">
                      <td>
                        <span className="mr-2 text-[0.8rem] text-muted">{r.key}</span>
                        <Link
                          to={qaLink(`/requirements/${r.requirement_id}`, projectId)}
                          className="font-semibold wrap-anywhere"
                        >
                          {r.title}
                        </Link>
                      </td>
                      <td>{labelize(r.type)}</td>
                      <td>{labelize(r.priority)}</td>
                      <td>
                        <RequirementStatusBadge status={r.status} />
                      </td>
                      <td>v{r.version}</td>
                      <td title={formatDateTime(r.updated_at)}>{relativeTime(r.updated_at)}</td>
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

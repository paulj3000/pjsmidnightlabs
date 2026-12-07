import { Link } from 'react-router';
import { RequirementStatusBadge, VerdictBadge } from '../../../components/requirements/RequirementBadges';
import { RequirementsPage } from '../../../components/requirements/RequirementsPage';
import { EmptyState, ErrorState, Loading } from '../../../components/States';
import { useDocumentTitle } from '../../../hooks/useDocumentTitle';
import { useApi } from '../../../services/ApiContext';
import { errorMessage } from '../../../services/apiClient';
import type { RequirementTrace } from '../../../types/work';
import { STACKED_TABLE, useLoader } from '../qa/pageKit';
import { qaLink, useQaProject } from '../qa/useQaProject';

export default function Traceability() {
  useDocumentTitle('Traceability');
  return (
    <RequirementsPage
      title="Traceability"
      description="Every requirement traced through tasks, pull requests, automated tests and manual QA to user verification. Merged code alone never counts as verification."
    >
      <Matrix />
    </RequirementsPage>
  );
}

function totals(t: RequirementTrace) {
  let prs = 0;
  let merged = 0;
  let autoPassed = 0;
  let autoFailed = 0;
  let manualPassed = 0;
  let manualFailed = 0;
  let notRun = 0;
  let verified = 0;
  for (const task of t.tasks) {
    prs += task.pull_requests.length;
    merged += task.pull_requests.filter((p) => p.merged).length;
    autoPassed += task.automated.passed;
    autoFailed += task.automated.failed;
    manualPassed += task.manual.passed;
    manualFailed += task.manual.failed;
    notRun += task.manual.not_run;
    if (task.verified) verified += 1;
  }
  return { prs, merged, autoPassed, autoFailed, manualPassed, manualFailed, notRun, verified };
}

function Matrix() {
  const api = useApi();
  const { projectId } = useQaProject();
  const matrix = useLoader((signal) => api.work.getTraceability(projectId, signal), projectId);
  if (matrix.loading) return <Loading label="Loading traceability…" />;
  if (matrix.error && !matrix.data)
    return <ErrorState title="Could not load traceability" message={errorMessage(matrix.error)} />;
  const rows = matrix.data ?? [];
  if (rows.length === 0)
    return (
      <EmptyState title="No requirements yet">
        <Link to={qaLink('/requirements/new', projectId)}>Create a requirement</Link> to start tracing work.
      </EmptyState>
    );
  return (
    <section className="card" aria-label="Traceability matrix">
      <div className="overflow-x-auto">
        <table className={STACKED_TABLE}>
          <thead>
            <tr>
              <th>Requirement</th>
              <th>Tasks</th>
              <th>Pull requests</th>
              <th>Automated tests</th>
              <th>Manual QA</th>
              <th>Defects</th>
              <th>Verdict</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((t) => {
              const n = totals(t);
              return (
                <tr key={t.requirement.requirement_id} data-testid="trace-row">
                  <td>
                    <span className="mr-2 text-[0.8rem] text-muted">{t.requirement.key}</span>
                    <Link
                      to={qaLink(`/requirements/${t.requirement.requirement_id}`, projectId)}
                      className="font-semibold wrap-anywhere"
                    >
                      {t.requirement.title}
                    </Link>
                    <div className="mt-1">
                      <RequirementStatusBadge status={t.requirement.status} />
                    </div>
                  </td>
                  <td>
                    {t.tasks.length === 0 ? (
                      <span className="text-muted">None</span>
                    ) : (
                      `${t.tasks.length} (${n.verified} verified)`
                    )}
                  </td>
                  <td>
                    {n.prs === 0 ? <span className="text-muted">None</span> : `${n.merged}/${n.prs} merged`}
                  </td>
                  <td>
                    {n.autoPassed + n.autoFailed === 0 ? (
                      <span className="text-muted">No results</span>
                    ) : (
                      `${n.autoPassed} passed, ${n.autoFailed} failed`
                    )}
                  </td>
                  <td>
                    {n.manualPassed + n.manualFailed + n.notRun === 0 ? (
                      <span className="text-muted">None</span>
                    ) : (
                      `${n.manualPassed} passed, ${n.manualFailed} failed, ${n.notRun} not run`
                    )}
                  </td>
                  <td>
                    {t.defects.open} open, {t.defects.closed} closed
                  </td>
                  <td>
                    <VerdictBadge verdict={t.verdict} />
                    {t.explanation.length > 0 && (
                      <details className="mt-1 text-[0.82rem]">
                        <summary className="cursor-pointer">Why</summary>
                        <ul className="m-0 pl-4">
                          {t.explanation.map((e, i) => (
                            <li key={i} className="wrap-anywhere">
                              {e}
                            </li>
                          ))}
                        </ul>
                      </details>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

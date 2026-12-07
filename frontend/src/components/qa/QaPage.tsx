/**
 * Frame of every QA Manager page: header, project picker and the QA section navigation. Children are
 * rendered only once a project is selected; they read it themselves with useQaProject().
 */
import { useId, type ReactNode } from 'react';
import { Link, NavLink } from 'react-router';
import { PageHeader } from '../Platform';
import { EmptyState, ErrorState, Loading } from '../States';
import { qaLink, useQaProject } from '../../pages/app/qa/useQaProject';

const QA_SECTIONS: Array<{ to: string; label: string; end?: boolean }> = [
  { to: '/qa', label: 'Overview', end: true },
  { to: '/qa/plans', label: 'Test Plans' },
  { to: '/qa/cases', label: 'Test Cases' },
  { to: '/qa/runs', label: 'Test Runs' },
  { to: '/qa/automated', label: 'Automated Tests' },
  { to: '/qa/defects', label: 'Defects' },
  { to: '/qa/regression', label: 'Regression' },
  { to: '/qa/readiness', label: 'Release Readiness' },
  { to: '/qa/settings', label: 'Settings' },
];

export function QaNav({ projectId }: { projectId: string }) {
  return (
    <nav aria-label="QA sections" className="mb-5 overflow-x-auto border-b border-line">
      <ul className="m-0 flex list-none gap-1 p-0">
        {QA_SECTIONS.map((s) => (
          <li key={s.to}>
            <NavLink
              end={s.end}
              to={qaLink(s.to, projectId)}
              className={({ isActive }) =>
                `block border-b-2 px-3 py-2 whitespace-nowrap no-underline! ${
                  isActive ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
                }`
              }
            >
              {s.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export function ProjectPicker() {
  const id = useId();
  const { projectId, projects, setProjectId } = useQaProject();
  if (!projects || projects.length === 0) return null;
  return (
    <div className="field mb-0! w-full sm:w-auto sm:min-w-[260px]">
      <label htmlFor={id}>Project</label>
      <select id={id} value={projectId} onChange={(e) => setProjectId(e.target.value)}>
        {projects.map((p) => (
          <option key={p.project_id} value={p.project_id}>
            {p.name}
            {p.status === 'archived' ? ' (archived)' : ''}
          </option>
        ))}
      </select>
    </div>
  );
}

export function QaPage({
  title,
  description,
  actions,
  breadcrumb,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  breadcrumb?: ReactNode;
  children?: ReactNode;
}) {
  const { projectId, projects, loading, error } = useQaProject();
  let body: ReactNode;
  if (loading) body = <Loading label="Loading projects…" />;
  else if (error) body = <ErrorState title="Could not load projects" message={errorText(error)} />;
  else if (!projects || projects.length === 0)
    body = (
      <EmptyState title="No projects yet">
        QA plans, cases, runs and defects belong to a project. <Link to="/projects">Create a project</Link> to
        start using the QA Manager.
      </EmptyState>
    );
  else if (!projectId) body = <EmptyState title="Select a project" />;
  else body = children;

  return (
    <>
      <PageHeader
        title={title}
        description={description}
        breadcrumb={breadcrumb}
        actions={
          <div className="flex w-full flex-col gap-3 sm:w-auto sm:flex-row sm:items-end">
            <ProjectPicker />
            {actions}
          </div>
        }
      />
      <QaNav projectId={projectId} />
      {body}
    </>
  );
}

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : 'The request failed.';
}

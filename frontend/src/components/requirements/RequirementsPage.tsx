/**
 * Frame of the Requirements Manager pages: header, project picker and section navigation. Children
 * render only once a project is selected; they read it with useQaProject().
 */
import type { ReactNode } from 'react';
import { Link, NavLink } from 'react-router';
import { qaLink, useQaProject } from '../../pages/app/qa/useQaProject';
import { PageHeader } from '../Platform';
import { ProjectPicker } from '../qa/QaPage';
import { EmptyState, ErrorState, Loading } from '../States';

const SECTIONS: Array<{ to: string; label: string; end?: boolean }> = [
  { to: '/requirements', label: 'Requirements', end: true },
  { to: '/requirements/traceability', label: 'Traceability' },
];

export function RequirementsPage({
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
  else if (error)
    body = (
      <ErrorState
        title="Could not load projects"
        message={error instanceof Error ? error.message : 'The request failed.'}
      />
    );
  else if (!projects || projects.length === 0)
    body = (
      <EmptyState title="No projects yet">
        Requirements belong to a project. <Link to="/projects">Create a project</Link> first.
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
      <nav aria-label="Requirements sections" className="mb-5 overflow-x-auto border-b border-line">
        <ul className="m-0 flex list-none gap-1 p-0">
          {SECTIONS.map((s) => (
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
      {body}
    </>
  );
}

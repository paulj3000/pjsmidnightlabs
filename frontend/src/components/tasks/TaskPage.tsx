/**
 * Frame of every Task Manager page: header, project picker and the Tasks section navigation. Children
 * render once a project is selected; they read it with useQaProject() (the shared `?project=` hook).
 */
import type { ReactNode } from 'react';
import { Link, NavLink } from 'react-router';
import { PageHeader } from '../Platform';
import { ProjectPicker } from '../qa/QaPage';
import { EmptyState, ErrorState, Loading } from '../States';
import { useQaProject } from '../../pages/app/qa/useQaProject';
import { taskLink } from '../../utils/taskLabels';

const TASK_SECTIONS: Array<{ to: string; label: string; end?: boolean }> = [
  { to: '/tasks', label: 'Dashboard', end: true },
  { to: '/tasks/list', label: 'List' },
  { to: '/tasks/board', label: 'Board' },
  { to: '/tasks/dependencies', label: 'Dependencies' },
  { to: '/tasks/milestones', label: 'Milestones' },
  { to: '/tasks/settings', label: 'Workflow settings' },
];

export function TaskNav({ projectId }: { projectId: string }) {
  return (
    <nav aria-label="Task sections" className="mb-5 overflow-x-auto border-b border-line">
      <ul className="m-0 flex list-none gap-1 p-0">
        {TASK_SECTIONS.map((s) => (
          <li key={s.to}>
            <NavLink
              end={s.end}
              to={taskLink(s.to, projectId)}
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

export function TaskPage({
  title,
  description,
  actions,
  breadcrumb,
  hidePicker = false,
  children,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  breadcrumb?: ReactNode;
  /** Detail pages are bound to one project; the picker is hidden there. */
  hidePicker?: boolean;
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
        Tasks belong to a project. <Link to="/projects">Create a project</Link> to start using the Task
        Manager.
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
            {!hidePicker && <ProjectPicker />}
            {actions}
          </div>
        }
      />
      <TaskNav projectId={projectId} />
      {body}
    </>
  );
}

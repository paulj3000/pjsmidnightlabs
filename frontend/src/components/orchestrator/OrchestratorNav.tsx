import { NavLink } from 'react-router';

const LINKS = [
  { to: '/orchestrator', label: 'Jobs', end: true },
  { to: '/orchestrator/jobs/new', label: 'New job', end: true },
  { to: '/orchestrator/prompts', label: 'Prompt templates', end: false },
  { to: '/orchestrator/rules', label: 'Rules', end: false },
  { to: '/orchestrator/recommendations', label: 'Recommendations', end: true },
];

/** Section navigation shared by the orchestrator pages. */
export function OrchestratorNav() {
  return (
    <nav aria-label="Orchestrator sections" className="mb-4 overflow-x-auto border-b border-line">
      <ul className="m-0 flex list-none gap-1 p-0">
        {LINKS.map((l) => (
          <li key={l.to}>
            <NavLink
              end={l.end}
              to={l.to}
              className={({ isActive }) =>
                `block border-b-2 px-3 py-2 whitespace-nowrap no-underline! ${
                  isActive ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink'
                }`
              }
            >
              {l.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

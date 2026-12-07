import { NavLink, Outlet } from 'react-router';
import { QA_DOCS } from './qaDocs';
import { AI_DOCS, INTEGRATION_DOCS, ORCHESTRATOR_DOCS, PLATFORM_DOCS, TASK_DOCS } from './workDocs';

interface DocLink {
  to: string;
  label: string;
  end?: boolean;
}

const DOC_GROUPS: { heading: string; pages: DocLink[] }[] = [
  {
    heading: 'Docs',
    pages: [
      { to: '/docs', label: 'Overview', end: true },
      { to: '/docs/integration', label: 'Integration' },
      { to: '/docs/github-integration', label: 'GitHub integration' },
    ],
  },
  {
    heading: 'Quality Assurance',
    pages: QA_DOCS.map((d) => ({ to: `/docs/${d.path}`, label: d.label, end: d.path === 'qa' })),
  },
  {
    heading: 'Tasks and requirements',
    pages: TASK_DOCS.map((d) => ({ to: `/docs/${d.path}`, label: d.label, end: d.path === 'tasks' })),
  },
  {
    heading: 'Integrations',
    pages: INTEGRATION_DOCS.map((d) => ({
      to: `/docs/${d.path}`,
      label: d.label,
      end: d.path === 'integrations',
    })),
  },
  {
    heading: 'Remote orchestration',
    pages: ORCHESTRATOR_DOCS.map((d) => ({
      to: `/docs/${d.path}`,
      label: d.label,
      end: d.path === 'orchestrator',
    })),
  },
  {
    heading: 'AI',
    pages: AI_DOCS.map((d) => ({ to: `/docs/${d.path}`, label: d.label })),
  },
  {
    heading: 'Operations and releases',
    pages: PLATFORM_DOCS.map((d) => ({ to: `/docs/${d.path}`, label: d.label })),
  },
];

/** Documentation shell: a section navigation beside the page (above it on small screens). */
export function DocsLayout() {
  return (
    <div className="grid grid-cols-1 gap-8 md:grid-cols-[200px_minmax(0,1fr)]">
      <nav aria-label="Documentation" className="md:sticky md:top-6 md:self-start">
        {DOC_GROUPS.map((group) => (
          <div key={group.heading} className="mb-4">
            <p className="mb-2 text-[0.72rem] tracking-[0.06em] text-muted uppercase">{group.heading}</p>
            <ul className="m-0 flex list-none flex-wrap gap-1 p-0 md:flex-col">
              {group.pages.map((p) => (
                <li key={p.to}>
                  <NavLink
                    to={p.to}
                    end={p.end}
                    className={({ isActive }) =>
                      `block rounded-control px-3 py-1.5 no-underline! hover:bg-hover hover:text-ink ${
                        isActive ? 'bg-accent/14 text-ink' : 'text-muted'
                      }`
                    }
                  >
                    {p.label}
                  </NavLink>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>
      <div className="min-w-0">
        <Outlet />
      </div>
    </div>
  );
}

import { NavLink, Outlet } from 'react-router';

const DOC_PAGES = [
  { to: '/docs', label: 'Overview', end: true },
  { to: '/docs/integration', label: 'Integration' },
  { to: '/docs/github-integration', label: 'GitHub integration' },
] as const;

/** Documentation shell: a section navigation beside the page (above it on small screens). */
export function DocsLayout() {
  return (
    <div className="grid grid-cols-1 gap-8 md:grid-cols-[200px_minmax(0,1fr)]">
      <nav aria-label="Documentation" className="md:sticky md:top-6 md:self-start">
        <p className="mb-2 text-[0.72rem] tracking-[0.06em] text-muted uppercase">Docs</p>
        <ul className="m-0 flex list-none flex-wrap gap-1 p-0 md:flex-col">
          {DOC_PAGES.map((p) => (
            <li key={p.to}>
              <NavLink
                to={p.to}
                end={'end' in p}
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
      </nav>
      <div className="min-w-0">
        <Outlet />
      </div>
    </div>
  );
}

import { Link } from 'react-router';
import { useAuth } from '../auth/useAuth';

/** Site-wide footer in the style of github.com: small mark, copyright and a row of links. */
export function SiteFooter({ className = '' }: { className?: string }) {
  const { user } = useAuth();
  const links: { to: string; label: string }[] = [
    { to: '/', label: 'Home' },
    { to: '/docs', label: 'Docs' },
    { to: '/docs/integration', label: 'Integration' },
    { to: '/docs/github-integration', label: 'GitHub integration' },
    user ? { to: '/dashboard', label: 'Dashboard' } : { to: '/signin', label: 'Sign in' },
  ];
  return (
    <footer
      className={`border-t border-line px-[clamp(1rem,4vw,3rem)] py-6 text-[0.8rem] text-muted ${className}`}
      aria-label="Site"
    >
      <div className="mx-auto flex max-w-[1280px] flex-col items-center gap-3 sm:flex-row sm:justify-between">
        <div className="flex items-center gap-2">
          <svg className="size-5 flex-none" viewBox="0 0 64 64" aria-hidden="true">
            <path d="M40 12a20 20 0 1 0 12 34A16 16 0 1 1 40 12z" fill="currentColor" />
          </svg>
          <span>© {new Date().getFullYear()} Pjs Midnight Labs</span>
        </div>
        <nav aria-label="Footer">
          <ul className="m-0 flex list-none flex-wrap justify-center gap-x-5 gap-y-1 p-0">
            {links.map((l) => (
              <li key={l.to}>
                <Link to={l.to} className="text-muted no-underline! hover:text-accent hover:underline!">
                  {l.label}
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </div>
    </footer>
  );
}

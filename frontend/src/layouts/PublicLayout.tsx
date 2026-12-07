import { Link, NavLink, Outlet } from 'react-router';
import { useAuth } from '../auth/useAuth';
import { Brand } from '../components/Brand';

export function PublicLayout() {
  const { user } = useAuth();
  return (
    <div>
      <a
        href="#main"
        className="absolute top-0 -left-[999px] z-[100] bg-accent px-4 py-2 text-black focus:left-2"
      >
        Skip to content
      </a>
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-line px-[clamp(1rem,4vw,3rem)] py-4">
        <Brand />
        <nav className="flex items-center gap-4 [&_a.active]:text-ink" aria-label="Main">
          <NavLink to="/docs">Documentation</NavLink>
          {user ? (
            <Link to="/dashboard" className="btn btn-primary btn-sm">
              Open dashboard
            </Link>
          ) : (
            <>
              <NavLink to="/signin">Sign in</NavLink>
              <Link to="/signup" className="btn btn-primary btn-sm">
                Sign up
              </Link>
            </>
          )}
        </nav>
      </header>
      <main id="main" className="mx-auto max-w-[1100px] px-[clamp(1rem,4vw,3rem)] py-8">
        <Outlet />
      </main>
      <footer className="px-4 py-8 text-center text-[0.8rem] text-muted">
        © Pjs Midnight Labs · Agent Monitoring &amp; Development Operations
      </footer>
    </div>
  );
}

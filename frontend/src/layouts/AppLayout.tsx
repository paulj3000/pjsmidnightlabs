import { useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router';
import { useAuth } from '../auth/useAuth';
import { Brand } from '../components/Brand';
import { SiteFooter } from '../components/SiteFooter';
import { NotificationsInbox } from '../components/NotificationsInbox';
import { UserMenu } from '../components/UserMenu';
import { MODULES } from '../modules/registry';

const PRIMARY = MODULES.filter((m) => m.group === 'primary');
const AI = MODULES.filter((m) => m.group === 'ai');
const SECONDARY = MODULES.filter((m) => m.group === 'secondary');
const LINK =
  'flex items-center gap-2.5 rounded-control px-3 py-[0.55rem] font-medium no-underline! hover:bg-hover hover:text-ink';

export function AppLayout() {
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  const [menuOpen, setMenuOpen] = useState(false);
  const close = () => setMenuOpen(false);

  async function handleSignOut() {
    await signOut();
    navigate('/signin', { replace: true });
  }

  return (
    <div className="grid min-h-screen grid-cols-1 grid-rows-[auto_1fr] [grid-template-areas:'top''main'] lg:grid-cols-[240px_1fr] lg:[grid-template-areas:'top_top''side_main']">
      <a
        href="#main"
        className="absolute top-0 -left-[999px] z-[100] bg-accent px-4 py-2 text-black focus:left-2"
      >
        Skip to content
      </a>
      <header className="sticky top-0 z-20 flex items-center gap-4 border-b border-line bg-bg/85 px-5 py-[0.7rem] backdrop-blur-[8px] [grid-area:top]">
        <button
          type="button"
          className="inline-block size-10 cursor-pointer rounded-control border border-line-strong bg-transparent text-[1.2rem] text-ink lg:hidden"
          aria-label="Toggle navigation"
          aria-expanded={menuOpen}
          aria-controls="app-sidebar"
          onClick={() => setMenuOpen((o) => !o)}
        >
          ☰
        </button>
        <Brand to="/dashboard" />
        <div className="ml-auto flex min-w-0 items-center gap-3">
          <NotificationsInbox />
          {user && <UserMenu user={user} onSignOut={() => void handleSignOut()} />}
        </div>
      </header>
      <nav
        id="app-sidebar"
        aria-label="Dashboard"
        className={`fixed inset-y-0 left-0 z-40 w-[min(80vw,240px)] border-r border-line bg-elev px-3 pt-[4.5rem] pb-4 transition-transform max-lg:overflow-y-auto duration-200 [grid-area:side] lg:static lg:z-auto lg:w-auto lg:translate-x-0 lg:pt-4 ${
          menuOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <ul className="sticky top-[4.5rem] m-0 list-none p-0 lg:max-h-[calc(100vh-5.5rem)] lg:overflow-y-auto">
          {PRIMARY.map((item) => (
            <li key={item.id}>
              <NavLink
                to={item.to}
                onClick={close}
                className={({ isActive }) => `${LINK} ${isActive ? 'bg-accent/14 text-ink' : 'text-muted'}`}
              >
                <span className="w-[1.2rem] text-center text-accent" aria-hidden="true">
                  {item.icon}
                </span>
                {item.label}
              </NavLink>
            </li>
          ))}
          <li
            className="mt-4 mb-1 px-3 text-[0.72rem] tracking-[0.06em] text-muted uppercase"
            aria-hidden="true"
          >
            AI
          </li>
          {AI.map((item) => (
            <li key={item.id}>
              <NavLink
                to={item.to}
                end={item.end}
                onClick={close}
                className={({ isActive }) => `${LINK} ${isActive ? 'bg-accent/14 text-ink' : 'text-muted'}`}
              >
                <span className="w-[1.2rem] text-center text-accent" aria-hidden="true">
                  {item.icon}
                </span>
                {item.label}
              </NavLink>
            </li>
          ))}
          <li
            className="mt-4 mb-1 px-3 text-[0.72rem] tracking-[0.06em] text-muted uppercase"
            aria-hidden="true"
          >
            Tools
          </li>
          {SECONDARY.map((item) => (
            <li key={item.id}>
              <NavLink
                to={item.to}
                onClick={close}
                className={({ isActive }) => `${LINK} ${isActive ? 'bg-accent/14 text-ink' : 'text-muted'}`}
              >
                <span className="w-[1.2rem] text-center text-accent" aria-hidden="true">
                  {item.icon}
                </span>
                {item.label}
              </NavLink>
            </li>
          ))}
          <li>
            <NavLink to="/docs" onClick={close} className={`${LINK} text-muted`}>
              <span className="w-[1.2rem] text-center text-accent" aria-hidden="true">
                ?
              </span>
              Documentation
            </NavLink>
          </li>
        </ul>
      </nav>
      {menuOpen && (
        <div
          className="fixed inset-0 z-30 bg-black/50 lg:hidden"
          onClick={() => setMenuOpen(false)}
          aria-hidden="true"
        />
      )}
      <div className="flex min-w-0 flex-col [grid-area:main]">
        <main id="main" className="min-w-0 flex-1 px-[clamp(1rem,3vw,2rem)] py-6">
          <Outlet />
        </main>
        <SiteFooter />
      </div>
    </div>
  );
}

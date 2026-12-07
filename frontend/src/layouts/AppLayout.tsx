import { useState } from 'react';
import { NavLink, Outlet, useNavigate } from 'react-router';
import { useAuth } from '../auth/useAuth';
import { Brand } from '../components/Brand';

const NAV = [
  { to: '/dashboard', label: 'Dashboard', icon: '◧' },
  { to: '/agents', label: 'Agents', icon: '◉' },
  { to: '/messages', label: 'Messages', icon: '☰' },
  { to: '/api-keys', label: 'API Keys', icon: '⚿' },
  { to: '/integration', label: 'Integration', icon: '⇄' },
  { to: '/settings', label: 'Account Settings', icon: '⚙' },
];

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
    <div className={`app-shell ${menuOpen ? 'menu-open' : ''}`}>
      <a href="#main" className="skip-link">
        Skip to content
      </a>
      <header className="app-topbar">
        <button
          type="button"
          className="menu-toggle"
          aria-label="Toggle navigation"
          aria-expanded={menuOpen}
          aria-controls="app-sidebar"
          onClick={() => setMenuOpen((o) => !o)}
        >
          ☰
        </button>
        <Brand to="/dashboard" />
        <div className="topbar-user">
          <span className="muted user-email" title={user?.email}>
            {user?.email}
          </span>
          <button type="button" className="btn btn-secondary btn-sm" onClick={() => void handleSignOut()}>
            Sign out
          </button>
        </div>
      </header>
      <nav id="app-sidebar" className="app-sidebar" aria-label="Dashboard">
        <ul>
          {NAV.map((item) => (
            <li key={item.to}>
              <NavLink
                to={item.to}
                onClick={close}
                className={({ isActive }) => (isActive ? 'nav-link active' : 'nav-link')}
              >
                <span className="nav-icon" aria-hidden="true">
                  {item.icon}
                </span>
                {item.label}
              </NavLink>
            </li>
          ))}
          <li>
            <NavLink to="/docs" onClick={close} className="nav-link">
              <span className="nav-icon" aria-hidden="true">
                ?
              </span>
              Documentation
            </NavLink>
          </li>
        </ul>
      </nav>
      {menuOpen && <div className="sidebar-backdrop" onClick={() => setMenuOpen(false)} aria-hidden="true" />}
      <main id="main" className="app-main">
        <Outlet />
      </main>
    </div>
  );
}

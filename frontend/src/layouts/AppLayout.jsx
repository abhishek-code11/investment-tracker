import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../features/auth/AuthContext';
import { ChartIcon, HomeIcon, ListIcon, UserIcon, UsersIcon } from '../components/Icons';

const NAV = [
  { to: '/', label: 'Home', Icon: HomeIcon, end: true },
  { to: '/investments', label: 'Investments', Icon: ListIcon },
  { to: '/reports', label: 'Reports', Icon: ChartIcon },
  { to: '/users', label: 'Users', Icon: UsersIcon, adminOnly: true },
  { to: '/profile', label: 'Profile', Icon: UserIcon },
];

const TITLES = {
  '/': 'Portfolio',
  '/investments': 'Investments',
  '/investments/new': 'Add investment',
  '/reports': 'Reports',
  '/users': 'Family members',
  '/profile': 'Profile',
};

export function AppLayout() {
  const { user, isAdmin } = useAuth();
  const { pathname } = useLocation();
  const items = NAV.filter((item) => !item.adminOnly || isAdmin);
  const title = TITLES[pathname] || 'Investment Tracker';

  return (
    <div className="shell">
      {/* Desktop navigation */}
      <nav className="sidebar" aria-label="Main">
        <div className="brand">Investment Tracker</div>
        {items.map(({ to, label, Icon, end }) => (
          <NavLink key={to} to={to} end={end}>
            <Icon />
            {label}
          </NavLink>
        ))}
        <div className="sidebar-footer">
          <NavLink to="/profile">
            <UserIcon />
            <span className="legend-name">
              {user?.display_name || user?.username}
              {isAdmin && <span className="faint"> · Admin</span>}
            </span>
          </NavLink>
        </div>
      </nav>

      <div className="shell-main">
        <header className="topbar">
          <div className="topbar-inner">
            <div>
              <h1>{title}</h1>
              <div className="topbar-sub">
                {isAdmin ? 'Family administrator' : 'Your portfolio'} · {user?.display_name || user?.username}
              </div>
            </div>
          </div>
        </header>

        <main className="shell-body">
          <Outlet />
        </main>
      </div>

      {/* Mobile navigation */}
      <nav className="bottom-nav" aria-label="Main">
        {items.map(({ to, label, Icon, end }) => (
          <NavLink key={to} to={to} end={end}>
            <Icon />
            {label}
          </NavLink>
        ))}
      </nav>
    </div>
  );
}

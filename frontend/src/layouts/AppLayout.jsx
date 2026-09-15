import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { useAuth } from '../features/auth/AuthContext';
import { NotificationsBell } from '../features/notifications/NotificationsBell';
import { ThemeToggle } from '../features/theme/ThemeToggle';
import {
  ChartIcon,
  HomeIcon,
  HouseIcon,
  ListIcon,
  TagIcon,
  TrashIcon,
  UploadIcon,
  UserIcon,
  UsersIcon,
} from '../components/Icons';

const NAV = [
  { to: '/', label: 'Home', Icon: HomeIcon, end: true },
  { to: '/investments', label: 'Investments', Icon: ListIcon },
  { to: '/market-rates', label: 'Rates', Icon: TagIcon },
  { to: '/import', label: 'Import', Icon: UploadIcon },
  { to: '/reports', label: 'Reports', Icon: ChartIcon },
  { to: '/users', label: 'Users', Icon: UsersIcon, adminOnly: true },
  { to: '/families', label: 'Families', Icon: HouseIcon, superAdminOnly: true },
  { to: '/delete-data', label: 'Delete', Icon: TrashIcon },
  { to: '/profile', label: 'Profile', Icon: UserIcon },
];

const TITLES = {
  '/': 'Portfolio',
  '/investments': 'Investments',
  '/investments/new': 'Add investment',
  '/market-rates': 'Market rates',
  '/reports': 'Reports',
  '/users': 'Members',
  '/families': 'Families',
  '/delete-data': 'Delete data',
  '/profile': 'Profile',
};

export function AppLayout() {
  const { user, isAdmin, isSuperAdmin } = useAuth();
  const { pathname } = useLocation();
  const items = NAV.filter(
    (item) => (!item.adminOnly || isAdmin) && (!item.superAdminOnly || isSuperAdmin),
  );
  const title = TITLES[pathname] || 'Investment Tracker';
  const name = user?.display_name || user?.username;

  return (
    <div className="shell">
      {/* Desktop navigation */}
      <nav className="sidebar" aria-label="Main">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true">
            ₹
          </span>
          Investment Tracker
        </div>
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
              {name}
              {isAdmin && <span className="faint"> · Admin</span>}
            </span>
          </NavLink>
        </div>
      </nav>

      <div className="shell-main">
        <header className="topbar">
          <div className="topbar-inner">
            <div className="topbar-title">
              <h1>{title}</h1>
              <div className="topbar-sub">
                {isAdmin ? 'Family administrator' : 'Your portfolio'} · {name}
              </div>
            </div>
            <div className="topbar-actions">
              <NotificationsBell />
              <ThemeToggle />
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

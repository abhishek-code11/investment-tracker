import { lazy, Suspense } from 'react';
import { Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { AuthProvider, useAuth } from './features/auth/AuthContext';
import { AppLayout } from './layouts/AppLayout';
import { LoginPage } from './features/auth/LoginPage';
import { DashboardPage } from './features/dashboard/DashboardPage';
import { StatePanel } from './components/Ui';

// Screens behind the fold are split out: the dashboard is what most sessions open.
const InvestmentsPage = lazy(() =>
  import('./features/investments/InvestmentsPage').then((m) => ({ default: m.InvestmentsPage })),
);
const InvestmentDetailPage = lazy(() =>
  import('./features/investments/InvestmentDetailPage').then((m) => ({ default: m.InvestmentDetailPage })),
);
const InvestmentFormPage = lazy(() =>
  import('./features/investments/InvestmentFormPage').then((m) => ({ default: m.InvestmentFormPage })),
);
const ImportPage = lazy(() =>
  import('./features/imports/ImportPage').then((m) => ({ default: m.ImportPage })),
);
const DeleteDataPage = lazy(() =>
  import('./features/data/DeleteDataPage').then((m) => ({ default: m.DeleteDataPage })),
);
const MarketRatesPage = lazy(() =>
  import('./features/investments/MarketRatesPage').then((m) => ({ default: m.MarketRatesPage })),
);
const ReportsPage = lazy(() =>
  import('./features/reports/ReportsPage').then((m) => ({ default: m.ReportsPage })),
);
const UsersPage = lazy(() => import('./features/users/UsersPage').then((m) => ({ default: m.UsersPage })));
const FamiliesPage = lazy(() =>
  import('./features/families/FamiliesPage').then((m) => ({ default: m.FamiliesPage })),
);
const ProfilePage = lazy(() =>
  import('./features/profile/ProfilePage').then((m) => ({ default: m.ProfilePage })),
);

/** Route guard. Convenience only - the API refuses unauthenticated calls regardless. */
function RequireAuth({ children }) {
  const { status } = useAuth();
  const location = useLocation();

  if (status === 'checking') {
    return (
      <div style={{ padding: 40 }}>
        <StatePanel state="loading" title="Signing you in…" />
      </div>
    );
  }
  if (status !== 'authenticated') {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  }
  return children;
}

/** Admin-only routes. The server enforces this too; hiding the page is only UX. */
function RequireAdmin({ children }) {
  const { isAdmin } = useAuth();
  return isAdmin ? children : <Navigate to="/" replace />;
}

function Fallback() {
  return (
    <div style={{ paddingTop: 24 }}>
      <StatePanel state="loading" title="Loading…" />
    </div>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          element={
            <RequireAuth>
              <AppLayout />
            </RequireAuth>
          }
        >
          <Route index element={<DashboardPage />} />
          <Route
            path="investments"
            element={
              <Suspense fallback={<Fallback />}>
                <InvestmentsPage />
              </Suspense>
            }
          />
          <Route
            path="investments/new"
            element={
              <Suspense fallback={<Fallback />}>
                <InvestmentFormPage mode="create" />
              </Suspense>
            }
          />
          <Route
            path="investments/:id"
            element={
              <Suspense fallback={<Fallback />}>
                <InvestmentDetailPage />
              </Suspense>
            }
          />
          <Route
            path="investments/:id/edit"
            element={
              <Suspense fallback={<Fallback />}>
                <InvestmentFormPage mode="edit" />
              </Suspense>
            }
          />
          <Route
            path="import"
            element={
              <Suspense fallback={<Fallback />}>
                <ImportPage />
              </Suspense>
            }
          />
          <Route
            path="delete-data"
            element={
              <Suspense fallback={<Fallback />}>
                <DeleteDataPage />
              </Suspense>
            }
          />
          <Route
            path="market-rates"
            element={
              <Suspense fallback={<Fallback />}>
                <MarketRatesPage />
              </Suspense>
            }
          />
          <Route
            path="reports"
            element={
              <Suspense fallback={<Fallback />}>
                <ReportsPage />
              </Suspense>
            }
          />
          <Route
            path="users"
            element={
              <RequireAdmin>
                <Suspense fallback={<Fallback />}>
                  <UsersPage />
                </Suspense>
              </RequireAdmin>
            }
          />
          <Route
            path="families"
            element={
              <RequireAdmin>
                <Suspense fallback={<Fallback />}>
                  <FamiliesPage />
                </Suspense>
              </RequireAdmin>
            }
          />
          <Route
            path="profile"
            element={
              <Suspense fallback={<Fallback />}>
                <ProfilePage />
              </Suspense>
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </AuthProvider>
  );
}

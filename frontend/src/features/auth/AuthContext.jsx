import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { auth } from '../../api/endpoints';
import { ensureCsrf } from '../../api/client';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [status, setStatus] = useState('checking');

  useEffect(() => {
    let cancelled = false;
    (async () => {
      await ensureCsrf();
      try {
        const me = await auth.me();
        if (!cancelled) {
          setUser(me);
          setStatus('authenticated');
        }
      } catch {
        if (!cancelled) setStatus('anonymous');
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const login = useCallback(async (identifier, password) => {
    const me = await auth.login(identifier, password);
    setUser(me);
    setStatus('authenticated');
    return me;
  }, []);

  const logout = useCallback(async () => {
    try {
      await auth.logout();
    } finally {
      setUser(null);
      setStatus('anonymous');
    }
  }, []);

  const value = useMemo(
    () => ({
      user,
      status,
      login,
      logout,
      // `isAdmin` stays "administers someone", so every existing check keeps
      // its meaning; the two below are for the things only one of them can do.
      isAdmin: Boolean(user?.is_admin),
      isSuperAdmin: Boolean(user?.is_super_admin),
      isFamilyAdmin: Boolean(user?.is_family_admin),
      familyId: user?.family ?? null,
      familyName: user?.family_name ?? null,
    }),
    [user, status, login, logout],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used inside <AuthProvider>');
  return context;
}

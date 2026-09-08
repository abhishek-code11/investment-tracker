import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';

/**
 * Light / dark / system, persisted per browser.
 *
 * The *choice* is one of three; the *applied* theme is always light or dark and
 * is stamped on <html data-theme>. Resolving "system" here rather than in a CSS
 * media query keeps one dark palette in the stylesheet instead of two copies,
 * and lets an explicit choice always win over the OS preference.
 *
 * The same resolution runs as an inline script in index.html so the first paint
 * is already the right colour - see the comment there before changing KEY.
 */
const KEY = 'it-theme';
const CHOICES = ['light', 'dark', 'system'];

const ThemeContext = createContext(null);

function readStored() {
  try {
    const stored = localStorage.getItem(KEY);
    return CHOICES.includes(stored) ? stored : 'system';
  } catch {
    // Private mode / storage disabled: fall back to following the OS.
    return 'system';
  }
}

const systemQuery = () =>
  typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-color-scheme: dark)') : null;

function resolve(choice) {
  if (choice !== 'system') return choice;
  return systemQuery()?.matches ? 'dark' : 'light';
}

function apply(resolved) {
  document.documentElement.setAttribute('data-theme', resolved);
  // Keeps the mobile browser chrome in step with the page.
  document
    .querySelector('meta[name="theme-color"]')
    ?.setAttribute('content', resolved === 'dark' ? '#0e1117' : '#ffffff');
}

export function ThemeProvider({ children }) {
  const [theme, setThemeState] = useState(readStored);
  const [resolved, setResolved] = useState(() => resolve(readStored()));

  // Apply on mount and whenever the choice changes.
  useEffect(() => {
    const next = resolve(theme);
    setResolved(next);
    apply(next);
    try {
      localStorage.setItem(KEY, theme);
    } catch {
      /* nothing to do - the theme still applies for this session */
    }
  }, [theme]);

  // While following the system, react to the OS flipping mid-session.
  useEffect(() => {
    if (theme !== 'system') return undefined;
    const query = systemQuery();
    if (!query) return undefined;
    const onChange = (event) => {
      const next = event.matches ? 'dark' : 'light';
      setResolved(next);
      apply(next);
    };
    query.addEventListener('change', onChange);
    return () => query.removeEventListener('change', onChange);
  }, [theme]);

  const setTheme = useCallback((next) => {
    if (CHOICES.includes(next)) setThemeState(next);
  }, []);

  const value = useMemo(
    () => ({ theme, resolved, setTheme, isDark: resolved === 'dark' }),
    [theme, resolved, setTheme],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const context = useContext(ThemeContext);
  if (!context) throw new Error('useTheme must be used inside <ThemeProvider>');
  return context;
}

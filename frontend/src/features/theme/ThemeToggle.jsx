import { useTheme } from './ThemeContext';
import { MonitorIcon, MoonIcon, SunIcon } from '../../components/Icons';

const OPTIONS = [
  { value: 'light', label: 'Light', Icon: SunIcon },
  { value: 'dark', label: 'Dark', Icon: MoonIcon },
  { value: 'system', label: 'Match system', Icon: MonitorIcon },
];

/**
 * Three-way segmented control. Icon-only to stay out of the way in the header,
 * so each button carries a title and an accessible name of its own.
 */
export function ThemeToggle() {
  const { theme, setTheme } = useTheme();

  return (
    <div className="theme-toggle" role="group" aria-label="Colour theme">
      {OPTIONS.map(({ value, label, Icon }) => (
        <button
          key={value}
          type="button"
          onClick={() => setTheme(value)}
          aria-pressed={theme === value}
          aria-label={label}
          title={label}
        >
          <Icon />
        </button>
      ))}
    </div>
  );
}

import { useTranslation } from 'react-i18next'
import { useTheme } from '@/lib/theme'
import type { ThemePreference } from '@/lib/theme'

const OPTIONS: ThemePreference[] = ['light', 'dark', 'system']

export function ThemeToggle() {
  const { t } = useTranslation()
  const { theme, setTheme } = useTheme()
  return (
    <select
      aria-label={t('theme.label')}
      className="rounded border border-border bg-surface px-2 py-1 text-text"
      value={theme}
      onChange={(event) => setTheme(event.target.value as ThemePreference)}
    >
      {OPTIONS.map((option) => (
        <option key={option} value={option}>
          {t(`theme.${option}`)}
        </option>
      ))}
    </select>
  )
}

import { useTranslation } from 'react-i18next'
import { SUPPORTED_LANGUAGES } from '@/i18n'

export function LanguageSwitch() {
  const { t, i18n } = useTranslation()
  const current = i18n.resolvedLanguage ?? 'en'
  return (
    <select
      aria-label={t('language.label')}
      className="h-(--control-sm) cursor-pointer rounded-sm border border-glass-border bg-glass-control px-2 text-sm text-fg transition-colors duration-(--duration-fast) ease-out hover:bg-glass-selected"
      value={current}
      onChange={(event) => void i18n.changeLanguage(event.target.value)}
    >
      {SUPPORTED_LANGUAGES.map((lng) => (
        <option key={lng} value={lng}>
          {t(`language.${lng}`)}
        </option>
      ))}
    </select>
  )
}

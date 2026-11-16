import { useTranslation } from 'react-i18next'
import { LanguageSwitch } from '@/components/LanguageSwitch'
import { ThemeToggle } from '@/components/ThemeToggle'

export function HomePage() {
  const { t } = useTranslation()
  return (
    <div className="min-h-screen">
      <header className="flex items-center justify-between border-b border-border bg-surface px-6 py-3">
        <span className="font-display text-lg font-semibold">{t('app.name')}</span>
        <div className="flex gap-2">
          <ThemeToggle />
          <LanguageSwitch />
        </div>
      </header>
      <main className="p-6 text-fg-muted">{t('home.placeholder')}</main>
    </div>
  )
}

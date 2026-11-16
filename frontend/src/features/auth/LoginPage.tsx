import { useTranslation } from 'react-i18next'

export function LoginPage() {
  const { t } = useTranslation()
  return (
    <main className="p-6">
      <h1 className="text-xl font-semibold">{t('login.title')}</h1>
      <p className="text-text-muted">{t('login.placeholder')}</p>
    </main>
  )
}

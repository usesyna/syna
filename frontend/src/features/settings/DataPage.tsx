import { useTranslation } from 'react-i18next'
import { StaleThreshold } from '@/features/health/StaleThreshold'
import { SettingsPage } from './SettingsPage'

/** What the workspace keeps: when pages need a second look, and (below) taking it all out. */
export function DataPage() {
  const { t } = useTranslation('settings')
  const { t: tHealth } = useTranslation('health')
  return (
    <SettingsPage title={t('data.title')} lead={t('data.lead')}>
      <section aria-labelledby="health-title">
        <h2 id="health-title" className="font-display text-xl font-semibold tracking-heading">
          {tHealth('threshold.title')}
        </h2>
        <p className="mt-1 mb-5 text-fg-muted">{tHealth('threshold.lead')}</p>
        <StaleThreshold />
      </section>
    </SettingsPage>
  )
}

import { useTranslation } from 'react-i18next'
import { AgentGuideSection } from '@/features/settings/AgentGuideSection'
import { AdminPage } from './AdminPage'

/** What every agent connected to the server reads first: the guide of the instance. */
export function AgentGuidePage() {
  const { t } = useTranslation('settings')
  return (
    <AdminPage title={t('shell.server.agents')} lead={t('shell.lead.server.agents')}>
      <AgentGuideSection scope={{ kind: 'instance' }} editable standalone />
    </AdminPage>
  )
}

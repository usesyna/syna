import { useTranslation } from 'react-i18next'
import { AdminPage } from './AdminPage'
import { AgentModeSection } from './AgentModeSection'

/** How Ask Syna answers on the whole server: whether it may work in agent mode. */
export function AskPage() {
  const { t } = useTranslation('settings')
  return (
    <AdminPage title={t('shell.server.ask')} lead={t('shell.lead.server.ask')}>
      <AgentModeSection />
    </AdminPage>
  )
}

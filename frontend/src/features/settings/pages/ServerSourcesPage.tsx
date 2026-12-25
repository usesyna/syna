import { useTranslation } from 'react-i18next'
import { ConnectInstanceSource } from '@/features/sources/InstanceSources'
import { Section } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'
import { DeletedWorkspacesLine } from './sources/DeletedWorkspacesLine'
import { ServerSources } from './sources/ServerSources'
import { UnsortedLine } from './sources/UnsortedLine'

export default function ServerSourcesPage() {
  const { t } = useTranslation('settings')
  return (
    <SettingsPage page="server.sources">
      <Section title={t('serverSources.sections.sources')} actions={<ConnectInstanceSource />}>
        <ServerSources />
        <UnsortedLine />
      </Section>
      <Section title={t('serverSources.sections.workspaces')}>
        <DeletedWorkspacesLine />
      </Section>
    </SettingsPage>
  )
}

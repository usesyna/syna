import { useTranslation } from 'react-i18next'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { Advanced, Section } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'
import { ExportLine, StaleLine, TrashLine } from './sharing/DataLines'
import { PublicPages } from './sharing/PublicPages'
import { PublicNameLine, PublishLine } from './sharing/PublishLines'

export default function SharingPage() {
  const { t } = useTranslation('settings')
  const personal = useCurrentWorkspace().kind === 'personal'
  return (
    <SettingsPage page="ws.sharing">
      <Section title={t('wsSharing.sections.web')}>
        <PublishLine />
        <PublicPages />
      </Section>
      <Section title={t(personal ? 'wsSharing.sections.dataPersonal' : 'wsSharing.sections.data')}>
        <ExportLine />
        <TrashLine />
      </Section>
      <Advanced>
        <PublicNameLine />
        <StaleLine />
      </Advanced>
    </SettingsPage>
  )
}

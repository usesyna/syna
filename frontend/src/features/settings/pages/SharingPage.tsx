import { useTranslation } from 'react-i18next'
import { isAdminRole } from '@/api/hooks'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { Advanced, Section } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'
import { ExportLine, StaleLine, TrashLine } from './sharing/DataLines'
import { PublicPages } from './sharing/PublicPages'
import { PublicNameLine, PublishLine } from './sharing/PublishLines'

export default function SharingPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const personal = workspace.kind === 'personal'
  // Who looks after security finds only what is on the web.
  const manages = isAdminRole(workspace.role)
  return (
    <SettingsPage page="ws.sharing">
      <Section title={t('wsSharing.sections.web')}>
        {personal ? <PublishLine /> : null}
        <PublicPages />
      </Section>
      {manages ? (
        <>
          <Section
            title={t(personal ? 'wsSharing.sections.dataPersonal' : 'wsSharing.sections.data')}
          >
            <ExportLine />
            <TrashLine />
          </Section>
          <Advanced>
            <PublicNameLine />
            <StaleLine />
          </Advanced>
        </>
      ) : null}
    </SettingsPage>
  )
}

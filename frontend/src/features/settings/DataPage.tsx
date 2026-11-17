import { useTranslation } from 'react-i18next'
import { ExportSection } from '@/features/exports/ExportSection'
import { StaleThreshold } from '@/features/health/StaleThreshold'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { SettingsPage } from './SettingsPage'

/** What the workspace keeps: when pages need a second look, and (below) taking it all out. */
export function DataPage() {
  const { t } = useTranslation('settings')
  const { t: tHealth } = useTranslation('health')
  const workspace = useCurrentWorkspace()
  return (
    <SettingsPage title={t('data.title')} lead={t('data.lead')}>
      <section aria-labelledby="health-title">
        <h2 id="health-title" className="font-display text-xl font-semibold tracking-heading">
          {tHealth('threshold.title')}
        </h2>
        <p className="mt-1 mb-5 text-fg-muted">{tHealth('threshold.lead')}</p>
        <StaleThreshold />
      </section>
      <ExportSection workspaceId={workspace.id} />
    </SettingsPage>
  )
}

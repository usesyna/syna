import { useTranslation } from 'react-i18next'
import { useLevels, useProjects } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { AuditLog } from '@/features/audit/AuditLog'
import { WORKSPACE_ACTIONS } from '@/features/audit/describe'
import type { DescribeContext } from '@/features/audit/describe'
import { useMembers } from '@/features/people/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { SettingsPage } from './SettingsPage'

export function ActivityPage() {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const members = useMembers(workspace.id)
  const levels = useLevels(workspace.id)
  const projects = useProjects(workspace.id)

  const context: DescribeContext = {
    levelName: (rank) => {
      const level = levels.data?.find((item) => item.rank === rank)
      if (level) return levelName(level, tCommon)
      return rank >= 2147483647 ? t('activity.everything') : String(rank)
    },
    projectName: (id) => projects.data?.find((project) => project.id === id)?.name,
  }

  return (
    <SettingsPage title={t('activity.title')} lead={t('activity.lead')}>
      <AuditLog
        scope={{ kind: 'workspace', workspaceId: workspace.id }}
        actions={WORKSPACE_ACTIONS}
        people={(members.data ?? []).map((member) => ({ id: member.user_id, name: member.name }))}
        context={context}
      />
    </SettingsPage>
  )
}

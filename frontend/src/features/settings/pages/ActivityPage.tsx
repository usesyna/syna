import { useTranslation } from 'react-i18next'
import { useLevels, useProjects } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { AuditLog } from '@/features/audit/AuditLog'
import { WORKSPACE_ACTIONS } from '@/features/audit/describe'
import type { LogContext } from '@/features/audit/describe'
import { useMembers } from '@/features/people/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { OutsideSearch } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'

export default function ActivityPage() {
  return (
    <SettingsPage page="ws.activity">
      <OutsideSearch>
        <Activity />
      </OutsideSearch>
    </SettingsPage>
  )
}

function Activity() {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const labelOf = useWorkspaceLabel()
  const members = useMembers(workspace.id)
  const levels = useLevels(workspace.id)
  const projects = useProjects(workspace.id)

  const context: LogContext = {
    levelName: (rank) => {
      const level = levels.data?.find((item) => item.rank === rank)
      if (level) return levelName(level, tCommon)
      return rank >= 2147483647 ? t('activity.everything') : String(rank)
    },
    projectName: (id) => projects.data?.find((project) => project.id === id)?.name,
  }

  return (
    <div className="grid gap-5">
      <p className="max-w-(--measure) text-fg-muted">
        {t('wsActivity.sentence', { workspace: labelOf(workspace) })} {t('wsActivity.notHere')}
      </p>
      <AuditLog
        scope={{ kind: 'workspace', workspaceId: workspace.id }}
        actions={WORKSPACE_ACTIONS}
        people={(members.data ?? []).map((member) => ({ id: member.user_id, name: member.name }))}
        context={context}
      />
    </div>
  )
}

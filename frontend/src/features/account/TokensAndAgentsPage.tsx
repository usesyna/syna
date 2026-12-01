import { Plus, Terminal } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isAdminRole, useMe, useWorkspaces } from '@/api/hooks'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { AgentHistory } from '@/features/agents/AgentHistory'
import { useAgentActivity } from '@/features/agents/api'
import { AgentGuideSection } from '@/features/settings/AgentGuideSection'
import { useSettingsFrame } from '@/features/settings/shell/frame'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths, settingsPaths } from '@/lib/paths'
import { TwoStepConfirmProvider } from './confirmation'
import { CreateTokenDialog } from './CreateTokenDialog'
import { TokensPage } from './TokensPage'

export function TokensAndAgentsPage() {
  const { t } = useTranslation('agents')
  const { t: settings } = useTranslation('settings')
  const { t: account } = useTranslation('account')
  const frame = useSettingsFrame()
  const workspace = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const instanceAdmin = useMe().data?.user.is_instance_admin ?? false
  const activity = useAgentActivity()
  const [creating, setCreating] = useState(false)
  const auditable = [workspace, ...workspaces].filter(
    (item) => item.kind !== 'personal' && isAdminRole(item.role),
  )
  const latestWrite = activity.data?.items.find(
    (event) =>
      event.action === 'mcp.write' && auditable.some((item) => item.id === event.workspace_id),
  )
  const auditWorkspace =
    auditable.find((item) => item.id === latestWrite?.workspace_id) ?? auditable[0]
  const auditUrl = auditWorkspace
    ? `${settingsPaths.workspace(auditWorkspace.slug, 'activity')}?action=mcp.write`
    : undefined
  const connect = paths.connectAgent(workspace.slug)

  return (
    <Page
      className="max-w-240"
      eyebrow={frame?.eyebrow}
      title={settings('shell.you.tokens')}
      lead={settings('shell.lead.you.tokens')}
      below={frame?.scope}
      actions={
        <>
          <Button asChild size="sm">
            <Link to={connect}>{t('manage.connectOther')}</Link>
          </Button>
          <Button asChild size="sm" variant="primary">
            <Link to={`${connect}&client=claude-code`}>
              <Terminal aria-hidden />
              {t('claudeCode')}
            </Link>
          </Button>
        </>
      }
    >
      <TwoStepConfirmProvider>
        <TokensPage
          weeklyWrites={activity.data?.weekly_writes}
          revoked={activity.data?.revoked_tokens ?? []}
          createAction={
            <Button size="sm" onClick={() => setCreating(true)}>
              <Plus aria-hidden />
              {account('tokens.create')}
            </Button>
          }
        />
        <CreateTokenDialog open={creating} onOpenChange={setCreating} />
      </TwoStepConfirmProvider>
      <p className="mt-4 text-sm text-fg-muted">
        {t('manage.captureNote')}{' '}
        <Link
          className="font-medium text-secondary-text underline-offset-2 hover:underline"
          to={settingsPaths.you('capture')}
        >
          {settings('shell.you.capture')}
        </Link>
      </p>
      <AgentHistory activity={activity} auditUrl={auditUrl} />
      {/* What every agent connected to the server reads: changed in the server's settings. */}
      <AgentGuideSection
        scope={{ kind: 'instance' }}
        editable={false}
        editTo={instanceAdmin ? settingsPaths.server('agents') : undefined}
      />
    </Page>
  )
}

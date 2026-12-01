import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspaces } from '@/api/hooks'
import { Select } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { AccountSection } from '@/features/account/Section'
import { useNotificationSettings } from '../api'
import { toClock } from '../preferences'
import { BriefingSection } from './BriefingSection'
import { CalendarSection } from './CalendarSection'
import { ConversationLevels } from './ConversationLevels'
import { EmailSection } from './EmailSection'
import { PushSection } from './PushSection'
import { QuietSection } from './QuietSection'
import { TextSection } from './TextSection'

/** What reaches the person and when: the briefing on Home, email, push on this device, quiet hours, and each conversation. */
export function NotificationSettingsPage() {
  const { t } = useTranslation('notifications')
  const settings = useNotificationSettings()

  if (settings.isPending) return <ListLoading rows={5} />
  if (settings.isError) {
    return <LoadError error={settings.error} onRetry={() => void settings.refetch()} />
  }
  const data = settings.data
  return (
    <div>
      <AccountSection title={t('settings.briefing.title')} lead={t('settings.briefing.lead')}>
        <BriefingSection settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.inApp.title')} lead={t('settings.inApp.lead')}>
        <p className="max-w-[60ch] text-sm text-fg-muted">{t('settings.inApp.body')}</p>
      </AccountSection>
      <AccountSection title={t('settings.email.title')} lead={t('settings.email.lead')}>
        <EmailSection settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.push.title')} lead={t('settings.push.lead')}>
        <PushSection settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.quiet.title')} lead={t('settings.quiet.lead')}>
        {/* Keyed by the saved hours, so a change from another device shows here. */}
        <QuietSection
          key={`${toClock(data.quiet_from)}|${toClock(data.quiet_until)}`}
          settings={data}
        />
      </AccountSection>
      <AccountSection title={t('settings.text.title')} lead={t('settings.text.lead')}>
        <TextSection settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.calendar.title')}>
        <CalendarSection />
      </AccountSection>
      <AccountSection title={t('settings.levels.title')} lead={t('settings.levels.lead')}>
        <ConversationsOf />
      </AccountSection>
    </div>
  )
}

/**
 * What each conversation notifies about, one workspace at a time: the same choice as the "…" of
 * each conversation. Starts from the workspace in use.
 */
function ConversationsOf() {
  const { t } = useTranslation('notifications')
  const current = useCurrentWorkspace()
  const label = useWorkspaceLabel()
  const workspaces = useWorkspaces()
  const [chosen, setChosen] = useState(current.id)
  const workspace = workspaces.find((item) => item.id === chosen) ?? current
  return (
    <div className="grid gap-4">
      {workspaces.length > 1 ? (
        <Select
          aria-label={t('settings.levels.workspace')}
          className="w-64 max-w-full"
          value={workspace.id}
          onChange={(event) => setChosen(event.target.value)}
        >
          {workspaces.map((item) => (
            <option key={item.id} value={item.id}>
              {item.icon ? `${item.icon} ` : ''}
              {label(item)}
            </option>
          ))}
        </Select>
      ) : null}
      <WorkspaceScope workspace={workspace} keepTitle>
        <ConversationLevels key={workspace.id} />
      </WorkspaceScope>
    </div>
  )
}

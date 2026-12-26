import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstance, useLevels, useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useTokens } from '@/features/account/tokens'
import { useInstanceUsers, useMcpFeedback } from '@/features/admin/api'
import { readEvents } from '@/features/audit/events'
import { useLinkedServers } from '@/features/linked/api'
import { useNotificationSettings } from '@/features/notifications/api'
import { activePause, toClock } from '@/features/notifications/preferences'
import { useInvites } from '@/features/people/api'
import { useWorkspacePublicLinks } from '@/features/sharing/api'
import { useAgents } from '@/features/workspaceAgents/api'
import { formatNumber, formatRelative } from '@/lib/format'
import { useTheme } from '@/lib/theme'
import { useUsage, useWorkspaceRules } from '../api'
import { joinNames } from '../lines/names'
import { pageEditable } from '../lines/registry'
import type { PageId } from '../lines/registry'
import { MOST_ACCOUNTS } from '../pages/accounts/most'
import { useCostValue } from '../pages/ai/Costs'
import { limitLevel, useLimitName } from '../pages/ai/LimitLine'
import { cityOf } from '../pages/general/zones'
import { useDelayName, usePauseText } from '../pages/notifications/words'
import { useServerIssuesCount } from '../pages/status/failed'
import { useWorkspaceMembers } from './frame'

/** Whether something on a page needs a look: today only the state of the server. */
export function useNeedsLook(page: PageId): boolean {
  const runs = useMe().data?.user.is_instance_admin ?? false
  return useServerIssuesCount(runs && page === 'server.status') > 0
}

type Summary = (props: { workspace: Workspace }) => ReactNode

/** The words of a value read as the rest of a sentence. */
const inside = (text: string) => text.charAt(0).toLowerCase() + text.slice(1)

function Profile() {
  const { t } = useTranslation('settings')
  const { theme } = useTheme()
  return t(`summary.profile.${theme}`, { name: useMe().data!.user.name })
}

function Notifications() {
  const { t } = useTranslation('settings')
  const { data } = useNotificationSettings()
  const [now] = useState(() => new Date())
  const delay = useDelayName()
  const pause = usePauseText()
  if (!data) return null
  const until = activePause(data, now)
  if (until) return t('summary.notifications.paused', { until: inside(pause(until, now)) })
  const from = toClock(data.quiet_from)
  return [
    data.email_available && data.email_enabled
      ? t('summary.notifications.emailAfter', { delay: inside(delay(data.email_delay_minutes)) })
      : t('summary.notifications.emailNever'),
    from && toClock(data.quiet_until)
      ? t('summary.notifications.quiet', { from })
      : t('summary.notifications.noQuiet'),
  ].join(', ')
}

function Security() {
  const { t } = useTranslation('settings')
  const { has_password, two_step_enabled } = useMe().data!.user
  if (!has_password) return t('summary.security.account')
  return t(`summary.security.${two_step_enabled ? 'both' : 'password'}`)
}

function Apps() {
  const { t, i18n } = useTranslation('settings')
  const names = useTokens().data?.map((token) => token.name)
  if (!names) return null
  return names.length ? joinNames(names, i18n.language) : t('summary.apps.none')
}

function Servers() {
  const { t, i18n } = useTranslation('settings')
  const names = useLinkedServers().data?.map((server) => server.name)
  if (!names) return null
  return names.length ? joinNames(names, i18n.language) : t('summary.servers.none')
}

const General: Summary = function General({ workspace }) {
  const { t } = useTranslation('settings')
  return t(`summary.general.${(workspace.page_display.full_width ?? true) ? 'wide' : 'narrow'}`, {
    city: cityOf(workspace.time_zone),
  })
}

const People: Summary = function People({ workspace }) {
  const { t } = useTranslation('settings')
  const manages = pageEditable('ws.people', { workspace, instanceAdmin: false })
  const count = useWorkspaceMembers(workspace).data?.filter((m) => m.status === 'active').length
  const invites = useInvites(workspace.id, manages).data?.length
  if (count === undefined) return null
  return [
    t('summary.people.count', { count }),
    invites ? t('summary.people.invites', { count: invites }) : null,
  ]
    .filter(Boolean)
    .join(', ')
}

const Ai: Summary = function Ai({ workspace }) {
  return pageEditable('ws.models', { workspace, instanceAdmin: false }) ? (
    <Cost workspace={workspace} />
  ) : (
    <Limit workspace={workspace} />
  )
}

function Cost({ workspace }: { workspace: Workspace }) {
  const usage = useUsage(workspace.id, 30).data
  const valueOf = useCostValue()
  return usage ? valueOf(usage.total, '30') : null
}

function Limit({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('settings')
  const rules = useWorkspaceRules(workspace.id).data
  const levels = useLevels(workspace.id).data
  const nameOf = useLimitName(levels)
  if (!rules || !levels) return null
  const level = limitLevel(levels, rules.external_processing_max_rank)
  return level ? t('summary.ai.reads', { what: inside(nameOf(level)) }) : t('summary.ai.all')
}

const OwnAgents: Summary = function OwnAgents({ workspace }) {
  const { t } = useTranslation('workspaceAgents')
  const agents = useAgents(workspace.id).data?.agents
  return agents ? t('list.count', { count: agents.length }) : null
}

const Chat: Summary = function Chat({ workspace }) {
  const { t } = useTranslation('settings')
  const rules = useWorkspaceRules(workspace.id).data
  return rules ? t(`wsChat.calls.${rules.calls}`) : null
}

const Sharing: Summary = function Sharing({ workspace }) {
  const { t } = useTranslation('settings')
  const links = useWorkspacePublicLinks(workspace.id).data
  if (!links) return null
  const count = links.filter((link) => link.status === 'active').length
  return t('summary.sharing.pages', { count })
}

const Activity: Summary = function Activity({ workspace }) {
  const { t, i18n } = useTranslation('settings')
  const { data } = useQuery({
    queryKey: ['audit', 'latest', workspace.id],
    queryFn: async () => {
      const all = { actions: [], actor: '', from: '', to: '' }
      const scope = { kind: 'workspace', workspaceId: workspace.id } as const
      return (await readEvents(scope, all, null)).items[0]?.occurred_at ?? null
    },
  })
  if (data === undefined) return null
  return data
    ? t('summary.activity.latest', { when: formatRelative(data, i18n.language) })
    : t('summary.activity.none')
}

function Accounts() {
  const { t, i18n } = useTranslation('settings')
  const users = useInstanceUsers(MOST_ACCOUNTS).data
  if (!users) return null
  const blocked = users.filter((user) => !user.is_active).length
  const total = formatNumber(users.length, i18n.language)
  return blocked
    ? t('serverAccounts.accounts.value', { total, count: blocked })
    : t('summary.people.count', { count: users.length })
}

function Agents() {
  const { t } = useTranslation('settings')
  const count = useMcpFeedback(undefined, false).data?.pages[0]?.total
  if (count === undefined) return null
  return count ? t('summary.agents.reports', { count }) : t('summary.agents.none')
}

function Appearance() {
  const { t } = useTranslation('settings')
  const instance = useInstance().data
  if (!instance) return null
  return t('summary.appearance', {
    palette: t(`serverAppearance.palettes.${instance.palette}`),
    font: t(`serverAppearance.fonts.${instance.font_pair}`),
  })
}

function Status() {
  const { t } = useTranslation('settings')
  const count = useServerIssuesCount(true)
  return count ? t('summary.status.look', { count }) : t('summary.status.good')
}

const SUMMARIES: Partial<Record<PageId, Summary>> = {
  'you.profile': Profile,
  'you.notifications': Notifications,
  'you.security': Security,
  'you.tokens': Apps,
  'you.servers': Servers,
  'ws.general': General,
  'ws.people': People,
  'ws.models': Ai,
  'ws.agents': OwnAgents,
  'ws.calls': Chat,
  'ws.sharing': Sharing,
  'ws.activity': Activity,
  'server.users': Accounts,
  'server.agents': Agents,
  'server.appearance': Appearance,
  'server.status': Status,
}

/** How things are now on a page, in a few words: the second line of the index on a phone. */
export function PageSummary({
  page,
  workspace,
  closed,
}: {
  page: PageId
  workspace: Workspace
  closed: boolean
}) {
  const { t } = useTranslation('settings')
  const Words = SUMMARIES[page]
  // Who only visits a workspace learns nothing more about it from here.
  if (!Words || (page.startsWith('ws.') && workspace.role === 'guest')) return null
  return (
    <span className="truncate text-sm text-fg-muted">
      {closed ? (
        t(`summary.closed.${page === 'ws.sharing' ? 'sharing' : 'activity'}`)
      ) : (
        <Words workspace={workspace} />
      )}
    </span>
  )
}

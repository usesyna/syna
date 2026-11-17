import {
  Bot,
  GitFork,
  HeartPulse,
  House,
  Inbox,
  MessageCircle,
  Network,
  Search,
  ServerCog,
  Settings,
  Users,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { hasCapability, isAdminRole, useInstance, useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { graphPaths } from '@/features/graph/paths'
import { isGuest } from '@/features/guests/access'
import { healthPaths } from '@/features/health/paths'
import { canEdit } from '@/features/pages/roles'
import { paths } from '@/lib/paths'

/**
 * The three quiet groups of the default order: what people use every day, the
 * knowledge itself, then the workspace (with the rarely used and admin entries last).
 */
export type ToolGroup = 'daily' | 'knowledge' | 'workspace'

/** A tool entry of the sidebar. The person can reorder and hide it like any other. */
export interface ToolEntry {
  /** Stable and short: the person's saved order and hidden entries refer to it. */
  id: string
  group: ToolGroup
  label: string
  icon: ReactNode
  href: string
  /** Current only on its own address, not under it (Home). */
  exact?: boolean
  /** Something waiting, shown even while the entry is hidden. */
  count?: number
  /** Spoken in place of the bare number, for example "12 facts waiting". */
  countLabel?: string
  /** Trailing detail when there is no count, such as a keyboard shortcut. */
  hint?: ReactNode
}

/** An entry a feature provides from a hook of its own (with a count, for example). */
export type ProvidedEntry = Omit<ToolEntry, 'group'> | null | undefined

/**
 * Every tool entry this person sees in a workspace, in the default order. Adding
 * an entry is one line here, in its group; ordering and hiding apply to it at once.
 */
export function useToolEntries(
  workspace: Workspace | undefined,
  provided: { automations?: ProvidedEntry; capture?: ProvidedEntry },
): ToolEntry[] {
  const { t } = useTranslation()
  const { t: tShell } = useTranslation('shell')
  const { t: tGraph } = useTranslation('graph')
  const me = useMe().data!
  const agentsOn = hasCapability(useInstance().data, 'mcp')
  // A guest has no areas of the workspace to go to: only their conversations.
  if (!workspace || isGuest(workspace)) return []
  const ws = workspace.slug
  const company = workspace.kind !== 'personal'

  const entries: (ToolEntry | false | null | undefined)[] = [
    // Every day
    {
      id: 'home',
      group: 'daily',
      label: t('nav.home'),
      icon: <House aria-hidden />,
      href: paths.workspace(ws),
      exact: true,
    },
    {
      id: 'ask',
      group: 'daily',
      label: t('nav.ask'),
      icon: <MessageCircle aria-hidden />,
      href: paths.ask(ws),
      hint: <Kbd aria-hidden>{modKeyLabel()}J</Kbd>,
    },
    {
      id: 'search',
      group: 'daily',
      label: t('nav.search'),
      icon: <Search aria-hidden />,
      href: paths.search(ws),
    },
    // The knowledge
    {
      id: 'memories',
      group: 'knowledge',
      label: t('nav.memories'),
      icon: <GitFork aria-hidden />,
      href: paths.memories(ws),
    },
    {
      id: 'review',
      group: 'knowledge',
      label: t('nav.review'),
      icon: <Inbox aria-hidden />,
      href: paths.review(ws),
    },
    provided.capture && { ...provided.capture, group: 'knowledge' },
    {
      id: 'graph',
      group: 'knowledge',
      label: tGraph('nav'),
      icon: <Network aria-hidden />,
      href: graphPaths.home(ws),
    },
    canEdit(workspace.role) && {
      id: 'health',
      group: 'knowledge',
      label: tShell('health'),
      icon: <HeartPulse aria-hidden />,
      href: healthPaths.pages(ws),
    },
    // The workspace
    company && {
      id: 'people',
      group: 'workspace',
      label: tShell('people'),
      icon: <Users aria-hidden />,
      href: paths.people(ws),
    },
    provided.automations && { ...provided.automations, group: 'workspace' },
    agentsOn && {
      id: 'agents',
      group: 'workspace',
      label: tShell('agents'),
      icon: <Bot aria-hidden />,
      href: paths.connectAgent(),
    },
    isAdminRole(workspace.role) && {
      id: 'settings',
      group: 'workspace',
      label: tShell('settings'),
      icon: <Settings aria-hidden />,
      href: paths.settings(ws),
    },
    me.user.is_instance_admin && {
      id: 'admin',
      group: 'workspace',
      label: tShell('instance'),
      icon: <ServerCog aria-hidden />,
      href: paths.admin(),
    },
  ]
  return entries.filter((entry): entry is ToolEntry => Boolean(entry))
}

/** Whether the entry is the page at `pathname`. */
export function isCurrentTool(entry: Pick<ToolEntry, 'href' | 'exact'>, pathname: string): boolean {
  return entry.exact ? pathname === entry.href : pathname.startsWith(entry.href)
}

import {
  Bot,
  FolderTree,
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
import { hasCapability, useInstance, useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { graphPaths } from '@/features/graph/paths'
import { isGuest } from '@/features/guests/access'
import { healthPaths } from '@/features/health/paths'
import { canEdit } from '@/features/pages/roles'
import { paths } from '@/lib/paths'
import { placePaths } from './places'

/**
 * The quiet groups of the default order. Only the daily entries remain at the top
 * of the sidebar; the group stays so that a new entry can say where it belongs.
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
 * The entries at the top of the sidebar, in the default order: what people use
 * every day. Everything else is reached from the page it belongs to (All projects,
 * a project, the settings, the user menu) and from the command palette
 * (`usePlaceEntries`). Ordering and hiding apply to these at once.
 */
export function useToolEntries(
  workspace: Workspace | undefined,
  provided: { capture?: ProvidedEntry; tasks?: ProvidedEntry },
): ToolEntry[] {
  const { t } = useTranslation()
  // A guest has no areas of the workspace to go to: only their conversations.
  if (!workspace || isGuest(workspace)) return []
  const ws = workspace.slug

  const entries: (ToolEntry | false | null | undefined)[] = [
    {
      id: 'home',
      group: 'daily',
      label: t('nav.home'),
      icon: <House aria-hidden />,
      href: paths.workspace(ws),
      exact: true,
    },
    provided.capture && { ...provided.capture, group: 'daily' },
    provided.tasks && { ...provided.tasks, group: 'daily' },
    {
      id: 'ask',
      group: 'daily',
      label: t('nav.ask'),
      icon: <MessageCircle aria-hidden />,
      href: paths.ask(ws),
      hint: <Kbd aria-hidden>{modKeyLabel()}J</Kbd>,
    },
  ]
  return entries.filter((entry): entry is ToolEntry => Boolean(entry))
}

/** A place of the workspace the command palette goes to. */
export interface PlaceEntry {
  id: string
  label: string
  icon: ReactNode
  href: string
  keywords?: string[]
}

/**
 * Every page that no longer has an entry of its own at the top of the sidebar,
 * for the palette's "Go to": each person keeps a way to every page they could
 * reach before, by name.
 */
export function usePlaceEntries(
  workspace: Workspace | undefined,
  provided: { automations?: ProvidedEntry },
): PlaceEntry[] {
  const { t } = useTranslation()
  const { t: tShell } = useTranslation('shell')
  const { t: tGraph } = useTranslation('graph')
  const { t: tSidebar } = useTranslation('sidebar')
  const me = useMe().data!
  const agentsOn = hasCapability(useInstance().data, 'mcp')
  if (!workspace || isGuest(workspace)) return []
  const ws = workspace.slug
  const company = workspace.kind !== 'personal'

  const places: (PlaceEntry | false | null | undefined)[] = [
    {
      id: 'projects',
      label: tSidebar('allProjects'),
      icon: <FolderTree aria-hidden />,
      href: placePaths.allProjects(ws),
      keywords: ['projects', 'progetti', 'workspace'],
    },
    {
      id: 'search',
      label: t('nav.search'),
      icon: <Search aria-hidden />,
      href: paths.search(ws),
    },
    {
      id: 'review',
      label: t('nav.review'),
      icon: <Inbox aria-hidden />,
      href: paths.review(ws),
      keywords: ['review', 'inbox', 'facts', 'revisione', 'fatti'],
    },
    {
      id: 'memories',
      label: t('nav.memories'),
      icon: <GitFork aria-hidden />,
      href: paths.memories(ws),
    },
    {
      id: 'graph',
      label: tGraph('nav'),
      icon: <Network aria-hidden />,
      href: graphPaths.home(ws),
      keywords: ['graph', 'grafo'],
    },
    canEdit(workspace.role) && {
      id: 'health',
      label: tShell('health'),
      icon: <HeartPulse aria-hidden />,
      href: healthPaths.pages(ws),
    },
    provided.automations && {
      id: provided.automations.id,
      label: provided.automations.label,
      icon: provided.automations.icon,
      href: provided.automations.href,
    },
    company && {
      id: 'people',
      label: tShell('people'),
      icon: <Users aria-hidden />,
      href: paths.people(ws),
      keywords: ['people', 'members', 'persone', 'membri'],
    },
    agentsOn && {
      id: 'agents',
      label: tShell('agents'),
      icon: <Bot aria-hidden />,
      href: paths.connectAgent(ws),
      keywords: ['agent', 'mcp', 'agente'],
    },
    {
      id: 'settings',
      label: tShell('settings'),
      icon: <Settings aria-hidden />,
      href: paths.settings(ws),
      keywords: ['settings', 'impostazioni'],
    },
    me.user.is_instance_admin && {
      id: 'admin',
      label: tShell('instance'),
      icon: <ServerCog aria-hidden />,
      href: paths.admin(),
      keywords: ['admin', 'instance', 'istanza', 'amministrazione'],
    },
  ]
  return places.filter((place): place is PlaceEntry => Boolean(place))
}

/** Whether the entry is the page at `pathname`. */
export function isCurrentTool(entry: Pick<ToolEntry, 'href' | 'exact'>, pathname: string): boolean {
  return entry.exact ? pathname === entry.href : pathname.startsWith(entry.href)
}

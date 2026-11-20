import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import type { Project, Workspace } from '@/api/hooks'
import { useProjects } from '@/api/hooks'
import { useConversations } from '@/features/conversations/api'
import type { Conversation } from '@/features/conversations/api'
import { conversationGroups } from '@/features/conversations/sidebar/groups'
import type { ConversationGroup } from '@/features/conversations/sidebar/groups'
import { useToast } from '@/lib/toast'
import { useSidebarLayout } from './api'
import {
  CONVERSATION_VIEW_KEYS,
  EMPTY_LAYOUT,
  arrange,
  hide,
  moveEntry,
  show,
  stepPlacement,
} from './layout'
import type {
  Arrangement,
  HideableKind,
  OrderKind,
  Placement,
  SectionKey,
  SidebarLayout,
  Step,
} from './layout'
import type { ToolEntry } from './registry'

const EXPLAINED_KEY = 'syna.sidebarHideExplained'

function explainedBefore(): boolean {
  try {
    return localStorage.getItem(EXPLAINED_KEY) === '1'
  } catch {
    return false
  }
}

function rememberExplained(): void {
  try {
    localStorage.setItem(EXPLAINED_KEY, '1')
  } catch {
    // storage unavailable: the note shows again next time
  }
}

/** A list to move in: its full order, and what of it shows. */
export interface OrderedList {
  order: string[]
  visible?: string[]
}

export interface SidebarArrangementValue {
  arrangement: Arrangement
  /** False where nothing can be arranged (a guest's conversations-only sidebar). */
  customisable: boolean
  /**
   * `pending` until the saved layout arrives (the sidebar waits, rather than jump
   * from the default order), `error` when it could not be loaded.
   */
  status: 'pending' | 'error' | 'ready'
  /** Asks for the saved layout again, after an error. */
  retry: () => void
  retrying: boolean
  /** The person changed something since the default (or since a reset). */
  customised: boolean
  /** Dragging is offered: not on phones, where the menu moves entries. */
  canDrag: boolean
  tools: ReadonlyMap<string, ToolEntry>
  projects: ReadonlyMap<string, Project>
  conversations: ReadonlyMap<string, Conversation>
  groups: ConversationGroup[]
  /** Drops an entry next to another (drag and drop). */
  place: (
    kind: OrderKind,
    list: OrderedList,
    key: string,
    placement: Placement,
    name: string,
  ) => void
  /** One step from the menu, among the visible entries; announced. */
  step: (kind: OrderKind, list: OrderedList, key: string, step: Step, name: string) => void
  hide: (kind: HideableKind, key: string, name: string) => void
  show: (kind: HideableKind, key: string, name: string) => void
  reset: () => void
}

const SidebarArrangementContext = createContext<SidebarArrangementValue | null>(null)

/** The sidebar's own arrangement; null outside the provider (tests, previews). */
export function useSidebarArrangement(): SidebarArrangementValue | null {
  return useContext(SidebarArrangementContext)
}

/** Renders its children as if nothing were arranged (a guest's conversations-only sidebar). */
export function WithoutArrangement({ children }: { children: ReactNode }) {
  return (
    <SidebarArrangementContext.Provider value={null}>{children}</SidebarArrangementContext.Provider>
  )
}

/**
 * Arranges the sidebar of the current person in a workspace: the saved layout
 * applied to what exists, and the changes they make to it.
 */
export function SidebarArrangementProvider({
  workspace,
  sections,
  tools,
  toolsSettled,
  canDrag,
  customisable = true,
  children,
}: {
  workspace: Workspace
  /** The sections this workspace has, in their default order. */
  sections: SectionKey[]
  /** The tool entries this person sees, in their default order. */
  tools: ToolEntry[]
  /** Every entry this person will see is known (none still waits on data to appear). */
  toolsSettled: boolean
  canDrag: boolean
  customisable?: boolean
  children: ReactNode
}) {
  const { t } = useTranslation('sidebar')
  const notify = useToast()
  const {
    saved,
    ready,
    status,
    retry,
    retrying,
    change,
    reset: resetLayout,
  } = useSidebarLayout(customisable ? workspace.id : undefined)
  const projectsQuery = useProjects(workspace.id)
  const hasConversations = sections.includes('conversations')
  const conversationsQuery = useConversations(hasConversations ? workspace.id : undefined)
  const [message, setMessage] = useState('')

  const announce = useCallback((next: string) => {
    // Cleared first, so the same words are heard again.
    setMessage('')
    setTimeout(() => setMessage(next), 50)
  }, [])

  const groups = useMemo(
    () => (hasConversations ? conversationGroups(conversationsQuery.data, projectsQuery.data) : []),
    [hasConversations, conversationsQuery.data, projectsQuery.data],
  )
  const toolKeys = tools.map((tool) => tool.id).join(' ')
  const arrangement = useMemo(() => {
    const layout = customisable ? (saved?.layout ?? EMPTY_LAYOUT) : EMPTY_LAYOUT
    return arrange(
      {
        sections,
        tools: toolKeys ? toolKeys.split(' ') : [],
        toolsSettled,
        projects: projectsQuery.data?.map((project) => project.id),
        conversationGroups:
          !hasConversations || conversationsQuery.data
            ? groups.map((group) => ({
                key: group.key,
                ids: group.conversations.map((item) => item.id),
              }))
            : undefined,
        // A personal workspace lists conversations of other workspaces, without their views.
        conversationViews:
          hasConversations && workspace.kind !== 'personal' ? [...CONVERSATION_VIEW_KEYS] : [],
      },
      layout,
    )
  }, [
    customisable,
    saved,
    sections,
    toolKeys,
    toolsSettled,
    projectsQuery.data,
    hasConversations,
    workspace.kind,
    conversationsQuery.data,
    groups,
  ])

  const failed = useCallback(
    (error: unknown) =>
      notify({
        tone: 'error',
        title: t('toast.saveFailed'),
        description: `${t('toast.saveFailedHelp')} ${errorMessage(error)}`,
      }),
    [notify, t],
  )

  // Changes start from the layout without what no longer exists: dropped on the next save.
  const base = arrangement.layout
  const commit = useCallback(
    (next: SidebarLayout | ((current: SidebarLayout) => SidebarLayout)) => {
      // Nothing is saved before the person's layout is known: it would replace it.
      if (!ready) return
      change(next, failed)
    },
    [ready, change, failed],
  )

  const value = useMemo<SidebarArrangementValue>(() => {
    const byId = <T extends { id: string }>(items: T[] | undefined) =>
      new Map((items ?? []).map((item) => [item.id, item]))
    return {
      arrangement,
      customisable,
      status: !customisable || status === 'success' ? 'ready' : status,
      retry,
      retrying,
      customised: Boolean(saved?.updated_at),
      canDrag: canDrag && customisable && ready,
      tools: byId(tools),
      projects: byId(projectsQuery.data),
      conversations: byId(conversationsQuery.data),
      groups,
      place: (kind, list, key, placement, name) => {
        commit(moveEntry(base, kind, list.order, key, placement))
        announce(t('announce.moved', { name }))
      },
      step: (kind, list, key, step, name) => {
        const placement = stepPlacement(list.visible ?? list.order, key, step)
        if (!placement) return
        commit(moveEntry(base, kind, list.order, key, placement))
        const words = {
          up: 'announce.movedUp',
          down: 'announce.movedDown',
          top: 'announce.movedTop',
        } as const
        announce(t(words[step], { name }))
      },
      hide: (kind, key, name) => {
        if (!ready) return
        commit(hide(base, kind, key))
        const shared = kind === 'project' || kind === 'conversation'
        const explain = shared && !explainedBefore()
        if (explain) rememberExplained()
        notify({
          title: t(kind === 'section' ? 'toast.hiddenSection' : 'toast.hidden', { name }),
          description: explain ? t('toast.onlyYours') : t('toast.findInMore'),
          action: {
            label: t('toast.undo'),
            onClick: () => commit((current) => show(current, kind, key)),
          },
        })
      },
      show: (kind, key, name) => {
        commit(show(base, kind, key))
        announce(t('announce.shown', { name }))
      },
      reset: () =>
        resetLayout((error) =>
          notify({
            tone: 'error',
            title: t('toast.resetFailed'),
            description: errorMessage(error),
          }),
        ),
    }
  }, [
    arrangement,
    customisable,
    status,
    retry,
    retrying,
    saved?.updated_at,
    canDrag,
    ready,
    tools,
    projectsQuery.data,
    conversationsQuery.data,
    groups,
    commit,
    base,
    announce,
    t,
    notify,
    resetLayout,
  ])

  return (
    <SidebarArrangementContext.Provider value={value}>
      {children}
      <div role="status" aria-live="polite" className="sr-only">
        {message}
      </div>
    </SidebarArrangementContext.Provider>
  )
}

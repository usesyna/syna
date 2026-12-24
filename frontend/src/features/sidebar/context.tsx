import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import type { Project, Workspace } from '@/api/hooks'
import { useProjects } from '@/api/hooks'
import type { Conversation } from '@/features/conversations/api'
import { conversationGroups } from '@/features/conversations/sidebar/groups'
import type { ConversationGroup } from '@/features/conversations/sidebar/groups'
import { useToast } from '@/lib/toast'
import { useSidebarUndo, useSidebarUndoShortcut } from './undo'
import { useSidebarLayout } from './api'
import {
  CONVERSATION_VIEW_KEYS,
  EMPTY_LAYOUT,
  arrange,
  hide,
  moveEntry,
  show,
  stepPlacement,
  sortedProjectIds,
} from './layout'
import type {
  Arrangement,
  ConversationSection,
  HideableKind,
  OrderKind,
  Placement,
  ProjectSort,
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
  orderProjects: (by: ProjectSort) => void
  /** Changes the sections the person made inside Conversations. */
  saveSections: (
    change: (sections: ConversationSection[]) => ConversationSection[],
    message: string,
  ) => void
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
  mixedProjects,
  conversations,
  projectLabels,
  sections,
  tools,
  toolsSettled,
  canDrag,
  customisable = true,
  children,
}: {
  workspace: Workspace
  projectLabels?: { id: string; name: string; workspaceName?: string; recent?: number }[]
  mixedProjects?: { items: Project[]; complete: boolean }
  conversations: Conversation[] | undefined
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
  const offerUndo = useSidebarUndo(workspace.id)
  useSidebarUndoShortcut(workspace.id)
  const {
    saved,
    ready,
    status,
    retry,
    retrying,
    change,
    reset: resetLayout,
  } = useSidebarLayout(customisable ? (mixedProjects ? 'all' : workspace.id) : undefined)
  const projectsQuery = useProjects(workspace.id)
  const readableProjects = mixedProjects
    ? mixedProjects.items
    : projectsQuery.isSuccess
      ? projectsQuery.data
      : undefined
  const availableProjects = useMemo(
    () => readableProjects?.filter((project) => !project.archived),
    [readableProjects],
  )
  const hasConversations = !mixedProjects && sections.includes('conversations')
  const [message, setMessage] = useState('')

  const announce = useCallback((next: string) => {
    // Cleared first, so the same words are heard again.
    setMessage('')
    setTimeout(() => setMessage(next), 50)
  }, [])

  const groups = useMemo(
    () =>
      hasConversations
        ? conversationGroups(
            conversations,
            projectsQuery.data,
            customisable ? saved?.layout.conversation_sections : undefined,
          )
        : [],
    [hasConversations, conversations, projectsQuery.data, customisable, saved],
  )
  const toolKeys = tools.map((tool) => tool.id).join(' ')
  const arrangement = useMemo(() => {
    const layout = customisable ? (saved?.layout ?? EMPTY_LAYOUT) : EMPTY_LAYOUT
    return arrange(
      {
        sections,
        tools: toolKeys ? toolKeys.split(' ') : [],
        toolsSettled,
        projects:
          availableProjects &&
          sortedProjectIds(
            projectLabels?.filter((label) =>
              availableProjects.some((project) => project.id === label.id),
            ) ?? availableProjects,
            layout.project_sort,
          ),
        conversationGroups:
          !hasConversations || conversations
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
    availableProjects,
    projectLabels,
    hasConversations,
    workspace.kind,
    conversations,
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

  const commit = useCallback(
    (next: SidebarLayout, message?: { title: string; description?: string }) => {
      if (!ready) return
      const undo = change(next, failed)
      if (message) offerUndo(message, undo)
    },
    [ready, change, failed, offerUndo],
  )

  const value = useMemo<SidebarArrangementValue>(() => {
    // Changes start from the layout without what no longer exists: dropped on the next save.
    const base =
      mixedProjects && !mixedProjects.complete && saved
        ? {
            ...arrangement.layout,
            projects: saved.layout.projects,
            hidden_projects: saved.layout.hidden_projects,
          }
        : arrangement.layout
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
      projects: byId(availableProjects),
      conversations: byId(conversations),
      groups,
      place: (kind, list, key, placement, name) => {
        commit(moveEntry(base, kind, list.order, key, placement), { title: t('toast.moved') })
        announce(t('announce.moved', { name }))
      },
      step: (kind, list, key, step, name) => {
        const placement = stepPlacement(list.visible ?? list.order, key, step)
        if (!placement) return
        commit(moveEntry(base, kind, list.order, key, placement), { title: t('toast.moved') })
        const words = {
          up: 'announce.movedUp',
          down: 'announce.movedDown',
          top: 'announce.movedTop',
        } as const
        announce(t(words[step], { name }))
      },
      hide: (kind, key, name) => {
        if (!ready) return
        const shared = kind === 'project' || kind === 'conversation'
        const explain = shared && !explainedBefore()
        if (explain) rememberExplained()
        commit(hide(base, kind, key), {
          title: t(kind === 'section' ? 'toast.hiddenSection' : 'toast.hidden', { name }),
          description: explain ? t('toast.onlyYours') : t('toast.findInMore'),
        })
      },
      show: (kind, key, name) => {
        commit(show(base, kind, key))
        announce(t('announce.shown', { name }))
      },
      orderProjects: (by) =>
        commit(
          { ...base, projects: [], project_sort: by, project_moves: [] },
          { title: t('toast.moved') },
        ),
      saveSections: (change, title) =>
        commit({ ...base, conversation_sections: change(base.conversation_sections) }, { title }),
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
    saved,
    mixedProjects,
    canDrag,
    ready,
    tools,
    availableProjects,
    conversations,
    groups,
    commit,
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

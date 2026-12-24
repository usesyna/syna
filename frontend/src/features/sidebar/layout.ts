/*
 * The sidebar a person arranges for themselves: the saved layout (orders and
 * hidden entries, as the server stores it) and what to render from it.
 *
 * Everything is keyed: sections by a fixed key, tool entries by their registry
 * key, projects and conversations by id, the groups inside Conversations by a
 * key of their own. The layout only ever narrows or reorders what the person
 * can see; it never adds anything.
 */

export const SECTION_KEYS = ['tools', 'favourites', 'projects', 'conversations', 'sources'] as const
export type SectionKey = (typeof SECTION_KEYS)[number]

/** The views at the top of Conversations, in their default order. */
export const CONVERSATION_VIEW_KEYS = ['threads', 'saved', 'scheduled'] as const
export type ConversationViewKey = (typeof CONVERSATION_VIEW_KEYS)[number]

export type ProjectSort = 'name' | 'workspace' | 'recent'
interface ProjectPlacement {
  id: string
  anchor: string
  side: 'before' | 'after'
}

export function sortedProjectIds(
  projects: { id: string; name: string; workspaceName?: string; recent?: number }[],
  by?: ProjectSort | null,
) {
  const sorted = by
    ? [...projects].sort(
        (a, b) =>
          (by === 'workspace'
            ? (a.workspaceName ?? '').localeCompare(b.workspaceName ?? '')
            : by === 'recent'
              ? (b.recent ?? 0) - (a.recent ?? 0)
              : 0) ||
          a.name.localeCompare(b.name) ||
          a.id.localeCompare(b.id),
      )
    : projects
  return sorted.map((p) => p.id)
}

/** A section the person made inside Conversations, with the conversations they put in it. */
export interface ConversationSection {
  /** Also the key of its group in `conversation_groups`. */
  id: string
  name: string
  ids: string[]
}

/** As many as the server keeps. */
export const MAX_CONVERSATION_SECTIONS = 50

/** What the server stores for a person in a workspace. Empty lists keep the default. */
export interface SidebarLayout {
  sections: SectionKey[]
  tools: string[]
  hidden_tools: string[]
  hidden_sections: SectionKey[]
  projects: string[]
  project_sort: ProjectSort | null
  project_moves: ProjectPlacement[]
  hidden_projects: string[]
  conversations: string[]
  hidden_conversations: string[]
  conversation_groups: string[]
  conversation_sections: ConversationSection[]
  conversation_views: ConversationViewKey[]
  hidden_conversation_views: ConversationViewKey[]
}

export const EMPTY_LAYOUT: SidebarLayout = {
  sections: [],
  tools: [],
  hidden_tools: [],
  hidden_sections: [],
  projects: [],
  project_sort: null,
  project_moves: [],
  hidden_projects: [],
  conversations: [],
  hidden_conversations: [],
  conversation_groups: [],
  conversation_sections: [],
  conversation_views: [],
  hidden_conversation_views: [],
}

/** The kinds of things that can be hidden, with the field each is kept in. */
export type HideableKind = 'tool' | 'section' | 'project' | 'conversation' | 'conversationView'
/** The kinds of lists that can be reordered. */
export type OrderKind =
  'section' | 'tool' | 'project' | 'conversation' | 'conversationGroup' | 'conversationView'

const ORDER_FIELD = {
  section: 'sections',
  tool: 'tools',
  project: 'projects',
  conversation: 'conversations',
  conversationGroup: 'conversation_groups',
  conversationView: 'conversation_views',
} as const satisfies Record<OrderKind, keyof SidebarLayout>

const HIDDEN_FIELD = {
  section: 'hidden_sections',
  tool: 'hidden_tools',
  project: 'hidden_projects',
  conversation: 'hidden_conversations',
  conversationView: 'hidden_conversation_views',
} as const satisfies Record<HideableKind, keyof SidebarLayout>

/**
 * What exists for this person right now, each list in its default order.
 * `undefined` while a list is loading: what the layout says about it is then
 * kept as it is, never dropped.
 */
export interface SidebarDefaults {
  /** The sections this workspace has (a personal one has no conversations). */
  sections: SectionKey[]
  tools: string[] | undefined
  /**
   * False while some tool entries may still appear (they depend on data still
   * loading): the tools render, but what the layout says about them is kept.
   */
  toolsSettled?: boolean
  projects: string[] | undefined
  /** The groups inside Conversations, with their conversations in default order. */
  conversationGroups: { key: string; ids: string[] }[] | undefined
  /** The views at the top of Conversations (none without that section); unknown when left out. */
  conversationViews?: string[]
}

export interface Arranged<K extends string = string> {
  /** Every entry in the person's order, hidden ones included. */
  order: K[]
  /** The entries to render, in order. */
  visible: K[]
  /** The hidden entries, in order. */
  hidden: K[]
  /** There is something here and all of it is hidden. */
  allHidden: boolean
}

export interface Arrangement {
  sections: Arranged<SectionKey>
  tools: Arranged
  projects: Arranged
  conversationGroups: { order: string[] }
  /** Threads, Saved and Scheduled: the first block of Conversations. */
  conversationViews: Arranged
  /** Per group key, its conversations. */
  conversations: Record<string, Arranged>
  /** The layout without what no longer exists: the base of the next save. */
  layout: SidebarLayout
}

/**
 * The saved order applied to what exists. Saved keys that no longer exist are
 * dropped; keys the layout never mentioned take their default place: right
 * after the entry that precedes them by default, wherever the person put it.
 */
export function mergeOrder<K extends string>(
  defaults: readonly K[],
  saved: readonly string[],
): K[] {
  const known = new Set<string>(defaults)
  const result: K[] = []
  const placed = new Set<string>()
  for (const key of saved) {
    if (known.has(key) && !placed.has(key)) {
      result.push(key as K)
      placed.add(key)
    }
  }
  defaults.forEach((key, index) => {
    if (placed.has(key)) return
    const at = index === 0 ? 0 : result.indexOf(defaults[index - 1]!) + 1
    result.splice(at, 0, key)
    placed.add(key)
  })
  return result
}

function arrangeList<K extends string>(
  defaults: readonly K[],
  savedOrder: readonly string[],
  savedHidden: readonly string[],
): Arranged<K> {
  const order = mergeOrder(defaults, savedOrder)
  const hiddenSet = new Set(savedHidden)
  const visible = order.filter((key) => !hiddenSet.has(key))
  const hidden = order.filter((key) => hiddenSet.has(key))
  return { order, visible, hidden, allHidden: order.length > 0 && visible.length === 0 }
}

/** Keeps the saved keys that exist, or all of them while the list is unknown. */
function prune(saved: readonly string[], known: readonly string[] | undefined): string[] {
  if (!known) return [...saved]
  const set = new Set(known)
  return [...new Set(saved)].filter((key) => set.has(key))
}

/** What to render, from what exists and what the person saved. Pure. */
export function arrange(defaults: SidebarDefaults, layout: SidebarLayout): Arrangement {
  const groups = defaults.conversationGroups
  const settledTools = defaults.toolsSettled === false ? undefined : defaults.tools
  const groupKeys = groups?.map((group) => group.key)
  const conversationIds = groups?.flatMap((group) => group.ids)

  const sections = arrangeList(defaults.sections, layout.sections, layout.hidden_sections)
  const tools = arrangeList(defaults.tools ?? [], layout.tools, layout.hidden_tools)
  let projectOrder = mergeOrder(defaults.projects ?? [], layout.projects)
  for (const { id, anchor, side } of layout.project_moves ?? []) {
    projectOrder = placeIn(
      projectOrder,
      id,
      side === 'before' ? { before: anchor } : { after: anchor },
    )
  }
  const projects = arrangeList(projectOrder, [], layout.hidden_projects)
  const conversationViews = arrangeList(
    defaults.conversationViews ?? [],
    layout.conversation_views,
    layout.hidden_conversation_views,
  )
  const conversations: Record<string, Arranged> = {}
  for (const group of groups ?? []) {
    conversations[group.key] = arrangeList(
      group.ids,
      layout.conversations,
      layout.hidden_conversations,
    )
  }

  return {
    sections,
    tools,
    projects,
    conversationGroups: { order: mergeOrder(groupKeys ?? [], layout.conversation_groups) },
    conversationViews,
    conversations,
    layout: {
      sections: prune(layout.sections, defaults.sections) as SectionKey[],
      hidden_sections: prune(layout.hidden_sections, defaults.sections) as SectionKey[],
      tools: prune(layout.tools, settledTools),
      hidden_tools: prune(layout.hidden_tools, settledTools),
      projects: prune(layout.projects, defaults.projects),
      project_sort: layout.project_sort,
      project_moves: layout.project_moves,
      hidden_projects: prune(layout.hidden_projects, defaults.projects),
      conversations: prune(layout.conversations, conversationIds),
      hidden_conversations: prune(layout.hidden_conversations, conversationIds),
      conversation_groups: prune(layout.conversation_groups, groupKeys),
      conversation_sections: (layout.conversation_sections ?? []).map((section) => ({
        ...section,
        ids: prune(section.ids, conversationIds),
      })),
      conversation_views: prune(
        layout.conversation_views,
        defaults.conversationViews,
      ) as ConversationViewKey[],
      hidden_conversation_views: prune(
        layout.hidden_conversation_views,
        defaults.conversationViews,
      ) as ConversationViewKey[],
    },
  }
}

// --- Changes -------------------------------------------------------------------------------

export type Placement = { before: string } | { after: string }

/** `order` with `key` moved next to `anchor`. Unchanged when either is missing. */
export function placeIn<K extends string>(order: readonly K[], key: K, placement: Placement): K[] {
  const anchor = 'before' in placement ? placement.before : placement.after
  if (anchor === key || !order.includes(key) || !order.includes(anchor as K)) return [...order]
  const rest = order.filter((item) => item !== key)
  const index = rest.indexOf(anchor as K) + ('after' in placement ? 1 : 0)
  rest.splice(index, 0, key)
  return rest
}

export type Step = 'up' | 'down' | 'top'

/**
 * Where a step moves an entry among the visible ones: past the previous or the
 * next visible entry, or before the first. Null when it is already there.
 */
export function stepPlacement(
  visible: readonly string[],
  key: string,
  step: Step,
): Placement | null {
  const index = visible.indexOf(key)
  if (index === -1) return null
  if (step === 'top') return index === 0 ? null : { before: visible[0]! }
  if (step === 'up') return index === 0 ? null : { before: visible[index - 1]! }
  return index === visible.length - 1 ? null : { after: visible[index + 1]! }
}

/** Whether a step can move the entry: for disabling menu items. */
export function canStep(visible: readonly string[], key: string, step: Step): boolean {
  return stepPlacement(visible, key, step) !== null
}

/** The sections with a conversation in one of them, or in none: it is in one at most. */
export function putInSection(
  sections: readonly ConversationSection[],
  conversation: string,
  section: string | null,
): ConversationSection[] {
  return sections.map((item) => {
    const ids = item.ids.filter((id) => id !== conversation)
    return { ...item, ids: item.id === section ? [...ids, conversation] : ids }
  })
}

/** The layout with a list saved in its new full order. */
export function withOrder(
  layout: SidebarLayout,
  kind: OrderKind,
  order: readonly string[],
): SidebarLayout {
  return { ...layout, [ORDER_FIELD[kind]]: [...order] }
}

/**
 * Moves an entry within its list. `order` is the full current order of the
 * list (for conversations: of the group the entry is in); the saved list keeps
 * every other entry where it was.
 */
export function moveEntry(
  layout: SidebarLayout,
  kind: OrderKind,
  order: readonly string[],
  key: string,
  placement: Placement,
): SidebarLayout {
  const moved = placeIn(order, key, placement)
  if (kind === 'project') {
    // Keep contiguous runs of manually placed projects anchored to an untouched neighbour.
    const touched = new Set([...(layout.project_moves ?? []).map((move) => move.id), key])
    if (touched.size >= moved.length && moved.length)
      touched.delete(moved.find((id) => id !== key) ?? key)
    const moves: ProjectPlacement[] = []
    let previous: string | undefined
    const leading: string[] = []
    for (const id of moved) {
      if (touched.has(id)) {
        if (previous) {
          moves.push({ id, anchor: previous, side: 'after' })
          previous = id
        } else leading.push(id)
      } else {
        for (const first of leading) moves.push({ id: first, anchor: id, side: 'before' })
        leading.length = 0
        previous = id
      }
    }
    return { ...layout, project_moves: moves }
  }
  if (kind !== 'conversation') return withOrder(layout, kind, moved)
  // Conversations of every group share one list: replace this group's part of it.
  const inGroup = new Set(order)
  const others = layout.conversations.filter((id) => !inGroup.has(id))
  return withOrder(layout, kind, [...others, ...moved])
}

export function hide(layout: SidebarLayout, kind: HideableKind, key: string): SidebarLayout {
  const field = HIDDEN_FIELD[kind]
  const current = layout[field] as string[]
  if (current.includes(key)) return layout
  return { ...layout, [field]: [...current, key] }
}

export function show(layout: SidebarLayout, kind: HideableKind, key: string): SidebarLayout {
  const field = HIDDEN_FIELD[kind]
  return { ...layout, [field]: (layout[field] as string[]).filter((item) => item !== key) }
}

/** How many things the person hid, as "More" counts them. */
export function hiddenCount(arrangement: Arrangement): number {
  const conversations = Object.values(arrangement.conversations).reduce(
    (sum, group) => sum + group.hidden.length,
    0,
  )
  return (
    arrangement.sections.hidden.length +
    arrangement.tools.hidden.length +
    arrangement.projects.hidden.length +
    arrangement.conversationViews.hidden.length +
    conversations
  )
}

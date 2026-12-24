import type { Project, Workspace } from '@/api/hooks'
import type { ConversationSection } from '@/features/sidebar/layout'
import type { Conversation } from '../api'

export interface ConversationGroup {
  /**
   * `project.<id>` for the channels of a project, `loose` for channels of projects the
   * person cannot list, `direct` for direct conversations, `section.<id>` for a section the
   * person made.
   */
  key: string
  project: Project | null
  /** Set for a section the person made, which mixes channels and direct conversations. */
  section?: ConversationSection
  conversations: Conversation[]
}

export const DIRECT_GROUP = 'direct'
/** Channels of projects the person cannot list (a guest knows only the channels they were added to). */
export const LOOSE_GROUP = 'loose'

/**
 * Whether a workspace shows the Conversations section: a company workspace always; a
 * personal one, where nobody else is, while conversations of other workspaces are listed in it.
 */
export function showsConversations(
  workspace: Pick<Workspace, 'kind'>,
  conversations: Conversation[] | undefined,
): boolean {
  return workspace.kind !== 'personal' || Boolean(conversations?.some((item) => !item.archived_at))
}

/** What is waiting in a conversation for the person. */
export function unreadOf(conversation: Conversation) {
  const membership = conversation.membership
  if (!membership || conversation.archived_at) return { unread: false, count: 0 }
  const direct = conversation.kind !== 'channel'
  return {
    unread: membership.unread_count > 0,
    // Direct messages count every message; channels only what mentions the person.
    count: direct ? membership.unread_count : membership.mention_count,
  }
}

/** The count a hidden conversation still shows: nothing when muted. */
export function waitingIn(conversation: Conversation): number {
  return conversation.membership?.muted ? 0 : unreadOf(conversation).count
}

export function projectGroupKey(projectId: string): string {
  return `project.${projectId}`
}

/**
 * The conversations of the sidebar in their default order: the channels of each
 * project by name, in the order of the projects, then channels of projects the person
 * cannot list, then direct ones, latest first. What the person put in a section of their own
 * is there instead, and those come first.
 */
export function conversationGroups(
  conversations: Conversation[] | undefined,
  projects: Project[] | undefined,
  sections: readonly ConversationSection[] = [],
): ConversationGroup[] {
  const active = (conversations ?? []).filter((item) => !item.archived_at)
  const taken = new Set<string>()
  const own: ConversationGroup[] = sections.map((section) => {
    const inside = active.filter((item) => section.ids.includes(item.id) && !taken.has(item.id))
    for (const item of inside) taken.add(item.id)
    return {
      key: section.id,
      project: null,
      section,
      conversations: inside.sort((a, b) => section.ids.indexOf(a.id) - section.ids.indexOf(b.id)),
    }
  })
  const live = active.filter((item) => !taken.has(item.id))
  const byProject = new Map<string, Conversation[]>()
  for (const channel of live.filter((item) => item.kind === 'channel')) {
    const list = byProject.get(channel.project_id!) ?? []
    list.push(channel)
    byProject.set(channel.project_id!, list)
  }
  const groups: ConversationGroup[] = (projects ?? [])
    .filter((project) => byProject.has(project.id))
    .map((project) => ({
      key: projectGroupKey(project.id),
      project,
      conversations: byProject
        .get(project.id)!
        .sort((a, b) => (a.name ?? '').localeCompare(b.name ?? '')),
    }))
  const placed = new Set(groups.flatMap((group) => group.conversations.map((item) => item.id)))
  const loose = live
    .filter((item) => item.kind === 'channel' && !placed.has(item.id))
    .sort((a, b) => (a.name ?? '').localeCompare(b.name ?? ''))
  if (loose.length) groups.push({ key: LOOSE_GROUP, project: null, conversations: loose })
  const direct = live
    .filter((item) => item.kind !== 'channel')
    .sort((a, b) =>
      (b.last_message_at ?? b.created_at).localeCompare(a.last_message_at ?? a.created_at),
    )
  if (direct.length) groups.push({ key: DIRECT_GROUP, project: null, conversations: direct })
  return [...own, ...groups]
}

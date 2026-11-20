import { Hash, Lock } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useMe } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import type {
  PaletteCommand,
  PaletteSearchProps,
  PaletteSearchResults,
} from '@/features/shell/CommandPalette'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useConversations, usePeople } from './api'
import { useConversationHref } from './home'
import { conversationTitle, peerOf } from './names'

const MAX_CONVERSATIONS = 6
const MAX_PEOPLE = 4

function rank(name: string, query: string): number {
  const lower = name.toLowerCase()
  if (lower.startsWith(query)) return 0
  if (lower.split(/[\s\-_]+/).some((word) => word.startsWith(query))) return 1
  if (lower.includes(query)) return 2
  return -1
}

/** Channels and people whose name matches what is typed: ⌘K, a few letters, Enter. */
function useConversationResults(query: string): PaletteCommand[] {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const me = useMe().data!.user
  const company = workspace.kind === 'company'
  // A personal workspace lists the conversations of other workspaces shown everywhere.
  const conversations = useConversations(workspace.id).data ?? []
  const people = usePeople(company ? workspace.id : undefined).data ?? []
  const hrefOf = useConversationHref()
  const text = query.trim().toLowerCase().replace(/^[#@]/, '')
  if (!text) return []
  const ws = workspace.slug
  const names = {
    me: me.id,
    name: (id: string | null | undefined) => people.find((person) => person.user_id === id)?.name,
  }

  const found = conversations
    .filter((conversation) => !conversation.archived_at)
    .map((conversation) => ({ conversation, title: conversationTitle(conversation, names, t) }))
    .map((entry) => ({ ...entry, rank: rank(entry.title, text) }))
    .filter((entry) => entry.rank >= 0)
    .sort((a, b) => a.rank - b.rank)
    .slice(0, MAX_CONVERSATIONS)
    .map(({ conversation, title }): PaletteCommand => {
      const href = hrefOf(conversation)
      return {
        id: `conversation-${conversation.id}`,
        label: conversation.kind === 'channel' ? `#${title}` : title,
        group: t('palette.goTo'),
        icon:
          conversation.kind !== 'channel' ? (
            <Avatar name={title} userId={peerOf(conversation, me.id)} size="xs" decorative />
          ) : conversation.is_private ? (
            <Lock aria-hidden />
          ) : (
            <Hash aria-hidden />
          ),
        href,
        onSelect: () => void navigate(href),
      }
    })

  const direct = new Map(
    conversations
      // Writing to someone of this workspace opens the conversation kept here.
      .filter((item) => item.workspace_id === workspace.id)
      .filter((item) => item.kind === 'direct' && item.participant_ids?.length === 2)
      .map((item) => [item.participant_ids!.find((id) => id !== me.id) ?? me.id, item.id]),
  )
  const writeTo = people
    .filter((person) => person.user_id !== me.id && person.status === 'active')
    .filter(
      (person) =>
        !direct.has(person.user_id) ||
        !found.some((item) => item.id === `conversation-${direct.get(person.user_id)}`),
    )
    .map((person) => ({ person, rank: rank(person.name, text) }))
    .filter((entry) => entry.rank >= 0)
    .sort((a, b) => a.rank - b.rank)
    .slice(0, MAX_PEOPLE)
    .map(({ person }): PaletteCommand => {
      const existing = direct.get(person.user_id)
      const href = existing
        ? paths.conversation(ws, existing)
        : `${paths.conversations(ws)}?with=${encodeURIComponent(person.user_id)}`
      return {
        id: `write-${person.user_id}`,
        label: t('palette.messagePerson', { name: person.name }),
        group: t('palette.writeTo'),
        icon: <Avatar name={person.name} userId={person.user_id} size="xs" decorative />,
        href: existing ? href : undefined,
        onSelect: () => void navigate(href),
      }
    })
  return [...found, ...writeTo]
}

/**
 * A palette search that also finds conversations and people, ahead of what
 * the given search finds (pages and memories).
 */
export function withConversations(
  Search: ComponentType<PaletteSearchProps>,
): ComponentType<PaletteSearchProps> {
  return function SearchWithConversations({ query, onResults }: PaletteSearchProps) {
    const conversations = useConversationResults(query)
    const [inner, setInner] = useState<PaletteSearchResults>({ commands: [], loading: false })
    const report = useRef(onResults)
    useEffect(() => {
      report.current = onResults
    })
    const key = conversations.map((command) => command.id).join()
    useEffect(() => {
      report.current({ ...inner, commands: [...conversations, ...inner.commands] })
      // The commands are rebuilt each render; their ids say whether they changed.
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [inner, key])
    const onInner = useCallback((results: PaletteSearchResults) => setInner(results), [])
    return <Search query={query} onResults={onInner} />
  }
}

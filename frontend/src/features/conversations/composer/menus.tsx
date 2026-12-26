import { SuggestionMenuController } from '@blocknote/react'
import type { DefaultReactSuggestionItem, SuggestionMenuProps } from '@blocknote/react'
import { Bot, Hash, Lock, Megaphone, TextQuote, UsersRound } from 'lucide-react'
import { useCallback, useEffect, useMemo } from 'react'
import type { ReactElement, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useProjects } from '@/api/hooks'
import { useConversationBots } from '@/features/bots/api'
import { useAgents, useCallableAgents } from '@/features/workspaceAgents/api'
import { Avatar } from '@/components/ui/Avatar'
import { Kbd } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { iconSm } from '@/components/ui/icon'
import { ItemIcon, ItemLevel, useTypeName } from '@/features/memories/marks'
import { PageIcon } from '@/features/pages/PageIcon'
import { useReferences } from '@/features/pages/editor/references'
import {
  InvitedMark,
  InvitedState,
  invitedMatching,
  useInvitedPeople,
} from '@/features/people/invited'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { suggest, suggestionPlace } from '@/features/search/api'
import { useFindSnippets } from '@/features/snippets/api'
import { snippetForMessage } from '@/features/snippets/text'
import { insertSnippet, snippetPreview } from '@/features/snippets/insert'
import { cn } from '@/lib/cn'
import type { Conversation } from '../api'
import { matchCommands, slashQuery } from '../commands/parse'
import type { CommandInfo } from '../commands/parse'
import { Glyph } from '../emoji/Glyph'
import { searchEmoji, useEmojiSections } from '../emoji/data'
import type { EmojiEntry } from '../emoji/data'
import { AuthorAvatar } from '../message/author'
import { PresenceDot } from '../presence/PresenceDot'
import type { PeopleDirectory } from '../people'
import { useMentionGroups } from '../groups'
import { blocksToMarkdown, markdownToBlocks } from './markdown'
import type { Block } from './markdown'
import type { MessageEditor } from './schema'

// Fast enough to follow typing, slow enough to skip most keystrokes.
const TYPING_MS = 80

interface MenuItem extends Omit<DefaultReactSuggestionItem, 'icon'> {
  key: string
  group: string
  icon: ReactElement
  subtitle?: string
  trailing?: ReactNode
  insert: () => void
}

/** Told how many choices the open menu shows: Enter sends the message only when it shows none. */
export type MenuCount = (count: number) => void

function MenuList({
  items,
  loadingState,
  selectedIndex,
  onItemClick,
  label,
  empty,
  count,
}: SuggestionMenuProps<MenuItem> & { label: string; empty: string | null; count: MenuCount }) {
  const { t } = useTranslation('conversations')
  const loading = loadingState !== 'loaded'
  const selected = Math.min(selectedIndex ?? 0, items.length - 1)
  useEffect(() => {
    count(items.length)
    return () => count(0)
  }, [items.length, count])
  if (!items.length && !loading && !empty) return null
  return (
    <div
      id="bn-suggestion-menu"
      role="listbox"
      aria-label={label}
      // Opaque on purpose: it opens inside the glass composer, whose own blur would flatten a second one.
      className="w-80 max-w-[calc(100vw-1rem)] overflow-hidden rounded-lg bg-raised text-sm text-fg shadow-pop ring-1 ring-border-strong"
    >
      <div className="max-h-72 overflow-y-auto p-1">
        {items.map((item, index) => {
          const header = index === 0 || items[index - 1]!.group !== item.group
          return (
            <div key={item.key}>
              {header && item.group ? (
                <div
                  className="px-2 pt-2 pb-1 text-xs font-semibold text-fg-subtle"
                  role="presentation"
                >
                  {item.group}
                </div>
              ) : null}
              <div
                id={`bn-suggestion-menu-item-${index}`}
                role="option"
                aria-selected={index === selected}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => onItemClick?.(item)}
                className={cn(
                  'flex min-h-8 cursor-pointer items-center gap-2.5 rounded-sm px-2 py-1 transition-colors duration-(--duration-fast)',
                  index === selected ? 'bg-muted' : 'hover:bg-subtle',
                )}
              >
                <span className="grid w-5 shrink-0 place-items-center">{item.icon}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">{item.title}</span>
                  {item.subtitle ? (
                    <span className="block truncate text-xs text-fg-subtle">{item.subtitle}</span>
                  ) : null}
                </span>
                {item.trailing}
              </div>
            </div>
          )
        })}
        {items.length === 0 ? (
          <div
            className="flex min-h-8 items-center gap-2 px-2 py-1.5 text-fg-subtle"
            role="presentation"
          >
            {loading ? <Spinner /> : null}
            {loading ? t('composer.searching') : empty}
          </div>
        ) : null}
      </div>
      <div className="flex items-center gap-3 border-t border-border bg-subtle px-3 py-1.5 text-xs text-fg-subtle">
        <span className="inline-flex items-center gap-1">
          <Kbd>↑</Kbd>
          <Kbd>↓</Kbd>
        </span>
        <span className="inline-flex items-center gap-1">
          <Kbd>↵</Kbd>
          {t('composer.insert')}
        </span>
        {loading && items.length ? <Spinner className="ml-auto" /> : null}
      </div>
    </div>
  )
}

function matches(name: string, query: string) {
  const text = query.trim().toLowerCase()
  if (!text) return true
  const lower = name.toLowerCase()
  return lower.startsWith(text) || lower.split(/\s+/).some((word) => word.startsWith(text))
}

interface MenusProps {
  editor: MessageEditor
  people: PeopleDirectory
  conversation: Conversation
  /** Channels the person can mention with #. */
  channels: Conversation[]
  /** What can be typed after "/" at the start: built-in commands and those of the bots. */
  commands: CommandInfo[]
  /** Syna can be asked here (composer/syna.ts): it comes first after "@". */
  assistant: boolean
  onCount: MenuCount
}

/** The menus opened by typing: @ for people, pages and memories, # for channels, : for emoji. */
export function ComposerMenus({
  editor,
  people,
  conversation,
  channels,
  commands,
  assistant,
  onCount,
}: MenusProps) {
  const { t } = useTranslation('conversations')
  const { t: tPeople } = useTranslation('people')
  const workspace = useCurrentWorkspace()
  const references = useReferences()
  const typeName = useTypeName()
  const projects = useProjects(people.workspaceId).data
  const emoji = useEmojiSections()
  const projectName = useCallback(
    (id: string | undefined) => projects?.find((project) => project.id === id)?.name,
    [projects],
  )

  const insert = useCallback(
    (content: Parameters<MessageEditor['insertInlineContent']>[0]) =>
      editor.insertInlineContent([...content, ' ']),
    [editor],
  )

  const { data: groups, isLoading: groupsComing } = useMentionGroups()
  // An agent answers only in the channels it was added to.
  const callable = useCallableAgents(people.workspaceId)
  const channel = conversation.kind === 'channel'
  const { data: inside, isLoading: botsComing } = useConversationBots(
    conversation.id,
    channel && callable.length > 0,
  )
  const agentsComing = useAgents(people.workspaceId).isLoading
  // Someone who joins opens the open channels, never a conversation between others.
  const { choices, coming: invitedComing } = useInvitedPeople(
    channel && !conversation.is_private ? workspace : undefined,
  )
  const coming = groupsComing || botsComing || agentsComing || invitedComing
  const agents = useMemo(
    () => callable.filter((agent) => inside?.some((bot) => bot.id === agent.bot_id)),
    [callable, inside],
  )
  const getPeople = useCallback(
    async (query: string): Promise<MenuItem[]> => {
      // "@Syna" typed in full and a question after it: nothing to pick, Enter sends (and the
      // composer turns the words into the mention). Answered at once, so that a quick Enter
      // never inserts what the menu showed a moment before.
      if (assistant && /^syna\s/i.test(query)) return []
      const group = t('composer.people')
      const needle = query.trim().toLowerCase()
      const found: MenuItem[] = []
      if (assistant && matches('Syna', query)) {
        found.push({
          key: 'syna',
          title: 'Syna',
          group: '',
          icon: (
            <AuthorAvatar
              author={{ kind: 'assistant', name: 'Syna', icon: '', userId: null }}
              size="sm"
            />
          ),
          subtitle: t('composer.synaHelp'),
          onItemClick: () => {},
          insert: () => insert([{ type: 'synaMention', props: {} }]),
        })
      }
      const named: MenuItem[] = people.people
        .filter(
          (person) =>
            person.status === 'active' &&
            (matches(person.name, query) ||
              (person.email || person.user_id).toLowerCase().includes(needle)),
        )
        .slice(0, 8)
        .map((person) => ({
          key: `user-${person.user_id}`,
          title: [
            person.user_id === people.me ? t('composer.you', { name: person.name }) : person.name,
            people.status(person.user_id)?.emoji,
          ]
            .filter(Boolean)
            .join(' '),
          group,
          icon: (
            <span className="relative">
              <Avatar name={person.name} userId={person.user_id} size="sm" decorative />
              <PresenceDot
                presence={people.presence(person.user_id)}
                paused={Boolean(people.paused(person.user_id))}
                className="absolute -right-0.5 -bottom-0.5"
              />
            </span>
          ),
          subtitle: [person.email || person.user_id, people.status(person.user_id)?.text]
            .filter(Boolean)
            .join(' · '),
          onItemClick: () => {},
          insert: () => insert([{ type: 'userMention', props: { userId: person.user_id } }]),
        }))
      found.push(...named)
      for (const person of invitedMatching(choices, query).slice(0, 5)) {
        found.push({
          key: `user-${person.id}`,
          title: person.email!,
          group: tPeople('invited.group'),
          icon: <InvitedMark />,
          trailing: <InvitedState person={person} />,
          onItemClick: () => {},
          insert: () => insert([{ type: 'userMention', props: { userId: person.id } }]),
        })
      }
      for (const agent of agents) {
        if (!matches(agent.name, query)) continue
        found.push({
          key: `user-${agent.user_id}`,
          title: agent.name,
          group,
          icon: (
            <AuthorAvatar
              author={{ kind: 'bot', name: agent.name, icon: agent.avatar, userId: agent.user_id }}
              size="sm"
            />
          ),
          subtitle: [t('author.agent'), agent.description].filter(Boolean).join(' · '),
          onItemClick: () => {},
          insert: () => insert([{ type: 'userMention', props: { userId: agent.user_id } }]),
        })
      }
      if (conversation.kind !== 'direct') {
        for (const item of groups ?? []) {
          if (!matches(item.name, query)) continue
          found.push({
            key: `group-${item.id}`,
            title: `@${item.name}`,
            group,
            icon: <UsersRound aria-hidden className={cn(iconSm, 'text-fg-subtle')} />,
            subtitle: t('groups.people', { count: item.member_ids.length }),
            onItemClick: () => {},
            insert: () => insert([{ type: 'groupMention', props: { groupId: item.id } }]),
          })
        }
        for (const kind of ['here', 'everyone'] as const) {
          if (!matches(kind, query)) continue
          found.push({
            key: kind,
            title: `@${kind}`,
            group,
            icon: <Megaphone aria-hidden className={cn(iconSm, 'text-fg-subtle')} />,
            subtitle: t(`composer.${kind}Help`),
            onItemClick: () => {},
            insert: () => insert([{ type: 'broadcastMention', props: { kind } }]),
          })
        }
      }
      // The menu closes for good after a few letters that find nobody. While a list is still on
      // its way it gets no answer: when the list arrives, the same letters are asked again.
      const answer = () => (found.length || !coming ? found : new Promise<MenuItem[]>(() => {}))
      const text = query.trim()
      if (!text || !references) return answer()
      await new Promise((resolve) => setTimeout(resolve, TYPING_MS))
      try {
        const results = await suggest({ q: text, workspaceId: people.workspaceId, limit: 6 })
        for (const item of results) {
          const board = Boolean(item.whiteboard_id)
          const page = Boolean(item.page_id) || board
          found.push({
            key: board
              ? `whiteboard-${item.whiteboard_id}`
              : page
                ? `page-${item.page_id}`
                : `memory-${item.item_id}`,
            title: item.title || t('composer.untitled'),
            group: page ? t('composer.pages') : t('composer.memories'),
            icon: board ? (
              <BoardIcon icon={item.icon} className={cn(iconSm, 'text-fg-subtle')} />
            ) : page ? (
              <PageIcon kind="doc" icon={item.icon} className={cn(iconSm, 'text-fg-subtle')} />
            ) : (
              <ItemIcon
                item={{ kind: item.kind, source_type: item.source_type }}
                className={iconSm}
              />
            ),
            subtitle: [
              page ? null : typeName({ kind: item.kind, item_type: item.item_type }),
              suggestionPlace(item, people.workspaceId),
            ]
              .filter(Boolean)
              .join(' · '),
            trailing: <ItemLevel rank={item.level_rank} plain className="shrink-0 text-xs" />,
            onItemClick: () => {},
            insert: () => {
              references.remember(
                board ? item.whiteboard_id! : page ? item.page_id! : item.item_id,
                {
                  title: item.title,
                  kind: board ? 'whiteboard' : page ? undefined : item.kind,
                  sourceType: item.source_type,
                },
              )
              insert([
                board
                  ? { type: 'whiteboardMention', props: { whiteboardId: item.whiteboard_id! } }
                  : page
                    ? { type: 'pageMention', props: { pageId: item.page_id! } }
                    : { type: 'memoryCitation', props: { itemId: item.item_id } },
              ])
            },
          })
        }
      } catch {
        // Searching failed: people are still offered.
      }
      return answer()
    },
    [
      people,
      conversation.kind,
      references,
      insert,
      t,
      tPeople,
      typeName,
      assistant,
      groups,
      agents,
      choices,
      coming,
    ],
  )

  const getChannels = useCallback(
    async (query: string): Promise<MenuItem[]> =>
      channels
        .filter((channel) => channel.kind === 'channel' && matches(channel.name ?? '', query))
        .slice(0, 8)
        .map((channel) => ({
          key: channel.id,
          title: channel.name ?? '',
          group: '',
          icon: channel.is_private ? (
            <Lock aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
          ) : (
            <Hash aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
          ),
          subtitle: projectName(channel.project_id ?? undefined),
          onItemClick: () => {},
          insert: () => insert([{ type: 'channelMention', props: { conversationId: channel.id } }]),
        })),
    [channels, insert, projectName],
  )

  const getEmoji = useCallback(
    async (query: string): Promise<MenuItem[]> =>
      searchEmoji(emoji.data ?? [], query, 8).map((entry: EmojiEntry) => ({
        key: entry.value,
        title: entry.label,
        group: '',
        icon: entry.image ? (
          <img src={entry.image} alt="" className="size-5 object-contain" />
        ) : (
          <span className="text-lg leading-none">{entry.value}</span>
        ),
        trailing: entry.shortcodes[0] ? (
          <span className="font-mono text-xs text-fg-subtle">:{entry.shortcodes[0]}:</span>
        ) : undefined,
        onItemClick: () => {},
        insert: () => editor.insertInlineContent(entry.value),
      })),
    [emoji.data, editor],
  )

  const { t: tSnippets } = useTranslation('snippets')
  const findSnippets = useFindSnippets(editor)
  const getSnippets = useCallback(
    async (query: string): Promise<MenuItem[]> => {
      // Only at the start of a word: "and/or" is not looking for one.
      const { parent, parentOffset } = editor.prosemirrorState.selection.$from
      const before = parent.textBetween(0, parentOffset, undefined, ' ')
      if (/\S$/.test(before.slice(0, -query.length - 1))) return []
      return (await findSnippets())
        .filter((snippet) => matches(snippet.name, query))
        .slice(0, 8)
        .map((snippet) => ({
          key: `snippet-${snippet.id}`,
          title: snippet.name,
          subtitle: snippetPreview(snippet.body),
          group: tSnippets('title'),
          icon: <TextQuote aria-hidden className={cn(iconSm, 'text-fg-subtle')} />,
          onItemClick: () => {},
          insert: () => insertSnippet(editor, markdownToBlocks(snippetForMessage(snippet.body))),
        }))
    },
    [editor, findSnippets, tSnippets],
  )

  const getSlash = useCallback(
    async (query: string): Promise<MenuItem[]> => {
      // A command is the whole start of a message: "/" in the middle of a text is only a slash.
      const typed = blocksToMarkdown(editor.document as unknown as Block[])
      if (slashQuery(typed) !== query) return getSnippets(query)
      const found: MenuItem[] = matchCommands(commands, query).map((command) => ({
        key: `${command.source}-${command.name}`,
        title: `/${command.name}`,
        subtitle: command.description,
        group: command.source === 'builtin' ? t('commands.groupBuiltin') : (command.botName ?? ''),
        icon:
          command.source === 'bot' ? (
            command.botAvatar ? (
              <Glyph value={command.botAvatar} className="text-base" />
            ) : (
              <Bot aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
            )
          ) : (
            <span className="font-mono text-fg-subtle">/</span>
          ),
        trailing: command.hint ? (
          <span className="max-w-28 truncate font-mono text-xs text-fg-subtle">{command.hint}</span>
        ) : undefined,
        onItemClick: () => {},
        insert: () => editor.insertInlineContent(`/${command.name} `),
      }))
      return [...found, ...(await getSnippets(query))]
    },
    [editor, commands, t, getSnippets],
  )

  // Stable components: a new one on every render would close the open menu.
  const lists = useMemo(() => {
    const make = (label: string, empty: string | null) =>
      function List(props: SuggestionMenuProps<MenuItem>) {
        return <MenuList {...props} label={label} empty={empty} count={onCount} />
      }
    return {
      people: make(t('composer.mention'), t('composer.nobody')),
      channels: make(t('composer.channels'), t('composer.noChannel')),
      emoji: make(t('composer.emoji'), null),
      commands: make(t('commands.label'), null),
    }
  }, [t, onCount])

  return (
    <>
      <SuggestionMenuController
        triggerCharacter="@"
        getItems={getPeople}
        onItemClick={(item: MenuItem) => item.insert()}
        suggestionMenuComponent={lists.people}
      />
      <SuggestionMenuController
        triggerCharacter="#"
        getItems={getChannels}
        onItemClick={(item: MenuItem) => item.insert()}
        suggestionMenuComponent={lists.channels}
      />
      <SuggestionMenuController
        triggerCharacter=":"
        minQueryLength={2}
        getItems={getEmoji}
        onItemClick={(item: MenuItem) => item.insert()}
        suggestionMenuComponent={lists.emoji}
      />
      <SuggestionMenuController
        triggerCharacter="/"
        getItems={getSlash}
        onItemClick={(item: MenuItem) => item.insert()}
        suggestionMenuComponent={lists.commands}
      />
    </>
  )
}

import { Bot, Plug } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import type { AvatarSize } from '@/components/ui/Avatar'
import { Mark } from '@/components/ui/Mark'
import { cn } from '@/lib/cn'
import type { Message } from '../api'
import { GuestTag } from '@/features/guests/GuestTag'
import { Glyph } from '../emoji/Glyph'
import { usePeopleDirectory } from '../people'
import type { PeopleDirectory } from '../people'

export type AuthorKind = Message['author_kind']

/** Who wrote a message, ready to draw: the name, the kind, an icon when it has one. */
export interface Author {
  kind: AuthorKind
  name: string
  /** An emoji or `:name:` of a bot's avatar or an integration's icon. */
  icon: string
  /** The account of a person or a bot. */
  userId: string | null
  /** A bot that is an agent of the workspace: it reads and writes on its own. */
  agent?: boolean
  /** A person from outside the workspace, in only some of its conversations. */
  guest?: boolean
  /** Where an admin brought the message in from: who wrote it is what the archive says. */
  from?: 'slack' | null
}

type Authored = Pick<Message, 'author_id' | 'author_kind' | 'integration'> &
  Partial<Pick<Message, 'imported_from'>>

/** The name of the assistant of the product, as it signs its messages. */
const ASSISTANT_NAME = 'Syna'

export function authorOf(
  message: Authored,
  people: PeopleDirectory,
  unknown: string,
  unnamedBot = unknown,
): Author {
  const from = message.imported_from
  switch (message.author_kind) {
    case 'assistant':
      return { kind: 'assistant', name: ASSISTANT_NAME, icon: '', userId: null }
    case 'system':
      return { kind: 'system', name: ASSISTANT_NAME, icon: '', userId: null }
    case 'integration':
      return {
        kind: 'integration',
        name: message.integration?.name || unknown,
        icon: message.integration?.icon ?? '',
        userId: null,
        from,
      }
    case 'bot': {
      const bot = people.bot(message.author_id)
      return {
        kind: 'bot',
        name: bot?.name ?? unnamedBot,
        icon: bot?.avatar ?? '',
        userId: message.author_id,
        agent: bot?.is_agent,
      }
    }
    default:
      return {
        kind: 'person',
        name: people.name(message.author_id) ?? unknown,
        icon: '',
        userId: message.author_id,
        guest: message.author_id ? people.person(message.author_id)?.role === 'guest' : false,
        from,
      }
  }
}

/** Two messages sit under one name only when the same author wrote both. */
export function sameAuthor(a: Authored, b: Authored): boolean {
  if (a.author_kind !== b.author_kind || (a.imported_from ?? null) !== (b.imported_from ?? null))
    return false
  if (a.author_kind === 'integration') return a.integration?.name === b.integration?.name
  return a.author_id === b.author_id
}

const tile =
  'inline-grid shrink-0 place-items-center rounded-sm bg-muted text-fg-muted shadow-[inset_0_1px_0_var(--glass-rim)]'
const tileSizes: Record<AvatarSize, string> = {
  xs: 'size-4.5 text-2xs',
  sm: 'size-5 text-xs',
  md: 'size-6 text-sm',
  lg: 'size-8 text-lg',
  xl: 'size-9 text-xl',
}
const iconSizes: Record<AvatarSize, string> = {
  xs: 'size-2.5',
  sm: 'size-3',
  md: 'size-3.5',
  lg: 'size-4.5',
  xl: 'size-5',
}

/**
 * The avatar of an author. People are round and coloured; bots, integrations
 * and the assistant are quiet squares, so that a glance tells them apart.
 */
export function AuthorAvatar({ author, size = 'lg' }: { author: Author; size?: AvatarSize }) {
  // Somebody of Slack who is not a member is a person too: their initials.
  if (author.kind === 'person' || author.from) {
    return <Avatar name={author.name} userId={author.userId} size={size} decorative />
  }
  if (author.kind === 'assistant' || author.kind === 'system') {
    return (
      <span aria-hidden className={cn(tile, tileSizes[size], 'bg-mark-tile text-on-mark-tile')}>
        <Mark size={size === 'xl' ? 20 : size === 'lg' ? 18 : 14} />
      </span>
    )
  }
  const Fallback = author.kind === 'bot' ? Bot : Plug
  return (
    <span aria-hidden className={cn(tile, tileSizes[size])}>
      {author.icon ? <Glyph value={author.icon} /> : <Fallback className={iconSizes[size]} />}
    </span>
  )
}

/** A small quiet word after the name of an author that is not a person or Syna itself. */
export function AuthorTag({
  author: { kind: written, from, agent },
  className,
}: {
  author: Pick<Author, 'kind' | 'from' | 'agent'>
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const kind = from ?? written
  if (kind === 'person' || kind === 'system') return null
  const word = agent ? 'agent' : kind
  return (
    <span
      title={t(`author.${word}Help`)}
      className={cn(
        'shrink-0 rounded-xs bg-muted px-1 py-px text-2xs leading-4 font-medium text-fg-subtle',
        className,
      )}
    >
      {t(`author.${word}`)}
    </span>
  )
}

/** The name of the author of a message with its tag, for lists that show only text. */
export function AuthorName({ message, className }: { message: Authored; className?: string }) {
  const { t } = useTranslation('conversations')
  const people = usePeopleDirectory()
  const author = authorOf(message, people, t('people.someone'), t('author.unnamedBot'))
  return (
    <>
      <b className={cn('truncate font-semibold', className)}>{author.name}</b>
      <AuthorTag author={author} />
      {author.guest ? <GuestTag /> : null}
    </>
  )
}

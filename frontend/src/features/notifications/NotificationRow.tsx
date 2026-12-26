import { FileText, Hash, MessageSquareText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { AuthorAvatar, AuthorTag, authorOf } from '@/features/conversations/message/author'
import { usePeopleDirectory } from '@/features/conversations/people'
import { formatTime } from '@/features/conversations/time'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { safeNext } from '@/lib/paths'
import { useUntilWords } from '@/features/people/ends'
import { formatRelative } from '@/lib/format'
import type { CentreItem } from './api'
import { KindIcon, isProblem, kindOf } from './kinds'

const PLACE_ICONS = { page: FileText, comment: MessageSquareText, message: Hash }

/** One notification: who, what happened and where, the start of the text, and when. */
export function NotificationRow({
  item,
  onOpen,
  workspaceName,
}: {
  item: CentreItem
  /** Called when it is opened, to mark it read. */
  onOpen: (item: CentreItem) => void
  /** Shown when the list mixes workspaces. */
  workspaceName?: string
}) {
  const { t, i18n } = useTranslation('notifications')
  const people = usePeopleDirectory()
  const until = useUntilWords()
  const unread = !item.read_at
  const bot = people.bot(item.actor_id)
  const actor = item.actor_id
    ? authorOf(
        { author_id: item.actor_id, author_kind: bot ? 'bot' : 'person', integration: null },
        people,
        t('someone'),
      )
    : null
  const kind = kindOf(item.kind)
  const name = actor?.name ?? t('someone')
  const place = item.place?.trim() || null
  const { ending } = item
  const sentence =
    ending && place
      ? t(`ending.${ending.person ? 'other' : 'mine'}.${ending.of}`, {
          place,
          person: ending.person,
          until: until(ending.ends_on),
        })
      : kind === 'invited_assignments' || kind === 'invited_mentions'
        ? t(`kinds.${kind}`, { count: item.count ?? 0 })
        : t(`kinds.${kind}`, { context: place ? 'place' : undefined, place })
  const problem = isProblem(item.kind)
  const target = safeNext(item.path)

  const body = (
    <>
      <span className="relative mt-0.5 shrink-0">
        {actor && !problem ? (
          <AuthorAvatar author={actor} size="lg" />
        ) : (
          <span
            aria-hidden
            className={cn(
              'grid size-8 place-items-center rounded-full',
              problem ? 'bg-warning-soft text-warning-text' : 'bg-muted text-fg-muted',
            )}
          >
            <KindIcon kind={item.kind} className="size-4" />
          </span>
        )}
      </span>
      <span className="min-w-0 flex-1">
        <span className="flex items-baseline gap-x-1.5 leading-snug">
          <span className="min-w-0 text-sm text-fg-muted">
            {actor && !problem ? (
              <>
                <b className="font-semibold text-fg">{name}</b>
                {actor.kind !== 'person' ? <AuthorTag author={actor} className="mx-1" /> : ' '}
              </>
            ) : null}
            {sentence}
          </span>
        </span>
        {item.excerpt ? (
          <span className="mt-0.5 line-clamp-2 text-sm break-words text-fg">{item.excerpt}</span>
        ) : null}
        {/* With tasks as the main thing, the mentions are said under it. */}
        {kind === 'invited_assignments' && item.mentions ? (
          <span className="mt-0.5 block text-sm text-fg-muted">
            {t('kinds.invited_mentions', { count: item.mentions })}
          </span>
        ) : null}
        <time
          dateTime={item.created_at}
          title={`${new Date(item.created_at).toLocaleDateString(i18n.language)} ${formatTime(item.created_at, i18n.language)}`}
          className="mt-0.5 block text-xs text-fg-subtle"
        >
          {formatRelative(item.created_at, i18n.language)}
          {workspaceName ? ` · ${workspaceName}` : ''}
        </time>
      </span>
      <span
        aria-hidden={!unread}
        className={cn('mt-2 size-2 shrink-0 rounded-full', unread ? 'bg-secondary' : 'opacity-0')}
      />
      {unread ? <span className="sr-only">{t('unread')}</span> : null}
    </>
  )

  const className = cn(
    'flex w-full items-start gap-3 rounded-md px-3 py-2.5 text-left transition-colors duration-(--duration-fast) ease-out',
    'hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none',
    unread && 'bg-glass-accent/40',
  )

  const row = target ? (
    <Link to={target} onClick={() => onOpen(item)} className={className}>
      {body}
    </Link>
  ) : (
    <div className={className}>{body}</div>
  )
  if (!item.places?.length) return row
  const more = (item.mentions ?? 0) - item.places.length
  return (
    <>
      {row}
      <ul className="mb-1.5 ml-14 space-y-0.5 pr-3 text-sm">
        {item.places.map((found) => {
          const Icon = PLACE_ICONS[found.kind]
          // The icon already says it is a channel.
          const title = found.title?.replace(/^#/, '') || t('places.untitled')
          return (
            <li key={found.path}>
              <Link
                to={safeNext(found.path) ?? ''}
                onClick={() => onOpen(item)}
                className="flex min-h-8 min-w-0 items-center gap-2 rounded-sm px-1.5 text-fg hover:bg-glass-hover focus-visible:shadow-focus focus-visible:outline-none pointer-coarse:min-h-11"
              >
                <Icon aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
                <span className="truncate">
                  {found.kind === 'comment' ? t('places.comment', { title }) : title}
                </span>
              </Link>
            </li>
          )
        })}
        {more > 0 ? (
          <li className="px-1.5 py-1 text-xs text-fg-subtle">
            {t('places.more', { count: more })}
          </li>
        ) : null}
      </ul>
    </>
  )
}

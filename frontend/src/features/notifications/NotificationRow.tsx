import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { AuthorAvatar, AuthorTag, authorOf } from '@/features/conversations/message/author'
import { usePeopleDirectory } from '@/features/conversations/people'
import { formatTime } from '@/features/conversations/time'
import { cn } from '@/lib/cn'
import { safeNext } from '@/lib/paths'
import { formatRelative } from '@/lib/format'
import type { CentreItem } from './api'
import { KindIcon, isProblem, kindOf } from './kinds'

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
  const sentence =
    kind === 'invited_assignments'
      ? t('kinds.invited_assignments', { count: item.count ?? 0 })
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

  return target ? (
    <Link to={target} onClick={() => onOpen(item)} className={className}>
      {body}
    </Link>
  ) : (
    <div className={className}>{body}</div>
  )
}

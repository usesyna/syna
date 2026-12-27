import { useIsBlocked } from '@/features/blocks/api'
import { useQuery } from '@tanstack/react-query'
import { Pin } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { LoadError } from '@/components/LoadError'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { globalKeys } from '../global/api'
import type { Message } from '../api'
import { AuthorAvatar, AuthorName, authorOf } from '../message/author'
import { MessageBody } from '../message/MessageBody'
import type { PeopleDirectory } from '../people'
import { formatMoment } from '../time'

/** What people chose to keep at hand in a conversation, each with the way back to its place. */
export function PinnedMessages({
  anchor,
  people,
  onJump,
}: {
  anchor: string
  people: PeopleDirectory
  onJump: (message: Message) => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const { t: tBlocks } = useTranslation('blocks')
  const isBlocked = useIsBlocked()
  const pins = useQuery({
    queryKey: globalKeys.pins(anchor),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/global-messages/conversations/{conversation_id}/pins', {
          params: { path: { conversation_id: anchor } },
        }),
      ),
  })
  if (pins.isPending)
    return (
      <div className="grid gap-4" aria-hidden>
        <Skeleton className="h-14" />
        <Skeleton className="h-14 w-3/4" />
      </div>
    )
  if (pins.isError) return <LoadError error={pins.error} onRetry={() => void pins.refetch()} />
  if (!pins.data.length)
    return <EmptyState icon={Pin} title={t('pins.none')} description={t('pins.empty')} />
  const unknown = t('people.formerMember')
  return (
    <ul className="-mx-3 grid gap-1" aria-label={t('pins.title')}>
      {pins.data.map((message) => (
        <li key={message.id}>
          <button
            type="button"
            onClick={() => onJump(message)}
            className="grid w-full cursor-pointer grid-cols-[2.25rem_minmax(0,1fr)] gap-x-3 rounded-lg px-3 py-2.5 text-left hover:bg-subtle"
          >
            <AuthorAvatar
              author={authorOf(message, people, unknown, t('author.unnamedBot'))}
              size="lg"
            />
            <span className="min-w-0">
              <span className="flex items-baseline gap-2">
                <AuthorName message={message} className="font-semibold" />
                <time dateTime={message.created_at} className="text-xs text-fg-subtle">
                  {formatMoment(message.created_at, i18n.language, t)}
                </time>
              </span>
              {isBlocked(message.author_id) ? (
                <span className="text-sm text-fg-subtle">{tBlocks('message')}</span>
              ) : message.body ? (
                <MessageBody
                  body={message.body}
                  withheld={message.withheld}
                  me={people.me}
                  className="line-clamp-4"
                />
              ) : null}
            </span>
          </button>
        </li>
      ))}
    </ul>
  )
}

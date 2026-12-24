import { useTranslation } from 'react-i18next'
import { useLevels } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { cn } from '@/lib/cn'
import type { Message } from '../api'
import type { PeopleDirectory } from '../people'
import { formatTime, fullMoment } from '../time'
import { systemSentence } from './systemEvent'
import type { SystemEvent } from './systemEvent'

/**
 * What happened to the conversation, as one quiet line of its history under
 * the text of the messages: no author, no avatar, nothing to act on.
 */
export function SystemLine({
  message,
  event,
  people,
  compact = false,
}: {
  message: Message
  event: SystemEvent
  people: PeopleDirectory
  compact?: boolean
}) {
  const { t, i18n } = useTranslation('conversations')
  const { t: tCommon } = useTranslation()
  const levels = useLevels(
    event.event === 'conversation.level_changed' ? people.workspaceId : undefined,
  ).data
  const sentence = systemSentence(
    event,
    {
      name: people.name,
      level: (rank) => {
        const level = levels?.find((item) => item.rank === rank)
        return level ? levelName(level, tCommon) : undefined
      },
    },
    t,
  )
  return (
    <div
      data-message-id={message.id}
      className={cn(
        'grid grid-cols-[2.25rem_minmax(0,1fr)] gap-x-3 px-4 py-1 sm:px-5',
        compact && 'grid-cols-[1.5rem_minmax(0,1fr)] gap-x-2.5 px-0 sm:px-0',
      )}
    >
      <p className="col-start-2 flex flex-wrap items-baseline gap-x-2 text-sm text-fg-subtle">
        <span className="min-w-0">{sentence}</span>
        <time
          dateTime={message.created_at}
          title={fullMoment(message.created_at, i18n.language)}
          className="shrink-0 text-xs tabular-nums"
        >
          {formatTime(message.created_at, i18n.language)}
        </time>
      </p>
    </div>
  )
}

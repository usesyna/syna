import { Check } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { Tooltip } from '@/components/ui/Tooltip'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { closePoll, voteInPoll } from '../api'
import type { Message } from '../api'
import { changeMessage } from '../events'
import type { PeopleDirectory } from '../people'

/** The options of a poll: a press chooses, how many chose each one is the bar behind it. */
export function Poll({
  message,
  people,
  canVote,
  canClose,
}: {
  message: Message
  people: PeopleDirectory
  canVote: boolean
  canClose: boolean
}) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const queryClient = useQueryClient()
  const poll = message.poll!
  const closed = Boolean(poll.closed_at)
  const show = (next: Message['poll']) =>
    changeMessage(
      queryClient,
      message.conversation_id,
      message.id,
      message.thread_root_id,
      (item) => ({ ...item, poll: next }),
    )
  const failed = (error: unknown) =>
    notify({ tone: 'error', title: t('poll.failed'), description: errorMessage(error) })
  const vote = useMutation({
    mutationFn: (options: number[]) => voteInPoll(message.id, options),
    onSuccess: (saved) => show(saved.poll),
    onError: (error) => {
      show(poll)
      failed(error)
    },
  })
  const close = useMutation({
    mutationFn: () => closePoll(message.id),
    onSuccess: (saved) => show(saved.poll),
    onError: failed,
  })

  const chosen = poll.options.flatMap((option, position) =>
    option.user_ids.includes(people.me) ? [position] : [],
  )
  const voters = new Set(poll.options.flatMap((option) => option.user_ids)).size

  function choose(position: number) {
    const on = chosen.includes(position)
    const next = on
      ? chosen.filter((item) => item !== position)
      : poll.multiple
        ? [...chosen, position]
        : [position]
    show({
      ...poll,
      options: poll.options.map((option, index) => {
        const others = option.user_ids.filter((id) => id !== people.me)
        return { ...option, user_ids: next.includes(index) ? [...others, people.me] : others }
      }),
    })
    vote.mutate(next)
  }

  return (
    <div className="mt-1.5 grid w-110 max-w-full gap-2 rounded-xl border border-border bg-surface p-3">
      <div
        role={poll.multiple ? 'group' : 'radiogroup'}
        aria-label={message.body ?? ''}
        className="grid gap-1.5"
      >
        {poll.options.map((option, position) => {
          const mine = chosen.includes(position)
          const count = option.user_ids.length
          const names = option.user_ids.map((id) =>
            id === people.me ? t('reactions.you') : (people.name(id) ?? t('people.someone')),
          )
          const button = (
            <button
              key={position}
              type="button"
              role={poll.multiple ? 'checkbox' : 'radio'}
              aria-checked={mine}
              aria-label={t('poll.option', { text: option.text, count })}
              disabled={!canVote || closed || vote.isPending}
              onClick={() => choose(position)}
              className={cn(
                'relative flex min-h-9 w-full cursor-pointer items-center gap-2.5 overflow-hidden rounded-md border px-2.5 py-1.5 text-left text-sm',
                'transition-colors duration-(--duration-fast) focus-visible:shadow-focus focus-visible:outline-none disabled:cursor-default',
                mine
                  ? 'border-secondary'
                  : 'border-border enabled:hover:border-border-strong enabled:hover:bg-subtle',
              )}
            >
              <span
                aria-hidden
                className={cn(
                  'absolute inset-y-0 left-0 transition-[width] duration-(--duration-base)',
                  mine ? 'bg-secondary-soft' : 'bg-muted',
                )}
                style={{ width: `${voters ? (count / voters) * 100 : 0}%` }}
              />
              <span
                aria-hidden
                className={cn(
                  'relative grid size-4 shrink-0 place-items-center border',
                  poll.multiple ? 'rounded-xs' : 'rounded-full',
                  mine
                    ? 'border-secondary bg-secondary text-on-secondary'
                    : 'border-border-control bg-surface',
                )}
              >
                {mine ? <Check className="size-3" strokeWidth={3} /> : null}
              </span>
              <span className="relative min-w-0 flex-1 break-words">{option.text}</span>
              <span className="relative text-xs font-semibold text-fg-muted tabular-nums">
                {count}
              </span>
            </button>
          )
          return count ? (
            <Tooltip key={position} content={names.join(', ')}>
              {button}
            </Tooltip>
          ) : (
            button
          )
        })}
      </div>
      <div className="flex min-h-6 items-center gap-2 text-xs text-fg-subtle">
        <span className="mr-auto">
          {[
            t('poll.voters', { count: voters }),
            closed ? t('poll.closed') : poll.multiple ? t('poll.several') : null,
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
        {canClose && !closed ? (
          <Button
            size="xs"
            variant="ghost"
            loading={close.isPending}
            onClick={() => close.mutate()}
          >
            {t('poll.close')}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

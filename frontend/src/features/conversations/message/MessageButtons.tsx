import { Check } from 'lucide-react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { useToast } from '@/lib/toast'
import { pressButton } from '../api'
import type { Message } from '../api'
import { changeMessage } from '../events'
import type { PeopleDirectory } from '../people'

const VARIANTS = { default: 'secondary', primary: 'primary', danger: 'destructive' } as const

/** The buttons of a bot's message; once someone pressed one, what they chose. */
export function MessageButtons({
  message,
  people,
  canPress,
}: {
  message: Message
  people: PeopleDirectory
  canPress: boolean
}) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const queryClient = useQueryClient()
  const { items, chosen } = message.buttons!
  const press = useMutation({
    mutationFn: (id: string) => pressButton(message.id, id),
    onSuccess: (saved) =>
      changeMessage(
        queryClient,
        message.conversation_id,
        message.id,
        message.thread_root_id,
        (item) => ({ ...item, buttons: saved.buttons }),
      ),
    onError: (error) =>
      notify({ tone: 'error', title: t('buttons.failed'), description: errorMessage(error) }),
  })

  if (chosen) {
    const name =
      chosen.user_id === people.me
        ? t('reactions.you')
        : (people.name(chosen.user_id) ?? t('people.someone'))
    return (
      <p className="mt-1.5 flex w-fit max-w-full items-center gap-1.5 rounded-md border border-border bg-surface px-2.5 py-1.5 text-sm">
        <Check aria-hidden className="size-3.5 shrink-0 text-secondary-text" strokeWidth={3} />
        <b className="min-w-0 truncate font-semibold">
          {items.find((item) => item.id === chosen.id)?.label}
        </b>
        <span className="shrink-0 text-fg-subtle">{name}</span>
      </p>
    )
  }
  return (
    <div role="group" aria-label={t('buttons.label')} className="mt-1.5 flex flex-wrap gap-2">
      {items.map((item) => (
        <Button
          key={item.id}
          size="sm"
          variant={VARIANTS[item.style ?? 'default']}
          disabled={!canPress || press.isPending}
          loading={press.isPending && press.variables === item.id}
          onClick={() => press.mutate(item.id)}
        >
          {item.label}
        </Button>
      ))}
    </div>
  )
}

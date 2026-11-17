import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { PeopleDirectory } from '../people'

/** "Ada is typing", in a line that keeps its height so nothing moves when it changes. */
export function TypingLine({
  userIds,
  people,
  className,
}: {
  userIds: string[]
  people: PeopleDirectory
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const names = userIds.map((id) => people.name(id) ?? t('people.someone'))
  const text =
    names.length === 0
      ? ''
      : names.length === 1
        ? t('typing.one', { name: names[0] })
        : names.length === 2
          ? t('typing.two', { first: names[0], second: names[1] })
          : t('typing.many')
  return (
    <p
      aria-hidden={!text}
      className={cn('h-5 shrink-0 truncate text-xs leading-5 text-fg-subtle', className)}
    >
      {text}
    </p>
  )
}

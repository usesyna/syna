import { Forward } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { Message } from '../api'
import { fullMoment } from '../time'
import { MessageBody } from './MessageBody'

/** What a forwarded message quotes, as it was when it was forwarded. */
export function ForwardedQuote({
  quote,
  me,
}: {
  quote: NonNullable<Message['forwarded']>
  me: string
}) {
  const { t, i18n } = useTranslation('conversations')
  return (
    <blockquote className="mt-1 max-w-[68ch] border-l-2 border-border-strong pl-3">
      <p className="flex flex-wrap items-center gap-x-1.5 text-xs text-fg-subtle">
        <Forward aria-hidden className="size-3 shrink-0" />
        <span>{t('forward.from', { name: quote.author_name || t('people.formerMember') })}</span>
        <time dateTime={quote.created_at}>{fullMoment(quote.created_at, i18n.language)}</time>
      </p>
      {quote.body === null ? (
        <p className="text-sm text-fg-subtle italic">{t('message.deleted')}</p>
      ) : quote.body ? (
        <MessageBody body={quote.body} me={me} className="min-w-0" />
      ) : null}
      {quote.files ? (
        <p className="text-xs text-fg-subtle">{t('forward.files', { count: quote.files })}</p>
      ) : null}
    </blockquote>
  )
}

import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import type { BriefingSummary as Summary } from './api'
import { useSummaryLanguage, useWriteBriefingSummary } from './api'
import { eventKey } from './feed'
import type { HomeItem } from './feed'

/** Why the briefing shows lists only, said in its footer; undefined when it does not. */
export function summaryNote(summary: Summary | undefined) {
  if (summary?.state === 'no_model') return 'briefing.summary.noModel' as const
  if (summary?.state === 'limited') return 'briefing.summary.limited' as const
  return undefined
}

/**
 * The summary of the briefing, closed until the person opens it: a model writes it the
 * first time it is opened in a day. A sentence is shown only while every item it cites
 * is still in the briefing, and each one links to its source.
 */
export function BriefingSummary({
  userId,
  today,
  summary,
  listed,
}: {
  userId: string
  today: string
  summary: Summary | undefined
  listed: ReadonlyMap<string, HomeItem>
}) {
  const { t } = useTranslation('home')
  const write = useWriteBriefingSummary()
  const language = useSummaryLanguage()
  const request = { userId, day: today, language }
  if (summary?.state !== 'available' && summary?.state !== 'ready') return null
  const numbers = new Map<string, number>()
  const sentences = summary.sentences.flatMap((sentence) => {
    const items = sentence.cites.map((cite) => listed.get(cite.kind + ':' + cite.id))
    if (!items.length || items.some((item) => !item)) return []
    const cited = (items as HomeItem[]).map((item) => {
      const key = eventKey(item)
      if (!numbers.has(key)) numbers.set(key, numbers.size + 1)
      return { item, number: numbers.get(key)! }
    })
    return [{ text: sentence.text, cited }]
  })
  const failed = write.isError || write.data?.state === 'failed'
  let body
  if (write.isPending || (summary.state === 'available' && !failed)) {
    body = (
      <p role="status" className="mt-2 text-sm">
        {t('briefing.summary.writing')}
      </p>
    )
  } else if (failed) {
    body = (
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <p role="status" className="min-w-0 flex-1 text-sm">
          {t('briefing.summary.failed')}
        </p>
        <Button size="sm" variant="ghost" onClick={() => write.mutate(request)}>
          {t('briefing.retry')}
        </Button>
      </div>
    )
  } else if (sentences.length) {
    body = (
      <p className="mt-2 text-sm">
        {sentences.map(({ text, cited }, index) => (
          <span key={index}>
            {index > 0 && ' '}
            {text}
            {cited.map(({ item, number }) => (
              <Link
                key={number}
                data-navigation-intent
                to={item.href}
                aria-label={t('briefing.summary.cite', {
                  number,
                  title: item.title || t('recent.untitled'),
                })}
                className="mx-1 inline-grid min-w-5 place-items-center rounded-xs bg-secondary-soft px-1 align-baseline text-xs leading-normal font-semibold text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
              >
                {number}
              </Link>
            ))}
          </span>
        ))}
      </p>
    )
  } else {
    body = <p className="mt-2 text-sm">{t('briefing.summary.nothing')}</p>
  }
  return (
    <details
      className="mb-2.5 rounded-sm bg-subtle p-3 text-fg-muted"
      onToggle={(event) => {
        if (event.currentTarget.open && summary.state === 'available' && !write.isPending)
          write.mutate(request)
      }}
    >
      <summary className="w-fit cursor-pointer rounded-xs text-sm font-semibold focus-visible:shadow-focus focus-visible:outline-none">
        {t('briefing.summary.title')}
      </summary>
      {body}
    </details>
  )
}

import { useQuery } from '@tanstack/react-query'
import { Sparkles, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Mark } from '@/components/ui/Mark'
import { Button, IconButton } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import type { RowContext } from '../message/MessageRow'

/** Fewer new messages than this are quicker to read than to have summed up. */
export const WORTH_SUMMING_UP = 5

/**
 * Where the new messages start: Syna tells the person, and nobody else, what they missed.
 * Each sentence leads to the message it comes from.
 */
export function CatchUp({
  anchor,
  since,
  linkTo,
}: {
  anchor: string
  /** The first new message. */
  since: string
  linkTo: RowContext['linkTo']
}) {
  const { t, i18n } = useTranslation('conversations')
  const [asked, setAsked] = useState(false)
  const [closed, setClosed] = useState(false)
  const language = i18n.resolvedLanguage === 'it' ? 'it' : 'en'
  const found = useQuery({
    // Kept while the person moves around: the row leaves the page as they scroll away.
    queryKey: ['catch-up', anchor, since, language],
    enabled: asked,
    staleTime: Infinity,
    gcTime: 30 * 60_000,
    retry: false,
    queryFn: () =>
      unwrap(
        api.POST('/api/v1/global-messages/conversations/{conversation_id}/catch-up', {
          params: { path: { conversation_id: anchor } },
          body: { since, language },
        }),
      ),
  })
  if (closed || (!asked && !found.data)) {
    return (
      <Button
        size="xs"
        variant="ghost"
        className="text-secondary-text"
        onClick={() => {
          setClosed(false)
          setAsked(true)
        }}
      >
        <Sparkles aria-hidden />
        {t('catchUp.ask')}
      </Button>
    )
  }
  const problem = found.isError
    ? errorMessage(found.error)
    : found.data && found.data.state !== 'ready'
      ? t(`catchUp.state.${found.data.state}`)
      : null
  return (
    <section
      aria-label={t('catchUp.title')}
      aria-busy={found.isFetching}
      className="my-1 w-full max-w-[80ch] rounded-lg border border-border bg-secondary-soft/40 px-4 py-3"
    >
      <header className="flex items-center gap-2">
        <span className="grid size-6 place-items-center rounded-sm bg-mark-tile text-on-mark-tile">
          <Mark size={14} />
        </span>
        <h3 className="text-sm font-semibold text-fg">{t('catchUp.title')}</h3>
        <span className="text-xs text-fg-subtle">{t('commands.onlyYou')}</span>
        <IconButton
          size="xs"
          className="ml-auto"
          label={t('commands.dismiss')}
          icon={<X aria-hidden />}
          onClick={() => setClosed(true)}
        />
      </header>
      {found.isFetching ? (
        <div className="mt-3 grid gap-2.5 pb-1">
          <span className="sr-only">{t('catchUp.reading')}</span>
          <Skeleton className="w-5/6" />
          <Skeleton className="w-2/3" />
          <Skeleton className="w-3/4" />
        </div>
      ) : problem ? (
        <p role="status" className="mt-2 flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          {problem}
          {found.isError || found.data?.state === 'failed' ? (
            <Button size="xs" onClick={() => void found.refetch()}>
              {t('catchUp.again')}
            </Button>
          ) : null}
        </p>
      ) : (
        <ul className="mt-2 grid gap-0.5">
          {found.data?.points.map((point, index) => (
            <li key={index}>
              <Link
                to={linkTo({ ...point.cites[0]!, id: point.cites[0]!.message_id })}
                className="-mx-2 grid grid-cols-[0.5rem_minmax(0,1fr)] gap-x-2.5 rounded-sm px-2 py-1 text-[0.9375rem] leading-normal text-fg hover:bg-subtle"
              >
                <span
                  aria-hidden
                  className={cn(
                    'mt-[0.55em] size-1.5 rounded-full',
                    point.for_you ? 'bg-accent' : 'bg-secondary-text/50',
                  )}
                />
                <span>
                  {point.for_you ? (
                    <>
                      <b className="font-semibold text-accent-text">{t('catchUp.forYou')}</b>{' '}
                    </>
                  ) : null}
                  {point.text}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

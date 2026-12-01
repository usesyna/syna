import { ArrowUpRight, CalendarDays, MapPin, Video } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { LoadError } from '@/components/LoadError'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { itemLabel } from './describe'
import { ItemIcon } from './marks'
import { meetingTime, useMeetingPrep } from './prep'
import type { MeetingPrep as Prep, PrepSource } from './prep'

const RESPONSES = ['accepted', 'tentative', 'declined', 'needsAction'] as const

/**
 * The prep page of a meeting, above its text: who comes and what the memory knows about
 * them and the topic. It is gathered for the reader, so every entry is something they can
 * open, and each one links to where it comes from.
 */
export function MeetingPrep({
  itemId,
  hrefFor,
}: {
  itemId: string
  hrefFor: (itemId: string) => string
}) {
  const { t } = useTranslation('memories')
  const prep = useMeetingPrep(itemId, true)
  return (
    <section aria-labelledby="meeting-prep" className="grid gap-4">
      <h3 id="meeting-prep" className="text-xs font-semibold text-fg-subtle">
        {t('prep.title')}
      </h3>
      {prep.isPending ? (
        <div className="grid gap-2">
          <Skeleton className="h-4 w-64 rounded-sm" />
          <Skeleton className="h-12 rounded-md" />
        </div>
      ) : prep.isError ? (
        <LoadError error={prep.error} onRetry={() => void prep.refetch()} />
      ) : (
        <PrepBody prep={prep.data} hrefFor={hrefFor} />
      )}
    </section>
  )
}

function PrepBody({ prep, hrefFor }: { prep: Prep; hrefFor: (itemId: string) => string }) {
  const { t, i18n } = useTranslation('memories')
  const when = meetingTime(prep, i18n.language)
  const known =
    prep.facts.length +
    prep.related.length +
    prep.previous_meetings.length +
    prep.open_actions.length +
    prep.attendees.reduce((count, person) => count + person.facts.length, 0)
  return (
    <>
      <ul className="grid gap-1 text-sm text-fg-muted">
        {when ? (
          <li className="flex items-center gap-2">
            <CalendarDays aria-hidden className={cn(iconSm, 'shrink-0')} />
            {when}
          </li>
        ) : null}
        {prep.location ? (
          <li className="flex items-center gap-2">
            <MapPin aria-hidden className={cn(iconSm, 'shrink-0')} />
            <span className="min-w-0 break-words">{prep.location}</span>
          </li>
        ) : null}
        {prep.conference ? (
          <li className="flex items-center gap-2">
            <Video aria-hidden className={cn(iconSm, 'shrink-0')} />
            <a
              href={prep.conference}
              target="_blank"
              rel="noopener noreferrer"
              className="font-medium text-secondary-text hover:underline"
            >
              {t('prep.join')}
            </a>
          </li>
        ) : null}
      </ul>

      {prep.attendees.length ? (
        <Part title={t('prep.people')}>
          <ul className="grid gap-3">
            {prep.attendees.map((person, index) => (
              <li key={person.email ?? `${person.name}-${index}`} className="grid gap-1">
                <p className="flex flex-wrap items-baseline gap-x-2">
                  <span className="font-medium text-fg">{person.name ?? person.email}</span>
                  {person.name && person.email ? (
                    <span className="text-xs break-all text-fg-subtle">{person.email}</span>
                  ) : null}
                  <span className="text-xs text-fg-subtle">
                    {[
                      person.organizer ? t('prep.organizer') : null,
                      RESPONSES.includes(person.response as (typeof RESPONSES)[number])
                        ? t(`prep.response.${person.response as (typeof RESPONSES)[number]}`)
                        : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                </p>
                {person.facts.length ? (
                  <SourceList sources={person.facts} hrefFor={hrefFor} />
                ) : (
                  <p className="text-xs text-fg-subtle">{t('prep.nothingKnown')}</p>
                )}
              </li>
            ))}
          </ul>
        </Part>
      ) : null}

      {prep.open_actions.length ? (
        <Part title={t('prep.openActions')}>
          <ul className="grid gap-1.5">
            {prep.open_actions.map((action, index) => (
              <li key={`${action.meeting.item_id}-${index}`} className="leading-snug">
                <span className="text-fg">{action.text}</span>
                {action.owner_name ? (
                  <span className="text-fg-muted"> · {action.owner_name}</span>
                ) : null}{' '}
                <Link
                  to={hrefFor(action.meeting.item_id)}
                  className="text-xs whitespace-nowrap text-fg-subtle hover:text-fg hover:underline"
                >
                  {t('prep.from', { meeting: itemLabel(action.meeting) || t('list.untitled') })}
                </Link>
              </li>
            ))}
          </ul>
        </Part>
      ) : null}

      {prep.previous_meetings.length ? (
        <Part title={t('prep.previous')}>
          <SourceList sources={prep.previous_meetings} hrefFor={hrefFor} />
        </Part>
      ) : null}

      {prep.facts.length || prep.related.length ? (
        <Part title={t('prep.related')}>
          <SourceList sources={[...prep.facts, ...prep.related]} hrefFor={hrefFor} />
        </Part>
      ) : null}

      <p className="text-xs text-fg-subtle">{known ? t('prep.scope') : t('prep.empty')}</p>
    </>
  )
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <h4 className="mb-1.5 text-sm font-semibold text-fg">{title}</h4>
      <div className="text-sm text-fg">{children}</div>
    </div>
  )
}

/** Where each entry comes from, as a link the reader can open. */
function SourceList({
  sources,
  hrefFor,
}: {
  sources: PrepSource[]
  hrefFor: (itemId: string) => string
}) {
  const { t } = useTranslation('memories')
  return (
    <ul className="grid gap-1.5">
      {sources.map((source) => (
        <li key={source.item_id}>
          <Link
            to={hrefFor(source.item_id)}
            className="group block rounded-md border border-glass-divider bg-glass-control px-3 py-2 transition-colors duration-(--duration-fast) ease-out hover:border-border-strong hover:bg-glass-selected"
          >
            <span className="flex items-center gap-2">
              <ItemIcon item={source} className={cn(iconSm, 'shrink-0')} />
              <span className="min-w-0 flex-1 truncate font-medium">
                {itemLabel({ title: source.title, excerpt: source.snippet }) || t('list.untitled')}
              </span>
              <ArrowUpRight
                aria-hidden
                className={cn(iconSm, 'shrink-0 text-fg-subtle opacity-0 group-hover:opacity-100')}
              />
            </span>
            {source.title && source.snippet ? (
              <span className="mt-0.5 line-clamp-2 text-xs text-fg-muted">{source.snippet}</span>
            ) : null}
          </Link>
        </li>
      ))}
    </ul>
  )
}

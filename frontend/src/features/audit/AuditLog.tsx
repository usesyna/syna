import {
  keepPreviousData,
  useInfiniteQuery,
  useQueries,
  useQueryClient,
} from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { conversationKeys, fetchConversation } from '@/features/conversations/api'
import { AgentWrite } from './AgentWrite'
import { GroupedWrites } from './GroupedWrites'
import { isStaleCursor } from './cursor'
import {
  INSTANCE_FAMILIES,
  WORKSPACE_FAMILIES,
  actionKey,
  actorName,
  auditWriter,
  auditWriteSummary,
  describeEvent,
} from './describe'
import type {
  ActionFamily,
  AuditEvent,
  DescribeContext,
  FilterAction,
  LogContext,
} from './describe'
import { dayOf, readEvents } from './events'
import type { AuditScope } from './events'

export type { AuditScope } from './events'

type When = 'month' | 'today' | 'yesterday' | 'dates'

interface Filters {
  /** A family, or one exact action (from the address); empty for everything. */
  what: string
  actor: string
  when: When
  /** yyyy-mm-dd, inclusive, for chosen dates; empty for no bound. */
  from: string
  to: string
}

/** On a phone a control is as tall as a finger needs. */
const TOUCH = 'max-[760px]:h-11'
const TOUCH_SELECT = 'max-[760px]:[&>select]:h-11'

const NO_FILTERS: Filters = { what: '', actor: '', when: 'month', from: '', to: '' }

function daysOf({ when, from, to }: Filters, today: string): { from: string; to: string } {
  const noon = `${today}T12:00:00`
  switch (when) {
    case 'month':
      return { from: dayOf(noon, -29), to: '' }
    case 'today':
      return { from: today, to: today }
    case 'yesterday':
      return { from: dayOf(noon, -1), to: dayOf(noon, -1) }
    case 'dates':
      return { from, to }
  }
}

/** The first filter as the address asks for it: its family when it has only that action. */
function asked(
  action: string | null,
  actions: readonly FilterAction[],
  families: ActionFamily[],
): string {
  const found = actions.find((item) => item === action)
  if (!found) return ''
  const family = families.find((item) => item.actions.length === 1 && item.actions[0] === found)
  return family?.id ?? found
}

interface AuditLogProps {
  scope: AuditScope
  /** The actions `?action=` in the address can ask for. */
  actions: readonly FilterAction[]
  /** Who can be picked in the person filter. */
  people: { id: string; name: string }[]
  context: LogContext
}

/** An audit log as sentences, newest first and by day, with filters. */
export function AuditLog({ scope, actions, people, context }: AuditLogProps) {
  const { t } = useTranslation('audit')
  const queryClient = useQueryClient()
  const [params] = useSearchParams()
  const families = scope.kind === 'workspace' ? WORKSPACE_FAMILIES : INSTANCE_FAMILIES
  const [filters, setFilters] = useState<Filters>(() => ({
    ...NO_FILTERS,
    what: asked(params.get('action'), actions, families),
  }))
  const [today] = useState(() => dayOf(Date.now()))
  const family = families.find((item) => item.id === filters.what)
  const exact = actions.find((item) => item === filters.what)
  const { from, to } = daysOf(filters, today)
  const rangeInvalid = Boolean(from && to && from > to)
  const wanted = {
    actions: family?.actions ?? (exact ? [exact] : []),
    actor: filters.actor,
    from,
    to,
  }

  const queryKey = ['audit', scope, wanted]
  const events = useInfiniteQuery({
    queryKey,
    queryFn: ({ pageParam }) => readEvents(scope, wanted, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => page.next_cursor ?? null,
    enabled: !rangeInvalid,
    placeholderData: keepPreviousData,
  })
  const stale = isStaleCursor(events.error)
  const key = JSON.stringify(queryKey)
  useEffect(() => {
    if (stale) void queryClient.resetQueries({ queryKey: JSON.parse(key) as unknown[] })
  }, [stale, key, queryClient])

  const items = events.data?.pages.flatMap((page) => page.items) ?? []

  // The log carries no conversation names: each one is asked for, and a conversation the
  // reader cannot open any more (404) gets a placeholder.
  const conversationIds = [
    ...new Set(
      items
        .filter(
          (item) =>
            item.action !== 'mcp.write' && item.target_type === 'conversation' && item.target_id,
        )
        .map((item) => item.target_id as string),
    ),
  ]
  const conversations = useQueries({
    queries: conversationIds.map((id) => ({
      queryKey: conversationKeys.one(id),
      queryFn: () => fetchConversation(id),
      staleTime: 60_000,
      retry: false,
    })),
  })
  const names = new Map(conversationIds.map((id, index) => [id, conversations[index]] as const))
  const described: DescribeContext = {
    ...context,
    conversationName: (id) => {
      const found = names.get(id)
      if (!found || found.isPending) return t('conversation.loading')
      return found.data?.name ? `#${found.data.name}` : t('conversation.unavailable')
    },
  }

  const update = (patch: Partial<Filters>) => setFilters((current) => ({ ...current, ...patch }))
  const filtered = filters.what !== '' || filters.actor !== '' || filters.when !== 'month'
  // Dates left open on both sides are the whole log.
  const everything = !wanted.actions.length && !wanted.actor && !from && !to

  return (
    <div>
      <fieldset className="grid gap-3 sm:grid-cols-3">
        <legend className="sr-only">{t('log.filters')}</legend>
        <FormField label={t('log.action')}>
          <Select
            className={TOUCH_SELECT}
            value={filters.what}
            onChange={(event) => update({ what: event.target.value })}
          >
            <option value="">{t('log.anyAction')}</option>
            {families.map((item) => (
              <option key={item.id} value={item.id}>
                {t(`log.families.${item.id}`)}
              </option>
            ))}
            <optgroup label={t('log.single')}>
              {actions.map((action) => (
                <option key={action} value={action}>
                  {t(`actions.${actionKey(action)}` as 'actions.job_retry')}
                </option>
              ))}
            </optgroup>
          </Select>
        </FormField>
        <FormField label={t('log.person')}>
          <Select
            className={TOUCH_SELECT}
            value={filters.actor}
            onChange={(event) => update({ actor: event.target.value })}
          >
            <option value="">{t('log.anyone')}</option>
            {people.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('log.when')}>
          <Select
            className={TOUCH_SELECT}
            value={filters.when}
            onChange={(event) => update({ when: event.target.value as When })}
          >
            {(['month', 'today', 'yesterday', 'dates'] as const).map((when) => (
              <option key={when} value={when}>
                {t(`log.${when}`)}
              </option>
            ))}
          </Select>
        </FormField>
        {filters.when === 'dates' ? (
          <div className="grid grid-cols-2 gap-3 sm:col-span-3 sm:max-w-100">
            <FormField
              label={t('log.from')}
              error={rangeInvalid ? t('log.rangeInvalid') : undefined}
            >
              <Input
                type="date"
                className={TOUCH}
                value={filters.from}
                max={filters.to || undefined}
                onChange={(event) => update({ from: event.target.value })}
              />
            </FormField>
            <FormField label={t('log.to')}>
              <Input
                type="date"
                className={TOUCH}
                value={filters.to}
                min={filters.from || undefined}
                onChange={(event) => update({ to: event.target.value })}
              />
            </FormField>
          </div>
        ) : null}
      </fieldset>
      {filtered ? (
        <Button
          size="sm"
          variant="ghost"
          className="mt-2 -ml-2.5 max-[760px]:h-11"
          onClick={() => setFilters(NO_FILTERS)}
        >
          {t('log.clear')}
        </Button>
      ) : null}

      <div className="mt-5" aria-busy={events.isFetching || undefined}>
        {rangeInvalid ? null : events.isPending || stale ? (
          <ListLoading rows={4} />
        ) : events.isError && !items.length ? (
          <LoadError error={events.error} onRetry={events.refetch} className="p-0 sm:p-0" />
        ) : items.length === 0 ? (
          <p role="status" className="text-fg-muted">
            {everything ? t('log.emptyEver') : filtered ? t('log.noMatch') : t('log.emptyMonth')}
          </p>
        ) : (
          <Days
            items={items}
            context={described}
            heading={scope.kind === 'workspace' ? 'h2' : 'h3'}
          />
        )}
        {items.length && events.isFetchNextPageError && !stale ? (
          <LoadError
            error={events.error}
            onRetry={() => void events.fetchNextPage()}
            className="mt-4 p-0 sm:p-0"
          />
        ) : events.hasNextPage && !events.isPlaceholderData && !rangeInvalid ? (
          <Button
            className="mt-4 max-[760px]:h-11"
            loading={events.isFetchingNextPage}
            onClick={() => void events.fetchNextPage()}
          >
            {t('log.more')}
          </Button>
        ) : null}
      </div>
    </div>
  )
}

function Days({
  items,
  context,
  heading: Heading,
}: {
  items: AuditEvent[]
  context: DescribeContext
  heading: 'h2' | 'h3'
}) {
  const { t, i18n } = useTranslation('audit')
  const days: { day: string; items: AuditEvent[] }[] = []
  for (const item of items) {
    const day = dayOf(item.occurred_at)
    const last = days[days.length - 1]
    if (last?.day === day) last.items.push(item)
    else days.push({ day, items: [item] })
  }
  const [[today, yesterday]] = useState(() => [dayOf(Date.now()), dayOf(Date.now(), -1)] as const)
  const nameOf = (day: string) => {
    if (day === today) return t('log.today')
    if (day === yesterday) return t('log.yesterday')
    return new Intl.DateTimeFormat(i18n.language, {
      weekday: 'long',
      day: 'numeric',
      month: 'long',
      year: day.slice(0, 4) === today.slice(0, 4) ? undefined : 'numeric',
    }).format(new Date(`${day}T12:00:00`))
  }
  return days.map(({ day, items: ofDay }) => (
    <section key={day} aria-labelledby={`day-${day}`} className="mt-6 first:mt-0">
      <Heading
        id={`day-${day}`}
        className="border-b border-border pb-1.5 text-sm font-semibold text-fg-muted first-letter:uppercase"
      >
        {nameOf(day)}
      </Heading>
      <ol className="*:border-b *:border-border *:last:border-b-0">
        <GroupedWrites items={ofDay} writerOf={auditWriter} summary={auditWriteSummary}>
          {(item) => <EventRow key={item.id} item={item} context={context} />}
        </GroupedWrites>
      </ol>
    </section>
  ))
}

function EventRow({ item, context }: { item: AuditEvent; context: DescribeContext }) {
  const { t, i18n } = useTranslation('audit')
  const { t: tCommon } = useTranslation()
  const time = new Intl.DateTimeFormat(i18n.language, { timeStyle: 'short' })
  return (
    <li className="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-x-3 py-2.5">
      <time dateTime={item.occurred_at} className="pt-px text-sm text-fg-muted tabular-nums">
        {time.format(new Date(item.occurred_at))}
      </time>
      <span className="flex flex-wrap items-center gap-x-2 gap-y-1 wrap-anywhere text-fg">
        {item.action === 'mcp.write' ? (
          <AgentWrite event={item} />
        ) : (
          <span>
            {withActor(
              describeEvent(item, t, tCommon, context),
              item.actor ? actorName(item, t) : '',
            )}
          </span>
        )}
        {item.outcome === 'failure' ? <Badge tone="danger">{t('log.failed')}</Badge> : null}
        {item.actor?.token_id ? <Badge>{t('log.token')}</Badge> : null}
      </span>
    </li>
  )
}

/** The sentence with who did it standing out. */
function withActor(sentence: string, actor: string): ReactNode {
  if (!actor || !sentence.startsWith(actor)) return sentence
  return (
    <>
      <span className="font-semibold">{actor}</span>
      {sentence.slice(actor.length)}
    </>
  )
}

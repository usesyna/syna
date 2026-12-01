import { keepPreviousData, useQueries, useQuery } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight, History, SearchX } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { conversationKeys, fetchConversation } from '@/features/conversations/api'
import { formatDateTime } from '@/lib/format'
import { AgentWrite } from './AgentWrite'
import { GroupedWrites } from './GroupedWrites'
import { isStaleCursor } from './cursor'
import { actionKey, auditWriter, auditWriteSummary, describeEvent } from './describe'
import type { AuditEvent, DescribeContext, FilterAction, LogContext } from './describe'

const PAGE_SIZE = 25

export type AuditScope = { kind: 'workspace'; workspaceId: string } | { kind: 'instance' }

interface Filters {
  action: string
  actor: string
  /** yyyy-mm-dd, inclusive; empty for no bound. */
  from: string
  to: string
}

const NO_FILTERS: Filters = { action: '', actor: '', from: '', to: '' }

/** Midnight of a yyyy-mm-dd date in the browser's time zone, as an ISO instant. */
export function startOfDay(date: string, addDays = 0): string {
  const [year, month, day] = date.split('-').map(Number) as [number, number, number]
  return new Date(year, month - 1, day + addDays).toISOString()
}

function fetchPage(scope: AuditScope, filters: Filters, cursor: string | null) {
  const query = {
    action: filters.action || undefined,
    actor: filters.actor || undefined,
    since: filters.from ? startOfDay(filters.from) : undefined,
    // The end date is included: the range stops at the next midnight.
    until: filters.to ? startOfDay(filters.to, 1) : undefined,
    cursor: cursor ?? undefined,
    limit: PAGE_SIZE,
  }
  return scope.kind === 'workspace'
    ? unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/audit', {
          params: { path: { workspace_id: scope.workspaceId }, query },
        }),
      )
    : unwrap(api.GET('/api/v1/instance/audit', { params: { query } }))
}

interface AuditLogProps {
  scope: AuditScope
  actions: readonly FilterAction[]
  /** Who can be picked in the person filter. */
  people: { id: string; name: string }[]
  context: LogContext
}

/** An audit log as sentences, newest first, with filters and pages. */
export function AuditLog({ scope, actions, people, context }: AuditLogProps) {
  const { t } = useTranslation('audit')
  const [params] = useSearchParams()
  const [filters, setFilters] = useState<Filters>(() => {
    const action = actions.find((item) => item === params.get('action'))
    return action ? { ...NO_FILTERS, action } : NO_FILTERS
  })
  // The cursor of each page shown so far: the first page has none.
  const [cursors, setCursors] = useState<(string | null)[]>([null])
  const page = cursors.length - 1
  const cursor = cursors[page] ?? null
  const rangeInvalid = Boolean(filters.from && filters.to && filters.from > filters.to)

  const events = useQuery({
    queryKey: ['audit', scope, filters, cursor],
    queryFn: () => fetchPage(scope, filters, cursor),
    enabled: !rangeInvalid,
    placeholderData: keepPreviousData,
  })
  const stale = isStaleCursor(events.error)
  // Adjusted while rendering, the way React suggests for state that follows another.
  if (stale && cursors.length > 1) setCursors([null])

  // The log carries no conversation names: each one is asked for, and a conversation the
  // reader cannot open any more (404) gets a placeholder.
  const conversationIds = [
    ...new Set(
      (events.data?.items ?? [])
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

  function update(patch: Partial<Filters>) {
    setFilters((current) => ({ ...current, ...patch }))
    setCursors([null])
  }

  const filtered =
    filters.action !== '' || filters.actor !== '' || filters.from !== '' || filters.to !== ''

  return (
    <div>
      <fieldset className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <legend className="sr-only">{t('log.filters')}</legend>
        <FormField label={t('log.action')}>
          <Select
            value={filters.action}
            onChange={(event) => update({ action: event.target.value })}
          >
            <option value="">{t('log.anyAction')}</option>
            {actions.map((action) => (
              <option key={action} value={action}>
                {t(`actions.${actionKey(action)}` as 'actions.job_retry')}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('log.person')}>
          <Select value={filters.actor} onChange={(event) => update({ actor: event.target.value })}>
            <option value="">{t('log.anyone')}</option>
            {people.map((person) => (
              <option key={person.id} value={person.id}>
                {person.name}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('log.from')} error={rangeInvalid ? t('log.rangeInvalid') : undefined}>
          <Input
            type="date"
            value={filters.from}
            max={filters.to || undefined}
            onChange={(event) => update({ from: event.target.value })}
          />
        </FormField>
        <FormField label={t('log.to')}>
          <Input
            type="date"
            value={filters.to}
            min={filters.from || undefined}
            onChange={(event) => update({ to: event.target.value })}
          />
        </FormField>
      </fieldset>
      {filtered ? (
        <Button
          size="sm"
          variant="ghost"
          className="mt-2 -ml-2.5"
          onClick={() => update(NO_FILTERS)}
        >
          {t('log.clear')}
        </Button>
      ) : null}

      <div className="mt-6" aria-busy={events.isFetching || undefined}>
        {rangeInvalid ? null : events.isPending || stale ? (
          <ListLoading rows={4} />
        ) : events.isError ? (
          <LoadError error={events.error} onRetry={events.refetch} className="p-0 sm:p-0" />
        ) : events.data.items.length === 0 ? (
          <EmptyState
            icon={filtered ? SearchX : History}
            titleAs="h2"
            title={filtered ? t('log.noMatchTitle') : t('log.emptyTitle')}
            description={
              filtered
                ? t('log.noMatchBody')
                : scope.kind === 'workspace'
                  ? t('log.workspaceEmptyBody')
                  : t('log.emptyBody')
            }
            className="max-w-none rounded-lg border border-dashed border-border-strong p-6"
          />
        ) : (
          <EventList items={events.data.items} context={described} />
        )}
      </div>

      {page > 0 || events.data?.next_cursor ? (
        <nav aria-label={t('log.pagination')} className="mt-4 flex items-center gap-2">
          <Button
            size="sm"
            disabled={page === 0}
            onClick={() => setCursors((current) => current.slice(0, -1))}
          >
            <ChevronLeft aria-hidden />
            {t('log.newer')}
          </Button>
          <span className="px-2 text-sm text-fg-subtle tabular-nums">
            {t('log.page', { page: page + 1 })}
          </span>
          <Button
            size="sm"
            disabled={!events.data?.next_cursor || events.isPlaceholderData}
            onClick={() => {
              const next = events.data?.next_cursor
              if (next) setCursors((current) => [...current, next])
            }}
          >
            {t('log.older')}
            <ChevronRight aria-hidden />
          </Button>
        </nav>
      ) : null}
    </div>
  )
}

function EventList({ items, context }: { items: AuditEvent[]; context: DescribeContext }) {
  const { t, i18n } = useTranslation('audit')
  const { t: tCommon } = useTranslation()
  return (
    <ol className="border-y border-border">
      <GroupedWrites items={items} writerOf={auditWriter} summary={auditWriteSummary}>
        {(item) => (
          <li
            key={item.id}
            className="grid gap-x-6 gap-y-0.5 border-b border-border py-2.5 text-sm last:border-b-0 sm:grid-cols-[11rem_1fr]"
          >
            <time
              dateTime={item.occurred_at}
              className="text-xs text-fg-subtle tabular-nums sm:pt-0.5 sm:text-sm"
            >
              {formatDateTime(item.occurred_at, i18n.language)}
            </time>
            <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-fg">
              {item.action === 'mcp.write' ? (
                <AgentWrite event={item} />
              ) : (
                describeEvent(item, t, tCommon, context)
              )}
              {item.outcome === 'failure' ? <Badge tone="danger">{t('log.failed')}</Badge> : null}
              {item.actor?.token_id ? <Badge>{t('log.token')}</Badge> : null}
            </span>
          </li>
        )}
      </GroupedWrites>
    </ol>
  )
}

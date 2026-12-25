import { api, unwrap } from '@/api/client'

const PAGE_SIZE = 25

export type AuditScope = { kind: 'workspace'; workspaceId: string } | { kind: 'instance' }

export interface EventFilters {
  /** Empty for everything. */
  actions: readonly string[]
  actor: string
  /** yyyy-mm-dd, inclusive; empty for no bound. */
  from: string
  to: string
}

/** Midnight of a yyyy-mm-dd date in the browser's time zone, as an ISO instant. */
export function startOfDay(date: string, addDays = 0): string {
  const [year, month, day] = date.split('-').map(Number) as [number, number, number]
  return new Date(year, month - 1, day + addDays).toISOString()
}

/** The yyyy-mm-dd date of an instant in the browser's time zone. */
export function dayOf(instant: string | number, addDays = 0): string {
  const date = new Date(instant)
  date.setDate(date.getDate() + addDays)
  const two = (value: number) => String(value).padStart(2, '0')
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`
}

/** A page of the log, newest first; a family of actions is asked for all at once. */
export function readEvents(scope: AuditScope, filters: EventFilters, cursor: string | null) {
  const query = {
    action: filters.actions.length ? [...filters.actions] : undefined,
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

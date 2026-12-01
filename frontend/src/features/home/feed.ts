import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import type { Capture } from '@/features/capture/api'
import { captureName } from '@/features/capture/draft'
import { capturePaths } from '@/features/capture/paths'
import { pagePaths } from '@/features/pages/paths'
import { sourcePaths } from '@/features/sources/paths'
import { paths, safeNext } from '@/lib/paths'

export type Feed = Schemas['HomeFeed']
export type Assigned = Schemas['HomeAssignedRow']
type Source =
  | { kind: 'task'; row: Assigned }
  | { kind: 'review'; pending: boolean }
  | { kind: 'capture'; capture: Capture }
  | { kind: 'mention'; from: string }
  | { kind: 'reply'; from: string }
  | { kind: 'source'; since: string | null }
  | { kind: 'page' }

export type HomeItem = Source & {
  id: string
  workspace: Workspace
  /** The project it belongs to; direct and group messages and captures have none. */
  project?: string
  title: string
  place?: string
  href: string
  at: string
}

/** Calendar dates stay local. Date-time values refer to an instant in the viewer's zone. */
export function localDay(date: Date) {
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, '0'),
    String(date.getDate()).padStart(2, '0'),
  ].join('-')
}

export function dueDay(row: Assigned) {
  return row.due?.includes('T') ? localDay(new Date(row.due)) : row.due
}

export function homeItems(feed: Feed, spaces: Workspace[], captures: Capture[]) {
  const byId = new Map(spaces.map((w) => [w.id, w]))
  const pages = (list: Feed['recent']) =>
    list.flatMap((page): HomeItem[] => {
      const workspace = byId.get(page.workspace_id)
      if (!workspace) return []
      return [
        {
          kind: 'page',
          id: page.id,
          workspace,
          project: page.project_id,
          title: page.title,
          place: page.project_name,
          at: page.updated_at,
          href: pagePaths.page(workspace.slug, page.project_slug, page.id),
        },
      ]
    })
  const recent = pages(feed.recent)
  const changes = pages(feed.changes)
  const queue: HomeItem[] = []
  const replies: HomeItem[] = []
  const sources: HomeItem[] = []
  for (const row of feed.assigned) {
    const workspace = byId.get(row.workspace_id)
    if (workspace)
      queue.push({
        kind: 'task',
        row,
        id: row.id,
        workspace,
        project: row.project_id,
        title: row.title,
        place: row.database_title,
        at: row.updated_at,
        href: pagePaths.page(workspace.slug, row.project_slug, row.id),
      })
  }
  for (const review of feed.reviews) {
    const workspace = byId.get(review.workspace_id)
    if (workspace)
      queue.push({
        kind: 'review',
        id: review.id,
        pending: review.pending,
        workspace,
        project: review.project_id,
        title: review.title,
        at: review.raised_at,
        href: paths.memory(workspace.slug, review.id),
      })
  }
  for (const mention of feed.mentions) {
    const workspace = byId.get(mention.workspace_id)
    const href = safeNext(mention.path)
    if (workspace && href)
      queue.push({
        kind: 'mention',
        from: mention.source.type + ':' + mention.source.id,
        id: mention.id,
        workspace,
        project: mention.project_id ?? undefined,
        title: mention.excerpt || mention.place || '',
        place: mention.place ?? undefined,
        at: mention.created_at,
        href,
      })
  }
  for (const reply of feed.replies) {
    const workspace = byId.get(reply.workspace_id)
    const href = safeNext(reply.path)
    if (workspace && href)
      replies.push({
        kind: 'reply',
        from: reply.source.type + ':' + reply.source.id,
        id: reply.id,
        workspace,
        project: reply.project_id ?? undefined,
        title: reply.excerpt || reply.place || '',
        place: reply.place ?? undefined,
        at: reply.created_at,
        href,
      })
  }
  for (const source of feed.sources) {
    const workspace = byId.get(source.workspace_id)
    if (workspace)
      sources.push({
        kind: 'source',
        since: source.last_success_at,
        id: source.id,
        workspace,
        project: source.project_id,
        title: source.name,
        place: source.project_name,
        at: source.updated_at,
        href: sourcePaths.connection(workspace.slug, source.id, source.project_slug),
      })
  }
  const personal = spaces.find((w) => w.kind === 'personal')
  if (personal)
    for (const capture of captures) {
      queue.push({
        kind: 'capture',
        capture,
        id: capture.id,
        workspace: personal,
        title: captureName(capture) || capture.note || '',
        at: capture.created_at,
        href: capturePaths.file(capture.id),
      })
    }
  return { recent, queue, changes, replies, sources }
}

/** One entry of Home: the same object can be a change and an assigned row at once. */
export function eventKey(item: HomeItem) {
  return item.kind + ':' + item.id
}

export function prioritise(
  items: HomeItem[],
  today: string,
  snoozed: Record<string, string>,
  expanded: boolean,
) {
  const dueNow = (item: HomeItem) => {
    const day = item.kind === 'task' ? dueDay(item.row) : null
    return day && day <= today ? day : null
  }
  const waiting = items.filter((item) => (snoozed[item.id] ?? '') <= today)
  const actionable = waiting.filter((item) => item.kind !== 'task' || dueNow(item))
  actionable.sort((a, b) => {
    const first = dueNow(a)
    const second = dueNow(b)
    if (first && second && first !== second) return first.localeCompare(second)
    if (first && !second) return -1
    if (second && !first) return 1
    return b.at.localeCompare(a.at) || a.id.localeCompare(b.id)
  })
  const queue = expanded ? actionable : actionable.slice(0, 7)
  return {
    queue,
    total: actionable.length,
    due: actionable.slice(queue.length).filter((item) => item.kind === 'task'),
    later: waiting.filter((item) => item.kind === 'task' && !dueNow(item)),
  }
}

type BriefItems = {
  queue: HomeItem[]
  changes: HomeItem[]
  replies: HomeItem[]
  sources: HomeItem[]
}

/** What the briefing may list: nothing of the projects the person left out of it. */
export function covered(items: BriefItems, hidden: readonly string[]): BriefItems {
  if (!hidden.length) return items
  const left = new Set(hidden)
  const keep = (list: HomeItem[]) => list.filter((item) => !item.project || !left.has(item.project))
  return {
    queue: keep(items.queue),
    changes: keep(items.changes),
    replies: keep(items.replies),
    sources: keep(items.sources),
  }
}

export type BriefGroup = 'due' | 'change' | 'review' | 'message'
/** The id of a snoozed item: the store also holds other keys. */
const ITEM = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i
export const BRIEF_ROWS = 5

/**
 * What the morning briefing lists: rows due today or overdue, pages others changed,
 * what waits for review (facts and failing sources) and messages for the person, the
 * newest of each conversation or page.
 * Collapsed, it shows the first item of each group in turn, up to five rows.
 */
export function briefing(
  items: BriefItems,
  today: string,
  snoozed: Record<string, string>,
  expanded: boolean,
) {
  const waiting = (item: HomeItem) => (snoozed[item.id] ?? '') <= today
  const newest = (a: HomeItem, b: HomeItem) => b.at.localeCompare(a.at) || a.id.localeCompare(b.id)
  const dueBy = (item: HomeItem) => (item.kind === 'task' && dueDay(item.row)) || ''
  const due = items.queue
    .filter((item) => dueBy(item) && dueBy(item) <= today && waiting(item))
    .sort((a, b) => dueBy(a).localeCompare(dueBy(b)) || newest(a, b))
  const listed = new Set(due.map((item) => item.id))
  const sorted = (list: HomeItem[]) =>
    list.filter((item) => waiting(item) && !listed.has(item.id)).sort(newest)
  const of = (kind: HomeItem['kind']) => items.queue.filter((item) => item.kind === kind)
  const places = new Set<string>()
  const newestOfPlace = (item: HomeItem) => {
    if (item.kind !== 'mention' && item.kind !== 'reply') return true
    if (places.has(item.from)) return false
    places.add(item.from)
    return true
  }
  const groups: [BriefGroup, HomeItem[]][] = [
    ['due', due],
    ['change', sorted(items.changes)],
    ['review', sorted([...of('review'), ...items.sources])],
    ['message', sorted([...of('mention'), ...items.replies]).filter(newestOfPlace)],
  ]
  const total = groups.reduce((sum, [, list]) => sum + list.length, 0)
  const picked = new Set<HomeItem>()
  for (let round = 0; picked.size < Math.min(total, BRIEF_ROWS); round++)
    for (const [, list] of groups) {
      const item = list[round]
      if (item && picked.size < BRIEF_ROWS) picked.add(item)
    }
  const shown = groups
    .map(([group, list]) => [group, expanded ? list : list.filter((i) => picked.has(i))] as const)
    .filter(([, list]) => list.length > 0)
  return {
    groups: shown,
    total,
    keys: new Set(shown.flatMap(([, list]) => list.map(eventKey))),
    /** Every item of the briefing, shown or not, by event key: what the summary may cite. */
    listed: new Map(
      groups.flatMap(([, list]) => list.map((item) => [eventKey(item), item] as const)),
    ),
    /**
     * Every item the person snoozed, listed here or not, for the summary to skip: the server
     * builds its own list. Keys of no item, like the snooze of the whole briefing, are not sent.
     */
    snoozed: Object.keys(snoozed)
      .filter((id) => ITEM.test(id) && (snoozed[id] ?? '') > today)
      .sort(),
  }
}

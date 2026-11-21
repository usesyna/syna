import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import type { Capture } from '@/features/capture/api'
import { captureName } from '@/features/capture/draft'
import { capturePaths } from '@/features/capture/paths'
import { pagePaths } from '@/features/pages/paths'
import { paths, safeNext } from '@/lib/paths'

export type Feed = Schemas['HomeFeed']
export type Assigned = Schemas['HomeAssignedRow']
type Source =
  | { kind: 'task'; row: Assigned }
  | { kind: 'review'; pending: boolean }
  | { kind: 'capture'; capture: Capture }
  | { kind: 'mention' }
  | { kind: 'page' }

export type HomeItem = Source & {
  id: string
  workspace: Workspace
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
  const recent: HomeItem[] = []
  const queue: HomeItem[] = []
  for (const page of feed.recent) {
    const workspace = byId.get(page.workspace_id)
    if (workspace)
      recent.push({
        kind: 'page',
        id: page.id,
        workspace,
        title: page.title,
        place: page.project_name,
        at: page.updated_at,
        href: pagePaths.page(workspace.slug, page.project_slug, page.id),
      })
  }
  for (const row of feed.assigned) {
    const workspace = byId.get(row.workspace_id)
    if (workspace)
      queue.push({
        kind: 'task',
        row,
        id: row.id,
        workspace,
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
        id: mention.id,
        workspace,
        title: mention.excerpt || mention.place || '',
        place: mention.place ?? undefined,
        at: mention.created_at,
        href,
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
  return { recent, queue }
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

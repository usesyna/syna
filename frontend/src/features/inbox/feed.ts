import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import type { Capture } from '@/features/capture/api'
import { captureName } from '@/features/capture/draft'
import { pagePaths } from '@/features/pages/paths'
import { paths, safeNext } from '@/lib/paths'

export const kinds = ['people', 'review', 'approval', 'task', 'file'] as const
export type Kind = (typeof kinds)[number]
type Source =
  | { kind: 'people'; notice: Schemas['InboxNotice'] }
  | { kind: 'review'; fact: Schemas['InboxFact'] }
  | { kind: 'approval'; publication: Schemas['InboxPublication'] }
  | { kind: 'task'; row: Schemas['HomeAssignedRow'] }
  | { kind: 'file'; capture: Capture }
export type Entry = Source & {
  id: string
  workspace: Workspace
  title: string
  place?: string
  href?: string
  at: string
}

export function entries(
  feed: Schemas['InboxFeed'],
  captures: Capture[],
  spaces: Workspace[],
): Entry[] {
  const byId = new Map(spaces.map((workspace) => [workspace.id, workspace]))
  const items: Entry[] = []
  for (const notice of feed.notices) {
    const workspace = byId.get(notice.workspace_id)
    const href = safeNext(notice.path)
    if (workspace && href)
      items.push({
        kind: 'people',
        notice,
        id: notice.id,
        workspace,
        title: '',
        place: notice.place ?? undefined,
        href,
        at: notice.created_at,
      })
  }
  for (const fact of feed.facts) {
    const workspace = byId.get(fact.workspace_id)
    if (workspace)
      items.push({
        kind: 'review',
        fact,
        id: fact.id,
        workspace,
        title: fact.title,
        place: fact.project,
        href: paths.memory(workspace.slug, fact.id),
        at: fact.created_at,
      })
  }
  for (const publication of feed.publications ?? []) {
    const workspace = byId.get(publication.workspace_id)
    if (!workspace) continue
    const { destination, destination_id: id, project_slug } = publication
    items.push({
      kind: 'approval',
      publication,
      id: publication.id,
      workspace,
      // Null when the caller no longer reaches its rule or destination.
      title: publication.title ?? '',
      place: destination ?? undefined,
      href:
        destination === null || id === null
          ? undefined
          : publication.target === 'channel'
            ? paths.conversation(workspace.slug, id)
            : project_slug
              ? pagePaths.page(workspace.slug, project_slug, id)
              : undefined,
      at: publication.created_at,
    })
  }
  for (const row of feed.tasks) {
    const workspace = byId.get(row.workspace_id)
    if (workspace)
      items.push({
        kind: 'task',
        row,
        id: row.id,
        workspace,
        title: row.title,
        place: row.project_name,
        href: pagePaths.page(workspace.slug, row.project_slug, row.id),
        at: row.updated_at,
      })
  }
  const personal = spaces.find((w) => w.kind === 'personal')
  if (personal)
    for (const capture of captures) {
      items.push({
        kind: 'file',
        capture,
        id: capture.id,
        workspace: personal,
        title: captureName(capture) || capture.note || '',
        at: capture.created_at,
      })
    }
  return items.sort((a, b) => b.at.localeCompare(a.at) || a.id.localeCompare(b.id))
}

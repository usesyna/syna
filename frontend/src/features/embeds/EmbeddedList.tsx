import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { iconSm } from '@/components/ui/icon'
import { usePageReferences } from '@/features/pages/editor/references'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { cn } from '@/lib/cn'

interface Entry {
  key: string
  href: string | null
  icon: React.ReactNode
  title: string
  project: string | undefined
}

/**
 * The whiteboards and databases the page shows, under its text with what links
 * here. Only those the reader can open: a restricted one is not even counted.
 */
export function EmbeddedList({ workspace, pageId }: { workspace: Workspace; pageId: string }) {
  const { t } = useTranslation('embeds')
  const { t: tBoards } = useTranslation('whiteboards')
  const { t: tDb } = useTranslation('databases')
  const references = usePageReferences(pageId)
  const projects = useProjects(workspace.id).data ?? []
  const project = (id: string | null) => projects.find((item) => item.id === id)
  const data = references.data
  if (!data) return null
  const entries: Entry[] = [
    ...data.whiteboards
      .filter((board) => board.state === 'available')
      .map((board) => {
        const home = project(board.project_id)
        return {
          key: board.whiteboard_id,
          href: home ? whiteboardPaths.board(workspace.slug, home.slug, board.whiteboard_id) : null,
          icon: <BoardIcon icon={board.icon} className={cn(iconSm, 'text-fg-subtle')} />,
          title: board.title || tBoards('untitled'),
          project: home?.name,
        }
      }),
    ...data.mentions
      .filter((mention) => mention.kind === 'database' && mention.state === 'available')
      .map((mention) => {
        const home = project(mention.project_id)
        return {
          key: mention.page_id,
          href: home ? pagePaths.page(workspace.slug, home.slug, mention.page_id) : null,
          icon: (
            <PageIcon
              kind="database"
              icon={mention.icon}
              className={cn(iconSm, 'text-fg-subtle')}
            />
          ),
          title: mention.title || tDb('untitled'),
          project: home?.name,
        }
      }),
  ]
  if (entries.length === 0) return null
  return (
    <section aria-labelledby="page-embedded" className="mt-16 border-t border-border pt-4">
      <h2 id="page-embedded" className="mb-2 text-xs font-semibold text-fg-subtle">
        {t('list.title')}
      </h2>
      <ul className="-mx-2 grid">
        {entries.map((entry) => (
          <li key={entry.key}>
            {entry.href ? (
              <Link
                to={entry.href}
                className="flex h-8 items-center gap-2 rounded-sm px-2 text-sm transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:bg-subtle"
              >
                {entry.icon}
                <span className="min-w-0 truncate font-medium">{entry.title}</span>
                {entry.project ? (
                  <span className="min-w-0 truncate text-xs text-fg-subtle">{entry.project}</span>
                ) : null}
              </Link>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  )
}

import { ChevronRight } from 'lucide-react'
import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { isPageNode, ROW_PAGE_REFRESH_MS, usePageChildren } from '../api'
import type { PageOut } from '../api'
import { BacklinkList, usePageBacklinks } from '../Backlinks'
import { useBacklinksCollapsed } from '../backlinksPreference'
import { PageIcon } from '../PageIcon'
import { PageLinkRow } from '../PageLinkRow'
import { pagePaths } from '../paths'
import { useSubpagesCollapsed } from '../subpagesPreference'

// Picks up what other people create, rename, move and trash while the page stays open.
const REFRESH_MS = 20_000
// A database lists every row as a sub-page: thousands at once would weigh on the page.
const SHOWN_AT_ONCE = 50

/**
 * The lists under the text of a page: its sub-pages, then the pages that link to it. Each one
 * is there when its editors left it on and when it has something to show the reader.
 */
export function PageSections({ workspace, page }: { workspace: Workspace; page: PageOut }) {
  return (
    // Nothing to show leaves nothing behind: no rule, no room.
    <div className="mt-16 grid gap-6 empty:hidden">
      {(page.show_subpages ?? true) ? <PageSubpages workspace={workspace} page={page} /> : null}
      {(page.show_backlinks ?? true) ? (
        <PageBacklinks workspace={workspace} pageId={page.id} />
      ) : null}
    </div>
  )
}

/**
 * A list under the text with its title, its count and a fold. The title folds the list away;
 * the lists of one page look and behave the same.
 */
export function FoldableSection({
  title,
  count,
  collapsed,
  onCollapsedChange,
  children,
}: {
  title: string
  count?: number
  collapsed: boolean
  onCollapsedChange: (collapsed: boolean) => void
  children: ReactNode
}) {
  const id = useId()
  return (
    <section aria-labelledby={id} className="border-t border-border pt-4">
      <h2 id={id} className="mb-1 text-xs font-semibold text-fg-subtle">
        <button
          type="button"
          aria-expanded={!collapsed}
          aria-controls={`${id}-list`}
          onClick={() => onCollapsedChange(!collapsed)}
          className={cn(
            '-mx-1 inline-flex cursor-pointer items-center gap-1 rounded-xs px-1 py-1 font-semibold',
            'hover:text-fg focus-visible:shadow-focus focus-visible:outline-none',
          )}
        >
          <ChevronRight
            aria-hidden
            className={cn(
              'size-3.5 transition-transform duration-(--duration-fast) ease-out motion-reduce:transition-none',
              !collapsed && 'rotate-90',
            )}
          />
          {title}
          {count === undefined ? null : <span className="font-normal tabular-nums">{count}</span>}
        </button>
      </h2>
      <div id={`${id}-list`} hidden={collapsed}>
        {children}
      </div>
    </section>
  )
}

/**
 * The sub-pages and the whiteboards under the page that the reader can open, in the order of
 * the tree; what they cannot open is neither listed nor counted. It follows the changes of the
 * tree while the page stays open. Each person's fold is kept for every page.
 */
export function PageSubpages({ workspace, page }: { workspace: Workspace; page: PageOut }) {
  const { t, i18n } = useTranslation('pages')
  const { t: tBoards } = useTranslation('whiteboards')
  const me = useMe().data!
  const projects = useProjects(workspace.id).data ?? []
  const interval =
    page.kind === 'database' || page.kind === 'row' ? ROW_PAGE_REFRESH_MS : REFRESH_MS
  const children = usePageChildren(page.project_id, page.id, true, interval)
  const [collapsed, setCollapsed] = useSubpagesCollapsed(me.user.id)
  const [limit, setLimit] = useState(SHOWN_AT_ONCE)
  if (!children.data?.length) return null
  const remaining = children.data.length - limit
  const place = projects.find((project) => project.id === page.project_id)
  return (
    <FoldableSection
      title={t('subpages.title')}
      count={children.data.length}
      collapsed={collapsed}
      onCollapsedChange={setCollapsed}
    >
      <ul className="-mx-2 grid">
        {children.data.slice(0, limit).map((node) => {
          const slug = place?.slug ?? '-'
          return (
            <li key={node.id}>
              {isPageNode(node) ? (
                <PageLinkRow
                  to={pagePaths.page(workspace.slug, slug, node.id)}
                  icon={
                    <PageIcon
                      kind={node.kind}
                      icon={node.icon}
                      className={cn(iconSm, 'text-fg-subtle')}
                    />
                  }
                  title={node.title || t('untitled')}
                  untitled={!node.title}
                  place={place?.name}
                  updatedAt={node.updated_at}
                />
              ) : (
                <PageLinkRow
                  to={whiteboardPaths.board(workspace.slug, slug, node.id)}
                  icon={<BoardIcon icon={node.icon} className={cn(iconSm, 'text-fg-subtle')} />}
                  title={node.title || tBoards('untitled')}
                  untitled={!node.title}
                  place={place?.name}
                  updatedAt={node.updated_at}
                />
              )}
            </li>
          )
        })}
      </ul>
      {remaining > 0 ? (
        <Button
          size="xs"
          variant="ghost"
          className="mt-1"
          onClick={() => setLimit(limit + SHOWN_AT_ONCE)}
        >
          {t('subpages.more', { remaining: formatNumber(remaining, i18n.language) })}
        </Button>
      ) : null}
    </FoldableSection>
  )
}

/**
 * The pages that link here, under the text: only when there are some the reader can open.
 * The title folds the list away, and each person's choice is kept for every page.
 */
export function PageBacklinks({ workspace, pageId }: { workspace: Workspace; pageId: string }) {
  const { t } = useTranslation('pages')
  const me = useMe().data!
  const backlinks = usePageBacklinks(pageId)
  const [collapsed, setCollapsed] = useBacklinksCollapsed(me.user.id)
  if (!backlinks.data?.length) return null
  return (
    <FoldableSection
      title={t('references.linkedFrom')}
      count={backlinks.data.length}
      collapsed={collapsed}
      onCollapsedChange={setCollapsed}
    >
      <BacklinkList workspace={workspace} backlinks={backlinks} />
    </FoldableSection>
  )
}

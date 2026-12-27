/*
 * The sub-pages of the page, listed in its body (layout in backend pages/document.py): a
 * `childPages` block that stores nothing, not even an id. The list is read for the person
 * looking, so a sub-page they cannot open is not in it and not counted, and it follows
 * creation, renames, icons, moves and the trash like the sidebar does.
 */
import { createReactBlockSpec } from '@blocknote/react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm } from '@/components/ui/icon'
import { LoadFailed } from '@/features/embeds/parts'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { cn } from '@/lib/cn'
import { isPageNode, ROW_PAGE_REFRESH_MS, usePage, usePageChildren } from '../api'
import { PageIcon } from '../PageIcon'
import { pagePaths } from '../paths'
import { useReferences } from './references'

// Picks up what other people create, rename, move and trash while the page stays open.
const REFRESH_MS = 20_000

export const childPagesBlockSpec = createReactBlockSpec(
  { type: 'childPages', propSchema: {}, content: 'none' },
  {
    render: function ChildPagesRender() {
      return <ChildPages />
    },
    // Outside Syna there is nothing to list: the titles are read for whoever looks.
    toExternalHTML: function ChildPagesExternal() {
      return <p />
    },
  },
)

/** The list, for the page the editor around it shows. */
export function ChildPages() {
  const { t } = useTranslation('pages')
  const references = useReferences()
  const workspace = references?.workspace
  const pageId = references?.pageId
  const page = usePage(pageId)
  const projectId = page.data?.project_id
  const interval =
    page.data?.kind === 'database' || page.data?.kind === 'row' ? ROW_PAGE_REFRESH_MS : REFRESH_MS
  const children = usePageChildren(projectId ?? '', pageId ?? null, Boolean(projectId), interval)

  let body
  if (!workspace || !pageId) {
    // A past version, or any view without the page around it: nothing to read the list from.
    body = <Note>{t('editor.childPagesPast')}</Note>
  } else if (children.isError) {
    body = <LoadFailed onRetry={() => void children.refetch()} />
  } else if (!children.data) {
    body = (
      <div aria-busy className="grid gap-1.5 py-1">
        <span className="sr-only">{t('editor.childPagesLoading')}</span>
        <Skeleton className="h-5 w-1/3" />
        <Skeleton className="h-5 w-1/4" />
      </div>
    )
  } else if (children.data.length === 0) {
    body = <Note>{t('editor.childPagesEmpty')}</Note>
  } else {
    body = (
      <ul className="grid gap-px">
        {children.data.map((node) => {
          const title = node.title || t('untitled')
          const href = isPageNode(node)
            ? pagePaths.page(workspace.slug, '-', node.id)
            : whiteboardPaths.board(workspace.slug, '-', node.id)
          return (
            <li key={node.id}>
              <Link
                to={href}
                className={cn(
                  '-mx-2 flex min-h-8 pointer-coarse:min-h-11 items-center gap-2 rounded-sm px-2 py-1 text-fg',
                  'hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none',
                )}
              >
                {isPageNode(node) ? (
                  <PageIcon
                    kind={node.kind}
                    icon={node.icon}
                    className={cn(iconSm, 'text-fg-subtle')}
                  />
                ) : (
                  <BoardIcon icon={node.icon} className={cn(iconSm, 'text-fg-subtle')} />
                )}
                <span
                  className={cn(
                    'min-w-0 flex-1 truncate font-medium',
                    !node.title && 'text-fg-subtle',
                  )}
                >
                  {title}
                </span>
              </Link>
            </li>
          )
        })}
      </ul>
    )
  }

  return (
    <nav
      aria-label={t('editor.childPagesLabel')}
      className="syna-child-pages w-full py-1"
      contentEditable={false}
      suppressContentEditableWarning
    >
      {body}
    </nav>
  )
}

function Note({ children }: { children: string }) {
  return <p className="py-1 text-sm text-fg-subtle">{children}</p>
}

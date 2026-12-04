import { useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import type { Project, Workspace } from '@/api/hooks'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  fetchChildren,
  pageKeys,
  removeTreeNode,
  useCreatePage,
  useDuplicatePage,
  useRestorePage,
  useTrashPage,
} from './api'
import type { PageOut } from './api'
import { createdEarlyTyping, dropEarlyTyping, holdEarlyTyping } from './page/earlyTyping'
import { pagePaths } from './paths'

/** The page open in the URL, if any. */
export function pageIdIn(pathname: string): string | null {
  return /\/pages\/([^/]+)/.exec(pathname)?.[1] ?? null
}

/** Creating pages and moving them to the trash, from the tree, the page or the project home. */
export function usePageActions(workspace: Workspace, project: Project) {
  const { t } = useTranslation('pages')
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const queryClient = useQueryClient()
  const notify = useToast()
  const create = useCreatePage(project.id)
  const trash = useTrashPage()
  const restore = useRestorePage()
  const duplicate = useDuplicatePage()

  const open = (pageId: string, state?: { created: boolean; typing?: number }) =>
    navigate(pagePaths.page(workspace.slug, project.slug, pageId), { state })

  function createPage(parentId: string | null, privatePage = false, kind: 'doc' | 'html' = 'doc') {
    // What is typed before the new title appears is for that title.
    const typing = holdEarlyTyping()
    create.mutate(
      { parent_id: parentId, title: '', kind, private: privatePage },
      {
        onSuccess: (page) => {
          createdEarlyTyping(typing)
          void open(page.id, { created: true, typing })
        },
        onError: (error) => {
          dropEarlyTyping(typing)
          notify({ tone: 'error', title: t('create.failed'), description: errorMessage(error) })
        },
      },
    )
  }

  /** True when the open page is this one or lies below it. */
  function isShowing(pageId: string): boolean {
    const openId = pageIdIn(pathname)
    if (!openId) return false
    if (openId === pageId) return true
    const openPage = queryClient.getQueryData<PageOut>(pageKeys.page(openId))
    return Boolean(openPage?.breadcrumbs.some((crumb) => crumb.id === pageId))
  }

  /** How many whiteboards are nested right under the page: they go to the trash with it. */
  async function boardsUnder(page: { id: string; has_children?: boolean }): Promise<number> {
    if (page.has_children === false) return 0
    try {
      const children = await queryClient.fetchQuery({
        queryKey: pageKeys.children(project.id, page.id),
        queryFn: () => fetchChildren(project.id, page.id),
        staleTime: 30_000,
      })
      return children.filter((node) => node.node === 'whiteboard').length
    } catch {
      return 0
    }
  }

  function trashPage(page: { id: string; title: string; has_children?: boolean }) {
    // The tree drops the page at once, while the whiteboards under it are counted.
    void queryClient.cancelQueries({ queryKey: ['pages', 'children'] }).then(() => {
      const putBack = removeTreeNode(queryClient, page.id)
      return boardsUnder(page).then((boards) => moveToTrash(page, boards, putBack))
    })
  }

  function moveToTrash(page: { id: string; title: string }, boards: number, putBack: () => void) {
    const wasShowing = isShowing(page.id)
    const title = page.title || t('untitled')
    // Access refreshes after trashing can unmount the page that started the mutation.
    void trash.mutateAsync(page.id).then(
      () => {
        const leaving = wasShowing && window.location.pathname === pathname
        if (leaving) void navigate(paths.project(workspace.slug, project.slug))
        notify({
          title: t('trash.moved', { title }),
          description:
            boards > 0 ? t('trash.movedWithBoards', { count: boards }) : t('trash.movedHelp'),
          action: {
            label: t('trash.undo'),
            // The page that asked may be gone by now: wait on the promise, not on callbacks.
            onClick: () => {
              // Back in the tree at once; the restore's answer settles where it is.
              putBack()
              void restore.mutateAsync(page.id).then(
                () => {
                  notify({ title: t('trash.restored', { title }) })
                  if (leaving) void open(page.id)
                },
                (error: unknown) =>
                  notify({
                    tone: 'error',
                    title: t('trash.restoreFailed'),
                    description: errorMessage(error),
                  }),
              )
            },
          },
        })
      },
      (error: unknown) => {
        putBack()
        notify({ tone: 'error', title: t('trash.failed'), description: errorMessage(error) })
      },
    )
  }

  /** Copies a page next to the original; the toast offers to open the copy. */
  function duplicatePage(page: { id: string }, includeSubpages = false) {
    duplicate.mutate(
      { pageId: page.id, includeSubpages },
      {
        onSuccess: (copy) =>
          notify({
            title: t('duplicate.done', { title: copy.title }),
            description: copy.skipped.length
              ? t('duplicate.skipped', { count: copy.skipped.length })
              : undefined,
            action: { label: t('duplicate.open'), onClick: () => void open(copy.id) },
          }),
        onError: (error) =>
          notify({
            tone: 'error',
            title: t('duplicate.failed'),
            description: errorMessage(error),
          }),
      },
    )
  }

  return {
    createPage,
    createHtmlPage: (parentId: string | null) => createPage(parentId, false, 'html'),
    creating: create.isPending,
    trashPage,
    duplicatePage,
    duplicating: duplicate.isPending,
    openPage: open,
  }
}

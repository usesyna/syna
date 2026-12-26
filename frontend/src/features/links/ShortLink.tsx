import { useTranslation } from 'react-i18next'
import { Navigate, useLocation, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { useMe, useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Skeleton } from '@/components/ui/Skeleton'
import { TwoStepRequired } from '@/features/account/TwoStepRequired'
import { useSharedWithMe } from '@/features/grants/api'
import { sharedPath } from '@/features/grants/paths'
import { useMemoryItem } from '@/features/memories/api'
import { usePage } from '@/features/pages/api'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useWhiteboard } from '@/features/whiteboards/api'
import { whiteboardPaths } from '@/features/whiteboards/paths'
import { memoryDestination, pageDestination } from './destination'

/** The page that arrives while the object is looked up. */
function Opening() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="mx-auto grid w-full max-w-(--measure) gap-4 px-5 py-14 sm:px-0">
      <span className="sr-only">{t('ui.loading')}</span>
      <Skeleton className="h-6 w-1/2" />
      <Skeleton className="w-2/3" />
      <Skeleton className="w-1/2" />
    </div>
  )
}

/**
 * What to show when the object cannot be read: the same "not found or no access" as any other
 * page, or the explanation of a workspace that waits for two-step verification.
 */
function Unreadable({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const { pathname, search } = useLocation()
  const held = useMe().data?.workspaces_requiring_two_step ?? []
  if (isApiError(error) && error.code === 'workspace.two_step_required') {
    const named = held.find((workspace) => workspace.id === error.params.workspace_id)
    return (
      <TwoStepRequired
        names={[named?.name ?? held[0]?.name ?? ''].filter(Boolean)}
        returnTo={`${pathname}${search}`}
      />
    )
  }
  if (isApiError(error) && [403, 404, 422].includes(error.status)) return <NotFoundPage />
  return <LoadError error={error} onRetry={onRetry} />
}

/** /pages/:id → the page under its workspace and project. */
export function PageLink() {
  const { id } = useParams()
  const { search } = useLocation()
  const workspaces = useMe().data?.workspaces ?? []
  const page = usePage(id)
  const workspace = workspaces.find((item) => item.id === page.data?.workspace_id)
  const projects = useProjects(workspace?.id)
  const project = projects.data?.find((item) => item.id === page.data?.project_id)

  // A page outside their projects may have been shared with them alone.
  const shared = useSharedWithMe(page.isError)
  if (page.isError) {
    if (shared.isPending) return <Opening />
    const found = shared.data?.find((item) => item.page_id === id)
    const at = workspaces.find((item) => item.id === found?.workspace_id)
    if (found && at) return <Navigate to={sharedPath(at.slug, found.id)} replace />
    return <Unreadable error={page.error} onRetry={() => void page.refetch()} />
  }
  if (page.isPending) return <Opening />
  if (!workspace) return <NotFoundPage />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (projects.isPending) return <Opening />
  // The page route follows a page to its project, so a project that is not listed still lands.
  const target = pageDestination(workspace.slug, project?.slug ?? '-', page.data.id, search)
  return <Navigate to={target} replace />
}

/** /whiteboards/:id → the whiteboard under its workspace and project: the path a card holds. */
export function WhiteboardLink() {
  const { id } = useParams()
  const workspaces = useMe().data?.workspaces ?? []
  const board = useWhiteboard(id)
  const workspace = workspaces.find((item) => item.id === board.data?.workspace_id)
  const projects = useProjects(workspace?.id)
  const project = projects.data?.find((item) => item.id === board.data?.project_id)

  if (board.isError) return <Unreadable error={board.error} onRetry={() => void board.refetch()} />
  if (board.isPending) return <Opening />
  if (!workspace) return <NotFoundPage />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (projects.isPending) return <Opening />
  // The board route follows a board to its project, so a project that is not listed still lands.
  return (
    <Navigate
      to={whiteboardPaths.board(workspace.slug, project?.slug ?? '-', board.data.id)}
      replace
    />
  )
}

/** /memory/:id → the memory item under its workspace. */
export function MemoryLink() {
  const { id } = useParams()
  const workspaces = useMe().data?.workspaces ?? []
  const item = useMemoryItem(id)
  const workspace = workspaces.find((candidate) => candidate.id === item.data?.workspace_id)

  if (item.isError) return <Unreadable error={item.error} onRetry={() => void item.refetch()} />
  if (item.isPending) return <Opening />
  if (!workspace) return <NotFoundPage />
  return <Navigate to={memoryDestination(workspace.slug, item.data.id)} replace />
}

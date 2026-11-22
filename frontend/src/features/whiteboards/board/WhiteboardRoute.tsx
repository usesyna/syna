import { useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Ellipsis,
  Eye,
  FileImage,
  FolderInput,
  Download,
  Link2,
  SmilePlus,
  Trash2,
} from 'lucide-react'
import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { LazyLoadError, lazyWithRecovery } from '@/components/LazyLoad'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Presence } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm, iconXs } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { Spinner } from '@/components/ui/Spinner'
import { Tooltip } from '@/components/ui/Tooltip'
import {
  NoAccessNotice,
  RefusedNotice,
  SignedOutNotice,
  TrashedNotice,
} from '@/features/pages/page/PageNotices'
import { SyncIndicator } from '@/features/pages/page/SyncIndicator'
import { hasPendingWork, isStopped } from '@/features/pages/page/syncStatus'
import type { SyncStatus } from '@/features/pages/page/syncStatus'
import { IconPicker } from '@/features/pages/IconPicker'
import { pagePaths } from '@/features/pages/paths'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { shortDate } from '@/features/pages/time'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { ToolPage } from '@/features/shell/ToolPage'
import { useShell } from '@/features/shell/ShellContext'
import { ShowInGraphItem } from '@/features/graph/ShowInGraph'
import { TopBarSlot, useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useRestoreWhiteboard, useSetWhiteboardIcon, useWhiteboard, whiteboardKeys } from '../api'
import type { Whiteboard } from '../api'
import { BoardIcon } from '../BoardIcon'
import { MoveWhiteboardDialog } from '../MoveWhiteboardDialog'
import { whiteboardPaths } from '../paths'
import { useWhiteboardActions } from '../useWhiteboardActions'
import type { CardTarget } from '../cards/links'
import type { BoardPerson } from './binding'
import { BoardTitle } from './BoardTitle'
import { download } from './download'
import type { BoardControls } from './types'
import { WhiteboardLevelControl } from './WhiteboardLevelControl'
import './whiteboard.css'

const CardPeek = lazyWithRecovery(() =>
  import('../cards/CardPeek').then(({ CardPeek }) => ({ default: CardPeek })),
)

// Picks up metadata changes and trashing by other people.
const REFRESH_MS = 20_000
const TRASH_DAYS = 30

/** /w/:workspace/p/:project/whiteboards/:whiteboardId */
export function WhiteboardRoute() {
  const { t } = useTranslation('whiteboards')
  const { t: tPages } = useTranslation('pages')
  const { project: slug, whiteboardId } = useParams()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const project = projects.data?.find((item) => item.slug === slug)
  const [signedOut, setSignedOut] = useState(false)
  const [revoked, setRevoked] = useState<{ id: string; at: number; unsent: boolean } | null>(null)
  const board = useWhiteboard(whiteboardId, { refetchInterval: signedOut ? undefined : REFRESH_MS })
  const { refetch } = board
  const onForbidden = useCallback(
    (id: string, unsent: boolean) => {
      setRevoked({ id, at: Date.now(), unsent })
      void refetch()
    },
    [refetch],
  )
  // A successful read after the room closed is required before showing the board again.
  const lostAccess = revoked && revoked.id === whiteboardId && board.dataUpdatedAt <= revoked.at
  const visibleBoard = lostAccess || board.isError ? undefined : board.data

  const projectHref = project ? paths.project(workspace.slug, project.slug) : undefined
  usePageTitle(
    ...(project && projectHref ? [{ label: project.name, href: projectHref }] : []),
    // Nested under a page: the page and its ancestors, as for a sub-page.
    ...(visibleBoard?.breadcrumbs.map((crumb) => ({
      label: [crumb.icon, crumb.title || tPages('untitled')].filter(Boolean).join(' '),
      href: project ? pagePaths.page(workspace.slug, project.slug, crumb.id) : undefined,
    })) ?? []),
    visibleBoard
      ? [visibleBoard.icon, visibleBoard.title || t('untitled')].filter(Boolean).join(' ')
      : '',
  )

  if (projects.isPending) return <BoardSkeleton />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  const denied = board.isError && (isApiError(board.error, 404) || isApiError(board.error, 403))
  if (lostAccess || (denied && board.data)) {
    if (!projectHref) return <BoardGone />
    return (
      <ToolPage className="items-center px-5 py-10 sm:px-12">
        <NoAccessNotice
          title={t('notice.noAccessTitle')}
          unsent={Boolean(lostAccess && revoked?.unsent)}
          projectHref={projectHref}
        />
      </ToolPage>
    )
  }
  if (board.isPending) return <BoardSkeleton />
  if (board.isError) {
    if (denied) return <BoardGone projectHref={projectHref} />
    return <LoadError error={board.error} onRetry={board.refetch} />
  }
  // Moved to another project: follow it there.
  const home = projects.data.find((item) => item.id === board.data.project_id)
  if (!home) return <NotFoundPage />
  if (home.slug !== slug) {
    return <Navigate to={whiteboardPaths.board(workspace.slug, home.slug, board.data.id)} replace />
  }

  return (
    <BoardView
      key={board.data.id}
      workspace={workspace}
      project={home}
      board={board.data}
      onSignedOut={setSignedOut}
      onForbidden={onForbidden}
    />
  )
}

function BoardView({
  workspace,
  project,
  board,
  onSignedOut,
  onForbidden,
}: {
  workspace: Workspace
  project: Project
  board: Whiteboard
  onSignedOut: (signedOut: boolean) => void
  onForbidden: (id: string, unsent: boolean) => void
}) {
  const { t, i18n } = useTranslation('whiteboards')
  const { openCommandPalette } = useShell()
  const { t: tPages } = useTranslation('pages')
  const { t: tCommon } = useTranslation()
  const location = useLocation()
  const notify = useToast()
  const queryClient = useQueryClient()
  // The shell and board header can paint while Excalidraw loads. Keep the
  // existing opening indicator until the canvas mounts and joins the room.
  const { data: WhiteboardCanvas, error: canvasError } = useQuery({
    queryKey: ['whiteboard-canvas'],
    queryFn: async () => (await import('./WhiteboardCanvas')).default,
    staleTime: 'static',
    retry: false,
  })
  const me = useMe().data!
  const actions = useWhiteboardActions(workspace, project)
  const restore = useRestoreWhiteboard()
  const changeIcon = useSetWhiteboardIcon(board.id)
  const [iconOpen, setIconOpen] = useState(false)
  const iconFromMenu = useRef(false)
  const controlsRef = useRef<BoardControls | null>(null)
  const canvasRef = useRef<HTMLDivElement>(null)
  const [status, setStatus] = useState<SyncStatus>({ kind: 'loading' })
  const [people, setPeople] = useState<BoardPerson[]>([])
  const [uploadProgress, setUploadProgress] = useState<number | null>(null)
  const [moving, setMoving] = useState(false)
  // A page or a database of a card, open beside the board.
  const [peek, setPeek] = useState<CardTarget | null>(null)

  const isPersonal = workspace.kind === 'personal'
  const trashed = board.trashed_at !== null
  const mayEdit = roleCanEdit(board.role)
  const canEdit = mayEdit && !trashed
  const stopped = isStopped(status)
  const editable = canEdit && !stopped
  const created = (location.state as { created?: boolean } | null)?.created === true
  const title = board.title || t('untitled')
  const iconLabel = tPages(board.icon ? 'icon.change' : 'icon.add')
  const setIcon = (icon: string | null) =>
    changeIcon.mutate(icon, {
      onError: (error) =>
        notify({ tone: 'error', title: t('board.iconFailed'), description: errorMessage(error) }),
    })

  useEffect(() => onSignedOut(status.kind === 'unauthenticated'), [status.kind, onSignedOut])

  // Leaving with changes on their way asks first.
  const pending = hasPendingWork(status) || uploadProgress !== null
  useEffect(() => {
    if (!pending) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [pending])

  // Every stroke reports a status: the chrome renders again only when what it says changes.
  const onStatus = useCallback(
    (next: SyncStatus) => {
      if (next.kind === 'forbidden') {
        onForbidden(board.id, next.unsent)
        return
      }
      setStatus((current) =>
        current.kind === next.kind && JSON.stringify(current) === JSON.stringify(next)
          ? current
          : next,
      )
    },
    [board.id, onForbidden],
  )
  const onPeople = useCallback((next: BoardPerson[]) => setPeople(next), [])
  const onUploadFailed = useCallback(
    () => notify({ tone: 'error', title: t('upload.failed', { name: t('kind') }) }),
    [notify, t],
  )
  const onPreviewChanged = useCallback(() => {
    void queryClient.invalidateQueries({ queryKey: whiteboardKeys.list(project.id) })
    void queryClient.invalidateQueries({ queryKey: whiteboardKeys.board(board.id) })
  }, [queryClient, project.id, board.id])
  const onDownload = useCallback(
    async (kind: 'png' | 'svg') => {
      try {
        const image = await controlsRef.current?.exportImage(kind)
        if (!image) {
          notify({ title: t('board.exportEmpty') })
          return
        }
        download(image, `${(board.title || t('untitled')).replace(/[\\/:*?"<>|]+/g, ' ')}.${kind}`)
      } catch (error) {
        notify({ tone: 'error', title: t('board.exportFailed'), description: errorMessage(error) })
      }
    },
    [board.title, notify, t],
  )
  const copyLink = () =>
    void navigator.clipboard.writeText(window.location.href).then(
      () => notify({ title: t('board.linkCopied') }),
      () => notify({ tone: 'error', title: t('board.linkCopyFailed') }),
    )
  // Back to drawing after the title: the canvas takes the keyboard again.
  const focusCanvas = () =>
    canvasRef.current?.querySelector<HTMLElement>('.excalidraw-container, .excalidraw')?.focus()

  const editors = people.filter((person) => person.canEdit)
  const presenceLabel =
    editors.length === people.length
      ? tCommon('presence.editing', { count: people.length })
      : editors.length === 0
        ? tCommon('presence.viewing', { count: people.length })
        : tPages('presence.mixed', {
            editing: editors.length,
            viewing: people.length - editors.length,
          })
  const purgeDate = board.trashed_at
    ? shortDate(
        new Date(Date.parse(board.trashed_at) + TRASH_DAYS * 86_400_000).toISOString(),
        i18n.language,
      )
    : ''

  let notice = null
  const floating = 'mx-auto w-full max-w-120 shadow-pop'
  // Saved, saving and connecting are quiet: a reader only hears about trouble.
  const quiet = status.kind === 'saved' || status.kind === 'saving' || status.kind === 'loading'
  if (trashed) {
    notice = (
      <TrashedNotice
        className={floating}
        title={t('notice.trashedTitle')}
        canRestore={mayEdit}
        restoring={restore.isPending}
        purgeDate={purgeDate}
        onRestore={() =>
          restore.mutate(board.id, {
            onSuccess: () => notify({ title: t('trash.restored', { title }) }),
            onError: (error) =>
              notify({
                tone: 'error',
                title: t('trash.restoreFailed'),
                description: errorMessage(error),
              }),
          })
        }
      />
    )
  } else if (status.kind === 'unauthenticated') {
    notice = (
      <SignedOutNotice
        className={floating}
        unsent={status.unsent}
        onReconnect={() => controlsRef.current?.reconnect()}
      />
    )
  } else if (status.kind === 'tooLarge' || status.kind === 'rateLimited') {
    notice = (
      <RefusedNotice
        className={floating}
        status={status}
        onReconnect={() => controlsRef.current?.reconnect()}
      />
    )
  }

  return (
    <>
      {/* The title stands in for the last crumb; the level follows it. */}
      <TopBarSlot slot="level">
        {editable ? (
          <IconPicker
            value={board.icon}
            onChange={setIcon}
            open={iconOpen}
            onOpenChange={setIconOpen}
          >
            <IconButton
              size="xs"
              label={iconLabel}
              icon={
                board.icon ? (
                  <BoardIcon icon={board.icon} className="text-base" />
                ) : (
                  <SmilePlus aria-hidden className={iconSm} />
                )
              }
            />
          </IconPicker>
        ) : null}
        <BoardTitle
          board={board}
          editable={canEdit && !stopped}
          autoFocus={created}
          onDone={focusCanvas}
        />
        {isPersonal ? null : (
          <WhiteboardLevelControl workspace={workspace} board={board} canChange={canEdit} />
        )}
      </TopBarSlot>
      {people.length > 0 ? (
        <TopBarSlot slot="presence">
          <Presence
            people={people.map((person) => ({ name: person.name, userId: person.id }))}
            label={presenceLabel}
            labelClassName="hidden min-[1240px]:inline"
          />
        </TopBarSlot>
      ) : null}
      <TopBarSlot slot="actions">
        {/* Readers have nothing to save: the view-only note says it, unless something went wrong. */}
        {canEdit || trashed || !quiet ? (
          <span className="mr-1 hidden items-center text-xs text-fg-subtle sm:flex">
            <SyncIndicator status={status} readOnly={!canEdit} uploadProgress={uploadProgress} />
          </span>
        ) : null}
        <IconButton label={t('board.copyLink')} icon={<Link2 aria-hidden />} onClick={copyLink} />
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton label={t('board.actions')} icon={<Ellipsis aria-hidden />} />
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="end"
            onCloseAutoFocus={(event) => {
              if (!iconFromMenu.current) return
              iconFromMenu.current = false
              event.preventDefault()
              setIconOpen(true)
            }}
          >
            {editable ? (
              <DropdownMenuItem
                icon={<SmilePlus aria-hidden />}
                onSelect={() => {
                  iconFromMenu.current = true
                }}
              >
                {iconLabel}
              </DropdownMenuItem>
            ) : null}
            <ShowInGraphItem type="whiteboard" id={board.id} />
            <DropdownMenuSeparator />
            <DropdownMenuItem
              icon={<FileImage aria-hidden />}
              onSelect={() => void onDownload('png')}
            >
              {t('board.exportPng')}
            </DropdownMenuItem>
            <DropdownMenuItem
              icon={<Download aria-hidden />}
              onSelect={() => void onDownload('svg')}
            >
              {t('board.exportSvg')}
            </DropdownMenuItem>
            {canEdit ? (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  icon={<FolderInput aria-hidden />}
                  onSelect={() => setMoving(true)}
                >
                  {t('tree.moveTo')}
                </DropdownMenuItem>
                <DropdownMenuItem
                  icon={<Trash2 aria-hidden />}
                  onSelect={() => actions.trashWhiteboard(board)}
                >
                  {t('tree.trash')}
                </DropdownMenuItem>
              </>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      </TopBarSlot>

      <ToolPage>
        {/* ⌘K opens the app's palette here too, rather than Excalidraw's link editor. */}
        <div
          ref={canvasRef}
          className="relative min-h-0 flex-1"
          onKeyDownCapture={(event) => {
            const mod = event.metaKey || event.ctrlKey
            if (!mod || event.altKey || event.key.toLowerCase() !== 'k') return
            event.preventDefault()
            event.stopPropagation()
            openCommandPalette()
          }}
        >
          {WhiteboardCanvas && (
            <WhiteboardCanvas
              key={trashed ? 'snapshot' : 'live'}
              whiteboardId={board.id}
              hasPreview={board.has_preview}
              snapshot={trashed}
              autoFocus={!created && !iconOpen}
              user={{ id: me.user.id, name: me.user.name }}
              canEdit={canEdit}
              editable={editable}
              onStatus={onStatus}
              onPeople={onPeople}
              onUploadProgress={setUploadProgress}
              onUploadFailed={onUploadFailed}
              onPreviewChanged={onPreviewChanged}
              onDownload={onDownload}
              controlsRef={controlsRef}
              onOpenCard={setPeek}
            />
          )}
          {canvasError ? (
            <LazyLoadError error={canvasError} />
          ) : (
            <CanvasLoading label={t('board.opening')} hidden={status.kind !== 'loading'} />
          )}
          {/* Readers have no toolbar: the note takes its place, top centre. */}
          {notice ? (
            <div className="pointer-events-none absolute inset-x-0 top-4 z-10 px-4 [&>*]:pointer-events-auto">
              {notice}
            </div>
          ) : !canEdit && !trashed && !stopped ? (
            <ViewOnlyNote />
          ) : null}
        </div>
      </ToolPage>

      {peek ? (
        <Suspense fallback={null}>
          <CardPeek
            key={peek.id}
            target={peek}
            workspace={workspace}
            onClose={() => {
              setPeek(null)
              // What was written beside the board shows on its card.
              void queryClient.invalidateQueries({ queryKey: whiteboardKeys.cards(board.id) })
            }}
          />
        </Suspense>
      ) : null}
      {moving ? (
        <MoveWhiteboardDialog
          workspace={workspace}
          project={project}
          board={board}
          onClose={() => setMoving(false)}
        />
      ) : null}
    </>
  )
}

/** A calm word for readers: they look, the others draw. Floats where the toolbar would be. */
function ViewOnlyNote() {
  const { t } = useTranslation('whiteboards')
  return (
    <Tooltip content={t('board.viewOnlyHelp')}>
      <span
        tabIndex={0}
        className="glass absolute top-4 left-1/2 z-10 inline-flex h-9 -translate-x-1/2 items-center gap-1.5 rounded-lg px-3 text-xs font-medium text-fg-muted anim-fade focus-visible:shadow-focus focus-visible:outline-none"
      >
        <Eye aria-hidden className={iconXs} />
        {t('board.viewOnly')}
      </span>
    </Tooltip>
  )
}

/** Over the canvas until the board has arrived, then fades away. */
function CanvasLoading({ label, hidden = false }: { label: string; hidden?: boolean }) {
  return (
    <div
      aria-hidden={hidden}
      className={cn(
        'absolute inset-0 z-20 grid place-items-center bg-surface transition-[opacity,visibility] duration-(--duration-base) ease-out motion-reduce:transition-none',
        hidden && 'invisible opacity-0',
      )}
    >
      <span className="inline-flex items-center gap-2 text-sm text-fg-subtle">
        <Spinner className="size-3.5" />
        {label}
      </span>
    </div>
  )
}

function BoardSkeleton() {
  const { t } = useTranslation('whiteboards')
  return (
    <ToolPage className="items-center pt-4">
      <span aria-busy className="sr-only">
        {t('board.loading')}
      </span>
      <Skeleton className="h-12 w-[min(32rem,calc(100%-2rem))] rounded-lg" />
    </ToolPage>
  )
}

/** The board is gone, or out of reach: says so without telling whether it exists. */
function BoardGone({ projectHref }: { projectHref?: string }) {
  const { t } = useTranslation('whiteboards')
  return (
    <div className="px-5 py-10 sm:px-12">
      <EmptyState
        titleAs="h2"
        title={t('gone.title')}
        description={t('gone.body')}
        actions={
          projectHref ? (
            <Button asChild variant="primary">
              <Link to={projectHref}>{t('gone.back')}</Link>
            </Button>
          ) : undefined
        }
      />
    </div>
  )
}

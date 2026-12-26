import type { Schemas } from '@/api/client'
import { MoveAudience } from '@/components/AudienceGain'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  CodeXml,
  Ellipsis,
  FilePlus,
  Files,
  FileUp,
  FolderInput,
  PencilLine,
  Plus,
  Table2,
  Trash2,
} from 'lucide-react'
import { useState } from 'react'
import type { DragEvent, KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { OpenBesideItem } from '@/features/beside/OpenBesideItem'
import { Link, useLocation, useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import type { Project, Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { importPaths } from '@/features/imports/paths'
import {
  previewWhiteboardMove,
  useMoveWhiteboard,
  useWhiteboard,
  useWhiteboards,
} from '@/features/whiteboards/api'
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { MoveWhiteboardDialog } from '@/features/whiteboards/MoveWhiteboardDialog'
import { whiteboardIdIn, whiteboardPaths } from '@/features/whiteboards/paths'
import { BoardRenameField } from '@/features/whiteboards/tree/BoardRenameField'
import { WhiteboardRows } from '@/features/whiteboards/tree/WhiteboardRows'
import { useWhiteboardActions } from '@/features/whiteboards/useWhiteboardActions'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  isPageNode,
  usePage,
  usePageChildren,
  useMovePage,
  previewMove,
  siteOfflineOf,
  useUpdatePage,
  wideningOf,
} from '../api'
import type { MoveTarget, PageNode, WhiteboardNode } from '../api'
import { DuplicateItems } from '../DuplicateItems'
import { LockKeyhole } from 'lucide-react'
import { PageIcon } from '../PageIcon'
import { pagePaths } from '../paths'
import { pageIdIn, usePageActions } from '../usePageActions'
import { canEditIn } from '../roles'
import { useOpenTemplateGallery } from '../templates/galleryContext'
import { FavouriteMenuItem, useFavouriteControls } from '@/features/sidebar/FavouriteControls'
import { isProjectCurrent } from '@/features/sidebar/places'
import { useArrangeSlot } from '@/features/sidebar/slot'
import { dropPosition, dropTarget, stepTarget } from './drop'
import type { DropPosition, DropRow } from './drop'
import { FilesStaying, MoveDialog, SiteGoingOffline } from './MoveDialog'

// Long lists open a page of rows at a time.
const BATCH = 50
const INDENT = 20
// Where the first level of pages starts, a step in from its project.
const BASE = 32

type Dragged = DropRow & { title: string }

// The page or whiteboard being dragged, shared by the trees of every project.
let dragging: Dragged | null = null

/** Starts dragging a row of the tree, or a whiteboard at the top level of a project. */
export function startDragging(row: Dragged, event: DragEvent) {
  dragging = row
  // Moved within a tree, put on a whiteboard as a card (a copy): the browser drops
  // nowhere the effect asked for is not allowed.
  event.dataTransfer.effectAllowed = 'copyMove'
  event.dataTransfer.setData('text/plain', row.title)
}

export function stopDragging() {
  dragging = null
}

/** The page, database or whiteboard being dragged from a tree, for a board to drop as a card. */
export function draggedRow(): { id: string; kind?: DropRow['kind'] } | null {
  return dragging
}

/** What moves: a page, or a whiteboard (always a leaf). */
interface Moving {
  id: string
  title: string
  has_children?: boolean
  kind?: DropRow['kind']
}

/** A row of the sidebar tree; other kinds of content in a project use it too. */
export const rowClasses = cn(
  'group/row relative flex h-(--row-height) items-center gap-2 rounded-sm pr-1',
  '[content-visibility:auto] [contain-intrinsic-block-size:var(--row-height)]',
  'text-sm font-medium whitespace-nowrap text-fg-muted',
  'transition-colors duration-(--duration-fast) ease-out hover:bg-canvas-hover hover:text-fg',
  'has-[a[aria-current=page]]:bg-glass-selected has-[a[aria-current=page]]:font-semibold has-[a[aria-current=page]]:text-fg has-[a[aria-current=page]]:shadow-lifted',
)
// Shown on hover and while the row has keyboard focus, so Tab reaches them; always on touch screens.
export const hoverActions =
  'hidden shrink-0 items-center gap-px group-focus-within/row:flex group-hover/row:flex has-[[data-state=open]]:flex [@media(hover:none)]:flex'
export const ghostOnCanvas = 'size-6 pointer-coarse:size-8 hover:not-disabled:bg-canvas-hover'

const dropClasses: Record<DropPosition, string> = {
  before:
    'before:absolute before:inset-x-1 before:-top-px before:h-0.5 before:rounded-full before:bg-secondary',
  after:
    'after:absolute after:inset-x-1 after:-bottom-px after:h-0.5 after:rounded-full after:bg-secondary',
  inside: 'border-secondary bg-secondary-soft',
}

interface WideningMove {
  page: Moving
  target: MoveTarget
  /** Who gains access and which files stay, for a move to another project. */
  change: Schemas['ContentMoveChange'] | null
  /** The published site whose start page this move takes elsewhere. */
  site: string | null
}

interface TreeContext {
  workspace: Workspace
  project: Project
  canEdit: boolean
  activeId: string | null
  /** Pages open in the tree: explicit choices, else the ancestors of the open page. */
  isOpen: (id: string) => boolean
  setOpen: (id: string, open: boolean) => void
  actions: ReturnType<typeof usePageActions>
  move: (item: Moving, target: MoveTarget) => void
  openMoveDialog: (page: PageNode) => void
  openBoardMoveDialog: (board: WhiteboardNode) => void
  boards: ReturnType<typeof useWhiteboardActions>
  /** The project shows other rows, so it is not empty without pages. */
  hasOtherRows: boolean
}

/** Something else to create from the "+" of a project, next to a page. */
export interface NewItem {
  id: string
  label: string
  icon: ReactNode
  onSelect: () => void
}

/** A project in the sidebar with its pages: lazily loaded, editable and reorderable. */
export function ProjectPageTree({
  workspace,
  project,
  pathname,
  newItems = [],
  marker,
}: {
  workspace: Workspace
  project: Project
  pathname: string
  /** A quiet mark after the project's name, such as a source that needs attention. */
  marker?: ReactNode
  /** More things to create in the project: the "+" then opens a menu. */
  newItems?: NewItem[]
}) {
  const { t } = useTranslation('pages')
  const { t: tImports } = useTranslation('imports')
  const navigate = useNavigate()
  const { t: tDb } = useTranslation('databases')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const openGallery = useOpenTemplateGallery()
  const href = paths.project(workspace.slug, project.slug)
  const inside = pathname === href || pathname.startsWith(`${href}/`)
  const activeId = inside ? pageIdIn(pathname) : null
  const canEdit = canEditIn(project)
  const actions = usePageActions(workspace, project)
  const moveMutation = useMovePage()
  const moveBoard = useMoveWhiteboard()
  const boards = useWhiteboardActions(workspace, project)
  const active = usePage(activeId ?? undefined)
  const activeBoard = useWhiteboard(inside ? (whiteboardIdIn(pathname) ?? undefined) : undefined)
  // The sidebar's own handle and "…" for the project row: reorder and hide.
  const arrange = useArrangeSlot()

  const [expanded, setExpanded] = useState<boolean | null>(null)
  const [choices, setChoices] = useState<Map<string, boolean>>(() => new Map())
  const [moving, setMoving] = useState<PageNode | null>(null)
  const [movingBoard, setMovingBoard] = useState<WhiteboardNode | null>(null)
  const [dropping, setDropping] = useState(false)
  const [widening, setWidening] = useState<WideningMove | null>(null)
  // Opening a page of this project opens the project in the tree again.
  const [seenActive, setSeenActive] = useState(activeId)
  if (activeId !== seenActive) {
    setSeenActive(activeId)
    if (activeId) setExpanded(true)
  }
  const projectOpen = expanded ?? inside
  const whiteboards = useWhiteboards(project.id, projectOpen || inside)
  const topLevelBoards = whiteboards.data?.filter((board) => !board.parent_page_id) ?? []

  const breadcrumbs = active.data?.breadcrumbs ?? activeBoard.data?.breadcrumbs ?? []
  const ancestors = new Set(breadcrumbs.map((crumb) => crumb.id))
  const context: TreeContext = {
    workspace,
    project,
    canEdit,
    activeId,
    isOpen: (id) => choices.get(id) ?? ancestors.has(id),
    setOpen: (id, open) => setChoices((current) => new Map(current).set(id, open)),
    actions,
    move: (item, target) => {
      const failed = (error: unknown) =>
        notify({
          tone: 'error',
          title: t('move.failed', { title: item.title || t('untitled') }),
          description: errorMessage(error),
        })
      const isBoard = item.kind === 'whiteboard'
      // A site the preview did not show going offline is shown now, to confirm.
      const refused = (error: unknown) => {
        const site = siteOfflineOf(error)
        const change = wideningOf(error)
        // Inside a page shared with guests, they gain it: said even in the same project.
        if (site || change) setWidening({ page: item, target, change, site })
        else failed(error)
      }
      const apply = () =>
        isBoard
          ? moveBoard.mutate({ whiteboardId: item.id, target }, { onError: failed })
          : moveMutation.mutate({ pageId: item.id, target }, { onError: refused })
      if (!target.projectId) {
        apply()
        return
      }
      // Into another project: when somebody gains access, they are shown before it moves.
      const preview = isBoard ? previewWhiteboardMove : previewMove
      // Files that stay behind are named first too.
      preview(item.id, target).then((outcome) => {
        const change = outcome.move_change ?? null
        const site = ('site_offline' in outcome ? outcome.site_offline : null) ?? null
        if (change && (change.widening || change.files_staying.length > 0 || site))
          setWidening({ page: item, target, change, site })
        else apply()
      }, failed)
    },
    openMoveDialog: setMoving,
    openBoardMoveDialog: setMovingBoard,
    boards,
    hasOtherRows: whiteboards.isPending || topLevelBoards.length > 0,
  }

  const branchId = `project-${project.id}-pages`
  const Chevron = projectOpen ? ChevronDown : ChevronRight

  function onProjectDragOver(event: DragEvent) {
    if (!dragging || !canEdit || (dragging.projectId === project.id && !dragging.parentId)) return
    event.preventDefault()
    setDropping(true)
  }

  function onProjectDrop(event: DragEvent) {
    setDropping(false)
    const source = dragging
    if (!source || !canEdit) return
    event.preventDefault()
    context.move(source, {
      projectId: source.projectId !== project.id ? project.id : undefined,
      parentId: null,
      beforeId: null,
    })
  }

  return (
    <div className="min-w-0">
      <div
        className={cn(rowClasses, 'pl-0 font-semibold text-fg', dropping && dropClasses.inside)}
        onDragOver={onProjectDragOver}
        onDragLeave={() => setDropping(false)}
        onDrop={onProjectDrop}
        {...arrange?.rowProps}
      >
        <button
          type="button"
          aria-expanded={projectOpen}
          aria-controls={branchId}
          aria-label={t(projectOpen ? 'tree.collapse' : 'tree.expand', { name: project.name })}
          onClick={() => setExpanded(!projectOpen)}
          className="grid h-full w-6 shrink-0 cursor-pointer place-items-center rounded-sm text-fg-subtle hover:text-fg"
        >
          <Chevron aria-hidden className="size-3.5" />
        </button>
        <Link
          to={href}
          aria-current={isProjectCurrent(pathname, href) ? 'page' : undefined}
          className="-ml-1.5 flex min-w-0 flex-1 items-center gap-2 self-stretch outline-offset-[-2px]"
          {...arrange?.handle}
        >
          <Avatar name={project.name} icon={project.icon} size="xs" shape="square" decorative />
          <span className="min-w-0 flex-1 truncate">{project.name}</span>
        </Link>
        {marker}
        {canEdit || arrange?.menu ? (
          // On touch screens the project's actions stay in view: nothing hovers there.
          <span className={hoverActions}>
            {arrange?.menu}
            {canEdit ? (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <IconButton
                    size="xs"
                    label={t('tree.addTo', { name: project.name })}
                    icon={<Plus aria-hidden className={iconSm} />}
                    disabled={actions.creating}
                    className={ghostOnCanvas}
                  />
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="min-w-44">
                  <DropdownMenuItem
                    icon={<FilePlus aria-hidden />}
                    disabled={actions.creating}
                    onSelect={() => {
                      setExpanded(true)
                      actions.createPage(null)
                    }}
                  >
                    {t('project.newPage')}
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    icon={<CodeXml aria-hidden />}
                    disabled={actions.creating}
                    onSelect={() => {
                      setExpanded(true)
                      actions.createHtmlPage(null)
                    }}
                  >
                    {t('html.new')}
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    icon={<Files aria-hidden />}
                    onSelect={() => openGallery('page', project)}
                  >
                    {t('templates.newPage')}
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    icon={<Table2 aria-hidden />}
                    onSelect={() => {
                      setExpanded(true)
                      openGallery('database', project)
                    }}
                  >
                    {tDb('tree.newDatabase')}
                  </DropdownMenuItem>
                  {newItems.map((item) => (
                    <DropdownMenuItem
                      key={item.id}
                      icon={item.icon}
                      onSelect={() => {
                        setExpanded(true)
                        item.onSelect()
                      }}
                    >
                      {item.label}
                    </DropdownMenuItem>
                  ))}
                  <DropdownMenuItem
                    icon={<FileUp aria-hidden />}
                    onSelect={() => void navigate(importPaths.start(workspace.slug, project.slug))}
                  >
                    {tImports('entry.intoProject')}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            ) : null}
          </span>
        ) : null}
      </div>
      {projectOpen ? (
        <div id={branchId}>
          <PageList context={context} parentId={null} depth={0} ancestorIds={[]} />
          <WhiteboardRows
            workspace={workspace}
            project={project}
            pathname={pathname}
            boards={topLevelBoards}
          />
        </div>
      ) : null}
      <ConfirmDialog
        open={widening !== null}
        onOpenChange={(open) => {
          if (!open) {
            moveMutation.reset()
            moveBoard.reset()
            setWidening(null)
          }
        }}
        title={t('move.title', { title: widening?.page.title || t('untitled') })}
        confirmLabel={
          widening?.change?.widening ? tCommon('widening.confirmMove') : t('move.submit')
        }
        pending={moveMutation.isPending || moveBoard.isPending}
        error={moveMutation.error ?? moveBoard.error}
        onConfirm={() => {
          if (!widening) return
          const done = { onSuccess: () => setWidening(null) }
          const confirmWidening = Boolean(widening.change?.widening)
          if (widening.page.kind === 'whiteboard') {
            moveBoard.mutate(
              { whiteboardId: widening.page.id, target: widening.target, confirmWidening },
              done,
            )
          } else {
            moveMutation.mutate(
              {
                pageId: widening.page.id,
                target: widening.target,
                confirmWidening,
                confirmSiteOffline: Boolean(widening.site),
              },
              {
                ...done,
                // The site went offline-bound since the preview: show it, then confirm again.
                onError: (error) => {
                  const site = siteOfflineOf(error)
                  if (site) setWidening({ ...widening, change: wideningOf(error), site })
                },
              },
            )
          }
        }}
      >
        {widening?.change?.widening ? (
          <MoveAudience
            workspaceId={workspace.id}
            change={widening.change}
            what={tCommon(
              widening.page.kind === 'whiteboard'
                ? 'widening.thisBoard'
                : widening.page.has_children
                  ? 'widening.thesePages'
                  : 'widening.thisPage',
            )}
            loading={false}
            error={undefined}
          />
        ) : null}
        {widening ? <FilesStaying workspaceId={workspace.id} change={widening.change} /> : null}
        {widening ? (
          <SiteGoingOffline
            projectId={widening.change?.from_project_id ?? project.id}
            site={widening.site}
          />
        ) : null}
      </ConfirmDialog>
      {moving ? (
        <MoveDialog
          workspace={workspace}
          project={project}
          page={moving}
          onClose={() => setMoving(null)}
        />
      ) : null}
      {movingBoard ? (
        <MoveWhiteboardDialog
          workspace={workspace}
          project={project}
          board={{
            id: movingBoard.id,
            title: movingBoard.title,
            parent_page_id: movingBoard.parent_id,
            level_rank: movingBoard.level_rank,
          }}
          onClose={() => setMovingBoard(null)}
        />
      ) : null}
    </div>
  )
}

function PageList({
  context,
  parentId,
  depth,
  ancestorIds,
}: {
  context: TreeContext
  parentId: string | null
  depth: number
  ancestorIds: string[]
}) {
  const { t } = useTranslation('pages')
  const children = usePageChildren(context.project.id, parentId)
  const [shown, setShown] = useState(BATCH)
  const guide = BASE - 10 + depth * INDENT

  if (children.isPending) {
    return (
      <div aria-busy className="grid gap-3 py-2" style={{ paddingLeft: guide + 10 }}>
        <span className="sr-only">{t('tree.loading')}</span>
        <Skeleton className="w-3/4" />
      </div>
    )
  }
  if (children.isError) {
    return (
      <p className="py-1 pr-2 text-xs text-danger-text" style={{ paddingLeft: guide + 10 }}>
        {t('tree.loadFailed')}{' '}
        <button
          type="button"
          onClick={() => void children.refetch()}
          className="cursor-pointer font-semibold underline-offset-2 hover:underline"
        >
          {t('tree.retry')}
        </button>
      </p>
    )
  }

  const pages = children.data
  if (pages.length === 0) {
    if (parentId !== null || context.hasOtherRows) return null
    return (
      <p className="py-1 pr-2 text-xs text-fg-subtle" style={{ paddingLeft: guide + 10 }}>
        {t('tree.empty')}
      </p>
    )
  }

  // Sub-pages and whiteboards share one order under a page.
  const siblingIds = pages.map((page) => page.id)
  return (
    <div className="relative">
      {pages
        .slice(0, shown)
        .map((page, index) =>
          isPageNode(page) ? (
            <PageRow
              key={page.id}
              context={context}
              page={page}
              depth={depth}
              ancestorIds={ancestorIds}
              nextSiblingId={pages[index + 1]?.id ?? null}
              siblingIds={siblingIds}
            />
          ) : (
            <BoardRow
              key={page.id}
              context={context}
              board={page}
              depth={depth}
              ancestorIds={ancestorIds}
              nextSiblingId={pages[index + 1]?.id ?? null}
              siblingIds={siblingIds}
            />
          ),
        )}
      {pages.length > shown ? (
        <button
          type="button"
          onClick={() => setShown((count) => count + BATCH)}
          className="block h-(--row-height) w-full cursor-pointer rounded-sm pr-2 text-left text-xs font-medium text-fg-subtle hover:bg-canvas-hover hover:text-fg"
          style={{ paddingLeft: guide + 10 }}
        >
          {t('tree.showMore', { count: Math.min(BATCH, pages.length - shown) })}
        </button>
      ) : null}
    </div>
  )
}

/** A whiteboard nested under a page: a leaf that moves among the page's children like a page. */
function BoardRow({
  context,
  board,
  depth,
  ancestorIds,
  nextSiblingId,
  siblingIds,
}: {
  context: TreeContext
  board: WhiteboardNode
  depth: number
  ancestorIds: string[]
  nextSiblingId: string | null
  siblingIds: string[]
}) {
  const { t } = useTranslation('whiteboards')
  const { t: tPages } = useTranslation('pages')
  const { pathname } = useLocation()
  const { workspace, project, canEdit } = context
  const [renaming, setRenaming] = useState(false)
  const [drop, setDrop] = useState<DropPosition | null>(null)
  const title = board.title || t('untitled')
  const place: DropRow = {
    id: board.id,
    projectId: project.id,
    parentId: board.parent_id,
    ancestorIds,
    nextSiblingId,
    kind: 'whiteboard',
  }
  const item: Moving = { id: board.id, title: board.title, kind: 'whiteboard' }
  const index = siblingIds.indexOf(board.id)
  const favourites = useFavouriteControls()

  function onDragOver(event: DragEvent<HTMLDivElement>) {
    if (!dragging || !canEdit) return
    const box = event.currentTarget.getBoundingClientRect()
    // Nothing goes inside a whiteboard: its upper half drops before it, the lower half after.
    const position = event.clientY - box.top < box.height / 2 ? 'before' : 'after'
    if (!dropTarget(dragging, place, position)) {
      setDrop(null)
      return
    }
    event.preventDefault()
    event.dataTransfer.dropEffect = 'move'
    setDrop(position)
  }

  function onDrop(event: DragEvent) {
    const position = drop
    setDrop(null)
    const source = dragging
    if (!source || !position) return
    const target = dropTarget(source, place, position)
    if (!target) return
    event.preventDefault()
    context.move({ id: source.id, title: source.title, kind: source.kind }, target)
  }

  function step(direction: 'up' | 'down') {
    const target = stepTarget(siblingIds, board.id, board.parent_id, direction)
    if (target) context.move(item, target)
  }

  return (
    <div
      className={cn(rowClasses, drop && dropClasses[drop])}
      style={{ paddingLeft: BASE + depth * INDENT }}
      onDragOver={onDragOver}
      onDragLeave={() => setDrop(null)}
      onDrop={onDrop}
      onDragEnd={stopDragging}
    >
      <BoardIcon
        icon={board.icon}
        className="text-fg-subtle group-has-[a[aria-current=page]]/row:text-secondary-text"
      />
      {renaming ? (
        <BoardRenameField board={board} onDone={() => setRenaming(false)} />
      ) : (
        <Link
          to={whiteboardPaths.board(workspace.slug, project.slug, board.id)}
          aria-current={board.id === whiteboardIdIn(pathname) ? 'page' : undefined}
          draggable={canEdit}
          onDragStart={(event) => startDragging({ ...place, title: board.title }, event)}
          className={cn(
            'min-w-0 flex-1 self-stretch truncate leading-(--row-height) outline-offset-[-2px]',
            !board.title && 'text-fg-subtle',
          )}
        >
          {title}
        </Link>
      )}
      {(canEdit || favourites) && !renaming ? (
        <span className={hoverActions}>
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton
                size="xs"
                label={t('tree.actions', { title })}
                icon={<Ellipsis aria-hidden className={iconSm} />}
                className={ghostOnCanvas}
              />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start">
              <FavouriteMenuItem
                target={{ kind: 'whiteboard', target_id: board.id }}
                name={title}
              />
              <OpenBesideItem
                path={whiteboardPaths.board(workspace.slug, project.slug, board.id)}
              />
              {canEdit ? (
                <>
                  {favourites ? <DropdownMenuSeparator /> : null}
                  <DropdownMenuItem
                    icon={<PencilLine aria-hidden />}
                    onSelect={() => setRenaming(true)}
                  >
                    {t('tree.rename')}
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    icon={<ArrowUp aria-hidden />}
                    disabled={index <= 0}
                    onSelect={() => step('up')}
                  >
                    {tPages('tree.moveUp')}
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    icon={<ArrowDown aria-hidden />}
                    disabled={index === siblingIds.length - 1}
                    onSelect={() => step('down')}
                  >
                    {tPages('tree.moveDown')}
                  </DropdownMenuItem>
                  <DropdownMenuItem
                    icon={<FolderInput aria-hidden />}
                    onSelect={() => context.openBoardMoveDialog(board)}
                  >
                    {t('tree.moveTo')}
                  </DropdownMenuItem>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    icon={<Trash2 aria-hidden />}
                    onSelect={() => context.boards.trashWhiteboard(board)}
                  >
                    {t('tree.trash')}
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        </span>
      ) : null}
    </div>
  )
}

function PageRow({
  context,
  page,
  depth,
  ancestorIds,
  nextSiblingId,
  siblingIds,
}: {
  context: TreeContext
  page: PageNode
  depth: number
  ancestorIds: string[]
  nextSiblingId: string | null
  siblingIds: string[]
}) {
  const { t } = useTranslation('pages')
  const { t: tImports } = useTranslation('imports')
  const navigate = useNavigate()
  const { workspace, project, canEdit, activeId, actions } = context
  const [renaming, setRenaming] = useState(false)
  const [drop, setDrop] = useState<DropPosition | null>(null)
  // The rows of a database are not listed in the tree, and only rows go inside it.
  const isDatabase = page.kind === 'database'
  const hasChildren = page.has_children && !isDatabase
  const open = hasChildren && context.isOpen(page.id)
  const title = page.title || t('untitled')
  const indent = BASE + depth * INDENT
  const place: DropRow = {
    id: page.id,
    projectId: project.id,
    parentId: page.parent_id,
    ancestorIds,
    nextSiblingId,
    kind: isDatabase ? 'database' : 'page',
  }

  function onDragOver(event: DragEvent<HTMLDivElement>) {
    if (!dragging || !canEdit) return
    const box = event.currentTarget.getBoundingClientRect()
    const position = dropPosition(event.clientY - box.top, box.height)
    if (!dropTarget(dragging, place, position)) {
      setDrop(null)
      return
    }
    event.preventDefault()
    event.dataTransfer.dropEffect = 'move'
    setDrop(position)
  }

  function onDrop(event: DragEvent) {
    const position = drop
    setDrop(null)
    const source = dragging
    if (!source || !position) return
    const target = dropTarget(source, place, position)
    if (!target) return
    event.preventDefault()
    if (position === 'inside') context.setOpen(page.id, true)
    context.move({ id: source.id, title: source.title, kind: source.kind }, target)
  }

  function step(direction: 'up' | 'down') {
    const target = stepTarget(siblingIds, page.id, page.parent_id, direction)
    if (target)
      context.move({ id: page.id, title: page.title, has_children: page.has_children }, target)
  }

  function onKeyDown(event: KeyboardEvent) {
    if (!hasChildren) return
    if (event.key === 'ArrowRight' && !open) {
      event.preventDefault()
      context.setOpen(page.id, true)
    } else if (event.key === 'ArrowLeft' && open) {
      event.preventDefault()
      context.setOpen(page.id, false)
    }
  }

  const Chevron = open ? ChevronDown : ChevronRight
  const index = siblingIds.indexOf(page.id)
  const favourites = useFavouriteControls()

  return (
    <>
      <div
        className={cn(rowClasses, drop && dropClasses[drop])}
        style={{ paddingLeft: indent }}
        onDragOver={onDragOver}
        onDragLeave={() => setDrop(null)}
        onDrop={onDrop}
        onDragEnd={stopDragging}
      >
        {hasChildren ? (
          <button
            type="button"
            aria-expanded={open}
            aria-label={t(open ? 'tree.collapse' : 'tree.expand', { name: title })}
            onClick={() => context.setOpen(page.id, !open)}
            className="absolute top-1/2 grid size-4.5 -translate-y-1/2 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-canvas-hover hover:text-fg"
            style={{ left: indent - 20 }}
          >
            <Chevron aria-hidden className="size-3.5" />
          </button>
        ) : null}
        <PageIcon
          kind={page.kind}
          icon={page.icon}
          className="text-fg-subtle group-has-[a[aria-current=page]]/row:text-secondary-text"
        />
        {page.private ? (
          <LockKeyhole aria-label={t('privacy.private')} className="size-3 text-fg-subtle" />
        ) : null}
        {renaming ? (
          <RenameField page={page} onDone={() => setRenaming(false)} />
        ) : (
          <Link
            to={pagePaths.page(workspace.slug, project.slug, page.id)}
            aria-current={page.id === activeId ? 'page' : undefined}
            draggable={canEdit}
            onDragStart={(event) => startDragging({ ...place, title: page.title }, event)}
            onKeyDown={onKeyDown}
            className={cn(
              'min-w-0 flex-1 self-stretch truncate leading-(--row-height) outline-offset-[-2px]',
              !page.title && 'text-fg-subtle',
            )}
          >
            {title}
          </Link>
        )}
        {(canEdit || favourites) && !renaming ? (
          <span className={hoverActions}>
            {isDatabase || !canEdit ? null : (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <IconButton
                    size="xs"
                    label={t('tree.newSubpage', { title })}
                    icon={<Plus aria-hidden className={iconSm} />}
                    disabled={actions.creating || context.boards.creating}
                    className={ghostOnCanvas}
                  />
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="min-w-44">
                  <DropdownMenuItem
                    icon={<LockKeyhole aria-hidden />}
                    onSelect={() => actions.createPage(page.id, true)}
                  >
                    {t('privacy.new')}
                  </DropdownMenuItem>
                  <NewInsideItems context={context} page={page} />
                </DropdownMenuContent>
              </DropdownMenu>
            )}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton
                  size="xs"
                  label={t('tree.actions', { title })}
                  icon={<Ellipsis aria-hidden className={iconSm} />}
                  className={ghostOnCanvas}
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                <FavouriteMenuItem target={{ kind: 'page', target_id: page.id }} name={title} />
                <OpenBesideItem path={pagePaths.page(workspace.slug, project.slug, page.id)} />
                {canEdit ? (
                  <>
                    {favourites ? <DropdownMenuSeparator /> : null}
                    {isDatabase ? null : <NewInsideItems context={context} page={page} />}
                    <DropdownMenuItem
                      icon={<FileUp aria-hidden />}
                      onSelect={() =>
                        void navigate(
                          `${importPaths.start(workspace.slug, project.slug)}?parent=${page.id}`,
                        )
                      }
                    >
                      {tImports('entry.intoPage')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      icon={<PencilLine aria-hidden />}
                      onSelect={() => setRenaming(true)}
                    >
                      {t('tree.rename')}
                    </DropdownMenuItem>
                    <DuplicateItems
                      page={page}
                      onDuplicate={(all) => actions.duplicatePage(page, all)}
                    />
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      icon={<ArrowUp aria-hidden />}
                      disabled={index <= 0}
                      onSelect={() => step('up')}
                    >
                      {t('tree.moveUp')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      icon={<ArrowDown aria-hidden />}
                      disabled={index === siblingIds.length - 1}
                      onSelect={() => step('down')}
                    >
                      {t('tree.moveDown')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      icon={<FolderInput aria-hidden />}
                      onSelect={() => context.openMoveDialog(page)}
                    >
                      {t('tree.moveTo')}
                    </DropdownMenuItem>
                    <DropdownMenuSeparator />
                    <DropdownMenuItem
                      icon={<Trash2 aria-hidden />}
                      onSelect={() => actions.trashPage(page)}
                    >
                      {t('tree.trash')}
                    </DropdownMenuItem>
                  </>
                ) : null}
              </DropdownMenuContent>
            </DropdownMenu>
          </span>
        ) : null}
      </div>
      {open ? (
        <PageList
          context={context}
          parentId={page.id}
          depth={depth + 1}
          ancestorIds={[...ancestorIds, page.id]}
        />
      ) : null}
    </>
  )
}

/** What can be made inside a page: a sub-page, a database or a whiteboard. */
function NewInsideItems({ context, page }: { context: TreeContext; page: PageNode }) {
  const pageId = page.id
  const openGallery = useOpenTemplateGallery()
  const { t } = useTranslation('pages')
  const { t: tDb } = useTranslation('databases')
  const { t: tBoards } = useTranslation('whiteboards')
  const open = () => context.setOpen(pageId, true)
  return (
    <>
      <DropdownMenuItem
        icon={<FilePlus aria-hidden />}
        disabled={context.actions.creating}
        onSelect={() => {
          open()
          context.actions.createPage(pageId)
        }}
      >
        {t('tree.addSubpage')}
      </DropdownMenuItem>
      <DropdownMenuItem
        icon={<CodeXml aria-hidden />}
        disabled={context.actions.creating}
        onSelect={() => {
          open()
          context.actions.createHtmlPage(pageId)
        }}
      >
        {t('html.new')}
      </DropdownMenuItem>
      <DropdownMenuItem
        icon={<Files aria-hidden />}
        onSelect={() => openGallery('page', context.project, page)}
      >
        {t('templates.newPage')}
      </DropdownMenuItem>
      <DropdownMenuItem
        icon={<Table2 aria-hidden />}
        onSelect={() => {
          open()
          openGallery('database', context.project, page)
        }}
      >
        {tDb('tree.addDatabase')}
      </DropdownMenuItem>
      <DropdownMenuItem
        icon={<BoardIcon />}
        disabled={context.boards.creating}
        onSelect={() => {
          open()
          context.boards.createWhiteboard(pageId)
        }}
      >
        {tBoards('tree.addInside')}
      </DropdownMenuItem>
    </>
  )
}

function RenameField({ page, onDone }: { page: PageNode; onDone: () => void }) {
  const { t } = useTranslation('pages')
  const notify = useToast()
  const update = useUpdatePage()
  const [value, setValue] = useState(page.title)

  function save() {
    onDone()
    const title = value.trim()
    if (title === page.title) return
    update.mutate(
      { pageId: page.id, title },
      {
        onError: (error) =>
          notify({ tone: 'error', title: t('rename.failed'), description: errorMessage(error) }),
      },
    )
  }

  return (
    <input
      autoFocus
      aria-label={t('rename.label')}
      value={value}
      maxLength={255}
      placeholder={t('untitled')}
      onChange={(event) => setValue(event.target.value)}
      onFocus={(event) => event.target.select()}
      onBlur={save}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          save()
        } else if (event.key === 'Escape') {
          event.preventDefault()
          onDone()
        }
      }}
      className="h-6 min-w-0 flex-1 rounded-xs border border-border-control bg-surface px-1.5 text-sm font-medium text-fg outline-none focus-visible:border-focus"
    />
  )
}

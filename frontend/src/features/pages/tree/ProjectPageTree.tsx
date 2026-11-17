import type { Schemas } from '@/api/client'
import { MoveAudience } from '@/components/AudienceGain'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import {
  ArrowDown,
  ArrowUp,
  ChevronDown,
  ChevronRight,
  Ellipsis,
  FilePlus,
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
import { BoardIcon } from '@/features/whiteboards/BoardIcon'
import { whiteboardIdIn, whiteboardPaths } from '@/features/whiteboards/paths'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  isPageNode,
  usePage,
  usePageChildren,
  useMovePage,
  previewMove,
  useUpdatePage,
} from '../api'
import type { MoveTarget, PageNode, WhiteboardNode } from '../api'
import { PageIcon } from '../PageIcon'
import { pagePaths } from '../paths'
import { pageIdIn, usePageActions } from '../usePageActions'
import { canEditIn } from '../roles'
import { useCreateDatabase } from '@/features/databases/useCreateDatabase'
import { dropPosition, dropTarget, stepTarget } from './drop'
import type { DropPosition, DropRow } from './drop'
import { MoveDialog } from './MoveDialog'

// Long lists open a page of rows at a time.
const BATCH = 50
const INDENT = 18

// The page being dragged, shared by the trees of every project.
let dragging: (DropRow & { title: string }) | null = null

/** A row of the sidebar tree; other kinds of content in a project use it too. */
export const rowClasses = cn(
  'group/row relative flex h-(--row-height) items-center gap-2 rounded-sm pr-1',
  'text-sm font-medium whitespace-nowrap text-fg-muted',
  'transition-colors duration-(--duration-fast) ease-out hover:bg-canvas-hover hover:text-fg',
  'has-[a[aria-current=page]]:bg-glass-selected has-[a[aria-current=page]]:font-semibold has-[a[aria-current=page]]:text-fg has-[a[aria-current=page]]:shadow-lifted',
)
// Shown on hover and while the row has keyboard focus, so Tab reaches them.
export const hoverActions =
  'hidden items-center gap-px group-focus-within/row:flex group-hover/row:flex has-[[data-state=open]]:flex'
export const ghostOnCanvas = 'size-6 hover:not-disabled:bg-canvas-hover'

const dropClasses: Record<DropPosition, string> = {
  before:
    'before:absolute before:inset-x-1 before:-top-px before:h-0.5 before:rounded-full before:bg-secondary',
  after:
    'after:absolute after:inset-x-1 after:-bottom-px after:h-0.5 after:rounded-full after:bg-secondary',
  inside: 'border-secondary bg-secondary-soft',
}

interface WideningMove {
  page: { id: string; title: string; has_children?: boolean }
  target: MoveTarget
  change: Schemas['ContentMoveChange']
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
  move: (page: { id: string; title: string; has_children?: boolean }, target: MoveTarget) => void
  openMoveDialog: (page: PageNode) => void
  /** The project shows other rows, so it is not empty without pages. */
  hasOtherRows: boolean
  createDatabase: (parentId: string | null) => void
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
  children,
  hasOtherRows = false,
}: {
  workspace: Workspace
  project: Project
  pathname: string
  /** More things to create in the project: the "+" then opens a menu. */
  newItems?: NewItem[]
  /** More rows of the project, under its pages, while it is open. */
  children?: ReactNode
  /** Whether `children` shows any row: the "no pages" hint is left out then. */
  hasOtherRows?: boolean
}) {
  const { t } = useTranslation('pages')
  const { t: tImports } = useTranslation('imports')
  const navigate = useNavigate()
  const { t: tDb } = useTranslation('databases')
  const { t: tCommon } = useTranslation()
  const notify = useToast()
  const databases = useCreateDatabase(workspace)
  const href = paths.project(workspace.slug, project.slug)
  const inside = pathname === href || pathname.startsWith(`${href}/`)
  const activeId = inside ? pageIdIn(pathname) : null
  const canEdit = canEditIn(project)
  const actions = usePageActions(workspace, project)
  const moveMutation = useMovePage()
  const active = usePage(activeId ?? undefined)

  const [expanded, setExpanded] = useState<boolean | null>(null)
  const [choices, setChoices] = useState<Map<string, boolean>>(() => new Map())
  const [moving, setMoving] = useState<PageNode | null>(null)
  const [dropping, setDropping] = useState(false)
  const [widening, setWidening] = useState<WideningMove | null>(null)
  // Opening a page of this project opens the project in the tree again.
  const [seenActive, setSeenActive] = useState(activeId)
  if (activeId !== seenActive) {
    setSeenActive(activeId)
    if (activeId) setExpanded(true)
  }
  const projectOpen = expanded ?? inside

  const ancestors = new Set(active.data?.breadcrumbs.map((crumb) => crumb.id) ?? [])
  const context: TreeContext = {
    workspace,
    project,
    canEdit,
    activeId,
    isOpen: (id) => choices.get(id) ?? ancestors.has(id),
    setOpen: (id, open) => setChoices((current) => new Map(current).set(id, open)),
    actions,
    move: (page, target) => {
      const failed = (error: unknown) =>
        notify({
          tone: 'error',
          title: t('move.failed', { title: page.title || t('untitled') }),
          description: errorMessage(error),
        })
      if (!target.projectId) {
        moveMutation.mutate({ pageId: page.id, target }, { onError: failed })
        return
      }
      // Into another project: when somebody gains access, they are shown before it moves.
      previewMove(page.id, target).then((preview) => {
        if (preview.move_change?.widening)
          setWidening({ page, target, change: preview.move_change })
        else moveMutation.mutate({ pageId: page.id, target }, { onError: failed })
      }, failed)
    },
    openMoveDialog: setMoving,
    hasOtherRows,
    createDatabase: (parentId) => databases.createDatabase(project, parentId),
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
          aria-current={pathname === href ? 'page' : undefined}
          className="-ml-1.5 flex min-w-0 flex-1 items-center gap-2 self-stretch outline-offset-[-2px]"
        >
          <Avatar name={project.name} size="xs" shape="square" decorative />
          <span className="min-w-0 flex-1 truncate">{project.name}</span>
        </Link>
        {canEdit ? (
          <span className={hoverActions}>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton
                  size="xs"
                  label={t('tree.addTo', { name: project.name })}
                  icon={<Plus aria-hidden className={iconSm} />}
                  disabled={actions.creating || databases.creating}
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
                  icon={<Table2 aria-hidden />}
                  onSelect={() => {
                    setExpanded(true)
                    context.createDatabase(null)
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
          </span>
        ) : null}
      </div>
      {projectOpen ? (
        <div id={branchId}>
          <PageList context={context} parentId={null} depth={0} ancestorIds={[]} />
          {children}
        </div>
      ) : null}
      <ConfirmDialog
        open={widening !== null}
        onOpenChange={(open) => {
          if (!open) {
            moveMutation.reset()
            setWidening(null)
          }
        }}
        title={t('move.title', { title: widening?.page.title || t('untitled') })}
        confirmLabel={tCommon('widening.confirmMove')}
        pending={moveMutation.isPending}
        error={moveMutation.error}
        onConfirm={() =>
          widening &&
          moveMutation.mutate(
            { pageId: widening.page.id, target: widening.target, confirmWidening: true },
            { onSuccess: () => setWidening(null) },
          )
        }
      >
        {widening ? (
          <MoveAudience
            workspaceId={workspace.id}
            change={widening.change}
            what={tCommon(widening.page.has_children ? 'widening.thesePages' : 'widening.thisPage')}
            loading={false}
            error={undefined}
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
  const guide = 16 + depth * INDENT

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

  // Whiteboards under a page are leaves: they are not dragged, and nothing is dropped around them.
  const siblingIds = pages.filter(isPageNode).map((page) => page.id)
  return (
    <div className="relative">
      <span
        aria-hidden
        className="pointer-events-none absolute inset-y-0.5 border-l border-border-canvas"
        style={{ left: guide }}
      />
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
              nextSiblingId={pages.slice(index + 1).find(isPageNode)?.id ?? null}
              siblingIds={siblingIds}
            />
          ) : (
            <BoardLeaf key={page.id} context={context} board={page} depth={depth} />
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

/** A whiteboard nested under a page: a leaf that opens the board, without menus or dragging. */
function BoardLeaf({
  context,
  board,
  depth,
}: {
  context: TreeContext
  board: WhiteboardNode
  depth: number
}) {
  const { t } = useTranslation('whiteboards')
  const { pathname } = useLocation()
  const title = board.title || t('untitled')
  return (
    <div className={rowClasses} style={{ paddingLeft: 26 + depth * INDENT }}>
      <BoardIcon className="text-fg-subtle group-has-[a[aria-current=page]]/row:text-fg" />
      <Link
        to={whiteboardPaths.board(context.workspace.slug, context.project.slug, board.id)}
        aria-current={board.id === whiteboardIdIn(pathname) ? 'page' : undefined}
        className={cn(
          'min-w-0 flex-1 self-stretch truncate leading-(--row-height) outline-offset-[-2px]',
          !board.title && 'text-fg-subtle',
        )}
      >
        {title}
      </Link>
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
  const { t: tDb } = useTranslation('databases')
  const { workspace, project, canEdit, activeId, actions } = context
  const [renaming, setRenaming] = useState(false)
  const [drop, setDrop] = useState<DropPosition | null>(null)
  // The rows of a database are not listed in the tree, and only rows go inside it.
  const isDatabase = page.kind === 'database'
  const hasChildren = page.has_children && !isDatabase
  const open = hasChildren && context.isOpen(page.id)
  const title = page.title || t('untitled')
  const indent = 26 + depth * INDENT
  const place: DropRow = {
    id: page.id,
    projectId: project.id,
    parentId: page.parent_id,
    ancestorIds,
    nextSiblingId,
  }

  function onDragStart(event: DragEvent) {
    dragging = { ...place, title: page.title }
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', title)
  }

  function onDragOver(event: DragEvent<HTMLDivElement>) {
    if (!dragging || !canEdit) return
    const box = event.currentTarget.getBoundingClientRect()
    const position = dropPosition(event.clientY - box.top, box.height)
    if ((isDatabase && position === 'inside') || !dropTarget(dragging, place, position)) {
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
    context.move({ id: source.id, title: source.title }, target)
  }

  function step(direction: 'up' | 'down') {
    const target = stepTarget(siblingIds, page.id, page.parent_id, direction)
    if (target) context.move(page, target)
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

  return (
    <>
      <div
        className={cn(rowClasses, drop && dropClasses[drop])}
        style={{ paddingLeft: indent }}
        onDragOver={onDragOver}
        onDragLeave={() => setDrop(null)}
        onDrop={onDrop}
        onDragEnd={() => {
          dragging = null
        }}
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
        {renaming ? (
          <RenameField page={page} onDone={() => setRenaming(false)} />
        ) : (
          <Link
            to={pagePaths.page(workspace.slug, project.slug, page.id)}
            aria-current={page.id === activeId ? 'page' : undefined}
            draggable={canEdit}
            onDragStart={onDragStart}
            onKeyDown={onKeyDown}
            className={cn(
              'min-w-0 flex-1 self-stretch truncate leading-(--row-height) outline-offset-[-2px]',
              !page.title && 'text-fg-subtle',
            )}
          >
            {title}
          </Link>
        )}
        {canEdit && !renaming ? (
          <span className={hoverActions}>
            {isDatabase ? null : (
              <IconButton
                size="xs"
                label={t('tree.newSubpage', { title })}
                icon={<Plus aria-hidden className={iconSm} />}
                onClick={() => {
                  context.setOpen(page.id, true)
                  actions.createPage(page.id)
                }}
                disabled={actions.creating}
                className={ghostOnCanvas}
              />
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
                {isDatabase ? null : (
                  <>
                    <DropdownMenuItem
                      icon={<FilePlus aria-hidden />}
                      onSelect={() => {
                        context.setOpen(page.id, true)
                        actions.createPage(page.id)
                      }}
                    >
                      {t('tree.addSubpage')}
                    </DropdownMenuItem>
                    <DropdownMenuItem
                      icon={<Table2 aria-hidden />}
                      onSelect={() => {
                        context.setOpen(page.id, true)
                        context.createDatabase(page.id)
                      }}
                    >
                      {tDb('tree.addDatabase')}
                    </DropdownMenuItem>
                  </>
                )}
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

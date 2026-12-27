/*
 * A database shown in a page (layout in backend pages/document.py): a
 * `databaseView` block that keeps the database's id and one of its views, or a
 * view of its own that belongs to the page. It draws the same view components as
 * the database's own page, with the view's unsaved filter and the open row kept
 * per block instead of in the address.
 */
import { createReactBlockSpec } from '@blocknote/react'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowUpRight, FileText, Layers, Lock, LockOpen, Plus, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { useReadOnly } from '@/lib/offline'
import { clickedBeside, useOpenBeside } from '@/features/beside/open'
import { useHalf } from '@/features/beside/store'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { databaseKeys, useBlockView } from '@/features/databases/api'
import { Announcer } from '@/features/databases/components/Announcer'
import { DatabaseContext, databaseUndoScope } from '@/features/databases/context'
import type { DatabaseContextValue } from '@/features/databases/context'
import { defaultLeaf, filterNeedsRepair } from '@/features/databases/model/filters'
import {
  isEmptyPageFilter,
  pageConditions,
  withPageFilter,
} from '@/features/databases/model/pageFilter'
import type { PageFilter } from '@/features/databases/model/pageFilter'
import { viewConfig } from '@/features/databases/model/types'
import type {
  Database,
  FilterNode,
  Layout,
  Property,
  Row,
  Sort,
  View,
  ViewConfig,
} from '@/features/databases/model/types'
import { personNameLookup } from '@/features/databases/model/values'
import type { PasteContext } from '@/features/databases/model/values'
import {
  decodeAdhoc,
  effectiveConfig,
  updateAdhoc,
  adhocPatch,
  normalizeAdhoc,
  querySpec,
  visibleProperties,
} from '@/features/databases/model/viewState'
import type { Adhoc } from '@/features/databases/model/viewState'
import {
  OpenRowContext,
  RevealRowContext,
  RowNavigationContext,
  useRowPosition,
  useViewRowOrder,
} from '@/features/databases/row/navigation'
import type { RowOrigin } from '@/features/databases/row/navigation'
import { useDatabaseActions, useFilterSavePending } from '@/features/databases/useDatabaseActions'
import { ViewControlsContext } from '@/features/databases/viewContext'
import type { ViewControls } from '@/features/databases/viewContext'
import { AdhocBar } from '@/features/databases/view/AdhocBar'
import { LayoutBody } from '@/features/databases/view/LayoutBody'
import { Toolbar } from '@/features/databases/view/Toolbar'
import { ThisPageNotice } from '@/features/databases/view/ThisPageNotice'
import { ViewRepairNotice } from '@/features/databases/view/ViewRepairNotice'
import { ViewTabs } from '@/features/databases/view/ViewTabs'
import { pagePaths } from '@/features/pages/paths'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { PageIcon } from '@/features/pages/PageIcon'
import { useMembers } from '@/features/people/api'
import { useInvitedPeople } from '@/features/people/invited'
import { usePage, useRestorePage } from '@/features/pages/api'
import { cn } from '@/lib/cn'
import { useHistoryShortcut } from '@/lib/historyShortcut'
import { useToast } from '@/lib/toast'
import { useHeldPhone } from '@/lib/layout'
import { embedState, ownViewState } from './embedState'
import { EmbeddedRowSurface } from './EmbeddedRowSurface'
import { failureOf, LoadFailed, Removed, Restricted, useHost, useNear, useTarget } from './parts'
import { usePageFilter } from './DatabaseFilterBlock'
import { requestEmbed, useBlockUi } from './state'

const NOTE_SEEN = 'syna.embeds.viewNoteSeen'

export const databaseViewBlockSpec = createReactBlockSpec(
  {
    type: 'databaseView',
    propSchema: {
      databaseId: { default: '' },
      viewId: { default: '' },
    },
    content: 'none',
  },
  {
    // Clicks inside the embed (view tabs, filters, cells) belong to it: the editor must not
    // turn them into a selection of the whole block.
    meta: { selectable: false },
    render: function DatabaseViewRender({ block, editor }) {
      const pageFilter = usePageFilter()
      if (!block.props.databaseId) {
        return <EmptySlot blockId={block.id} editable={editor.isEditable} />
      }
      return (
        <DatabaseEmbed
          blockId={block.id}
          databaseId={block.props.databaseId}
          viewId={block.props.viewId}
          editable={editor.isEditable}
          pageFilter={pageFilter}
          onViewChange={(viewId) => editor.updateBlock(block, { props: { viewId } })}
          onRemove={() => editor.removeBlocks([block])}
        />
      )
    },
    toExternalHTML: function DatabaseViewExternal({ block }) {
      return (
        <p>
          <a href={`/pages/${block.props.databaseId}`}>Database</a>
        </p>
      )
    },
  },
)

export function fetchDatabase(databaseId: string): Promise<Database> {
  return unwrap(
    api.GET('/api/v1/databases/{database_id}', {
      params: { path: { database_id: databaseId } },
    }),
  )
}

interface EmbedProps {
  blockId: string
  databaseId: string
  viewId: string
  editable: boolean
  onViewChange: (viewId: string) => void
  onRemove: () => void
  /** What the filter of the page asks of every view in it. */
  pageFilter?: PageFilter | null
  /** The page the block is in: the owner of the block's own view. */
  pageId?: string
  /** The block's own view, when it shows one. */
  ownView?: View
}

/** A place of a dashboard with nothing in it yet: whoever writes the page chooses what it shows. */
function EmptySlot({ blockId, editable }: { blockId: string; editable: boolean }) {
  const { t } = useTranslation('embeds')
  const hostId = useHost().references?.pageId
  if (!editable || !hostId) return <div contentEditable={false} />
  return (
    <button
      type="button"
      contentEditable={false}
      onClick={() => requestEmbed({ kind: 'pickDatabase', hostId, anchorId: blockId })}
      className="my-1 flex min-h-24 w-full cursor-pointer items-center justify-center gap-2 rounded-lg border border-dashed border-border-strong px-3 text-sm text-fg-muted hover:bg-subtle hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
    >
      <Plus aria-hidden className="size-4 shrink-0" />
      {t('slot.choose')}
    </button>
  )
}

function DatabaseEmbed(props: EmbedProps) {
  const { t } = useTranslation('embeds')
  const host = useHost()
  const notify = useToast()
  const restore = useRestorePage()
  const projects = useProjects(host.workspace?.id)
  const [ref, near] = useNear<HTMLDivElement>()
  const { databaseId, editable } = props
  const database = useTarget(databaseKeys.detail(databaseId), () => fetchDatabase(databaseId), near)
  const listed = host.references?.data?.mentions.find(
    (mention) => mention.page_id === databaseId,
  )?.state
  const state = embedState({
    listed,
    target: database.data ? { trashed: database.data.trashed_at !== null } : undefined,
    failure: database.isPending ? null : failureOf(database.error),
  })
  const expectReference = host.references?.expect
  useEffect(() => {
    if (state === 'available' && !listed) expectReference?.(databaseId)
  }, [databaseId, expectReference, listed, state])
  const project = projects.data?.find((item) => item.id === database.data?.project_id)
  // A view that is not among the database's is the block's own, read on its own.
  const pageId = host.references?.pageId
  const wantsOwn =
    database.data !== undefined &&
    Boolean(props.viewId && pageId) &&
    !database.data.views.some((view) => view.id === props.viewId)
  const ownQuery = useBlockView(props.viewId, near && wantsOwn)
  const ownView =
    wantsOwn && ownQuery.data?.database_id === databaseId && ownQuery.data.page_id === pageId
      ? ownQuery.data
      : undefined
  const own = wantsOwn
    ? ownViewState({
        pending: ownQuery.isPending,
        found: ownView !== undefined,
        failure: failureOf(ownQuery.error),
      })
    : 'fallback'

  let body
  // Not read before it comes near: many blocks on a page don't load all at once.
  if (!near || state === 'loading' || (state === 'available' && !project) || own === 'loading') {
    body = <EmbedSkeleton />
  } else if (state === 'restricted') {
    body = <Restricted />
  } else if (state === 'error') {
    body = <LoadFailed onRetry={() => void database.refetch()} />
  } else if (state === 'available' && own === 'error') {
    // Not the database's first view instead: changes meant for the block's own would go there.
    body = <LoadFailed onRetry={() => void ownQuery.refetch()} />
  } else if (state === 'removed') {
    const mayRestore = database.data !== undefined && roleCanEdit(database.data.role)
    body = (
      <Removed
        title={t('database.removed')}
        restoring={restore.isPending}
        onRestore={
          mayRestore
            ? () =>
                restore.mutate(databaseId, {
                  onSuccess: () => void database.refetch(),
                  onError: (error) =>
                    notify({
                      tone: 'error',
                      title: t('database.restoreFailed'),
                      description: errorMessage(error),
                    }),
                })
            : undefined
        }
        onRemoveBlock={editable ? props.onRemove : undefined}
      />
    )
  } else {
    body = (
      <EmbeddedView
        {...props}
        pageId={pageId}
        ownView={own === 'ready' ? ownView : undefined}
        workspace={host.workspace!}
        project={project!}
        database={database.data!}
        canEditPage={host.canEditPage && editable}
      />
    )
  }

  return (
    <div
      ref={ref}
      className="syna-embed w-full min-w-0 max-w-full py-1"
      data-embed="database"
      contentEditable={false}
      suppressContentEditableWarning
    >
      {body}
    </div>
  )
}

function EmbedSkeleton() {
  const { t } = useTranslation('embeds')
  return (
    <div aria-busy className="grid gap-3 py-1">
      <span className="sr-only">{t('database.loading')}</span>
      <Skeleton className="h-5 w-1/4" />
      <div className="flex gap-3">
        <Skeleton className="w-16" />
        <Skeleton className="w-16" />
      </div>
      <Skeleton className="h-32 rounded-lg" />
    </div>
  )
}

function noteSeen(): boolean {
  try {
    return window.localStorage.getItem(NOTE_SEEN) === '1'
  } catch {
    return true
  }
}

/** A view of a database with its toolbar and rows, as a block shows it; also beside a board. */
export function EmbeddedView({
  blockId,
  viewId: savedViewId,
  pageId,
  ownView,
  workspace,
  project,
  database,
  canEditPage,
  pageFilter,
  onViewChange,
}: EmbedProps & {
  workspace: Workspace
  project: Project
  database: Database
  canEditPage: boolean
}) {
  const { t, i18n } = useTranslation('embeds')
  const { t: tDb } = useTranslation('databases')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const notify = useToast()
  const me = useMe().data!.user
  const hostPage = usePage(pageId).data
  const shownIn = useMemo(
    () => (pageId ? hostPage && { id: hostPage.id, parentId: hostPage.parent_id ?? null } : null),
    [pageId, hostPage],
  )
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  const baseActions = useDatabaseActions(database)
  const [chartSettingsView, setChartSettingsView] = useState<string | null>(null)
  const [ui, setUi] = useBlockUi(blockId)
  const phone = useHeldPhone(Boolean(ui.rowId))
  const away = useReadOnly()
  const canEdit = roleCanEdit(database.role) && database.trashed_at === null && !away
  useHistoryShortcut(databaseUndoScope(database.id), baseActions.historyAction, {
    enabled: canEdit,
  })
  const [scroller, setScroller] = useState<HTMLElement | null>(null)
  const locateScroller = useCallback((block: HTMLDivElement | null) => {
    if (!block) return
    let parent = block.parentElement
    while (parent && !['auto', 'scroll'].includes(getComputedStyle(parent).overflowY)) {
      parent = parent.parentElement
    }
    const pageScroller = document.scrollingElement
    setScroller(parent ?? (pageScroller instanceof HTMLElement ? pageScroller : null))
  }, [])
  const [filterOpen, setFilterOpen] = useState(false)

  // The first change to a view's settings from a page says it is the same view everywhere.
  const ownId = ownView?.id
  const noteChange = useCallback(() => {
    if (noteSeen()) return
    try {
      window.localStorage.setItem(NOTE_SEEN, '1')
    } catch {
      // Without storage the note shows once per block instead.
    }
    setUi({ noted: true })
  }, [setUi])
  const actions = useMemo(
    () => ({
      ...baseActions,
      updateView: (...args: Parameters<typeof baseActions.updateView>) => {
        // The block's own view is not shown anywhere else.
        if (args[0] !== ownId) noteChange()
        return baseActions.updateView(...args)
      },
    }),
    [baseActions, noteChange, ownId],
  )

  // --- People, as the database's page knows them ----------------------------------

  const [learned, setLearned] = useState<Map<string, string>>(() => new Map())
  const {
    choices: invitedPeople,
    learn: learnInvited,
    invited,
    invitedName,
  } = useInvitedPeople(workspace)
  const learnUsers = useCallback(
    (users: { id: string; name: string; invited?: boolean }[]) => {
      learnInvited(users)
      setLearned((current) => {
        if (users.every((user) => current.get(user.id) === user.name)) return current
        const next = new Map(current)
        for (const user of users) next.set(user.id, user.name)
        return next
      })
    },
    [learnInvited],
  )
  const memberList = useMemo(() => members.data ?? [], [members.data])
  const cells = useMemo<PasteContext>(() => {
    const directory = new Map(memberList.map((member) => [member.user_id, member.name]))
    if (workspace.kind === 'personal') directory.set(me.id, me.name)
    return {
      locale: i18n.language,
      userName: (id) =>
        directory.get(id) ?? (id === me.id ? me.name : (invitedName(id) ?? learned.get(id))),
      invited,
      userIdByName: personNameLookup(directory),
    }
  }, [learned, invited, invitedName, memberList, me.id, me.name, workspace.kind, i18n.language])

  // --- The view shown and its unsaved changes, kept per block ----------------------

  const views = database.views
  const wanted = ui.viewId ?? savedViewId
  const view =
    (ownView?.id === wanted ? ownView : undefined) ??
    views.find((item) => item.id === wanted) ??
    views[0]!
  // A view chosen for the page stands alone. A database that lives in the page keeps its tabs,
  // and so does a block whose view is gone.
  const pinned = view.id === savedViewId && database.parent_id !== pageId
  // Settings are saved from a block only by the editors of its page: its own view, and a view
  // of the database by those who also edit the database. Other readers keep changes local.
  const own = Boolean(view.page_id)
  const canManageView = canEditPage && (own ? database.trashed_at === null : canEdit)
  const saved = useMemo(() => viewConfig(view), [view])
  const canEditView = canManageView && !saved.locked
  const draftContext = useMemo(
    () => ({
      filterRevision: view.filter_revision,
      schemaVersion: database.schema_version,
      properties: database.properties,
    }),
    [view.filter_revision, database.schema_version, database.properties],
  )
  const adhoc = useMemo(
    () => normalizeAdhoc(saved, decodeAdhoc(ui.adhoc || null), draftContext),
    [saved, ui.adhoc, draftContext],
  )
  const config = useMemo(() => effectiveConfig(saved, adhoc), [saved, adhoc])
  const internalScroll =
    config.row_limit === null && (view.layout === 'table' || view.layout === 'list')
  const search = ui.search
  const suspended = filterNeedsRepair(saved.filter)
  const shared = useMemo(
    () => pageConditions(pageFilter, database.properties, view, config),
    [pageFilter, database.properties, view, config],
  )
  const spec = useMemo(
    () =>
      withPageFilter(
        querySpec(
          config,
          database.properties,
          search,
          view.id,
          view.filter_revision,
          suspended,
          pageId,
        ),
        shared.leaves,
      ),
    [config, database.properties, search, suspended, view.id, view.filter_revision, pageId, shared],
  )
  const visible = useMemo(
    () => visibleProperties(database.properties, config),
    [database.properties, config],
  )
  const latest = useRef(ui.adhoc)
  useEffect(() => {
    latest.current = ui.adhoc
  }, [ui.adhoc])
  const filterSavePending = useFilterSavePending(database.id, view.id)

  const controls = useMemo<ViewControls>(() => {
    const setAdhoc = (patch: Adhoc) => {
      if ('filter' in patch && actions.isFilterSavePending(view.id)) return
      latest.current = updateAdhoc(saved, latest.current || null, patch, draftContext) ?? ''
      setUi({ adhoc: latest.current })
    }
    const saveConfig = (patch: Partial<ViewConfig>) => {
      if (!canEditView) return
      return actions.updateView(view.id, {
        config: patch,
        ...(patch.filter !== undefined
          ? {
              filter_revision: draftContext.filterRevision,
              schema_version: draftContext.schemaVersion,
            }
          : {}),
      })
    }
    return {
      view,
      saved,
      config,
      adhoc,
      spec,
      visible,
      search,
      setAdhoc,
      saveConfig,
      setSorts: (sorts: Sort[]) => setAdhoc({ sorts }),
      setFilter: (filter: FilterNode | null) => setAdhoc({ filter }),
      addFilter: (propertyId: string) => {
        if (actions.isFilterSavePending(view.id)) return
        const prop = database.properties.find((item) => item.id === propertyId)
        if (!prop) return
        const leaf = defaultLeaf(prop)
        const current = config.filter
        setAdhoc({
          filter: !current
            ? { and: [leaf] }
            : 'and' in current
              ? { and: [...current.and, leaf] }
              : { and: [current, leaf] },
        })
        setFilterOpen(true)
      },
      filterOpen: filterOpen && !filterSavePending,
      filterSavePending,
      setFilterOpen: (open) => {
        if (!open || !actions.isFilterSavePending(view.id)) setFilterOpen(open)
      },
      saveAdhoc: () => {
        if (actions.isFilterSavePending(view.id)) return
        const encoded = latest.current || null
        const patch = adhocPatch(saved, encoded, draftContext)
        if (!patch) return
        if (patch.filter !== undefined) setFilterOpen(false)
        void saveConfig(patch)?.then((updated) => {
          if (updated && latest.current === encoded) {
            latest.current = ''
            setUi({ adhoc: '' })
          }
        })
      },
    }
  }, [
    view,
    saved,
    config,
    adhoc,
    spec,
    visible,
    search,
    canEditView,
    actions,
    database.properties,
    draftContext,
    filterOpen,
    filterSavePending,
    setUi,
  ])

  const half = useHalf()
  const openBeside = useOpenBeside()
  const rowMode = phone ? 'full' : half && config.row_open === 'side' ? 'center' : config.row_open
  const { reportRows, queries, viewRef } = useViewRowOrder()
  const openRow = useCallback(
    (row: Pick<Row, 'id'>, mode: 'peek' | 'page' = 'peek') => {
      if (openBeside && clickedBeside()) {
        openBeside(pagePaths.page(workspace.slug, project.slug, row.id))
        return
      }
      if (mode === 'page' || rowMode === 'full') {
        const params = new URLSearchParams({ v: view.id })
        if (ui.search) params.set('q', ui.search)
        if (latest.current) params.set('a', latest.current)
        const origin: RowOrigin | undefined =
          mode === 'peek' || row.id === ui.rowId || viewRef.current.rowIds.has(row.id)
            ? {
                databaseId: database.id,
                search: params.toString(),
                queries: viewRef.current.queries,
              }
            : undefined
        setUi({ rowId: null })
        void navigate(pagePaths.page(workspace.slug, project.slug, row.id), {
          state: origin ? { rowOrigin: origin } : undefined,
        })
        return
      }
      setUi({ rowId: row.id })
    },
    [
      database.id,
      navigate,
      openBeside,
      project.slug,
      rowMode,
      setUi,
      ui.rowId,
      ui.search,
      view.id,
      viewRef,
      workspace.slug,
    ],
  )
  useEffect(() => {
    if (ui.rowId && rowMode === 'full') openRow({ id: ui.rowId })
  }, [openRow, rowMode, ui.rowId])

  const position = useRowPosition(
    database.id,
    queries,
    rowMode === 'full' ? null : ui.rowId,
    database.properties,
  )
  const stepRow = useCallback(
    (direction: -1 | 1) => {
      const id = direction < 0 ? position.previous : position.next
      if (id) setUi({ rowId: id })
    },
    [position.previous, position.next, setUi],
  )
  const [lastClosed, setLastClosed] = useState<string | null>(null)
  const closeRow = useCallback(() => {
    setLastClosed(ui.rowId)
    setUi({ rowId: null })
  }, [setUi, ui.rowId])
  const activeRow = rowMode === 'side' ? ui.rowId : null
  const revealId = ui.rowId ? activeRow : lastClosed
  const revealRow = useMemo(
    () => (revealId ? { id: revealId, seek: false, restoreFocus: !ui.rowId } : null),
    [revealId, ui.rowId],
  )

  const propertyMap = useMemo(
    () => new Map(database.properties.map((prop) => [prop.id, prop])),
    [database.properties],
  )
  const context = useMemo<DatabaseContextValue>(
    () => ({
      workspace,
      project,
      database,
      canEdit,
      canEditView,
      canManageView,
      shownIn,
      actions,
      me: { id: me.id, name: me.name },
      members: memberList,
      invitedPeople,
      cells,
      openRow,
      learnUsers,
      propertyById: (id: string): Property | undefined => propertyMap.get(id),
    }),
    [
      workspace,
      project,
      database,
      canEdit,
      canEditView,
      canManageView,
      shownIn,
      actions,
      me.id,
      me.name,
      memberList,
      invitedPeople,
      cells,
      openRow,
      learnUsers,
      propertyMap,
    ],
  )

  // Choosing a view saves it in the page for everyone who may change the page.
  const selectView = (id: string) => {
    setChartSettingsView(null)
    setUi({ adhoc: '', search: '' })
    latest.current = ''
    if (canEditPage) {
      setUi({ viewId: null })
      onViewChange(id)
    } else {
      setUi({ viewId: id })
    }
  }

  // A view of the block alone, from the view shown as it is saved, with its unsaved changes.
  const newOwnView = async () => {
    if (!pageId) return
    const changes = adhocPatch(saved, latest.current || null, draftContext) ?? {}
    try {
      const created = await unwrap(
        api.POST('/api/v1/databases/{database_id}/views', {
          params: { path: { database_id: database.id } },
          body: {
            name: view.name,
            layout: view.layout,
            config: changes as Record<string, unknown>,
            page_id: pageId,
            source_view_id: view.id,
            ...(changes.filter !== undefined
              ? {
                  filter_revision: draftContext.filterRevision,
                  schema_version: draftContext.schemaVersion,
                }
              : {}),
          },
        }),
      )
      queryClient.setQueryData(databaseKeys.blockView(created.id), created)
      selectView(created.id)
    } catch (error) {
      notify({ tone: 'error', title: t('picker.newViewFailed'), description: errorMessage(error) })
    }
  }
  const mayOwnView = canEditPage && Boolean(pageId) && database.trashed_at === null

  const href = pagePaths.page(workspace.slug, project.slug, database.id)
  const title = database.title || tDb('untitled')
  const chartSettingsOpen = canEditView && chartSettingsView === view.id

  return (
    <DatabaseContext.Provider value={context}>
      <ViewControlsContext.Provider value={controls}>
        <Announcer>
          <section
            aria-label={own ? view.name : title}
            data-undo-scope={databaseUndoScope(database.id)}
            className="group/embed grid min-w-0 grid-cols-[minmax(0,1fr)]"
          >
            <div className="@container/title">
              <div className="relative flex min-h-8 items-center gap-2">
                <PageIcon kind="database" icon={database.icon} className="text-fg-subtle" />
                {/* The block's own view is named here; one of the database's views is named beside
                  the title of the database, or in its tab when the block has tabs. */}
                {own && canManageView ? (
                  <EmbedTitle
                    key={view.id}
                    name={view.name}
                    onSave={(name) => void actions.updateView(view.id, { name })}
                  />
                ) : (
                  <Link
                    to={href}
                    className="min-w-0 truncate rounded-xs text-lg font-semibold text-fg decoration-border-strong underline-offset-4 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
                  >
                    {own ? view.name : title}
                  </Link>
                )}
                {pinned && !own ? (
                  <span className="min-w-0 truncate text-sm text-fg-subtle">{view.name}</span>
                ) : null}
                {/* Where the column is too narrow for both, the buttons cover the end of the title while
                  they show, instead of taking its room. */}
                <span className="ml-auto flex shrink-0 items-center gap-2 rounded-xs @max-[16rem]/title:absolute @max-[16rem]/title:right-0 @max-[16rem]/title:gap-1 @max-[16rem]/title:pl-1 @max-[16rem]/title:group-focus-within/embed:bg-surface @max-[16rem]/title:group-hover/embed:bg-surface @max-[16rem]/title:pointer-coarse:bg-surface">
                  {/* A block without tabs has no view menu: its own view and its lock are here. */}
                  {pinned && mayOwnView && view.layout !== 'form' ? (
                    <IconButton
                      size="xs"
                      label={own ? tDb('view.useDatabaseViews') : tDb('view.forThisPage')}
                      icon={
                        own ? (
                          <Layers aria-hidden className={iconSm} />
                        ) : (
                          <FileText aria-hidden className={iconSm} />
                        )
                      }
                      onClick={() => (own ? selectView(views[0]!.id) : void newOwnView())}
                      className="text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-focus-within/embed:opacity-100 group-hover/embed:opacity-100 pointer-coarse:opacity-100"
                    />
                  ) : null}
                  {pinned && canManageView && view.layout !== 'form' ? (
                    <IconButton
                      size="xs"
                      label={saved.locked ? tDb('view.unlock') : tDb('view.lock')}
                      icon={
                        saved.locked ? (
                          <Lock aria-hidden className={iconSm} />
                        ) : (
                          <LockOpen aria-hidden className={iconSm} />
                        )
                      }
                      onClick={() =>
                        void actions.updateView(view.id, { config: { locked: !saved.locked } })
                      }
                      className={cn(
                        'text-fg-subtle',
                        !saved.locked &&
                          'opacity-0 transition-opacity duration-(--duration-fast) group-focus-within/embed:opacity-100 group-hover/embed:opacity-100 pointer-coarse:opacity-100',
                      )}
                    />
                  ) : null}
                  <Link
                    to={href}
                    aria-label={t('database.openFull', { title })}
                    title={t('database.openFullShort')}
                    className="grid size-6 place-items-center rounded-xs text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-focus-within/embed:opacity-100 group-hover/embed:opacity-100 hover:bg-muted hover:text-fg focus-visible:shadow-focus focus-visible:outline-none pointer-coarse:opacity-100"
                  >
                    <ArrowUpRight aria-hidden className={iconSm} />
                  </Link>
                </span>
              </div>
            </div>
            {pinned ? null : (
              <ViewTabs
                view={view}
                onSelect={selectView}
                onNewOwnView={
                  mayOwnView && view.layout !== 'form' ? () => void newOwnView() : undefined
                }
                onLeaveOwnView={mayOwnView ? () => selectView(views[0]!.id) : undefined}
              />
            )}
            {view.layout !== 'form' && (
              <>
                <Toolbar
                  embedded
                  chartSettings={{
                    open: chartSettingsOpen,
                    onToggle: () => setChartSettingsView(chartSettingsOpen ? null : view.id),
                  }}
                />
                <ViewRepairNotice key={view.id} />
                {shownIn === undefined ? null : <ThisPageNotice />}
                <AdhocBar />
                {isEmptyPageFilter(pageFilter) ? null : (
                  <div className="pb-1 text-xs text-fg-subtle">
                    {shared.on.length
                      ? t('filter.follows', {
                          names: shared.on.map((prop) => prop.name).join(', '),
                        })
                      : t('filter.ignores')}
                  </div>
                )}
              </>
            )}
            {ui.noted ? (
              <p className="flex items-center gap-2 pb-1 text-xs text-fg-subtle" role="status">
                <span className="min-w-0 flex-1">{t('database.sameView')}</span>
                <IconButton
                  size="xs"
                  label={t('database.dismissNote')}
                  icon={<X aria-hidden className={iconSm} />}
                  onClick={() => setUi({ noted: false })}
                />
              </p>
            ) : null}
            <div
              ref={internalScroll ? setScroller : locateScroller}
              className={cn(
                'relative w-full min-w-0 overscroll-x-contain',
                internalScroll ? 'max-h-[30rem] overflow-auto' : scrollClasses(view.layout),
              )}
              data-embed-scroller=""
            >
              <RowNavigationContext.Provider value={reportRows}>
                <RevealRowContext.Provider value={revealRow}>
                  <OpenRowContext.Provider value={activeRow}>
                    <LayoutBody
                      scroller={scroller}
                      embeddedScroll={internalScroll}
                      layout={view.layout}
                      chartSettings={{
                        open: chartSettingsOpen,
                        onClose: () => setChartSettingsView(null),
                        embedded: true,
                      }}
                    />
                  </OpenRowContext.Provider>
                </RevealRowContext.Provider>
              </RowNavigationContext.Provider>
            </div>
          </section>
          {ui.rowId && rowMode !== 'full' ? (
            <EmbeddedRowSurface
              blockId={blockId}
              userId={me.id}
              rowId={ui.rowId}
              mode={rowMode}
              position={position}
              onStep={stepRow}
              onClose={closeRow}
            />
          ) : null}
        </Announcer>
      </ViewControlsContext.Provider>
    </DatabaseContext.Provider>
  )
}

function EmbedTitle({ name, onSave }: { name: string; onSave: (name: string) => void }) {
  const { t } = useTranslation('databases')
  return (
    <input
      key={name}
      defaultValue={name}
      maxLength={120}
      aria-label={t('view.name')}
      onBlur={(event) => {
        const next = event.currentTarget.value.trim() || name
        event.currentTarget.value = next
        if (next !== name) onSave(next)
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur()
        else if (event.key === 'Escape') {
          event.currentTarget.value = name
          event.currentTarget.blur()
        }
      }}
      className="field-sizing-content min-w-12 max-w-full truncate rounded-xs bg-transparent text-lg font-semibold text-fg outline-none placeholder:text-fg-subtle focus-visible:shadow-focus"
    />
  )
}

function scrollClasses(layout: Layout): string {
  switch (layout) {
    case 'table':
    case 'list':
    case 'chart':
      return 'overflow-visible'
    case 'board':
    case 'timeline':
      return 'overflow-x-auto overflow-y-hidden'
    default:
      return 'overflow-x-auto'
  }
}

import {
  Download,
  Ellipsis,
  Flag,
  FolderInput,
  Link2,
  Lock,
  MessageCircle,
  RotateCw,
  SmilePlus,
  Trash2,
  Upload,
  Workflow,
  Zap,
} from 'lucide-react'
import { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useReadOnly } from '@/lib/offline'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate, useSearchParams } from 'react-router'
import { clickedBeside, useOpenBeside } from '@/features/beside/open'
import { useHalf } from '@/features/beside/store'
import { isApiError } from '@/api/client'
import { isAdminRole, mayDo, useMe } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  MenuReturnFocus,
  useOpenAfterMenu,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { ReportDialog } from '@/features/reports/ReportDialog'
import type { PageOut } from '@/features/pages/api'
import { DuplicateItems } from '@/features/pages/DuplicateItems'
import { IconPicker } from '@/features/pages/IconPicker'
import { PageDisplayMenu } from '@/features/pages/page/PageDisplayMenu'
import { ProjectHomeItem } from '@/features/pages/page/ProjectHomeItem'
import { PageSections } from '@/features/pages/page/PageSections'
import { PageSummary } from '@/features/pages/page/PageSummary'
import { LevelControl } from '@/features/pages/page/LevelControl'
import { pagePaths } from '@/features/pages/paths'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { MoveDialog } from '@/features/pages/tree/MoveDialog'
import { usePageActions } from '@/features/pages/usePageActions'
import { useMembers } from '@/features/people/api'
import { useInvitedPeople } from '@/features/people/invited'
import { ShareControl } from '@/features/sharing/ShareControl'
import { WhoMay } from '@/features/settings/WhoMay'
import { TopBarSlot } from '@/features/shell/WorkspaceContext'
import { useFrameColumn } from '@/features/shell/column'
import { cn } from '@/lib/cn'
import { useHistoryShortcut } from '@/lib/historyShortcut'
import { useHeldPhone } from '@/lib/layout'
import { useAskAvailability } from '@/features/ask/api'
import type { ShownRows } from '@/features/ask/api'
import { useDatabase } from './api'
import { SelectedRowsContext } from './ask/selection'
import { useDatabaseRules } from './automation/api'
import { AutomationPreviewContext, EMPTY_AUTOMATION_PREVIEW } from './automation/preview'
import type { PreviewRow } from './automation/rules'
import { Announcer } from './components/Announcer'
import { SyncedSource } from './components/SyncedSource'
import { DatabaseContext, databaseUndoScope, useDatabaseContext } from './context'
import type { DatabaseContextValue } from './context'
import { defaultLeaf, filterNeedsRepair } from './model/filters'
import { viewConfig } from './model/types'
import type { Database, FilterNode, Property, Row, Sort, View, ViewConfig } from './model/types'
import { personNameLookup } from './model/values'
import type { PasteContext } from './model/values'
import {
  decodeAdhoc,
  effectiveConfig,
  shownView,
  unsavedView,
  updateAdhoc,
  normalizeAdhoc,
  querySpec,
  adhocPatch,
  visibleProperties,
} from './model/viewState'
import type { Adhoc } from './model/viewState'
import {
  OpenRowContext,
  RevealRowContext,
  RowNavigationContext,
  rememberRowVisit,
  rowVisitedFrom,
  useRowPosition,
  useViewRowOrder,
} from './row/navigation'
import type { RowOrigin } from './row/navigation'
import { RowSurface } from './row/RowSurface'
import { useIndexing, useLiveRows } from './live'
import { useDatabaseActions, useFilterSavePending } from './useDatabaseActions'
import { ViewControlsContext } from './viewContext'
import type { ViewControls } from './viewContext'
import { Toolbar } from './view/Toolbar'
import { ViewTabs } from './view/ViewTabs'
import { ThisPageNotice } from './view/ThisPageNotice'
import { ViewRepairNotice } from './view/ViewRepairNotice'
import { AdhocBar } from './view/AdhocBar'
import { LayoutBody } from './view/LayoutBody'

const ImportDialog = lazyWithRecovery(() => import('./csv/ImportDialog'))
const DatabaseAsk = lazyWithRecovery(() =>
  import('./ask/DatabaseAsk').then(({ DatabaseAsk }) => ({ default: DatabaseAsk })),
)
const DatabaseAutomations = lazyWithRecovery(() =>
  import('./automation/DatabaseAutomations').then(({ DatabaseAutomations }) => ({
    default: DatabaseAutomations,
  })),
)
/** A database page: its title, its views, and the rows of the open view. */
export function DatabaseScreen({
  workspace,
  project,
  page,
}: {
  workspace: Workspace
  project: Project
  page: PageOut
}) {
  const database = useDatabase(page.id)
  if (database.isPending) return <DatabaseSkeleton />
  if (database.isError) {
    if (isApiError(database.error, 404)) return <LoadError error={database.error} />
    return <LoadError error={database.error} onRetry={database.refetch} />
  }
  return (
    <DatabaseView workspace={workspace} project={project} page={page} database={database.data} />
  )
}

function DatabaseView({
  workspace,
  project,
  page,
  database,
}: {
  workspace: Workspace
  project: Project
  page: PageOut
  database: Database
}) {
  const { t, i18n } = useTranslation('databases')
  const navigate = useNavigate()
  const location = useLocation()
  const me = useMe().data!.user
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  const actions = useDatabaseActions(database)
  // Rows other people create, change, trash or restore show up without a reload.
  useLiveRows(database.id)
  const pageActions = usePageActions(workspace, project)
  // The width of the page is the editors' choice, as for any page; a phone has nothing to choose.
  const column = (page.full_width ?? true) ? 'max-w-full' : 'max-w-6xl'
  useFrameColumn(cn('sm:px-12', column))
  const [params, setParams] = useSearchParams()
  const [chartSettingsView, setChartSettingsView] = useState<string | null>(null)
  // The database as a summary: what it was written from, a redo asked of it.
  const [editingSources, setEditingSources] = useState(false)
  const [askingRedo, setAskingRedo] = useState(false)
  const { t: tMemories } = useTranslation('memories')
  const trashed = database.trashed_at !== null
  const away = useReadOnly()
  const canEdit = roleCanEdit(database.role) && !trashed && !away
  useHistoryShortcut(databaseUndoScope(database.id), actions.historyAction, {
    enabled: canEdit,
    fallback: true,
  })
  const automationRules = useDatabaseRules(database.id, !trashed && database.role !== 'guest')
  const activeAutomations = automationRules.data?.filter((rule) => rule.state === 'active').length
  const automationParam = params.get('automations')
  const automationMode =
    !trashed &&
    database.role !== 'guest' &&
    (automationParam === 'rules' || automationParam === 'history' || automationParam === 'panel')
      ? automationParam
      : null
  const [previewRows, setPreviewRows] = useState<PreviewRow[]>([])
  const previewByRow = useMemo(
    () => new Map(previewRows.map((row) => [row.row_id, row])),
    [previewRows],
  )
  function setAutomationMode(mode: 'panel' | 'rules' | 'history' | null, ruleId?: string) {
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous)
        if (mode) next.set('automations', mode)
        else next.delete('automations')
        if (ruleId) next.set('automationRule', ruleId)
        else next.delete('automationRule')
        return next
      },
      { replace: !mode || mode === 'panel' },
    )
  }
  const [scroller, setScroller] = useState<HTMLDivElement | null>(null)
  const [reporting, setReporting] = useState(false)
  const { t: tReports } = useTranslation('reports')
  const [moving, setMoving] = useState(false)
  const [importing, setImporting] = useState(false)
  const [iconOpen, setIconOpen] = useState(false)
  // Dialogs and pickers chosen in the menu open once it gave the focus back to its button,
  // and give it back there when they close.
  const { trigger: menuTrigger, ...afterMenu } = useOpenAfterMenu()

  // --- People ------------------------------------------------------------------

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

  // --- The open view and its unsaved changes -----------------------------------

  const views = database.views
  const view: View = views.find((item) => item.id === params.get('v')) ?? views[0]!
  const saved = useMemo(() => viewConfig(view), [view])
  const draftContext = useMemo(
    () => ({
      filterRevision: view.filter_revision,
      schemaVersion: database.schema_version,
      properties: database.properties,
    }),
    [view.filter_revision, database.schema_version, database.properties],
  )
  const adhoc = useMemo(
    () => normalizeAdhoc(saved, decodeAdhoc(params.get('a')), draftContext),
    [saved, params, draftContext],
  )
  const config = useMemo(() => effectiveConfig(saved, adhoc), [saved, adhoc])
  const search = params.get('q') ?? ''
  const suspended = filterNeedsRepair(saved.filter)
  const spec = useMemo(
    () => querySpec(config, database.properties, search, view.id, view.filter_revision, suspended),
    [config, database.properties, search, view.id, view.filter_revision, suspended],
  )
  const visible = useMemo(
    () => visibleProperties(database.properties, config),
    [database.properties, config],
  )

  const updateParams = useCallback(
    (change: (next: URLSearchParams) => void, replace = true) => {
      // From the link as it is now, not as the last render saw it: changes made in quick
      // succession all land.
      const next = new URLSearchParams(window.location.search)
      change(next)
      setParams(next, { replace })
    },
    [setParams],
  )

  const [filterOpen, setFilterOpen] = useState(false)
  const filterSavePending = useFilterSavePending(database.id, view.id)

  const controls = useMemo<ViewControls>(() => {
    // Merged with the link as it is now, so that quick changes in a row never undo each other.
    const setAdhoc = (patch: Adhoc) => {
      if ('filter' in patch && actions.isFilterSavePending(view.id)) return
      updateParams((next) => {
        const encoded = updateAdhoc(saved, next.get('a'), patch, draftContext)
        if (encoded) next.set('a', encoded)
        else next.delete('a')
      })
    }
    const saveConfig = (patch: Partial<ViewConfig>) => {
      if (!canEdit || saved.locked) return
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
        // The link is updated at once, the render that follows a change only later.
        const { pathname, search } = window.location
        const submitted = new URLSearchParams(search)
        const encoded = submitted.get('a')
        const patch = adhocPatch(saved, encoded, draftContext)
        if (!patch) return
        if (patch.filter !== undefined) setFilterOpen(false)
        void saveConfig(patch)?.then((updated) => {
          if (!updated || window.location.pathname !== pathname) return
          const current = new URLSearchParams(window.location.search)
          if (current.get('v') === submitted.get('v') && current.get('a') === encoded) {
            updateParams((next) => next.delete('a'))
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
    updateParams,
    canEdit,
    actions,
    database.properties,
    draftContext,
    filterOpen,
    filterSavePending,
  ])

  const openRowId = params.get('row')
  const phoneScreen = useHeldPhone(openRowId !== null)
  const half = useHalf()
  const openBeside = useOpenBeside()
  const rowMode = phoneScreen
    ? 'full'
    : half && config.row_open === 'side'
      ? 'center'
      : config.row_open
  const [leavingPreview, setLeavingPreview] = useState<string | null>(null)
  const { reportRows, queries, registered, viewRef } = useViewRowOrder()
  const openAsPage = useCallback(
    (id: string, fromView: boolean, replace = false) => {
      const search = new URLSearchParams(location.search)
      search.delete('row')
      const origin: RowOrigin | undefined = fromView
        ? {
            databaseId: database.id,
            search: search.toString(),
            queries: viewRef.current.queries,
          }
        : undefined
      if (origin) rememberRowVisit(origin, id)
      void navigate(pagePaths.page(workspace.slug, project.slug, id), {
        replace,
        state: origin ? { rowOrigin: origin } : undefined,
      })
    },
    [database.id, location.search, navigate, project.slug, viewRef, workspace.slug],
  )
  const openRow = useCallback(
    (row: Pick<Row, 'id'>, mode: 'peek' | 'page' = 'peek') => {
      if (openBeside && clickedBeside()) {
        openBeside(pagePaths.page(workspace.slug, project.slug, row.id))
        return
      }
      if (mode === 'page' || rowMode === 'full') {
        // The address can change before React commits the full page. Close its old
        // preview now so it cannot handle a keyboard shortcut during that handoff.
        if (row.id === openRowId) setLeavingPreview(location.key)
        openAsPage(
          row.id,
          mode === 'peek' || row.id === openRowId || viewRef.current.rowIds.has(row.id),
          row.id === openRowId,
        )
        return
      }
      updateParams((next) => next.set('row', row.id), Boolean(openRowId))
    },
    [
      location.key,
      openAsPage,
      openBeside,
      openRowId,
      project.slug,
      rowMode,
      updateParams,
      viewRef,
      workspace.slug,
    ],
  )
  useEffect(() => {
    if (openRowId && rowMode === 'full' && registered) openAsPage(openRowId, true, true)
  }, [openRowId, openAsPage, registered, rowMode])

  const [lastClosed, setLastClosed] = useState<string | null>(null)
  const closeRow = useCallback(() => {
    setLastClosed(openRowId)
    updateParams((next) => next.delete('row'))
  }, [openRowId, updateParams])
  const position = useRowPosition(
    database.id,
    queries,
    rowMode === 'full' ? null : openRowId,
    database.properties,
  )
  const stepRow = useCallback(
    (direction: -1 | 1) => {
      const nextId = direction < 0 ? position.previous : position.next
      if (nextId) updateParams((next) => next.set('row', nextId))
    },
    [position.previous, position.next, updateParams],
  )
  const returned =
    (location.state as { revealRow?: string } | null)?.revealRow ??
    rowVisitedFrom(database.id, params.toString())
  const revealRow = rowMode === 'center' && openRowId ? null : (openRowId ?? lastClosed ?? returned)
  const revealed = useRef<string | null>(null)
  const revealRequest = useMemo(
    () =>
      revealRow
        ? {
            id: revealRow,
            seek: !openRowId && revealRow === returned,
            restoreFocus: !openRowId,
          }
        : null,
    [openRowId, returned, revealRow],
  )
  const revealKey = revealRow ? `${openRowId ? 'open' : 'return'}:${revealRow}` : null
  useLayoutEffect(() => {
    if (
      !scroller ||
      !revealRow ||
      revealed.current === revealKey ||
      (rowMode === 'center' && openRowId)
    )
      return
    const reveal = () => {
      const row = scroller.querySelector<HTMLElement>(
        `[data-database-row-id="${CSS.escape(revealRow)}"]`,
      )
      if (!row) return false
      // The table restores its own cell cursor and focus.
      if (openRowId || !row.closest('[data-database-grid]')) {
        row.scrollIntoView({ block: openRowId ? 'nearest' : 'center', inline: 'nearest' })
        if (!openRowId) {
          const focus = row.matches('[tabindex], button')
            ? row
            : row.querySelector<HTMLElement>('button')
          focus?.focus({ preventScroll: true })
        }
      }
      revealed.current = revealKey
      return true
    }
    if (reveal()) return
    const observer = new MutationObserver(() => {
      if (reveal()) observer.disconnect()
    })
    observer.observe(scroller, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [openRowId, revealKey, revealRow, rowMode, scroller])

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
      canEditView: canEdit && !saved.locked,
      canManageView: canEdit,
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
      saved.locked,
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

  // A view removed elsewhere, or a link to one that is gone: show the first.
  useEffect(() => {
    const asked = params.get('v')
    if (asked && !views.some((item) => item.id === asked)) {
      updateParams((next) => {
        next.delete('v')
        next.delete('a')
      })
    }
  }, [params, views, updateParams])

  const selectView = (id: string) => {
    setChartSettingsView(null)
    updateParams((next) => {
      next.set('v', id)
      next.delete('a')
      next.delete('q')
    }, false)
  }
  // --- Asking in plain words -----------------------------------------------------

  const asks = useAskAvailability(workspace.id, !trashed && database.role !== 'guest')
  const [asking, setAsking] = useState(false)
  const [selectedRows, setSelectedRows] = useState<string[]>([])
  const askOpen = asking && asks.data?.agent === true
  /**
   * Puts what an answer showed in the table, as unsaved changes in place of any other; Back
   * returns to before.
   */
  const showRows = (shown: ShownRows) => {
    const target = views.find((item) => item.id === shown.view_id) ?? view
    updateParams((next) => {
      if (target.id !== view.id) next.set('v', target.id)
      next.delete('q')
      const encoded = updateAdhoc(viewConfig(target), null, shownView(shown), {
        ...draftContext,
        filterRevision: target.filter_revision,
      })
      if (encoded) next.set('a', encoded)
      else next.delete('a')
    }, false)
  }
  const chartSettingsOpen = canEdit && chartSettingsView === view.id
  const closeChartSettings = () => setChartSettingsView(null)

  return (
    <MenuReturnFocus value={afterMenu.returnFocus}>
      <DatabaseContext.Provider value={context}>
        <ViewControlsContext.Provider value={controls}>
          <Announcer>
            {workspace.kind === 'personal' ? null : (
              <TopBarSlot slot="level">
                <LevelControl workspace={workspace} page={page} canChange={canEdit} />
              </TopBarSlot>
            )}
            <TopBarSlot slot="actions">
              {trashed ? null : <ShareControl workspace={workspace} page={page} />}
              <DropdownMenu>
                <DropdownMenuTrigger asChild ref={menuTrigger}>
                  <IconButton label={t('database.actions')} icon={<Ellipsis aria-hidden />} />
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end" onCloseAutoFocus={afterMenu.onCloseAutoFocus}>
                  {canEdit ? (
                    <>
                      <PageDisplayMenu
                        page={page}
                        projectName={project.name}
                        showWidth={!phoneScreen}
                      />
                      <DropdownMenuSeparator />
                    </>
                  ) : null}
                  {canEdit ? (
                    <>
                      <DropdownMenuItem
                        icon={<SmilePlus aria-hidden />}
                        onSelect={() => afterMenu.later(() => setIconOpen(true))}
                      >
                        {database.icon ? t('database.changeIcon') : t('database.addIcon')}
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        icon={<Upload aria-hidden />}
                        onSelect={() => afterMenu.later(() => setImporting(true))}
                      >
                        {t('csv.import')}
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        icon={<Link2 aria-hidden />}
                        onSelect={() => afterMenu.later(() => setEditingSources(true))}
                      >
                        {tMemories('summary.sources.add')}
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        icon={<RotateCw aria-hidden />}
                        onSelect={() => afterMenu.later(() => setAskingRedo(true))}
                      >
                        {tMemories('summary.askRedo')}
                      </DropdownMenuItem>
                    </>
                  ) : null}
                  {!trashed && database.role !== 'guest' && (
                    <DropdownMenuItem
                      icon={<Zap aria-hidden />}
                      onSelect={() => setAutomationMode('panel')}
                    >
                      {t('automation.title')}
                    </DropdownMenuItem>
                  )}
                  {trashed ? null : (
                    <DropdownMenuItem
                      icon={<Workflow aria-hidden />}
                      onSelect={() =>
                        void navigate(pagePaths.databases(workspace.slug, project.slug))
                      }
                    >
                      {t('databaseMap.title')}
                    </DropdownMenuItem>
                  )}
                  <DropdownMenuItem
                    icon={<Download aria-hidden />}
                    disabled={!mayDo(workspace, 'export', database.role)}
                    onSelect={() => {
                      window.location.href = `/api/v1/databases/${database.id}/export?view_id=${view.id}`
                    }}
                  >
                    <span className="grid">
                      {t('csv.export')}
                      <WhoMay
                        workspace={workspace}
                        action="export"
                        className="max-w-56 text-xs text-fg-muted"
                      />
                    </span>
                  </DropdownMenuItem>
                  {workspace.kind !== 'personal' && !trashed && page.created_by_id !== me.id ? (
                    <DropdownMenuItem
                      icon={<Flag aria-hidden />}
                      onSelect={() => afterMenu.later(() => setReporting(true))}
                    >
                      {tReports('report')}
                    </DropdownMenuItem>
                  ) : null}
                  {canEdit ? (
                    <>
                      <DropdownMenuSeparator />
                      <ProjectHomeItem project={project} page={page} />
                      <DuplicateItems
                        page={page}
                        onDuplicate={(all) => pageActions.duplicatePage(page, all)}
                      />
                      <DropdownMenuItem
                        icon={<FolderInput aria-hidden />}
                        onSelect={() => afterMenu.later(() => setMoving(true))}
                      >
                        {t('database.move')}
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        danger
                        icon={<Trash2 aria-hidden />}
                        onSelect={() => pageActions.trashPage(page)}
                      >
                        {t('database.trash')}
                      </DropdownMenuItem>
                    </>
                  ) : null}
                </DropdownMenuContent>
              </DropdownMenu>
            </TopBarSlot>

            <div
              ref={setScroller}
              className="relative h-full min-w-0 overflow-x-hidden overflow-y-auto"
              data-database-scroller=""
              data-undo-scope={databaseUndoScope(database.id)}
            >
              {automationMode === 'history' || automationMode === 'rules' ? (
                <Suspense fallback={<Skeleton className="mx-auto mt-6 w-1/2" />}>
                  <DatabaseAutomations
                    workspace={workspace}
                    database={database}
                    rules={automationRules}
                    mode={automationMode}
                    initialRuleId={params.get('automationRule')}
                    onMode={setAutomationMode}
                    onPreview={setPreviewRows}
                  />
                </Suspense>
              ) : (
                <>
                  <div className={cn('mx-auto w-full', column)}>
                    <Header
                      database={database}
                      canEdit={canEdit}
                      iconOpen={iconOpen}
                      onIconOpenChange={setIconOpen}
                    />
                    {trashed ? null : (
                      <div className="px-4 sm:px-12">
                        <PageSummary
                          page={page}
                          workspace={workspace}
                          canEdit={canEdit}
                          editingSources={editingSources}
                          onEditingSourcesChange={setEditingSources}
                          askingRedo={askingRedo}
                          onAskingRedoChange={setAskingRedo}
                        />
                      </div>
                    )}
                    <div className="px-4 sm:px-12">
                      <div className="flex min-w-0 items-center gap-2">
                        <div className="min-w-0 flex-1">
                          <ViewTabs view={view} onSelect={selectView} />
                        </div>
                        {asks.data?.agent ? (
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-pressed={askOpen}
                            onClick={() => setAsking(!askOpen)}
                          >
                            <MessageCircle aria-hidden className="size-4" />
                            {t('ask.open')}
                          </Button>
                        ) : null}
                        {activeAutomations !== undefined && (activeAutomations > 0 || canEdit) && (
                          <Button
                            size="sm"
                            variant="ghost"
                            aria-pressed={automationMode === 'panel'}
                            onClick={() => {
                              if (automationMode) setPreviewRows([])
                              setAutomationMode(automationMode ? null : 'panel')
                            }}
                          >
                            <Zap aria-hidden className="size-4" />
                            {t('automation.count', { count: activeAutomations })}
                          </Button>
                        )}
                      </div>
                      {automationMode === 'panel' && (
                        <Suspense fallback={<Skeleton className="my-3 w-1/2" />}>
                          <DatabaseAutomations
                            workspace={workspace}
                            database={database}
                            rules={automationRules}
                            mode={automationMode}
                            initialRuleId={params.get('automationRule')}
                            onMode={setAutomationMode}
                            onPreview={setPreviewRows}
                          />
                        </Suspense>
                      )}
                      {view.layout !== 'form' && (
                        <>
                          <Toolbar
                            chartSettings={{
                              open: chartSettingsOpen,
                              onToggle: () =>
                                setChartSettingsView(chartSettingsOpen ? null : view.id),
                            }}
                          />
                          <ViewRepairNotice key={view.id} />
                          <ThisPageNotice />
                          <AdhocBar />
                          <IndexingNote databaseId={database.id} />
                        </>
                      )}
                    </div>
                  </div>
                  <div className={cn('mx-auto w-full min-w-0 pb-24 sm:px-12', column)}>
                    <RowNavigationContext.Provider value={reportRows}>
                      <RevealRowContext.Provider value={revealRequest}>
                        <OpenRowContext.Provider value={rowMode === 'side' ? openRowId : null}>
                          <AutomationPreviewContext.Provider
                            value={automationMode ? previewByRow : EMPTY_AUTOMATION_PREVIEW}
                          >
                            <SelectedRowsContext.Provider value={setSelectedRows}>
                              <LayoutBody
                                scroller={scroller}
                                layout={view.layout}
                                chartSettings={{
                                  open: chartSettingsOpen,
                                  onClose: closeChartSettings,
                                }}
                              />
                            </SelectedRowsContext.Provider>
                          </AutomationPreviewContext.Provider>
                        </OpenRowContext.Provider>
                      </RevealRowContext.Provider>
                    </RowNavigationContext.Provider>
                    <div className="px-4 sm:px-0">
                      <PageSections workspace={workspace} page={page} />
                    </div>
                  </div>
                </>
              )}
            </div>

            {openRowId && rowMode !== 'full' && leavingPreview !== location.key ? (
              <RowSurface
                userId={me.id}
                mode={rowMode}
                rowId={openRowId}
                position={position}
                onStep={stepRow}
                onClose={closeRow}
              />
            ) : null}
            {askOpen ? (
              <Suspense fallback={null}>
                <DatabaseAsk
                  viewId={view.id}
                  unsaved={unsavedView(adhoc, spec)}
                  selected={selectedRows}
                  onShow={showRows}
                  onClose={() => setAsking(false)}
                />
              </Suspense>
            ) : null}
            {reporting ? (
              <ReportDialog
                target={{ kind: 'page', id: page.id }}
                onClose={() => setReporting(false)}
              />
            ) : null}
            {moving ? (
              <MoveDialog
                workspace={workspace}
                project={project}
                page={page}
                onClose={() => setMoving(false)}
              />
            ) : null}
            {importing ? (
              <Suspense fallback={null}>
                <ImportDialog onClose={() => setImporting(false)} />
              </Suspense>
            ) : null}
          </Announcer>
        </ViewControlsContext.Provider>
      </DatabaseContext.Provider>
    </MenuReturnFocus>
  )
}

/** The title, icon and description of the database, edited in place. */
function Header({
  database,
  canEdit,
  iconOpen,
  onIconOpenChange,
}: {
  database: Database
  canEdit: boolean
  /** The icon picker, also opened from the menu of the database. */
  iconOpen: boolean
  onIconOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('databases')
  const { actions } = useDatabaseContext()
  const location = useLocation()
  const created = (location.state as { created?: boolean } | null)?.created === true
  const [title, setTitle] = useState(database.title)
  const [description, setDescription] = useState(database.description)
  const [seen, setSeen] = useState({ title: database.title, description: database.description })
  if (seen.title !== database.title || seen.description !== database.description) {
    setSeen({ title: database.title, description: database.description })
    if (document.activeElement?.getAttribute('data-field') !== 'title') setTitle(database.title)
    if (document.activeElement?.getAttribute('data-field') !== 'description')
      setDescription(database.description)
  }
  const descriptionRef = useRef<HTMLTextAreaElement>(null)
  // The description is not controlled: React rewrites a controlled textarea's text at every key,
  // and the browser's undo then takes it back one letter at a time. So the text is only written
  // when it differs.
  useLayoutEffect(() => {
    const element = descriptionRef.current
    if (!element) return
    if (element.value !== description) element.value = description
    element.style.height = 'auto'
    element.style.height = `${element.scrollHeight}px`
  }, [description, canEdit])

  const saveTitle = () => {
    const next = title.trim()
    if (next !== database.title) void actions.update({ title: next })
  }
  const saveDescription = () => {
    if (description !== database.description) void actions.update({ description })
  }

  return (
    <header className="group/header px-4 pt-8 pb-2 sm:px-12 sm:pt-10">
      {database.icon ? (
        canEdit ? (
          <IconPicker
            value={database.icon}
            onChange={(icon) => void actions.update({ icon })}
            open={iconOpen}
            onOpenChange={onIconOpenChange}
          >
            <button
              type="button"
              aria-label={t('database.changeIcon')}
              className="mb-2 -ml-1 grid min-h-12 min-w-12 cursor-pointer place-items-center rounded-md text-4xl leading-none transition-colors duration-(--duration-fast) hover:bg-muted"
            >
              {database.icon}
            </button>
          </IconPicker>
        ) : (
          <span aria-hidden className="mb-2 block text-4xl leading-none">
            {database.icon}
          </span>
        )
      ) : canEdit ? (
        <div className="-mt-6 mb-1 h-6">
          <IconPicker
            value={null}
            onChange={(icon) => void actions.update({ icon })}
            open={iconOpen}
            onOpenChange={onIconOpenChange}
          >
            <Button
              size="xs"
              variant="ghost"
              className="-ml-2 opacity-0 transition-opacity duration-(--duration-fast) group-hover/header:opacity-100 focus-visible:opacity-100 pointer-coarse:opacity-100 data-[state=open]:opacity-100"
            >
              <SmilePlus aria-hidden className={iconSm} />
              {t('database.addIcon')}
            </Button>
          </IconPicker>
        </div>
      ) : null}
      {canEdit ? (
        <input
          data-field="title"
          autoFocus={created && !database.title}
          aria-label={t('database.title')}
          value={title}
          maxLength={255}
          placeholder={t('untitled')}
          onChange={(event) => setTitle(event.target.value)}
          onBlur={saveTitle}
          onKeyDown={(event) => {
            if (event.key === 'Enter') {
              event.preventDefault()
              saveTitle()
              descriptionRef.current?.focus()
            }
          }}
          className="block w-full bg-transparent font-display text-3xl leading-tight font-bold tracking-display text-fg caret-accent outline-none placeholder:text-fg-disabled sm:text-4xl"
        />
      ) : (
        <h1 className="font-display text-3xl leading-tight font-bold tracking-display wrap-anywhere sm:text-4xl">
          {database.title || <span className="text-fg-subtle">{t('untitled')}</span>}
        </h1>
      )}
      {canEdit ? (
        <textarea
          ref={descriptionRef}
          data-field="description"
          rows={1}
          aria-label={t('database.description')}
          maxLength={10_000}
          placeholder={t('database.descriptionPlaceholder')}
          onChange={(event) => setDescription(event.target.value)}
          onBlur={saveDescription}
          className="mt-2 block w-full max-w-(--measure) resize-none bg-transparent text-md leading-normal text-fg-muted caret-accent outline-none placeholder:text-fg-disabled"
        />
      ) : database.description ? (
        <p className="mt-2 max-w-(--measure) text-md leading-normal wrap-anywhere whitespace-pre-wrap text-fg-muted">
          {database.description}
        </p>
      ) : null}
      <SyncedSource database={database} canEdit={canEdit} />
      {database.restricted_by ? (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-fg-subtle">
          <Lock aria-hidden className="size-3.5 shrink-0" />
          {t(isAdminRole(database.role) ? 'rowAccess.hintAdmin' : 'rowAccess.hint')}
        </p>
      ) : null}
    </header>
  )
}

/** After an import: the rows are in the table at once but reach search a few minutes later. */
function IndexingNote({ databaseId }: { databaseId: string }) {
  const { t } = useTranslation('databases')
  const indexing = useIndexing(databaseId)
  return indexing ? (
    <p role="status" className="pt-1 text-xs text-fg-subtle">
      {t('csv.indexing')}
    </p>
  ) : null
}

function DatabaseSkeleton() {
  const { t } = useTranslation('databases')
  return (
    <div aria-busy className="grid gap-4 px-4 pt-10 sm:px-12">
      <span className="sr-only">{t('database.loading')}</span>
      <Skeleton className="h-9 w-1/3" />
      <Skeleton className="w-1/4" />
      <div className="mt-6 flex gap-4">
        <Skeleton className="w-16" />
        <Skeleton className="w-16" />
      </div>
      <div className="mt-2 grid gap-5">
        {Array.from({ length: 6 }, (_, index) => (
          <Skeleton key={index} style={{ width: `${70 - index * 6}%` }} />
        ))}
      </div>
    </div>
  )
}

export default DatabaseScreen

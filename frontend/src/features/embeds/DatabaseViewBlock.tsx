/*
 * A database shown in a page (layout in backend pages/document.py): a
 * `databaseView` block that keeps the database's id and one of its views. It
 * draws the same view components as the database's own page, with the view's
 * unsaved filter and the open row kept per block instead of in the address.
 */
import { createReactBlockSpec } from '@blocknote/react'
import { ArrowUpRight, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { databaseKeys } from '@/features/databases/api'
import { Announcer } from '@/features/databases/components/Announcer'
import { DatabaseContext, databaseUndoScope } from '@/features/databases/context'
import type { DatabaseContextValue } from '@/features/databases/context'
import { defaultLeaf, filterNeedsRepair } from '@/features/databases/model/filters'
import { viewConfig } from '@/features/databases/model/types'
import type {
  Database,
  FilterNode,
  Layout,
  Property,
  Row,
  Sort,
  ViewConfig,
} from '@/features/databases/model/types'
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
import { ViewRepairNotice } from '@/features/databases/view/ViewRepairNotice'
import { ViewTabs } from '@/features/databases/view/ViewTabs'
import { pagePaths } from '@/features/pages/paths'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { PageIcon } from '@/features/pages/PageIcon'
import { useMembers } from '@/features/people/api'
import { useRestorePage } from '@/features/pages/api'
import { cn } from '@/lib/cn'
import { useHistoryShortcut } from '@/lib/historyShortcut'
import { useToast } from '@/lib/toast'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { embedState } from './embedState'
import { EmbeddedRowSurface } from './EmbeddedRowSurface'
import { failureOf, LoadFailed, Removed, Restricted, useHost, useNear, useTarget } from './parts'
import { useBlockUi } from './state'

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
      return (
        <DatabaseEmbed
          blockId={block.id}
          databaseId={block.props.databaseId}
          viewId={block.props.viewId}
          editable={editor.isEditable}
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

  let body
  // Not read before it comes near: many blocks on a page don't load all at once.
  if (!near || state === 'loading' || (state === 'available' && !project)) {
    body = <EmbedSkeleton />
  } else if (state === 'restricted') {
    body = <Restricted />
  } else if (state === 'error') {
    body = <LoadFailed onRetry={() => void database.refetch()} />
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
  workspace,
  project,
  database,
  canEditPage,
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
  const me = useMe().data!.user
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  const baseActions = useDatabaseActions(database)
  const phone = useMediaQuery(PHONE)
  const [chartSettingsView, setChartSettingsView] = useState<string | null>(null)
  const [ui, setUi] = useBlockUi(blockId)
  const canEdit = roleCanEdit(database.role) && database.trashed_at === null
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
        noteChange()
        return baseActions.updateView(...args)
      },
    }),
    [baseActions, noteChange],
  )

  // --- People, as the database's page knows them ----------------------------------

  const [learned, setLearned] = useState<Map<string, string>>(() => new Map())
  const learnUsers = useCallback((users: { id: string; name: string }[]) => {
    setLearned((current) => {
      if (users.every((user) => current.get(user.id) === user.name)) return current
      const next = new Map(current)
      for (const user of users) next.set(user.id, user.name)
      return next
    })
  }, [])
  const memberList = useMemo(() => members.data ?? [], [members.data])
  const cells = useMemo<PasteContext>(() => {
    const names = new Map<string, string>(learned)
    for (const member of memberList) names.set(member.user_id, member.name)
    names.set(me.id, me.name)
    return {
      locale: i18n.language,
      userName: (id) => names.get(id),
      userIdByName: (name) => {
        const folded = name.trim().toLocaleLowerCase()
        for (const [id, value] of names) if (value.toLocaleLowerCase() === folded) return id
        return undefined
      },
    }
  }, [learned, memberList, me.id, me.name, i18n.language])

  // --- The view shown and its unsaved changes, kept per block ----------------------

  const views = database.views
  const wanted = ui.viewId ?? savedViewId
  const view = views.find((item) => item.id === wanted) ?? views[0]!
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
    () => normalizeAdhoc(saved, decodeAdhoc(ui.adhoc || null), draftContext),
    [saved, ui.adhoc, draftContext],
  )
  const config = useMemo(() => effectiveConfig(saved, adhoc), [saved, adhoc])
  const internalScroll =
    config.row_limit === null && (view.layout === 'table' || view.layout === 'list')
  const search = ui.search
  const suspended = filterNeedsRepair(saved.filter)
  const spec = useMemo(
    () => querySpec(config, database.properties, search, view.id, view.filter_revision, suspended),
    [config, database.properties, search, suspended, view.id, view.filter_revision],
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
      if (!canEdit) return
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
    canEdit,
    actions,
    database.properties,
    draftContext,
    filterOpen,
    filterSavePending,
    setUi,
  ])

  const rowMode = phone ? 'full' : config.row_open
  const { reportRows, queries, viewRef } = useViewRowOrder()
  const openRow = useCallback(
    (row: Pick<Row, 'id'>, mode: 'peek' | 'page' = 'peek') => {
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
      actions,
      me: { id: me.id, name: me.name },
      members: memberList,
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
      actions,
      me.id,
      me.name,
      memberList,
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

  const href = pagePaths.page(workspace.slug, project.slug, database.id)
  const title = database.title || tDb('untitled')
  const chartSettingsOpen = canEdit && chartSettingsView === view.id

  return (
    <DatabaseContext.Provider value={context}>
      <ViewControlsContext.Provider value={controls}>
        <Announcer>
          <section
            aria-label={title}
            data-undo-scope={databaseUndoScope(database.id)}
            className="group/embed grid min-w-0"
          >
            <div className="flex min-h-8 items-center gap-2">
              <PageIcon kind="database" icon={database.icon} className="text-fg-subtle" />
              {canEdit ? (
                <EmbedTitle
                  database={database}
                  onSave={(next) => void actions.update({ title: next })}
                />
              ) : (
                <Link
                  to={href}
                  className="min-w-0 truncate rounded-xs text-lg font-semibold text-fg decoration-border-strong underline-offset-4 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
                >
                  {database.title || <span className="text-fg-subtle">{title}</span>}
                </Link>
              )}
              <span className="flex-1" />
              <Link
                to={href}
                aria-label={t('database.openFull', { title })}
                title={t('database.openFullShort')}
                className="grid size-6 place-items-center rounded-xs text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-focus-within/embed:opacity-100 group-hover/embed:opacity-100 hover:bg-muted hover:text-fg focus-visible:shadow-focus focus-visible:outline-none pointer-coarse:opacity-100"
              >
                <ArrowUpRight aria-hidden className={iconSm} />
              </Link>
            </div>
            <ViewTabs view={view} onSelect={selectView} />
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
                <AdhocBar />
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

/** The database's title, renamed in place by those who may change it. */
function EmbedTitle({ database, onSave }: { database: Database; onSave: (title: string) => void }) {
  const { t } = useTranslation('databases')
  const [value, setValue] = useState(database.title)
  const [seen, setSeen] = useState(database.title)
  if (seen !== database.title) {
    setSeen(database.title)
    setValue(database.title)
  }
  const save = () => {
    const next = value.trim()
    if (next !== database.title) onSave(next)
  }
  return (
    <input
      value={value}
      maxLength={255}
      aria-label={t('database.title')}
      placeholder={t('untitled')}
      onChange={(event) => setValue(event.target.value)}
      onBlur={save}
      onKeyDown={(event) => {
        if (event.key === 'Enter') event.currentTarget.blur()
        else if (event.key === 'Escape') {
          setValue(database.title)
          event.currentTarget.blur()
        }
      }}
      className="field-sizing-content min-w-24 max-w-full truncate rounded-xs bg-transparent text-lg font-semibold text-fg outline-none placeholder:text-fg-subtle focus-visible:shadow-focus"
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

import { ChevronDown, ChevronRight, PanelRight, Plus, Table2, X } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { useReadOnly } from '@/lib/offline'
import { useMe } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { pagePaths } from '@/features/pages/paths'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { useMembers } from '@/features/people/api'
import { useInvitedPeople } from '@/features/people/invited'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { useShell } from '@/features/shell/ShellContext'
import { useDatabase, useRow } from '../api'
import { DatabaseContext, useDatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import type { Database, Property, Row, RowDetail } from '../model/types'
import { cellValue } from '../model/values'
import type { PasteContext } from '../model/values'
import { useLiveRow } from '../live'
import { useDatabaseActions } from '../useDatabaseActions'
import { databaseUndoScope } from '../context'
import { useHistoryShortcut } from '@/lib/historyShortcut'
import { useKept } from '@/lib/useKept'
import { AddProperty, usePlaceInView } from '../properties/AddProperty'
import type { PropertySetup } from '../properties/AddProperty'
import { PropertyDialog } from '../properties/PropertyDialog'
import { RowAutomationHistory } from '../automation/RowAutomationHistory'
import { PropertyField } from './PropertyField'

// Past this many, empty properties fold away behind a toggle.
const FOLD_AFTER = 8

/** The properties of a row, above its content: in the side peek and on the full page. */
export function RowProperties({
  row,
  editable,
  showAddProperty = false,
  onBodyHidden,
  ownLayout,
  stacked = false,
}: {
  row: Row
  editable: boolean
  showAddProperty?: boolean
  /** With tabs, whether the text of the page gives way to the properties. */
  onBodyHidden?: (hidden: boolean) => void
  /** What the page of the row chose for itself; without it, as its database says. */
  ownLayout?: Database['page_layout'] | null
  /** Never beside the text, whatever the database says: where a panel has no room. */
  stacked?: boolean
}) {
  const { t } = useTranslation('databases')
  const { database, actions, openRow, canEdit, learnUsers } = useDatabaseContext()
  const users = (row as Partial<RowDetail>).users
  useEffect(() => {
    if (users?.length) learnUsers(users)
  }, [users, learnUsers])
  const [showEmpty, setShowEmpty] = useState(false)
  const all = database.properties.filter((prop) => prop.type !== 'title')
  const highlighted = all.filter((prop) => prop.on_page === 'highlight')
  const properties = all.filter((prop) => prop.on_page !== 'highlight')
  const empty = (prop: Property) => {
    if (prop.type === 'button') return false
    const value = cellValue(row, prop)
    return (
      value === null ||
      value === undefined ||
      value === '' ||
      (Array.isArray(value) && value.length === 0)
    )
  }
  const many = properties.length > FOLD_AFTER
  const folds = (prop: Property) => {
    if (prop.on_page === 'hidden') return true
    if (prop.on_page === 'always') return false
    return (many || prop.on_page === 'when_filled') && empty(prop)
  }
  const fold = properties.some(folds)
  const hidden = showEmpty ? [] : properties.filter(folds)
  const shown = properties.filter((prop) => !hidden.includes(prop))

  const chosen = ownLayout ?? database.page_layout
  const layout = !onBodyHidden || (stacked && chosen === 'panel') ? 'stacked' : chosen
  const [tab, setTab] = useState<'text' | 'properties'>('text')
  const bodyHidden = layout === 'tabs' && tab === 'properties'
  useEffect(() => onBodyHidden?.(bodyHidden), [onBodyHidden, bodyHidden])
  const [panelOpen, setPanelOpen] = useState(true)
  const { panelMode } = useShell()
  const list = (
    <section aria-label={t('row.properties')} className="grid gap-0.5">
      {row.public_form_submission && (
        <p className="mb-2 text-xs text-fg-subtle">{t('forms.publicSubmission')}</p>
      )}
      {shown.map((prop) => (
        <PropertyField
          key={prop.id}
          prop={prop}
          value={cellValue(row, prop)}
          editable={editable}
          rowLevel={row.level_rank}
          pageId={row.id}
          row={row}
          getCurrentValue={() => actions.currentCellValue(row, prop)}
          onChange={(display) => void actions.editCell(row, prop, display)}
          onOpenRelation={(target) => openRow(target, 'page')}
          configurable={canEdit && editable}
        />
      ))}
      {fold && (hidden.length || showEmpty) ? (
        <button
          type="button"
          aria-expanded={showEmpty}
          onClick={() => setShowEmpty(!showEmpty)}
          className="mt-1 flex h-7 w-fit cursor-pointer items-center gap-1 rounded-sm px-1.5 text-xs font-medium text-fg-subtle hover:bg-muted hover:text-fg"
        >
          {showEmpty ? (
            <ChevronDown aria-hidden className="size-3.5" />
          ) : (
            <ChevronRight aria-hidden className="size-3.5" />
          )}
          {showEmpty ? t('row.hideEmpty') : t('row.showEmpty', { count: hidden.length })}
        </button>
      ) : null}
      {showAddProperty && editable && canEdit ? <AddRowProperty /> : null}
      {row.trashed_at === null && <RowAutomationHistory rowId={row.id} />}
    </section>
  )

  // In the column or above the text, what is being written in a property goes on.
  const { kept, place } = useKept(list, layout === 'panel' && (panelOpen || panelMode !== 'docked'))
  const slot = <div ref={place} className="contents" />

  return (
    <>
      {layout === 'panel' ? kept : null}
      {highlighted.length ? (
        <section
          aria-label={t('row.highlights')}
          className="mb-3 flex flex-wrap gap-x-8 gap-y-2 empty:hidden"
        >
          {highlighted.map((prop) => (
            <div key={prop.id} className="max-w-full min-w-32">
              <PropertyField
                prop={prop}
                value={cellValue(row, prop)}
                editable={editable}
                rowLevel={row.level_rank}
                pageId={row.id}
                row={row}
                getCurrentValue={() => actions.currentCellValue(row, prop)}
                onChange={(display) => void actions.editCell(row, prop, display)}
                onOpenRelation={(target) => openRow(target, 'page')}
                configurable={canEdit && editable}
                above
              />
            </div>
          ))}
        </section>
      ) : null}
      {layout === 'tabs' ? (
        <>
          <SegmentedControl
            label={t('row.layout')}
            value={tab}
            onValueChange={setTab}
            options={[
              { value: 'text', label: t('row.text') },
              { value: 'properties', label: t('row.properties') },
            ]}
          />
          {bodyHidden ? <div className="mt-3">{list}</div> : null}
        </>
      ) : layout === 'panel' && panelMode === 'docked' ? (
        <>
          {panelOpen ? null : (
            <Button
              size="sm"
              variant="ghost"
              className="-ml-2 text-fg-subtle"
              onClick={() => setPanelOpen(true)}
            >
              <PanelRight aria-hidden className="size-3.5" />
              {t('row.showProperties')}
            </Button>
          )}
          <DockedPanel
            label={t('row.properties')}
            open={panelOpen}
            onOpenChange={setPanelOpen}
            className="p-4"
          >
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-sm font-semibold">{t('row.properties')}</h2>
              <IconButton
                size="sm"
                label={t('row.hideProperties')}
                icon={<X aria-hidden />}
                onClick={() => setPanelOpen(false)}
              />
            </div>
            {slot}
          </DockedPanel>
        </>
      ) : layout === 'panel' ? (
        slot
      ) : (
        list
      )}
    </>
  )
}

function AddRowProperty() {
  const { t } = useTranslation('databases')
  const [adding, setAdding] = useState(false)
  const [setup, setSetup] = useState<PropertySetup | null>(null)
  const placeInView = usePlaceInView()
  return (
    <>
      <Popover open={adding} onOpenChange={setAdding}>
        <PopoverTrigger asChild>
          <Button
            size="sm"
            variant="ghost"
            className="mt-1 -ml-1 w-fit text-fg-subtle print:hidden"
          >
            <Plus aria-hidden className="size-3.5" />
            {t('property.add')}
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-auto p-0">
          <AddProperty
            onDone={() => setAdding(false)}
            onSetup={(next) => {
              setAdding(false)
              setSetup(next)
            }}
          />
        </PopoverContent>
      </Popover>
      {setup ? (
        <PropertyDialog
          target={setup}
          onClose={() => setSetup(null)}
          onCreated={(prop) => placeInView(prop, setup.viewBeforeId)}
        />
      ) : null}
    </>
  )
}

/** Gives a row opened as a full page what it needs to show and edit its properties. */
export function RowPageProperties({
  workspace,
  project,
  rowId,
  editable,
  showDatabaseLink = true,
  onBodyHidden,
  ownLayout,
}: {
  workspace: Workspace
  project: Project
  rowId: string
  editable: boolean
  showDatabaseLink?: boolean
  onBodyHidden?: (hidden: boolean) => void
  ownLayout?: Database['page_layout'] | null
}) {
  const row = useRow(rowId)
  const away = useReadOnly()
  const database = useDatabase(row.data?.database_id)
  if (row.isError || database.isError) return null
  if (row.isPending || database.isPending) {
    return (
      <div aria-busy className="mt-6 grid gap-3">
        <Skeleton className="w-1/2" />
        <Skeleton className="w-2/5" />
        <Skeleton className="w-1/3" />
      </div>
    )
  }
  if (!row.data || !database.data) return null
  return (
    <RowDatabaseProvider workspace={workspace} project={project} database={database.data}>
      <div
        data-undo-scope={databaseUndoScope(database.data.id)}
        data-row-properties
        className="mt-6 border-b border-border pb-4"
      >
        {showDatabaseLink ? (
          <Link
            to={pagePaths.page(workspace.slug, project.slug, database.data.id)}
            className="mb-3 inline-flex items-center gap-1.5 text-xs font-medium text-fg-subtle hover:text-fg"
          >
            {database.data.icon ? (
              <span aria-hidden>{database.data.icon}</span>
            ) : (
              <Table2 aria-hidden className="size-3.5" />
            )}
            {database.data.title}
          </Link>
        ) : null}
        <RowProperties
          row={row.data}
          editable={editable && roleCanEdit(database.data.role) && !away}
          showAddProperty={!showDatabaseLink}
          onBodyHidden={onBodyHidden}
          ownLayout={ownLayout}
        />
      </div>
    </RowDatabaseProvider>
  )
}

function RowDatabaseProvider({
  workspace,
  project,
  database,
  children,
}: {
  workspace: Workspace
  project: Project
  database: Database
  children: React.ReactNode
}) {
  const { i18n } = useTranslation()
  const navigate = useNavigate()
  const away = useReadOnly()
  const me = useMe().data!.user
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  const actions = useDatabaseActions(database)
  useLiveRow(database.id)
  useHistoryShortcut(databaseUndoScope(database.id), actions.historyAction, {
    enabled: roleCanEdit(database.role) && !database.trashed_at,
    fallback: true,
  })
  const memberList = useMemo(() => members.data ?? [], [members.data])
  const {
    choices: invitedPeople,
    learn: learnUsers,
    invited,
    invitedName,
  } = useInvitedPeople(workspace)
  const cells = useMemo<PasteContext>(() => {
    const names = new Map(memberList.map((member) => [member.user_id, member.name]))
    names.set(me.id, me.name)
    return {
      locale: i18n.language,
      userName: (id) => names.get(id) ?? invitedName(id),
      invited,
      userIdByName: () => undefined,
    }
  }, [memberList, invited, invitedName, me.id, me.name, i18n.language])
  const openRow = useCallback(
    (target: Pick<Row, 'id'>) =>
      void navigate(pagePaths.page(workspace.slug, project.slug, target.id)),
    [navigate, workspace.slug, project.slug],
  )
  const value = useMemo<DatabaseContextValue>(
    () => ({
      workspace,
      project,
      database,
      canEdit: roleCanEdit(database.role) && !away,
      actions,
      me: { id: me.id, name: me.name },
      members: memberList,
      invitedPeople,
      cells,
      openRow,
      learnUsers,
      propertyById: (id) => database.properties.find((prop) => prop.id === id),
    }),
    [
      workspace,
      project,
      database,
      away,
      actions,
      me.id,
      me.name,
      memberList,
      invitedPeople,
      cells,
      openRow,
      learnUsers,
    ],
  )
  return <DatabaseContext.Provider value={value}>{children}</DatabaseContext.Provider>
}

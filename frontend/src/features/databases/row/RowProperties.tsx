import { ChevronDown, ChevronRight, Table2 } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { useMe } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Skeleton } from '@/components/ui/Skeleton'
import { pagePaths } from '@/features/pages/paths'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { useMembers } from '@/features/people/api'
import { useDatabase, useRow } from '../api'
import { DatabaseContext, useDatabaseContext } from '../context'
import type { DatabaseContextValue } from '../context'
import type { Database, Property, Row } from '../model/types'
import { cellValue } from '../model/values'
import type { PasteContext } from '../model/values'
import { useDatabaseActions } from '../useDatabaseActions'
import { writeValueOf } from '../components/editors'
import { PropertyField } from './PropertyField'

// Past this many, empty properties fold away behind a toggle.
const FOLD_AFTER = 8

/** The properties of a row, above its content: in the side peek and on the full page. */
export function RowProperties({ row, editable }: { row: Row; editable: boolean }) {
  const { t } = useTranslation('databases')
  const { database, actions, openRow } = useDatabaseContext()
  const [showEmpty, setShowEmpty] = useState(false)
  const properties = database.properties.filter((prop) => prop.type !== 'title')
  const empty = (prop: Property) => {
    const value = cellValue(row, prop)
    return (
      value === null ||
      value === undefined ||
      value === '' ||
      (Array.isArray(value) && value.length === 0)
    )
  }
  const fold = properties.length > FOLD_AFTER
  const hidden = fold && !showEmpty ? properties.filter(empty) : []
  const shown = properties.filter((prop) => !hidden.includes(prop))

  const change = (prop: Property, display: unknown) =>
    void actions.updateRow(
      row,
      { values: { [prop.id]: writeValueOf(prop, display) } },
      { values: { [prop.id]: display } },
    )

  return (
    <section aria-label={t('row.properties')} className="grid gap-0.5">
      {shown.map((prop) => (
        <PropertyField
          key={prop.id}
          prop={prop}
          value={cellValue(row, prop)}
          editable={editable}
          rowLevel={row.level_rank}
          row={row}
          onChange={(display) => change(prop, display)}
          onOpenRelation={(target) => openRow(target, 'page')}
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
    </section>
  )
}

/** Gives a row opened as a full page what it needs to show and edit its properties. */
export function RowPageProperties({
  workspace,
  project,
  rowId,
  editable,
}: {
  workspace: Workspace
  project: Project
  rowId: string
  editable: boolean
}) {
  const row = useRow(rowId)
  const database = useDatabase(row.data?.database_id)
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
      <div className="mt-6 border-b border-border pb-4">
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
        <RowProperties row={row.data} editable={editable && roleCanEdit(database.data.role)} />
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
  const me = useMe().data!.user
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  const actions = useDatabaseActions(database)
  const memberList = useMemo(() => members.data ?? [], [members.data])
  const cells = useMemo<PasteContext>(() => {
    const names = new Map(memberList.map((member) => [member.user_id, member.name]))
    names.set(me.id, me.name)
    return {
      locale: i18n.language,
      userName: (id) => names.get(id),
      userIdByName: () => undefined,
    }
  }, [memberList, me.id, me.name, i18n.language])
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
      canEdit: roleCanEdit(database.role),
      actions,
      me: { id: me.id, name: me.name },
      members: memberList,
      cells,
      openRow,
      learnUsers: () => undefined,
      propertyById: (id) => database.properties.find((prop) => prop.id === id),
    }),
    [workspace, project, database, actions, me.id, me.name, memberList, cells, openRow],
  )
  return <DatabaseContext.Provider value={value}>{children}</DatabaseContext.Provider>
}

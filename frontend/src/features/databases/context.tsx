import { createContext, useContext } from 'react'
import type { Project, Workspace } from '@/api/hooks'
import type { Member } from '@/features/people/api'
import type { InvitedPerson } from '@/features/people/invited'
import type { CellContext, PasteContext } from './model/values'
import type { Database, Property, Row } from './model/types'
import type { ShownIn } from './model/filters'
import type { DatabaseActions } from './useDatabaseActions'

export interface DatabaseContextValue {
  workspace: Workspace
  project: Project
  database: Database
  /** Editors change values, the schema and the views; viewers only read. */
  canEdit: boolean
  /** Whether the settings of the view shown can be changed: not while it is locked. */
  canEditView?: boolean
  /** Whether the view shown can be renamed, locked and unlocked, when not as the database. */
  canManageView?: boolean
  /** The page the view is embedded in; null on the database's own page, undefined until read. */
  shownIn?: ShownIn | null
  actions: DatabaseActions
  me: { id: string; name: string }
  members: Member[]
  /** People invited who can be chosen too: only for who sees the invitations. */
  invitedPeople?: InvitedPerson[]
  cells: PasteContext
  /** Opens a row beside the view, or as a full page. */
  openRow: (row: Pick<Row, 'id'>, mode?: 'peek' | 'page') => void
  /** Remembers names of people seen in query results. */
  learnUsers: (users: { id: string; name: string; invited?: boolean }[]) => void
  propertyById: (id: string) => Property | undefined
}

export const DatabaseContext = createContext<DatabaseContextValue | null>(null)

export function useDatabaseContext(): DatabaseContextValue {
  const value = useContext(DatabaseContext)
  if (!value) throw new Error('useDatabaseContext must be used inside a database')
  return value
}

/** Whether rows are added and trashed here: those of a synced database follow their source. */
export function useCanAddRows(): boolean {
  const { canEdit, database } = useDatabaseContext()
  return canEdit && !database.source
}

/** Whether the settings of the view shown (filters, sorts, layout, columns) can be saved. */
export function useCanEditView(): boolean {
  const { canEdit, canEditView } = useDatabaseContext()
  return canEditView ?? canEdit
}

/** Whether the view shown can be renamed, locked and unlocked, also while it is locked. */
export function useCanManageView(): boolean {
  const { canEdit, canManageView } = useDatabaseContext()
  return canManageView ?? canEdit
}

export type { CellContext }

export const databaseUndoScope = (id: string) => `database:${id}`

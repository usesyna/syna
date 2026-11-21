import { createContext, useContext } from 'react'
import type { FilterNode, Property, Sort, View, ViewConfig } from './model/types'
import type { Adhoc, QuerySpec } from './model/viewState'

export interface ViewControls {
  view: View
  /** As saved for everyone. */
  saved: ViewConfig
  /** As shown: the saved view with the unsaved changes on top. */
  config: ViewConfig
  adhoc: Adhoc
  spec: QuerySpec
  /** The properties shown, in order. */
  visible: Property[]
  /** Changes the filter, sorts or grouping for now, without saving them. */
  setAdhoc: (patch: Adhoc) => void
  /** Saves settings that are not ad hoc: widths, visible properties, options of a layout. */
  saveConfig: (patch: Partial<ViewConfig>) => void
  setSorts: (sorts: Sort[]) => void
  setFilter: (filter: FilterNode | null) => void
  /** Opens the filter builder with a new condition on a property. */
  addFilter: (propertyId: string) => void
  filterOpen: boolean
  filterSavePending: boolean
  setFilterOpen: (open: boolean) => void
  /** Saves the unsaved changes in the view, for everyone. */
  saveAdhoc: () => void
  search: string
}

export const ViewControlsContext = createContext<ViewControls | null>(null)

export function useViewControls(): ViewControls {
  const value = useContext(ViewControlsContext)
  if (!value) throw new Error('useViewControls must be used inside a database view')
  return value
}

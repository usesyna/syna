import { createContext, useContext } from 'react'

export interface ShellContextValue {
  /** True when the sidebar is a drawer instead of a column. */
  sidebarIsDrawer: boolean
  setSidebarOpen: (open: boolean) => void
  /** True when the right panel floats over the page instead of docking. */
  panelIsOverlay: boolean
  hasPanel: boolean
  panelOpen: boolean
  setPanelOpen: (open: boolean) => void
  panelLabel: string
  openCommandPalette: () => void
}

const noop = () => {}

const fallback: ShellContextValue = {
  sidebarIsDrawer: false,
  setSidebarOpen: noop,
  panelIsOverlay: false,
  hasPanel: false,
  panelOpen: false,
  setPanelOpen: noop,
  panelLabel: '',
  openCommandPalette: noop,
}

export const ShellContext = createContext<ShellContextValue>(fallback)

/** Shell controls for slot content: open the drawer, toggle the panel, open the palette. */
export function useShell(): ShellContextValue {
  return useContext(ShellContext)
}

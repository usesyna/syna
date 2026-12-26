import { createContext, useContext } from 'react'

/** Where docked panels go: beside the sheet, over it from the right, or as a phone sheet. */
export type PanelMode = 'docked' | 'overlay' | 'sheet'

export interface ShellContextValue {
  /** True when the sidebar is a drawer instead of a column. */
  sidebarIsDrawer: boolean
  /** Whether the drawer is open. */
  sidebarOpen: boolean
  setSidebarOpen: (open: boolean) => void
  /** True when the bottom bar leads to the menu and the notifications, in place of the top bar. */
  hasBottomBar: boolean
  /** True when this person can collapse the sidebar column (wide screens). */
  canCollapseSidebar: boolean
  /** True while the sidebar column is collapsed: it floats in only when asked. */
  sidebarCollapsed: boolean
  setSidebarCollapsed: (collapsed: boolean) => void
  /** Floats the collapsed sidebar in over the page, as the pointer at the edge does. */
  peekSidebar: () => void
  /** True when the right panel floats over the page instead of docking. */
  panelIsOverlay: boolean
  hasPanel: boolean
  panelOpen: boolean
  setPanelOpen: (open: boolean) => void
  panelLabel: string
  openCommandPalette: () => void
  /** The element that scrolls the page, under the top bar. For virtual lists and sticky headers. */
  scrollElement: HTMLElement | null
  panelMode: PanelMode
  /** Where <DockedPanel> renders when docked. */
  dockTarget: HTMLElement | null
  /** Reserves the docked column while a panel is open; returns the release. */
  claimDock: () => () => void
  rowDockTarget: HTMLElement | null
  claimRowDock: () => () => void
}

const noop = () => {}

const fallback: ShellContextValue = {
  sidebarIsDrawer: false,
  sidebarOpen: false,
  setSidebarOpen: noop,
  hasBottomBar: false,
  canCollapseSidebar: false,
  sidebarCollapsed: false,
  setSidebarCollapsed: noop,
  peekSidebar: noop,
  panelIsOverlay: false,
  hasPanel: false,
  panelOpen: false,
  setPanelOpen: noop,
  panelLabel: '',
  openCommandPalette: noop,
  scrollElement: null,
  panelMode: 'docked',
  dockTarget: null,
  claimDock: () => noop,
  rowDockTarget: null,
  claimRowDock: () => noop,
}

export const ShellContext = createContext<ShellContextValue>(fallback)

/** Shell controls for slot content: open the drawer, toggle the panel, open the palette. */
export function useShell(): ShellContextValue {
  return useContext(ShellContext)
}

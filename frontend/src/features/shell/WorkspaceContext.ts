import type { CreateKind } from '@/features/sidebar/CreateDestination'
import { createContext, useContext, useEffect } from 'react'
import type { ReactNode } from 'react'
import { createPortal } from 'react-dom'
import type { Workspace } from '@/api/hooks'
import type { OpenGallery } from '@/features/pages/templates/galleryContext'
import type { Crumb } from './TopBar'

/** Places in the top bar that the current page fills with its own controls. */
export interface TopBarSlots {
  /** A contextual return action before the breadcrumbs. */
  back?: HTMLElement | null
  /** Next to the breadcrumb: the confidentiality level of what is open. */
  level: HTMLElement | null
  /** On the right, before the actions: who else is here. */
  presence: HTMLElement | null
  /** On the right: actions on what is open. */
  actions: HTMLElement | null
}

export interface ShellPageValue {
  allWorkspaces?: boolean
  firstCreateKind?: CreateKind
  selectWorkspace?: (id: string) => void
  showAllWorkspaces?: () => void
  requestCreate?: (kind: CreateKind) => void
  /** The workspace shown in the shell: the one in the URL, or the one used last. */
  workspace: Workspace
  /** Sets the breadcrumb and the document title. Ancestors first. */
  setTitle: (crumbs: (string | Crumb)[]) => void
  /** Whether the breadcrumb starts with the workspace of the address. */
  setWorkspaceCrumb?: (shown: boolean) => void
  topBarSlots: TopBarSlots
  openGallery?: OpenGallery
}

export const ShellPageContext = createContext<ShellPageValue | null>(null)

/** In mixed navigation, workspace-wide creation starts with a destination. */
export function useDestinationPicker() {
  const context = useContext(ShellPageContext)
  return context?.allWorkspaces ? context.requestCreate : undefined
}

/** The current workspace. Only inside the app shell. */
export function useCurrentWorkspace(): Workspace {
  const context = useContext(ShellPageContext)
  if (!context) throw new Error('useCurrentWorkspace must be used inside the app shell')
  return context.workspace
}

/** True in a personal workspace, where roles, levels and sharing are hidden. */
export function useIsPersonal(): boolean {
  return useCurrentWorkspace().kind === 'personal'
}

/**
 * Names the page in the top bar and the browser tab. Pass the page title last,
 * after the crumbs leading to it; a crumb with an href links to its page.
 */
export function usePageTitle(...crumbs: (string | Crumb)[]): void {
  const context = useContext(ShellPageContext)
  const setTitle = context?.setTitle
  const key = JSON.stringify(crumbs)
  useEffect(() => {
    setTitle?.(JSON.parse(key) as (string | Crumb)[])
  }, [setTitle, key])
}

/**
 * Leaves the workspace of the address out of the breadcrumb while the page is not about it,
 * such as a search of every workspace.
 */
export function useWorkspaceCrumb(shown: boolean): void {
  const setWorkspaceCrumb = useContext(ShellPageContext)?.setWorkspaceCrumb
  useEffect(() => {
    setWorkspaceCrumb?.(shown)
    return () => setWorkspaceCrumb?.(true)
  }, [setWorkspaceCrumb, shown])
}

/** Renders the controls of the current page into a place of the top bar. */
export function TopBarSlot({ slot, children }: { slot: keyof TopBarSlots; children: ReactNode }) {
  const target = useContext(ShellPageContext)?.topBarSlots[slot]
  return target ? createPortal(children, target) : null
}

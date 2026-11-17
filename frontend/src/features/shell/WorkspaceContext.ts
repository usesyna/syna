import { createContext, useContext, useEffect } from 'react'
import type { Workspace } from '@/api/hooks'

export interface ShellPageValue {
  /** The workspace shown in the shell: the one in the URL, or the one used last. */
  workspace: Workspace
  /** Sets the breadcrumb and the document title. Ancestors first. */
  setTitle: (crumbs: string[]) => void
}

export const ShellPageContext = createContext<ShellPageValue | null>(null)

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
 * after the crumbs leading to it.
 */
export function usePageTitle(...crumbs: string[]): void {
  const context = useContext(ShellPageContext)
  const setTitle = context?.setTitle
  const key = JSON.stringify(crumbs)
  useEffect(() => {
    setTitle?.(JSON.parse(key) as string[])
  }, [setTitle, key])
}

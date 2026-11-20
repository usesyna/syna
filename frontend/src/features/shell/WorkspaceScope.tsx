import { useContext, useMemo } from 'react'
import type { ReactNode } from 'react'
import type { Workspace } from '@/api/hooks'
import { ShellPageContext } from './WorkspaceContext'
import type { Crumb } from './TopBar'

interface WorkspaceScopeProps {
  workspace: Workspace
  /** Leaves the title of the page to the one around it: the pages inside only render. */
  keepTitle?: boolean
  children: ReactNode
}

const ignore = (crumbs: (string | Crumb)[]) => void crumbs

/**
 * Renders a part of a page for another workspace than the one of the shell, such as the
 * settings of a workspace or the conversations of another one: everything inside that asks
 * for the current workspace gets this one.
 */
export function WorkspaceScope({ workspace, keepTitle = false, children }: WorkspaceScopeProps) {
  const outer = useContext(ShellPageContext)
  const value = useMemo(
    () =>
      outer
        ? { ...outer, workspace, setTitle: keepTitle ? ignore : outer.setTitle }
        : {
            workspace,
            setTitle: ignore,
            topBarSlots: { level: null, presence: null, actions: null },
          },
    [outer, workspace, keepTitle],
  )
  return <ShellPageContext.Provider value={value}>{children}</ShellPageContext.Provider>
}

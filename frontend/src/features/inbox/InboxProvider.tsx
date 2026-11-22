import type { ReactNode } from 'react'
import { InboxContext, useInbox } from './api'

export function InboxProvider({
  workspaceId,
  children,
}: {
  workspaceId: string | undefined
  children: ReactNode
}) {
  const inbox = useInbox(workspaceId)
  return <InboxContext.Provider value={inbox}>{children}</InboxContext.Provider>
}

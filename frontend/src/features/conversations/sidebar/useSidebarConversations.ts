import { useMemo } from 'react'
import type { Workspace } from '@/api/hooks'
import { isGuest } from '@/features/guests/access'
import { useContacts } from '@/features/guests/api'
import { useConversations, usePeople } from '../api'
import { othersOf, sharesConversationWorkspace } from '../names'

export function useSidebarConversations(workspace: Workspace | undefined, me: string) {
  const guest = isGuest(workspace)
  const query = useConversations(workspace?.id)
  const members = usePeople(guest ? undefined : workspace?.id)
  const contacts = useContacts(guest ? workspace?.id : undefined)
  const directory = guest ? contacts : members
  const needsDirectory = query.data?.some(
    (c) =>
      !c.archived_at &&
      c.kind !== 'channel' &&
      c.workspace_id !== workspace?.id &&
      othersOf(c, me).length > 0,
  )
  const isPending = query.isPending || (Boolean(needsDirectory) && directory.isPending)
  const data = useMemo(() => {
    if (!workspace || isPending || !query.data) return undefined
    const people = guest
      ? contacts.data
      : members.data?.filter((member) => member.status === 'active' && member.account_active)
    const known = new Set(directory.isSuccess ? people?.map((person) => person.user_id) : [])
    return query.data.filter(
      (c) =>
        c.kind === 'channel' ||
        sharesConversationWorkspace(c, workspace.id, othersOf(c, me), (id) => known.has(id)),
    )
  }, [
    workspace,
    isPending,
    query.data,
    guest,
    directory.isSuccess,
    contacts.data,
    members.data,
    me,
  ])
  return { data, isPending }
}

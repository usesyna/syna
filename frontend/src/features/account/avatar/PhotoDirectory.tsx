import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { rememberPhotos } from '@/components/ui/photos'
import { usePeople } from '@/features/conversations/api'
import { isGuest } from '@/features/guests/access'
import { useContacts } from '@/features/guests/api'
import { photoChanged } from './api'

/**
 * Keeps the photos `Avatar` draws from a user id in step with what the API says about
 * people: the account, the members of the workspace (a guest's contacts), and
 * `avatar.changed`. Mounted once by the shell; draws nothing.
 */
export function PhotoDirectory({ workspace }: { workspace: Workspace | undefined }) {
  const queryClient = useQueryClient()
  const me = useMe().data?.user
  const guest = isGuest(workspace)
  const members = usePeople(workspace && !guest ? workspace.id : undefined).data
  const contacts = useContacts(workspace && guest ? workspace.id : undefined).data

  useEffect(() => {
    if (me) rememberPhotos([{ user_id: me.id, avatar_url: me.avatar_url }])
  }, [me])
  useEffect(() => {
    if (members) rememberPhotos(members)
  }, [members])
  useEffect(() => {
    if (contacts) rememberPhotos(contacts)
  }, [contacts])

  useRealtime<{ user_id: string; avatar_url: string | null }>('avatar.changed', (data) =>
    photoChanged(queryClient, data.user_id, data.avatar_url),
  )
  return null
}

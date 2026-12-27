import { useEffect } from 'react'
import { useInstance } from '@/api/hooks'
import { router } from '@/app/router'
import { useNotificationCounts } from '@/features/notifications/api'
import { keepAppSubscribed, pushSource } from '@/features/notifications/push'
import { nativePush } from '@/lib/server'

/** What notifications need of the app while the person is signed in. Draws nothing. */
export function AppPush() {
  const unread = useNotificationCounts().data?.total
  const instance = useInstance().data
  const source = pushSource(instance)
  const key = source?.key
  const relay = source?.relay

  useEffect(() => {
    if (unread !== undefined) void nativePush().unread({ count: unread })
  }, [unread])

  useEffect(() => {
    // Without a network nothing changes: the next start tries again.
    if (key && relay) keepAppSubscribed({ key, relay }).catch(() => {})
  }, [key, relay])

  useEffect(() => {
    const listening = nativePush().addListener('open', ({ path }) => {
      // Only places of the app.
      if (/^\/(?!\/)/.test(path)) void router.navigate(path)
    })
    return () => listening.remove()
  }, [])

  return null
}

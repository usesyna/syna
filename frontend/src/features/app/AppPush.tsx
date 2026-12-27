import { useEffect } from 'react'
import { router } from '@/app/router'
import { useNotificationCounts } from '@/features/notifications/api'
import { nativePush } from '@/lib/server'

/** What notifications need of the app while the person is signed in. Draws nothing. */
export function AppPush() {
  const unread = useNotificationCounts().data?.total

  useEffect(() => {
    if (unread !== undefined) void nativePush().unread({ count: unread })
  }, [unread])

  useEffect(() => {
    const listening = nativePush().addListener('open', ({ path }) => {
      // Only places of the app.
      if (/^\/(?!\/)/.test(path)) void router.navigate(path)
    })
    return () => listening.remove()
  }, [])

  return null
}

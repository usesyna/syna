import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { api, unwrap } from '@/api/client'
import { queryKeys, useMe } from '@/api/hooks'
import { browserZone } from '@/features/conversations/scheduled/time'
import { forgetBriefingSummaries } from '@/features/home/api'

/**
 * Tells the account where this device is when it moved, so that others see what time it is
 * for the person before writing to them.
 */
export function useSyncTimeZone(): void {
  const queryClient = useQueryClient()
  const user = useMe().data?.user
  const known = user ? (user.time_zone ?? null) : undefined
  useEffect(() => {
    const zone = browserZone()
    if (known === undefined || known === zone) return
    // After what the screen needs first.
    const timer = setTimeout(
      () =>
        void unwrap(api.PATCH('/api/v1/auth/me', { body: { time_zone: zone } })).then(
          (me) => {
            queryClient.setQueryData(queryKeys.me, me)
            // Its day is the one of where the person is.
            forgetBriefingSummaries(queryClient)
          },
          // Told again at the next visit.
          () => undefined,
        ),
      2000,
    )
    return () => clearTimeout(timer)
  }, [known, queryClient])
}

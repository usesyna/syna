import { useQueryClient } from '@tanstack/react-query'
import { RESYNC } from '@/api/realtime'
import { useRealtime } from '@/api/RealtimeProvider'
import { refreshNotifications } from './api'

/** Keeps the notifications current, for whatever shows their unread count: the bell or the bottom bar. */
export function useLiveNotifications() {
  const queryClient = useQueryClient()
  const refresh = () => refreshNotifications(queryClient)
  useRealtime('notification.created', refresh)
  useRealtime('notification.read', refresh)
  useRealtime('notification.invalidated', refresh)
  useRealtime('access.changed', refresh)
  useRealtime(RESYNC, refresh)
}

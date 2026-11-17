import { Bell } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useQueryClient } from '@tanstack/react-query'
import { RESYNC } from '@/api/realtime'
import { useRealtime } from '@/api/RealtimeProvider'
import type { Workspace } from '@/api/hooks'
import { IconButton } from '@/components/ui/Button'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { paths } from '@/lib/paths'
import { refreshNotifications, unreadSplit, useNotificationCounts } from './api'
import { NotificationList } from './NotificationList'

/**
 * The bell of the top bar: the unread count as the server keeps it, and the
 * centre. A popover on wide screens; on a phone it opens the same list as a page.
 */
export function NotificationBell({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('notifications')
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const phone = useMediaQuery(PHONE)
  const [open, setOpen] = useState(false)
  const counts = useNotificationCounts()
  const unread = unreadSplit(counts.data, workspace.id)?.here ?? 0

  // The stream says when something arrived or was read, here or on another device.
  useRealtime('notification.created', () => refreshNotifications(queryClient))
  useRealtime('notification.read', () => refreshNotifications(queryClient))
  useRealtime(RESYNC, () => refreshNotifications(queryClient))

  const label = unread > 0 ? t('bellUnread', { count: unread }) : t('bell')
  const button = (
    <IconButton
      label={label}
      icon={
        <span className="relative grid place-items-center">
          <Bell aria-hidden />
          {unread > 0 ? (
            <span
              aria-hidden
              className="absolute -top-1.5 -right-2 grid h-3.5 min-w-3.5 place-items-center rounded-full bg-secondary px-0.75 text-[0.625rem] leading-none font-bold text-on-secondary tabular-nums"
            >
              {unread > 99 ? '99+' : unread}
            </span>
          ) : null}
        </span>
      }
      onClick={phone ? () => void navigate(paths.notifications(workspace.slug)) : undefined}
    />
  )

  if (phone) return button
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{button}</PopoverTrigger>
      <PopoverContent
        align="end"
        sideOffset={8}
        aria-label={t('title')}
        className="flex max-h-[min(36rem,calc(100dvh-5rem))] w-[26rem] flex-col p-0"
      >
        <NotificationList workspace={workspace} onNavigate={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  )
}

import { Bell, House, MessagesSquare, Plus, Search } from 'lucide-react'
import { useLayoutEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { useNotificationCounts } from '@/features/notifications/api'
import { useLiveNotifications } from '@/features/notifications/live'
import { cn } from '@/lib/cn'
import { useKeyboardOpen } from '@/lib/useKeyboardOpen'
import { useShell } from './ShellContext'

interface BottomBarProps {
  /** Left out for a guest, who has no home but their conversations. */
  home?: string
  /** The search page; left out, Search opens the palette. */
  search?: string
  /** Left out for a guest, who has nowhere to keep what they capture. */
  onCapture?: () => void
  chat: string
  notifications: string
  /** Conversations with something new. */
  unreadChats: number
}

const itemClasses = cn(
  'relative flex min-w-0 flex-1 cursor-pointer flex-col items-center justify-center gap-0.5 text-2xs font-medium text-fg-subtle',
  'transition-colors duration-(--duration-fast) ease-out active:bg-subtle',
  'focus-visible:outline-none focus-visible:before:absolute focus-visible:before:inset-1 focus-visible:before:rounded-sm focus-visible:before:outline-2 focus-visible:before:outline-focus',
  // The current place is marked like a tab, on the edge the bar shares with the page.
  'aria-[current=page]:font-semibold aria-[current=page]:text-secondary-text',
  'aria-[current=page]:after:absolute aria-[current=page]:after:inset-x-4 aria-[current=page]:after:-top-px aria-[current=page]:after:h-0.5 aria-[current=page]:after:rounded-b-xs aria-[current=page]:after:bg-secondary-text',
)

/**
 * The way around on a phone: a row of its own under the page, so it never covers the last
 * line or a composer. The rest is in the sidebar, behind the name in the top bar. It leaves its
 * room to the keyboard while that is open.
 */
export function BottomBar({
  home,
  search,
  onCapture,
  chat,
  notifications,
  unreadChats,
}: BottomBarProps) {
  const { t } = useTranslation('shell')
  const { pathname } = useLocation()
  const { openCommandPalette } = useShell()
  const keyboard = useKeyboardOpen()
  const unreadNotifications = useNotificationCounts().data?.total ?? 0
  useLiveNotifications()

  // What floats at the bottom of the screen (toasts, uploads, selections) stays above the bar.
  useLayoutEffect(() => {
    if (keyboard) return
    const root = document.documentElement
    root.style.setProperty('--bottom-inset', 'calc(var(--bottom-bar-height) + var(--safe-bottom))')
    return () => void root.style.removeProperty('--bottom-inset')
  }, [keyboard])

  if (keyboard) return null
  const inside = (path: string) => pathname === path || pathname.startsWith(`${path}/`)
  return (
    <nav
      aria-label={t('bottomBar.label')}
      data-print="hide"
      data-navigation-intent
      className="flex h-[calc(var(--bottom-bar-height)+var(--safe-bottom))] border-t border-border bg-surface pb-(--safe-bottom) select-none"
    >
      {home ? (
        <BarLink to={home} current={pathname.replace(/\/$/, '') === home} icon={<House />}>
          {t('home')}
        </BarLink>
      ) : null}
      {search ? (
        <BarLink to={search} current={inside(search)} icon={<Search />}>
          {t('bottomBar.search')}
        </BarLink>
      ) : (
        <button type="button" className={itemClasses} onClick={openCommandPalette}>
          <BarIcon icon={<Search />} />
          <span className="max-w-full truncate">{t('bottomBar.search')}</span>
        </button>
      )}
      {onCapture ? (
        <button
          type="button"
          aria-haspopup="dialog"
          aria-label={t('bottomBar.capture')}
          className="group/capture grid min-w-0 flex-1 cursor-pointer place-items-center focus-visible:outline-none"
          onClick={onCapture}
        >
          <span className="grid size-10 place-items-center rounded-lg bg-secondary text-on-secondary shadow-button transition-[background-color,scale] duration-(--duration-fast) ease-out group-focus-visible/capture:shadow-focus group-active/capture:scale-95 group-active/capture:bg-secondary-hover [&>svg]:size-5">
            <Plus aria-hidden />
          </span>
        </button>
      ) : null}
      <BarLink
        to={chat}
        current={inside('/messages') || /^\/w\/[^/]+\/c(\/|$)/.test(pathname)}
        icon={<MessagesSquare />}
        count={unreadChats}
        countLabel={t('bottomBar.chatUnread', { count: unreadChats })}
      >
        {t('bottomBar.chat')}
      </BarLink>
      <BarLink
        to={notifications}
        current={/^\/w\/[^/]+\/notifications\/?$/.test(pathname)}
        icon={<Bell />}
        count={unreadNotifications}
        countLabel={t('bottomBar.notificationsUnread', { count: unreadNotifications })}
      >
        {t('bottomBar.notifications')}
      </BarLink>
    </nav>
  )
}

function BarIcon({ icon, count = 0 }: { icon: ReactNode; count?: number }) {
  return (
    <span aria-hidden className="relative grid place-items-center [&>svg]:size-5">
      {icon}
      {count > 0 ? (
        <span className="absolute -top-1.5 left-3 grid h-4 min-w-4 place-items-center rounded-full bg-secondary px-1 text-[0.625rem] leading-none font-bold text-on-secondary tabular-nums ring-2 ring-surface">
          {count > 99 ? '99+' : count}
        </span>
      ) : null}
    </span>
  )
}

function BarLink({
  to,
  current,
  icon,
  count = 0,
  countLabel,
  children,
}: {
  to: string
  current: boolean
  icon: ReactNode
  count?: number
  countLabel?: string
  children: string
}) {
  return (
    <Link
      to={to}
      aria-current={current ? 'page' : undefined}
      aria-label={count > 0 ? countLabel : undefined}
      className={itemClasses}
    >
      <BarIcon icon={icon} count={count} />
      <span className="max-w-full truncate">{children}</span>
    </Link>
  )
}

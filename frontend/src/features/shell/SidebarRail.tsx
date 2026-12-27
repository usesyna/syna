import { Layers, MessagesSquare, Search } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Avatar } from '@/components/ui/Avatar'
import { modKeyLabel } from '@/components/ui/Kbd'
import { Tooltip } from '@/components/ui/Tooltip'
import { UserMenu } from '@/features/account/status/UserMenu'
import type { UserMenuProps } from '@/features/account/status/UserMenu'
import { useSidebarArrangement } from '@/features/sidebar/context'
import { cn } from '@/lib/cn'
import type { SidebarNavItem, SidebarWorkspace } from './Sidebar'
import { useShell } from './ShellContext'

interface SidebarRailProps {
  workspace: SidebarWorkspace
  nav: SidebarNavItem[]
  /** Conversations, in the bar of a phone and here. */
  chat: { href: string; current: boolean; count: number }
  account: UserMenuProps
}

const itemClasses = cn(
  'relative grid size-10 cursor-pointer place-items-center rounded-md text-fg-subtle pointer-coarse:size-11',
  'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg active:bg-glass-active',
  'aria-[current=page]:bg-glass-selected aria-[current=page]:text-secondary-text aria-[current=page]:shadow-lifted',
  '[&_svg]:size-4.5',
)

/** The picture of what the sidebar shows, and the button that opens it on small screens. */
export function WorkspacePicture({ workspace }: { workspace: SidebarWorkspace }) {
  return workspace.id === 'all' ? (
    <Layers aria-hidden className="text-secondary-text" />
  ) : (
    <Avatar name={workspace.name} icon={workspace.icon} size="md" shape="square" decorative />
  )
}

/** The sidebar where there is no room for it: its first entries, and the way to the rest. */
export function SidebarRail({ workspace, nav, chat, account }: SidebarRailProps) {
  const { t } = useTranslation()
  const { t: tShell } = useTranslation('shell')
  const { sidebarOpen, setSidebarOpen, openCommandPalette } = useShell()
  // The entries the person keeps, in their order.
  const kept = useSidebarArrangement()?.arrangement.tools.visible
  const shown = kept ? kept.flatMap((id) => nav.find((item) => item.id === id) ?? []) : nav
  return (
    <div data-navigation-intent className="flex min-h-0 flex-1 flex-col items-center gap-1 py-2">
      <Tooltip content={t('shell.openSidebar')} shortcut={`${modKeyLabel()}\\`} side="right">
        <button
          type="button"
          aria-label={t('shell.openSidebar')}
          aria-haspopup="dialog"
          aria-expanded={sidebarOpen}
          className={itemClasses}
          onClick={() => setSidebarOpen(true)}
        >
          <WorkspacePicture workspace={workspace} />
        </button>
      </Tooltip>
      <Tooltip content={t('shell.search')} shortcut={`${modKeyLabel()}K`} side="right">
        <button
          type="button"
          aria-label={t('shell.search')}
          className={itemClasses}
          onClick={openCommandPalette}
        >
          <Search aria-hidden />
        </button>
      </Tooltip>
      <span aria-hidden className="my-1 h-px w-6 shrink-0 bg-glass-divider" />
      <nav
        aria-label={t('shell.nav')}
        className="grid min-h-0 gap-1 overflow-y-auto [scrollbar-width:none]"
      >
        {shown.map((item) => (
          <RailLink key={item.id} {...item} />
        ))}
        <RailLink
          {...chat}
          icon={<MessagesSquare aria-hidden />}
          label={tShell('bottomBar.chat')}
          countLabel={tShell('bottomBar.chatUnread', { count: chat.count })}
        />
      </nav>
      <div className="mt-auto">
        <UserMenu {...account} compact />
      </div>
    </div>
  )
}

function RailLink({
  href,
  current,
  icon,
  label,
  count = 0,
  countLabel,
}: {
  href: string
  current?: boolean
  icon: ReactNode
  label: string
  count?: number
  countLabel?: string
}) {
  return (
    <Tooltip content={label} side="right">
      <Link
        to={href}
        aria-label={count > 0 ? `${label}, ${countLabel ?? count}` : label}
        aria-current={current ? 'page' : undefined}
        className={itemClasses}
      >
        {icon}
        {count > 0 ? (
          <span
            aria-hidden
            className="absolute top-2 right-2 size-2 rounded-full bg-accent ring-2 ring-surface"
          />
        ) : null}
      </Link>
    </Tooltip>
  )
}

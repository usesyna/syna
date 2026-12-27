import { ChevronsUpDown, PanelLeftOpen, PanelRightOpen } from 'lucide-react'
import { Fragment, useEffect, useRef } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { LevelBadge } from '@/components/ui/Badge'
import type { Level } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { modKeyLabel } from '@/components/ui/Kbd'
import { useHalf } from '@/features/beside/store'
import { cn } from '@/lib/cn'
import { EDGE_INTENT_MS } from './edgeIntent'
import { useShell } from './ShellContext'
import type { SidebarWorkspace } from './Sidebar'
import { WorkspacePicture } from './SidebarRail'

export interface Crumb {
  label: string
  href?: string
}

interface TopBarProps {
  /** What the sidebar shows: on a phone its name opens it. */
  workspace: SidebarWorkspace
  /** The home names the workspace, and nothing else. */
  home?: boolean
  workspaceControl?: ReactNode
  /** Ancestors first; the last crumb is the current page. */
  breadcrumb: Crumb[]
  back?: ReactNode
  /** Confidentiality level of the current page. Always shown when known. */
  level?: Level
  /** In place of `level`: a control that shows the level and changes it. */
  levelControl?: ReactNode
  /** Usually a <Presence />. Hidden on narrow screens. */
  presence?: ReactNode
  /** Page actions on the right, such as Share and a menu. */
  actions?: ReactNode
  /** The star that makes what is open a favourite, before the actions. */
  star?: ReactNode
  /** The notification bell, last before the panel toggle. The bottom bar has it on phones. */
  bell?: ReactNode
  /** Swaps and closes the halves, while there are two. */
  halves?: ReactNode
}

/**
 * The glass bar over the top of the sheet. Content scrolls under it; its hairline
 * appears only then (the sheet carries data-scrolled).
 */
export function TopBar({
  workspace,
  home = false,
  workspaceControl,
  breadcrumb,
  back,
  level,
  levelControl,
  presence,
  actions,
  star,
  bell,
  halves,
}: TopBarProps) {
  const { t } = useTranslation()
  const {
    sidebarOpen,
    hasBottomBar,
    setSidebarOpen,
    sidebarCollapsed,
    setSidebarCollapsed,
    peekSidebar,
    hasPanel,
    panelOpen,
    setPanelOpen,
    panelLabel,
  } = useShell()
  const half = useHalf()
  const peekTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  useEffect(() => () => clearTimeout(peekTimer.current), [])
  const ancestors = breadcrumb.slice(0, -1)
  const current = breadcrumb.at(-1)

  return (
    <header
      className={cn(
        'glass-bar absolute inset-x-0 top-0 z-(--z-bar) flex h-(--topbar-height) items-center gap-2 border-b border-transparent pr-3 pl-2 text-sm sm:pl-5',
        'transition-[border-color,box-shadow] duration-(--duration-base) ease-out',
        'group-data-scrolled/sheet:border-glass-divider group-data-scrolled/sheet:shadow-bar',
      )}
    >
      {/* The way back takes its place, as in a conversation. */}
      {hasBottomBar ? (
        <button
          type="button"
          aria-label={t('shell.openSidebar')}
          aria-haspopup="dialog"
          aria-expanded={sidebarOpen}
          onClick={() => setSidebarOpen(true)}
          className="flex h-11 min-w-11 cursor-pointer items-center gap-1.5 rounded-sm px-1.5 transition-colors duration-(--duration-fast) ease-out active:bg-glass-active in-[header:has([data-back])]:hidden"
        >
          <WorkspacePicture workspace={workspace} />
          {home ? (
            <span className="min-w-0 truncate font-display font-semibold tracking-heading">
              {workspace.name}
            </span>
          ) : null}
          <ChevronsUpDown aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
        </button>
      ) : null}

      {sidebarCollapsed ? (
        <IconButton
          label={t('shell.showSidebar')}
          shortcut={`${modKeyLabel()}\\`}
          icon={<PanelLeftOpen aria-hidden />}
          onClick={() => {
            clearTimeout(peekTimer.current)
            setSidebarCollapsed(false)
          }}
          // Resting on it floats the sidebar in; a click keeps it open.
          onPointerEnter={(event) => {
            if (event.pointerType === 'touch') return
            clearTimeout(peekTimer.current)
            peekTimer.current = setTimeout(peekSidebar, EDGE_INTENT_MS)
          }}
          onPointerLeave={() => clearTimeout(peekTimer.current)}
        />
      ) : null}

      {back}
      <nav
        aria-label={t('shell.breadcrumb')}
        className={cn(
          '-ml-1.5 flex min-w-0 items-center gap-0.5 whitespace-nowrap text-fg-muted',
          hasBottomBar && home && 'hidden',
        )}
      >
        {half || hasBottomBar ? null : workspaceControl}
        {workspaceControl && !half && !hasBottomBar && (
          <span aria-hidden className="text-fg-disabled">
            /
          </span>
        )}
        {ancestors.map((crumb, index) => (
          <Fragment key={`${crumb.label}-${index}`}>
            <span className={cn('hidden', !half && 'md:contents')}>
              {crumb.href ? (
                <Link
                  to={crumb.href}
                  className="inline-flex h-6.5 min-w-0 items-center rounded-sm px-1.5 transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg"
                >
                  <span className="truncate">{crumb.label}</span>
                </Link>
              ) : (
                <span className="min-w-0 truncate px-1.5">{crumb.label}</span>
              )}
              <span aria-hidden className="shrink-0 text-fg-disabled">
                /
              </span>
            </span>
          </Fragment>
        ))}
        {current ? (
          <span aria-current="page" className="truncate px-1.5 font-semibold text-fg">
            {current.label}
          </span>
        ) : null}
      </nav>

      {/* On a phone, or in half a window, the level is its shield alone: the title is what
          says where you are. */}
      {level || levelControl ? (
        <div
          className={cn(
            'contents max-sm:[&_[data-level-label]]:sr-only',
            half && '[&_[data-level-label]]:sr-only',
          )}
        >
          {level ? <LevelBadge level={level} className="shrink-0" /> : null}
          {levelControl}
        </div>
      ) : null}

      <div className="ml-auto flex shrink-0 items-center gap-2">
        {presence ? <div className="hidden sm:contents">{presence}</div> : null}
        {star || actions ? (
          <div className="flex items-center gap-1">
            {/* On a phone the star is in the "…" menu of what is open: the title needs the room. */}
            {star ? <div className="hidden sm:contents">{star}</div> : null}
            {actions}
          </div>
        ) : null}
        {hasBottomBar ? null : bell}
        {hasPanel && !panelOpen ? (
          <IconButton
            label={t('shell.showPanel', { name: panelLabel })}
            icon={<PanelRightOpen aria-hidden />}
            onClick={() => setPanelOpen(true)}
          />
        ) : null}
        {halves}
      </div>
    </header>
  )
}

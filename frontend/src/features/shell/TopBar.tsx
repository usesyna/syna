import { Menu, PanelRightOpen } from 'lucide-react'
import { Fragment } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { LevelBadge } from '@/components/ui/Badge'
import type { Level } from '@/components/ui/Badge'
import { IconButton } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import { useShell } from './ShellContext'

export interface Crumb {
  label: string
  href?: string
}

interface TopBarProps {
  /** Ancestors first; the last crumb is the current page. */
  breadcrumb: Crumb[]
  /** Confidentiality level of the current page. Always shown when known. */
  level?: Level
  /** In place of `level`: a control that shows the level and changes it. */
  levelControl?: ReactNode
  /** Usually a <Presence />. Hidden on narrow screens. */
  presence?: ReactNode
  /** Page actions on the right, such as Share and a menu. */
  actions?: ReactNode
}

export function TopBar({ breadcrumb, level, levelControl, presence, actions }: TopBarProps) {
  const { t } = useTranslation()
  const { sidebarIsDrawer, setSidebarOpen, hasPanel, panelOpen, setPanelOpen, panelLabel } =
    useShell()
  const ancestors = breadcrumb.slice(0, -1)
  const current = breadcrumb.at(-1)

  return (
    <header className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-border pr-3 pl-2 sm:gap-3 lg:pl-5">
      {sidebarIsDrawer ? (
        <IconButton
          label={t('shell.openSidebar')}
          icon={<Menu aria-hidden />}
          onClick={() => setSidebarOpen(true)}
        />
      ) : null}

      <nav
        aria-label={t('shell.breadcrumb')}
        className="flex min-w-0 items-center gap-1.5 text-sm whitespace-nowrap text-fg-subtle"
      >
        {ancestors.map((crumb, index) => (
          <Fragment key={`${crumb.label}-${index}`}>
            <span className="hidden md:contents">
              {crumb.href ? (
                <Link to={crumb.href} className="hover:text-fg">
                  {crumb.label}
                </Link>
              ) : (
                <span>{crumb.label}</span>
              )}
              <span aria-hidden className="text-fg-disabled">
                /
              </span>
            </span>
          </Fragment>
        ))}
        {current ? (
          <span aria-current="page" className="truncate font-semibold text-fg">
            {current.label}
          </span>
        ) : null}
      </nav>

      {level ? <LevelBadge level={level} className="shrink-0" /> : null}
      {levelControl}

      <div className="ml-auto flex shrink-0 items-center gap-2 sm:gap-3">
        {presence ? <div className="hidden sm:contents">{presence}</div> : null}
        {actions ? <div className="flex items-center gap-1">{actions}</div> : null}
        {hasPanel && !panelOpen ? (
          <IconButton
            label={t('shell.showPanel', { name: panelLabel })}
            icon={<PanelRightOpen aria-hidden />}
            onClick={() => setPanelOpen(true)}
            className={cn('-ml-1')}
          />
        ) : null}
      </div>
    </header>
  )
}

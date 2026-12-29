import { ChevronDown } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink, useLocation, useNavigate } from 'react-router'
import { Count } from '@/components/ui/Badge'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { navTabClasses } from '@/components/ui/Tabs'
import { useReviewCount } from '@/features/review/api'
import { columnClass, FrameColumnContext } from '@/features/shell/column'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import type { ScopeTab } from './tabs'
import { splitTabs, tabPath } from './tabs'

interface ScopeFrameProps {
  /** The project's mark, or nothing for "All projects". */
  leading?: ReactNode
  title: string
  titleAction?: ReactNode
  /** One quiet line under the title. */
  meta?: ReactNode
  actions?: ReactNode
  tabs: ScopeTab[]
  /** One of the sources here is failing: the Sources tab carries a quiet dot. */
  sourcesAttention?: boolean
  /** Items of its sources waiting to be sorted: counted on the tab. */
  sourcesSorting?: number
  /** The project the tabs belong to; none for "All projects". */
  project?: { id: string; slug: string }
  /** The tool fills the sheet below the tabs (the graph) instead of scrolling with them. */
  fill?: boolean
  children: ReactNode
}

/**
 * The header and the tab bar of a project's page and of "All projects". It stays
 * mounted while the person moves between tabs: only the tool below it changes.
 */
export function ScopeFrame({
  leading,
  title,
  titleAction,
  meta,
  actions,
  tabs,
  sourcesAttention = false,
  sourcesSorting = 0,
  project,
  fill = false,
  children,
}: ScopeFrameProps) {
  const { t } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const bar = useRef<HTMLElement>(null)
  // The column of the page a project opens on, when it is not the one of the tools.
  const [ownColumn, setOwnColumn] = useState<string | null>(null)
  const counted = tabs.includes('review')
  const reviewCount = useReviewCount(workspace.id, project?.id, counted).data
  // Whether the tab carries a count, not the count itself: filing an item does not scroll.
  const sorting = sourcesSorting > 0
  const pathOf = (tab: ScopeTab) =>
    tabPath(workspace.slug, tab, project?.slug, tabs.includes('home'))
  // The workspace-wide tools are few enough to stay side by side.
  const { shown, more } = project
    ? splitTabs(tabs, {
        waiting: Boolean(reviewCount),
        current: tabs.find(
          (tab) =>
            tab !== 'home' &&
            tab !== 'overview' &&
            (pathname === pathOf(tab) || pathname.startsWith(`${pathOf(tab)}/`)),
        ),
      })
    : { shown: tabs, more: [] }

  // On a phone the tabs scroll sideways: the current one stays in view, also once
  // the marks that arrive later (what waits for review, a source in trouble) widen the row.
  useEffect(() => {
    bar.current
      ?.querySelector('[aria-current=page]')
      ?.scrollIntoView({ inline: 'nearest', block: 'nearest' })
  }, [pathname, reviewCount, sourcesAttention, sorting, tabs.length])

  return (
    <div className={cn('flex flex-col', fill ? 'h-full min-h-0' : 'min-h-full')}>
      <div className={cn('shrink-0 px-4 pt-4 sm:px-8 sm:pt-6', columnClass, ownColumn)}>
        <header className="flex flex-wrap items-center gap-x-4 gap-y-3">
          <div className="flex min-w-0 flex-1 basis-64 items-center gap-3">
            {leading}
            <div className="min-w-0">
              <div className="flex min-w-0 items-center gap-1">
                <h1 className="truncate font-display text-2xl leading-tight font-bold tracking-display">
                  {title}
                </h1>
                {titleAction}
              </div>
              {meta ? (
                <div className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-sm text-fg-subtle">
                  {meta}
                </div>
              ) : null}
            </div>
          </div>
          {actions ? <div className="flex flex-wrap gap-2">{actions}</div> : null}
        </header>
        <nav
          ref={bar}
          aria-label={project ? t('tabs.projectLabel', { name: title }) : t('tabs.allLabel')}
          className="mt-4 flex gap-5 overflow-x-auto border-b border-border [scrollbar-width:none] max-sm:-mx-4 max-sm:scroll-px-4 max-sm:px-4 [&::-webkit-scrollbar]:hidden"
        >
          {shown.map((tab) => (
            <NavLink
              key={tab}
              to={pathOf(tab)}
              end={tab === 'home' || tab === 'overview'}
              className={navTabClasses}
            >
              {t(`tabs.${tab}`)}
              {tab === 'review' && reviewCount ? (
                <>
                  <Count aria-hidden value={reviewCount} />
                  <span className="sr-only">{t('tabs.reviewWaiting', { count: reviewCount })}</span>
                </>
              ) : null}
              {tab === 'sources' && sourcesSorting ? (
                <>
                  <Count aria-hidden value={sourcesSorting} />
                  <span className="sr-only">
                    {t('tabs.sourcesSorting', { count: sourcesSorting })}
                  </span>
                </>
              ) : null}
              {tab === 'sources' && sourcesAttention ? (
                <>
                  <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-danger" />
                  <span className="sr-only">{t('tabs.sourcesAttention')}</span>
                </>
              ) : null}
            </NavLink>
          ))}
          {more.length > 0 ? (
            <DropdownMenu>
              <DropdownMenuTrigger className={navTabClasses}>
                {t('tabs.more')}
                <ChevronDown aria-hidden className={iconSm} />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="min-w-44">
                {more.map((tab) => (
                  <DropdownMenuItem key={tab} onSelect={() => void navigate(pathOf(tab))}>
                    {t(`tabs.${tab}`)}
                  </DropdownMenuItem>
                ))}
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </nav>
      </div>
      <FrameColumnContext.Provider value={setOwnColumn}>
        <div
          className={cn(
            'flex flex-1 flex-col',
            fill && 'min-h-0',
            !fill && !ownColumn && columnClass,
          )}
        >
          {children}
        </div>
      </FrameColumnContext.Provider>
    </div>
  )
}

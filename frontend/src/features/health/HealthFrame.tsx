import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router'
import { useProjectScope } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { healthPaths } from './paths'

const segment = cn(
  'inline-flex h-6 cursor-pointer items-center rounded-sm px-2.5 text-xs font-semibold whitespace-nowrap text-fg-muted',
  'transition-[background-color,color,box-shadow] duration-(--duration-fast) ease-out hover:text-fg',
  'focus-visible:shadow-focus focus-visible:outline-none',
  'aria-[current=page]:bg-raised aria-[current=page]:text-fg aria-[current=page]:shadow-[var(--shadow-control),inset_0_0_0_1px_var(--glass-divider)]',
)

/** The parts of knowledge health: pages gone stale, questions with no answer, facts that
 * disagree. */
export function HealthNav() {
  const { t } = useTranslation('health')
  const workspace = useCurrentWorkspace()
  const scope = useProjectScope()
  const pages = scope
    ? paths.projectTab(workspace.slug, scope.slug, 'health')
    : healthPaths.pages(workspace.slug)
  return (
    <nav
      aria-label={t('nav.label')}
      className="inline-flex max-w-full gap-0.5 overflow-x-auto rounded-md bg-glass-hover p-0.5 shadow-[inset_0_0_0_1px_var(--glass-divider)] [scrollbar-width:none]"
    >
      <NavLink to={pages} end className={segment}>
        {t('nav.pages')}
      </NavLink>
      <NavLink
        to={scope ? `${pages}/unanswered` : healthPaths.unanswered(workspace.slug)}
        end
        className={segment}
      >
        {t('nav.questions')}
      </NavLink>
      <NavLink
        to={scope ? `${pages}/contradictions` : healthPaths.contradictions(workspace.slug)}
        end
        className={segment}
      >
        {t('nav.contradictions')}
      </NavLink>
    </nav>
  )
}

interface HealthFrameProps {
  title: string
  lead?: ReactNode
  children?: ReactNode
}

/** A screen of knowledge health, under the Health tab: its two halves, then the page itself. */
export function HealthFrame({ title, lead, children }: HealthFrameProps) {
  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      <div className="max-w-200">
        <HealthNav />
        <h2 className="sr-only">{title}</h2>
        {lead ? <p className="mt-4 max-w-(--measure) text-sm text-fg-muted">{lead}</p> : null}
        {children ? <div className="mt-6">{children}</div> : null}
      </div>
    </div>
  )
}

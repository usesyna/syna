import { useTranslation } from 'react-i18next'
import { NavLink } from 'react-router'
import { Count } from '@/components/ui/Badge'
import { useProjectScope } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useContradictionCount } from './contradictions'

const segment = cn(
  'inline-flex h-6 cursor-pointer items-center gap-1.5 rounded-sm px-2.5 text-xs font-semibold whitespace-nowrap text-fg-muted',
  'transition-[background-color,color,box-shadow] duration-(--duration-fast) ease-out hover:text-fg',
  'focus-visible:shadow-focus focus-visible:outline-none',
  'aria-[current=page]:bg-raised aria-[current=page]:text-fg aria-[current=page]:shadow-[var(--shadow-control),inset_0_0_0_1px_var(--glass-divider)]',
)

/** Where the review inbox of the current scope lives. */
export function useReviewBase(): string {
  const workspace = useCurrentWorkspace()
  const scope = useProjectScope()
  return scope
    ? paths.projectTab(workspace.slug, scope.slug, 'review')
    : paths.review(workspace.slug)
}

/** The two halves of the review inbox: contradicting facts, and facts and reports. */
export function ReviewNav() {
  const { t } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const scope = useProjectScope()
  const base = useReviewBase()
  const count = useContradictionCount(workspace.id, scope?.id).data ?? 0
  return (
    <nav
      aria-label={t('nav.label')}
      className="inline-flex max-w-full gap-0.5 overflow-x-auto rounded-md bg-glass-hover p-0.5 shadow-[inset_0_0_0_1px_var(--glass-divider)] [scrollbar-width:none]"
    >
      <NavLink to={`${base}/contradictions`} end className={segment}>
        {t('nav.contradictions')}
        {count ? <Count value={count} /> : null}
      </NavLink>
      <NavLink to={base} end className={segment}>
        {t('nav.facts')}
      </NavLink>
    </nav>
  )
}

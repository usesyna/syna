import { Check } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import type { Import } from './api'

export const IMPORT_STEPS = ['reading', 'pages', 'attachments', 'content'] as const
type StepName = (typeof IMPORT_STEPS)[number]

/** How far along the import is, from 0 to 1, when its step has a total. */
export function progressFraction(progress: Import['progress']): number | null {
  if (!progress || progress.total <= 0) return null
  return Math.min(1, progress.done / progress.total)
}

/** Step three: what the import is doing now. The person can leave: it keeps going. */
export function ProgressStep({
  row,
  workspaceSlug,
  project,
}: {
  row: Import
  workspaceSlug: string
  project: Project
}) {
  const { t, i18n } = useTranslation('imports')
  const progress = row.progress
  const step = IMPORT_STEPS.find((name) => name === progress?.step)
  const at = step ? IMPORT_STEPS.indexOf(step) : -1
  const fraction = progressFraction(progress)
  const percent = fraction === null ? null : Math.round(fraction * 100)

  // Announced when the step changes and every tenth, not on every tick.
  const announce = step
    ? percent === null
      ? t(`progress.steps.${step}`)
      : t('progress.announce', {
          step: t(`progress.steps.${step}`),
          percent: Math.floor(percent / 10) * 10,
        })
    : t('progress.queued')

  return (
    <div className="grid gap-6">
      <p role="status" className="sr-only">
        {announce}
      </p>
      <ol className="grid gap-1" aria-label={t('progress.label')}>
        {IMPORT_STEPS.map((name: StepName, index) => {
          const state = index < at ? 'done' : index === at ? 'active' : 'next'
          const showBar = state === 'active'
          return (
            <li
              key={name}
              aria-current={state === 'active' ? 'step' : undefined}
              className={cn(
                'grid gap-2 rounded-md px-3 py-2.5',
                'transition-colors duration-(--duration-base) ease-out motion-reduce:transition-none',
                state === 'active' && 'bg-subtle',
              )}
            >
              <div className="flex items-center gap-3">
                <span
                  aria-hidden
                  className={cn(
                    'grid size-5 shrink-0 place-items-center rounded-full text-2xs font-bold tabular-nums',
                    state === 'done' && 'bg-secondary text-on-secondary',
                    state === 'active' &&
                      'bg-secondary-soft text-secondary-text ring-1 ring-secondary',
                    state === 'next' && 'bg-muted text-fg-subtle',
                  )}
                >
                  {state === 'done' ? <Check className="size-3 stroke-[3]" /> : index + 1}
                </span>
                <span
                  className={cn(
                    'min-w-0 flex-1 font-medium',
                    state === 'next' && 'text-fg-subtle',
                    state === 'done' && 'text-fg-muted',
                  )}
                >
                  {t(`progress.steps.${name}`)}
                </span>
                {showBar && progress && progress.total > 0 ? (
                  <span className="text-sm text-fg-muted tabular-nums">
                    {t('progress.count', {
                      done: formatNumber(progress.done, i18n.language),
                      total: formatNumber(progress.total, i18n.language),
                    })}
                  </span>
                ) : null}
              </div>
              {showBar ? (
                fraction === null ? (
                  <Skeleton className="ml-8 h-1.5 w-1/3" />
                ) : (
                  <div
                    role="progressbar"
                    aria-label={t(`progress.steps.${name}`)}
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={percent ?? 0}
                    className="ml-8 h-1.5 overflow-hidden rounded-full bg-muted"
                  >
                    <div
                      className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-base) ease-out motion-reduce:transition-none"
                      style={{ width: `${(fraction ?? 0) * 100}%` }}
                    />
                  </div>
                )
              ) : null}
            </li>
          )
        })}
      </ol>
      {step ? null : <p className="text-sm text-fg-muted">{t('progress.queuedHelp')}</p>}
      <div className="grid gap-3 rounded-lg bg-subtle px-4 py-3 text-sm text-fg-muted">
        <p>{t('progress.leave')}</p>
        <div>
          <Button asChild>
            <Link to={paths.project(workspaceSlug, project.slug)}>
              {t('progress.back', { project: project.name })}
            </Link>
          </Button>
        </div>
      </div>
    </div>
  )
}

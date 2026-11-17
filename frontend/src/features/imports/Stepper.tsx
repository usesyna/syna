import { Check } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'

export const STEPS = ['source', 'review', 'import', 'done'] as const
export type Step = (typeof STEPS)[number]

/** Where the person is in the four steps. On a phone only the current one is named. */
export function Stepper({ current }: { current: Step }) {
  const { t } = useTranslation('imports')
  const at = STEPS.indexOf(current)
  return (
    <ol aria-label={t('steps.label')} className="flex items-center gap-2 text-sm">
      {STEPS.map((step, index) => {
        const state = index < at ? 'done' : index === at ? 'current' : 'next'
        return (
          <li
            key={step}
            aria-current={state === 'current' ? 'step' : undefined}
            className={cn(
              'flex items-center gap-2',
              state === 'current' ? 'font-semibold text-fg' : 'text-fg-subtle',
              index > 0 &&
                'before:mr-1 before:hidden before:h-px before:w-6 before:bg-border-strong sm:before:block',
            )}
          >
            <span
              aria-hidden
              className={cn(
                'grid size-5 place-items-center rounded-full text-2xs font-bold tabular-nums',
                'transition-colors duration-(--duration-base) ease-out motion-reduce:transition-none',
                state === 'done' && 'bg-secondary text-on-secondary',
                state === 'current' &&
                  'bg-secondary-soft text-secondary-text ring-1 ring-secondary',
                state === 'next' && 'bg-muted text-fg-subtle',
              )}
            >
              {state === 'done' ? <Check className="size-3 stroke-[3]" /> : index + 1}
            </span>
            <span className={cn(state === 'current' ? '' : 'hidden sm:inline')}>
              {t(`steps.${step}`)}
            </span>
            {state === 'done' ? <span className="sr-only">{t('steps.completed')}</span> : null}
          </li>
        )
      })}
    </ol>
  )
}

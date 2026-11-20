import { ChevronRight } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { iconXs } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { KNOWN_TOOLS, stepCounts, stepFell, stepKind } from './steps'
import type { StepView } from './steps'

type ToolKey = `steps.tool.${string}`

/** What a step did, in the person's language; the server's English label otherwise. */
function useStepLabel() {
  const { t } = useTranslation('ask')
  return (step: StepView) =>
    KNOWN_TOOLS.includes(step.tool)
      ? t(`steps.tool.${step.tool}` as ToolKey as 'steps.tool.search')
      : step.label
}

/**
 * The tools the assistant called, folded into one quiet line ("Searched, read 3 items");
 * opened, one label per step. Never what a tool read.
 */
export function AgentSteps({ steps }: { steps: StepView[] }) {
  const { t } = useTranslation('ask')
  const label = useStepLabel()
  const [open, setOpen] = useState(false)
  const listId = useId()
  if (!steps.length) return null

  const running = steps.findLast((step) => step.outcome === null)
  const parts = stepCounts(steps).map(([kind, count]) => t(`steps.${kind}`, { count }))
  const summary = parts.join(', ')
  const text = running
    ? t(`steps.now.${stepKind(running.tool)}`)
    : summary.charAt(0).toUpperCase() + summary.slice(1)

  return (
    <div className="mb-2 text-xs text-fg-subtle">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen(!open)}
        className="-mx-1 inline-flex max-w-full cursor-pointer items-center gap-1 rounded-xs px-1 py-0.5 text-left transition-colors duration-(--duration-fast) ease-out hover:text-fg-muted focus-visible:shadow-focus focus-visible:outline-none"
      >
        <ChevronRight
          aria-hidden
          className={cn(
            iconXs,
            'shrink-0 transition-transform duration-(--duration-fast)',
            open && 'rotate-90',
          )}
        />
        <span className="sr-only">{t('steps.title')}: </span>
        <span className={cn('truncate', running && 'motion-safe:animate-pulse')}>{text}</span>
      </button>
      {open ? (
        <ol id={listId} className="mt-1 ml-1 grid gap-0.5 border-l border-border pl-3">
          {steps.map((step, index) => (
            <li key={index} className="flex min-w-0 items-baseline gap-1.5">
              <span className="truncate text-fg-muted">{label(step)}</span>
              {step.outcome === null ? (
                <span className="shrink-0">{t('steps.inProgress')}</span>
              ) : stepFell(step) ? (
                <span className="shrink-0">
                  {step.outcome === 'left_out'
                    ? t('steps.leftOut')
                    : step.outcome === 'limit'
                      ? t('steps.limit')
                      : t('steps.refused')}
                </span>
              ) : step.outcome === 'proposed' ? (
                <span className="shrink-0">{t('steps.proposed')}</span>
              ) : null}
            </li>
          ))}
        </ol>
      ) : null}
    </div>
  )
}

import { Hourglass } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'
import type { Rule } from './api'
import { useAskWaiting, useDropWaiting } from './api'

/** How many of the latest items to offer, before "all". */
const STEPS = [100, 1000]

/**
 * The items a rule did not work on by itself, because they came with a large import or the
 * model calls of the day were spent: how many, and what one can do about them.
 */
export function WaitingNote({ rule }: { rule: Rule }) {
  const { t, i18n } = useTranslation('automations')
  const notify = useToast()
  const ask = useAskWaiting()
  const drop = useDropWaiting()
  const [open, setOpen] = useState<'ask' | 'drop' | null>(null)
  const [choice, setChoice] = useState(String(STEPS[0]))
  const waiting = rule.waiting
  if (!waiting) return null

  const { held, asked, per_day } = waiting
  const number = (value: number) => formatNumber(value, i18n.language)
  const steps = STEPS.filter((step) => step < held)
  const picked = steps.find((step) => String(step) === choice)
  const count = picked ?? held
  const days = (items: number) => Math.ceil(items / per_day)
  const failed = (error: unknown) =>
    notify({ tone: 'error', title: t('waiting.failed'), description: errorMessage(error) })

  return (
    <div
      role="note"
      className="flex flex-wrap items-start gap-x-3 gap-y-2 rounded-md bg-subtle px-3 py-2 text-sm leading-snug"
    >
      <p className="flex min-w-0 flex-1 basis-60 items-start gap-2 text-fg-muted">
        <Hourglass aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0')} />
        <span>
          {asked ? (
            <span className="block text-fg">
              {t('waiting.asked', { count: asked, number: number(asked) })}{' '}
              {t('waiting.days', { count: days(asked) })}
            </span>
          ) : null}
          {held ? (
            <>
              <span className="block text-fg">
                {t('waiting.held', { count: held, number: number(held) })}
              </span>
              <span className="mt-0.5 block">{t('waiting.why')}</span>
            </>
          ) : null}
        </span>
      </p>
      {rule.can_edit ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2">
          {asked ? (
            <Button
              size="xs"
              variant="secondary"
              loading={ask.isPending}
              onClick={() => ask.mutate({ ruleId: rule.id, latest: 0 }, { onError: failed })}
            >
              {t('waiting.stop')}
            </Button>
          ) : (
            <>
              <Button size="xs" variant="secondary" onClick={() => setOpen('ask')}>
                {t('waiting.ask')}
              </Button>
              <Button size="xs" variant="ghost" onClick={() => setOpen('drop')}>
                {t('waiting.drop')}
              </Button>
            </>
          )}
        </div>
      ) : null}
      <ConfirmDialog
        open={open === 'ask'}
        onOpenChange={(next) => {
          setOpen(next ? 'ask' : null)
          if (!next) ask.reset()
        }}
        title={t('waiting.askTitle')}
        confirmLabel={t('waiting.askConfirm', { count, number: number(count) })}
        pending={ask.isPending}
        error={ask.error}
        onConfirm={() =>
          // The number on the button, also for all of them: more may have come meanwhile.
          ask.mutate({ ruleId: rule.id, latest: count }, { onSuccess: () => setOpen(null) })
        }
      >
        <div className="grid gap-3">
          {steps.length ? (
            <SegmentedControl
              label={t('waiting.which')}
              value={picked ? choice : 'all'}
              onValueChange={setChoice}
              options={[
                ...steps.map((step) => ({
                  value: String(step),
                  label: t('waiting.latest', { number: number(step) }),
                })),
                { value: 'all', label: t('waiting.all', { number: number(held) }) },
              ]}
            />
          ) : null}
          <p>
            {t('waiting.cost', { count, number: number(count) })}{' '}
            {t('waiting.days', { count: days(count) })}
          </p>
          <p>{t('waiting.pace', { number: number(per_day) })}</p>
        </div>
      </ConfirmDialog>
      <ConfirmDialog
        open={open === 'drop'}
        onOpenChange={(next) => {
          setOpen(next ? 'drop' : null)
          if (!next) drop.reset()
        }}
        title={t('waiting.dropTitle')}
        confirmLabel={t('waiting.drop')}
        pending={drop.isPending}
        error={drop.error}
        onConfirm={() => drop.mutate(rule.id, { onSuccess: () => setOpen(null) })}
      >
        <p>{t('waiting.dropBody')}</p>
      </ConfirmDialog>
    </div>
  )
}

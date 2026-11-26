import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import type { FilesSummary } from './api'
import type { Lens } from './filters'
import { useBytes } from './marks'

const SWATCH: Record<Lens, string> = {
  used: 'bg-secondary',
  unused: 'bg-border-control',
  copies: 'bg-accent',
  old: 'shadow-[inset_0_0_0_1.5px_var(--color-fg-subtle)]',
  large: 'shadow-[inset_0_0_0_1.5px_var(--color-fg-subtle)]',
}

/**
 * The health of the project's files in one strip: how many, how much, how many
 * came lately and from agents, and a meter of what is in pages, in no page and
 * copies. Each part of the legend is a lens on the ledger below.
 */
export function HealthStrip({
  summary,
  lens,
  onLens,
}: {
  summary: FilesSummary | undefined
  lens: Lens | undefined
  onLens: (lens: Lens | undefined) => void
}) {
  const { t, i18n } = useTranslation('files')
  const bytes = useBytes()
  if (!summary) {
    return (
      <div aria-hidden className="grid max-w-270 gap-3 px-4 pt-5 pb-4 sm:px-8 sm:pt-5.5">
        <Skeleton className="h-5.5 w-56" />
        <Skeleton className="mt-1 h-1.5 w-full" />
        <Skeleton className="w-3/5" />
      </div>
    )
  }
  const count = (value: number) => formatNumber(value, i18n.language)
  const parts: { lens: Lens; value: FilesSummary['used']; label: string }[] = [
    { lens: 'used', value: summary.used, label: t('library.health.used') },
    { lens: 'unused', value: summary.unused, label: t('library.health.unused') },
    {
      lens: 'copies',
      value: summary.copies,
      label: t('library.health.copies', { count: summary.copies.count }),
    },
    { lens: 'old', value: summary.old, label: t('library.health.old') },
    { lens: 'large', value: summary.large, label: t('library.health.large') },
  ]
  const meterLens = lens === 'used' || lens === 'unused' || lens === 'copies' ? lens : undefined
  return (
    <section
      aria-label={t('library.health.label')}
      className="max-w-270 px-4 pt-5 pb-4 sm:px-8 sm:pt-5.5 sm:pb-4.5"
    >
      <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <strong className="font-display text-2xl leading-[1.1] font-semibold tracking-heading tabular-nums">
          {t('library.health.total', {
            count: summary.total.count,
            formatted: count(summary.total.count),
          })}
        </strong>
        <span className="text-sm text-fg-muted tabular-nums">
          {t('library.health.size', { size: bytes(summary.total.bytes) })}
          {summary.recent_7d.count
            ? ` · ${t('library.health.recent', {
                count: summary.recent_7d.count,
                agents: summary.recent_7d.by_agents,
              })}`
            : null}
        </span>
      </p>
      <div
        aria-hidden
        className="mt-3.5 mb-2.5 flex h-1.5 gap-0.5 overflow-hidden rounded-xs bg-muted"
      >
        {parts.slice(0, 3).map((part) => (
          <i
            key={part.lens}
            className={cn(
              'block h-full transition-[flex-grow,opacity] duration-(--duration-slow) ease-out',
              SWATCH[part.lens],
              meterLens && meterLens !== part.lens && 'opacity-28',
            )}
            style={{ flexGrow: part.value.bytes || (part.value.count ? 1 : 0.0001) }}
          />
        ))}
      </div>
      <div
        role="group"
        aria-label={t('library.health.lenses')}
        className="-ml-2 flex flex-wrap items-center gap-x-0.5 gap-y-1"
      >
        {parts.map((part, index) => (
          <span key={part.lens} className="contents">
            {index === 3 ? (
              <span aria-hidden className="mx-1.5 h-4 w-px bg-border max-[820px]:hidden" />
            ) : null}
            <button
              type="button"
              aria-pressed={lens === part.lens}
              onClick={() => onLens(lens === part.lens ? undefined : part.lens)}
              className={cn(
                'group/lens inline-flex h-(--control-sm) cursor-pointer items-center gap-1.75 rounded-sm px-2 text-sm text-fg-muted',
                'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle hover:text-fg',
                'focus-visible:shadow-focus focus-visible:outline-none press',
                'aria-pressed:bg-fg aria-pressed:text-surface aria-pressed:hover:bg-fg aria-pressed:hover:text-surface',
              )}
            >
              <span
                aria-hidden
                className={cn('size-2 shrink-0 rounded-[2px]', SWATCH[part.lens])}
              />
              <b className="font-semibold tabular-nums">{count(part.value.count)}</b>{' '}
              <span>{part.label}</span>{' '}
              <span className="text-xs text-fg-subtle tabular-nums group-aria-pressed/lens:text-current group-aria-pressed/lens:opacity-70 max-[820px]:hidden">
                {bytes(part.value.bytes)}
              </span>
            </button>
          </span>
        ))}
      </div>
    </section>
  )
}

/** What a lens keeps, in one sentence, with the ways out of it. */
export function LensLine({
  lens,
  summary,
  actions,
  onClear,
}: {
  lens: Lens
  summary: FilesSummary | undefined
  actions?: ReactNode
  onClear: () => void
}) {
  const { t } = useTranslation('files')
  const bytes = useBytes()
  const value = summary?.[lens]
  return (
    <div className="mt-3.5 mb-0.5 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md bg-subtle py-2.5 pr-3 pl-3.5 text-sm">
      <p className="min-w-0 flex-1 basis-72 text-fg-muted">
        {value ? (
          <>
            <b className="font-semibold text-fg">
              {t(`library.lens.${lens}.title`, { count: value.count })}
            </b>{' '}
            {t(`library.lens.${lens}.body`, { count: value.count, size: bytes(value.bytes) })}
          </>
        ) : null}
      </p>
      {actions}
      <Button variant="ghost" size="sm" onClick={onClear}>
        {t('library.lens.clear')}
      </Button>
    </div>
  )
}

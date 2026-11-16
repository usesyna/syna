import { cva } from 'class-variance-authority'
import type { VariantProps } from 'class-variance-authority'
import { Plus, Shield, X } from 'lucide-react'
import type { ComponentProps, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { iconXs } from './icon'
import { SOURCE_STYLES } from './sources'
import type { SourceKind } from './sources'

const badgeVariants = cva(
  'inline-flex h-5 items-center gap-1 rounded-xs px-1.5 text-xs leading-none font-semibold whitespace-nowrap',
  {
    variants: {
      tone: {
        neutral: 'bg-muted text-fg-muted',
        success: 'bg-success-soft text-success-text',
        warning: 'bg-warning-soft text-warning-text',
        danger: 'bg-danger-soft text-danger-text',
        info: 'bg-info-soft text-info-text',
        // Dashed outline: a machine produced this and nobody confirmed it yet.
        auto: 'border border-dashed border-border-control px-1.25 text-fg-muted',
      },
    },
    defaultVariants: { tone: 'neutral' },
  },
)

interface BadgeProps extends ComponentProps<'span'>, VariantProps<typeof badgeVariants> {
  icon?: ReactNode
}

export function Badge({ tone, icon, className, children, ...props }: BadgeProps) {
  return (
    <span className={cn(badgeVariants({ tone }), className)} {...props}>
      {icon}
      {children}
    </span>
  )
}

/** Marks content extracted automatically and not yet verified by a person. */
export function AutoExtractedBadge({ className }: { className?: string }) {
  const { t } = useTranslation()
  return (
    <Badge tone="auto" icon={<Plus aria-hidden className={iconXs} />} className={className}>
      {t('citation.autoExtracted')}
    </Badge>
  )
}

export const LEVELS = ['public', 'internal', 'restricted', 'confidential'] as const
export type Level = (typeof LEVELS)[number]

const levelClasses: Record<Level, string> = {
  public: 'bg-level-public-soft text-level-public',
  internal: 'bg-level-internal-soft text-level-internal',
  restricted: 'bg-level-restricted-soft text-level-restricted',
  confidential: 'bg-level-confidential-soft text-level-confidential',
}

interface LevelBadgeProps {
  level: Level
  /** Plain drops the fill, for meta lines that already carry other details. */
  plain?: boolean
  className?: string
}

export function LevelBadge({ level, plain = false, className }: LevelBadgeProps) {
  const { t } = useTranslation()
  const label = t(`levels.${level}`)
  if (plain) {
    return (
      <span
        className={cn(
          levelClasses[level],
          'bg-transparent font-medium whitespace-nowrap',
          className,
        )}
        title={t('levels.label')}
      >
        {label}
      </span>
    )
  }
  return (
    <span
      className={cn(badgeVariants(), levelClasses[level], 'pl-1.25', className)}
      title={t('levels.label')}
    >
      <Shield aria-hidden className={iconXs} />
      {label}
    </span>
  )
}

export const STATUSES = ['planned', 'progress', 'review', 'blocked', 'done'] as const
export type Status = (typeof STATUSES)[number]

const statusDot: Record<Status, string> = {
  planned: 'border-[1.5px] border-fg-subtle',
  progress: 'bg-accent',
  review: 'bg-warning',
  blocked: 'bg-danger',
  done: 'bg-success',
}

export function StatusBadge({ status, className }: { status: Status; className?: string }) {
  const { t } = useTranslation()
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1.5 text-sm whitespace-nowrap',
        status === 'done' ? 'text-fg-muted' : 'text-fg',
        className,
      )}
    >
      <i aria-hidden className={cn('size-2 shrink-0 rounded-full', statusDot[status])} />
      {t(`status.${status}`)}
    </span>
  )
}

export function SourceTag({ source, className }: { source: SourceKind; className?: string }) {
  const { t } = useTranslation()
  const { icon: Icon, vars } = SOURCE_STYLES[source]
  return (
    <span
      className={cn(
        vars,
        'inline-flex items-center gap-1.5 text-sm font-medium whitespace-nowrap',
        className,
      )}
    >
      <Icon aria-hidden className="text-(--source)" />
      {t(`sources.${source}`)}
    </span>
  )
}

interface CountProps extends ComponentProps<'span'> {
  value: number
  /** Coral, only when the items wait for the current user. */
  tone?: 'neutral' | 'accent'
  max?: number
}

export function Count({ value, tone = 'neutral', max = 99, className, ...props }: CountProps) {
  return (
    <span
      className={cn(
        'inline-grid h-4.5 min-w-4.5 place-items-center rounded-full px-1.25 text-2xs leading-none font-bold tabular-nums',
        tone === 'accent' ? 'bg-accent text-on-accent' : 'bg-muted text-fg-muted',
        className,
      )}
      {...props}
    >
      {value > max ? `${max}+` : value}
    </span>
  )
}

const chipClasses = cn(
  'inline-flex h-6 items-center gap-1.5 rounded-sm border border-border-strong bg-surface px-2 text-xs font-medium whitespace-nowrap text-fg',
  'transition-colors duration-(--duration-fast) ease-out',
)

interface ChipProps extends ComponentProps<'button'> {
  pressed?: boolean
}

/** A filter or scope the user can change, above lists and in the chat header. */
export function Chip({ pressed, className, type = 'button', ...props }: ChipProps) {
  return (
    <button
      type={type}
      aria-pressed={pressed}
      className={cn(
        chipClasses,
        'cursor-pointer hover:bg-subtle',
        'aria-pressed:border-transparent aria-pressed:bg-secondary-soft aria-pressed:font-semibold aria-pressed:text-secondary-text',
        className,
      )}
      {...props}
    />
  )
}

interface RemovableChipProps {
  children: ReactNode
  onRemove: () => void
  className?: string
}

/** An applied filter with its own remove button. */
export function RemovableChip({ children, onRemove, className }: RemovableChipProps) {
  const { t } = useTranslation()
  return (
    <span className={cn(chipClasses, className)}>
      {children}
      <button
        type="button"
        aria-label={t('ui.removeFilter')}
        onClick={onRemove}
        className="-mr-1 grid size-4 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
      >
        <X aria-hidden className={iconXs} />
      </button>
    </span>
  )
}

import { cva } from 'class-variance-authority'
import type { VariantProps } from 'class-variance-authority'
import { ChevronDown, Plus, X } from 'lucide-react'
import type { ComponentProps, CSSProperties, ReactNode } from 'react'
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
        auto: 'border border-dashed border-border-control px-1.25 font-medium text-fg-muted',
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

/** How full the shield is: one step per level, from an outline to a solid shield. */
export type ShieldFill = 0 | 1 | 2 | 3

const LEVEL_FILL: Record<Level, ShieldFill> = {
  public: 0,
  internal: 1,
  restricted: 2,
  confidential: 3,
}

const SHIELD = 'M12 3.5 19 6v5.5c0 4.3-3 7.6-7 9-4-1.4-7-4.7-7-9V6Z'
const SHIELD_FILLS: Record<ShieldFill, string | null> = {
  0: null,
  1: 'M6.4 15.5h11.2c-1.2 2.3-3.2 4-5.6 5-2.4-1-4.4-2.7-5.6-5Z',
  2: 'M5 11.5h14c0 4.3-3 7.6-7 9-4-1.4-7-4.7-7-9Z',
  3: SHIELD,
}

/** The level glyph: a shield that fills up as the level gets more restricted. */
export function LevelShield({
  fill,
  className,
  style,
}: {
  fill: ShieldFill
  className?: string
  style?: CSSProperties
}) {
  const inner = SHIELD_FILLS[fill]
  return (
    <svg
      aria-hidden
      viewBox="0 0 24 24"
      className={cn(iconXs, 'shrink-0', className)}
      style={style}
      fill="none"
      stroke="currentColor"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d={SHIELD} />
      {inner ? <path d={inner} fill="currentColor" stroke="none" /> : null}
    </svg>
  )
}

/**
 * The confidentiality tag, opaque on every material. Three forms: filled; plain,
 * without the fill, for dense lists; and with a chevron inside a button that
 * changes it (the button carries group/level).
 */
export const levelTagClasses = cn(
  'inline-flex h-5 shrink-0 items-center gap-1 rounded-xs pr-1.5 pl-1.25 text-xs leading-none font-semibold whitespace-nowrap',
  'shadow-[inset_0_0_0_1px_color-mix(in_srgb,currentColor_20%,transparent)]',
  'transition-shadow duration-(--duration-fast) ease-out',
  'group-hover/level:shadow-[inset_0_0_0_1px_color-mix(in_srgb,currentColor_46%,transparent)]',
)
export const levelPlainClasses =
  'inline-flex shrink-0 items-center gap-0.75 text-xs leading-none font-semibold whitespace-nowrap'

export function LevelChevron() {
  return <ChevronDown aria-hidden className={cn(iconXs, '-mr-0.75 -ml-px opacity-70')} />
}

interface LevelBadgeProps {
  level: Level
  /** Plain drops the fill, for dense lists and meta lines; the label always stays. */
  plain?: boolean
  /** Adds a chevron, for the tag inside a button that changes the level. */
  chevron?: boolean
  className?: string
}

export function LevelBadge({ level, plain = false, chevron = false, className }: LevelBadgeProps) {
  const { t } = useTranslation()
  const label = t(`levels.${level}`)
  return (
    <span
      className={cn(
        levelClasses[level],
        plain ? cn(levelPlainClasses, 'bg-transparent') : levelTagClasses,
        className,
      )}
      title={t('levels.label')}
    >
      <LevelShield fill={LEVEL_FILL[level]} />
      <span data-level-label>{label}</span>
      {chevron ? <LevelChevron /> : null}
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
  'inline-flex h-(--control-sm) items-center gap-1 rounded-sm px-2 text-sm font-medium whitespace-nowrap text-fg-muted',
  'shadow-[inset_0_0_0_1px_var(--color-border-strong)]',
  'transition-[background-color,box-shadow,color] duration-(--duration-fast) ease-out',
  '[&>svg]:text-fg-subtle',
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
        'press cursor-pointer hover:bg-subtle hover:text-fg hover:shadow-[inset_0_0_0_1px_var(--color-border-control)] data-[state=open]:bg-subtle data-[state=open]:text-fg',
        'focus-visible:shadow-focus focus-visible:outline-none',
        'aria-pressed:bg-secondary-soft aria-pressed:font-semibold aria-pressed:text-secondary-text aria-pressed:shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--color-secondary-text)_28%,transparent)] aria-pressed:[&>svg]:text-current',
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
    <span
      className={cn(
        chipClasses,
        'bg-secondary-soft pr-1 font-semibold text-secondary-text shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--color-secondary-text)_28%,transparent)]',
        className,
      )}
    >
      {children}
      <button
        type="button"
        aria-label={t('ui.removeFilter')}
        onClick={onRemove}
        className="grid size-5 cursor-pointer place-items-center rounded-xs text-current opacity-80 transition-[background-color,opacity] duration-(--duration-fast) hover:bg-glass-hover hover:opacity-100"
      >
        <X aria-hidden className={iconXs} />
      </button>
    </span>
  )
}

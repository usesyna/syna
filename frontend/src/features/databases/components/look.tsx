import {
  ArrowUpRight,
  AtSign,
  Calendar,
  CalendarClock,
  Check,
  CircleChevronDown,
  CircleDashed,
  Clock,
  FileText,
  Fingerprint,
  GitPullRequest,
  Files,
  Hash,
  Link,
  MapPin,
  List,
  MousePointerClick,
  Paperclip,
  Phone,
  Sigma,
  SquareCheck,
  SquareFunction,
  TextAlignStart,
  Type,
  UserPen,
  UserRound,
  Users,
  Tag,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import type { OptionColor, PropertyType, Row, SelectOption, StatusGroup } from '../model/types'

export const TYPE_ICONS: Record<PropertyType, LucideIcon> = {
  title: Type,
  button: MousePointerClick,
  text: TextAlignStart,
  number: Hash,
  select: CircleChevronDown,
  multi_select: List,
  status: CircleDashed,
  date: Calendar,
  checkbox: SquareCheck,
  url: Link,
  email: AtSign,
  phone: Phone,
  place: MapPin,
  person: Users,
  files: Paperclip,
  relation: ArrowUpRight,
  page: FileText,
  mention: Tag,
  sub_pages: Files,
  rollup: Sigma,
  formula: SquareFunction,
  created_time: CalendarClock,
  created_by: UserRound,
  last_edited_time: Clock,
  last_edited_by: UserPen,
  unique_id: Fingerprint,
  pull_requests: GitPullRequest,
}

export function TypeIcon({ type, className }: { type: PropertyType; className?: string }) {
  const Icon = TYPE_ICONS[type]
  return <Icon aria-hidden className={cn('size-3.5 stroke-[1.7]', className)} />
}

export function CheckboxGlyph({ checked, className }: { checked: boolean; className?: string }) {
  const { t } = useTranslation('databases')
  return (
    <span
      role="img"
      aria-label={t(checked ? 'cell.checked' : 'cell.unchecked')}
      className={cn(
        'grid size-4 shrink-0 place-items-center rounded-xs border-[1.5px] transition-colors duration-(--duration-fast) ease-out',
        checked
          ? 'border-secondary bg-secondary text-on-secondary'
          : 'border-border-control bg-surface',
        className,
      )}
    >
      {checked && <Check aria-hidden className="size-3 stroke-[2.4]" />}
    </span>
  )
}

/*
 * Option colours reuse the soft and text tones of the design tokens: the
 * semantic ones where they fit, the source hues for the rest. Each pair keeps
 * its contrast in both themes.
 */
export const OPTION_CLASSES: Record<OptionColor, string> = {
  default: 'bg-muted text-fg',
  gray: 'bg-level-public-soft text-level-public',
  brown: 'bg-source-webhook-soft text-source-webhook',
  orange: 'bg-accent-soft text-accent-text',
  yellow: 'bg-warning-soft text-warning-text',
  green: 'bg-success-soft text-success-text',
  blue: 'bg-info-soft text-info-text',
  purple: 'bg-source-github-soft text-source-github',
  pink: 'bg-source-slack-soft text-source-slack',
  red: 'bg-danger-soft text-danger-text',
}

/** The background a conditional colour gives a row, a card or a cell. */
const ROW_TINTS: Partial<Record<string, string>> = {
  gray: 'bg-level-public-soft',
  brown: 'bg-source-webhook-soft',
  orange: 'bg-accent-soft',
  yellow: 'bg-warning-soft',
  green: 'bg-success-soft',
  blue: 'bg-info-soft',
  purple: 'bg-source-github-soft',
  pink: 'bg-source-slack-soft',
  red: 'bg-danger-soft',
}

/** The colour a view gives a row (`target` "row") or one of its cells, if any. */
export function tintOf(row: Pick<Row, 'colors'>, target: string): string | undefined {
  const color = row.colors?.[target]
  return color ? ROW_TINTS[color] : undefined
}

/** The swatch of a colour in pickers. */
export const OPTION_SWATCH: Record<OptionColor, string> = {
  default: 'bg-muted border-border-strong',
  gray: 'bg-level-public-soft border-level-public',
  brown: 'bg-source-webhook-soft border-source-webhook',
  orange: 'bg-accent-soft border-accent-text',
  yellow: 'bg-warning-soft border-warning-text',
  green: 'bg-success-soft border-success-text',
  blue: 'bg-info-soft border-info-text',
  purple: 'bg-source-github-soft border-source-github',
  pink: 'bg-source-slack-soft border-source-slack',
  red: 'bg-danger-soft border-danger-text',
}

const STATUS_DOT: Record<StatusGroup, string> = {
  to_do: 'border-[1.5px] border-current bg-transparent',
  in_progress: 'bg-current opacity-80',
  complete: 'bg-current',
}

/** A select, multi-select or status option, in its colour. */
export function OptionPill({
  option,
  status = false,
  className,
  labelClassName,
  title,
  children,
}: {
  option: Pick<SelectOption, 'name' | 'color' | 'group'>
  status?: boolean
  className?: string
  labelClassName?: string
  title?: string
  children?: ReactNode
}) {
  return (
    <span
      title={title}
      className={cn(
        'inline-flex h-5 max-w-full min-w-0 items-center gap-1.5 rounded-xs px-1.5 text-xs leading-none font-medium whitespace-nowrap',
        status && 'rounded-full pr-2 pl-1.5',
        OPTION_CLASSES[option.color] ?? OPTION_CLASSES.default,
        className,
      )}
    >
      {status ? (
        <i
          aria-hidden
          className={cn('size-2 shrink-0 rounded-full', STATUS_DOT[option.group ?? 'to_do'])}
        />
      ) : null}
      <span className={cn('min-w-0', labelClassName ?? 'truncate')}>{option.name}</span>
      {children}
    </span>
  )
}

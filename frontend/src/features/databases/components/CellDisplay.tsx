import { FileText, Info, MapPin, MapPinOff, Paperclip, TriangleAlert } from 'lucide-react'
import { memo } from 'react'
import type { ReactNode } from 'react'
import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Tooltip } from '@/components/ui/Tooltip'
import { InvitedTag } from '@/features/people/invited'
import { attachmentUrl } from '@/features/pages/page/upload'
import { cn } from '@/lib/cn'
import { parsePlace, placeLabel } from '../model/places'
import type { CellContext } from '../model/values'
import { cellText, formatDate, formatNumber, isEmptyValue, optionById } from '../model/values'
import type {
  ComputedValue,
  DateValue,
  FileValue,
  MentionValue,
  Property,
  PullRequestValue,
  RelationValue,
  RowAgent,
  SelectOption,
  WrapLimit,
} from '../model/types'
import { CheckboxGlyph, OptionPill } from './look'
import { MentionChip } from './MentionChip'
import { PullRequestLink } from './PullRequestLink'

interface CellDisplayProps {
  prop: Property
  value: unknown
  ctx: CellContext
  /** For a created-by or last-edited-by cell: the agent the person wrote through. */
  agent?: RowAgent | null
  /** Lines wrap instead of being cut, as in cards and the wrap option of tables. */
  wrap?: boolean
  /** The line limit of a column in a table. */
  lineLimit?: WrapLimit
  /** Related rows one per line, with room for their whole title. */
  stacked?: boolean
  /** Opens a related row, or a page of a page property. */
  onOpenRelation?: (row: RelationValue) => void
  className?: string
}

/** What a person wrote through, as it reads next to their name: "via Claude Code". */
function agentLabel(agent: RowAgent, t: TFunction<'databases'>): string {
  if (agent.agent === 'assistant') return t('cell.viaAssistant')
  if (agent.client_name) return t('cell.viaAgent', { name: agent.client_name })
  return t(agent.agent === 'link' ? 'cell.viaLinkNameless' : 'cell.viaAgentNameless')
}

function isDateValue(value: unknown): value is DateValue {
  return Boolean(value) && typeof (value as DateValue).start === 'string'
}

function clampClass(limit: WrapLimit) {
  if (limit === 1) return 'truncate'
  if (limit === 2) return 'line-clamp-2'
  if (limit === 3) return 'line-clamp-3'
  return undefined
}

function ChipList({
  children,
  lineLimit,
  title,
  className,
  defaultClassName,
}: {
  children: ReactNode
  lineLimit?: WrapLimit
  title?: string
  className?: string
  defaultClassName: string
}) {
  if (lineLimit === undefined) {
    return <span className={cn(defaultClassName, className)}>{children}</span>
  }
  // Keep the chips in an inline formatting context inside the multiline clamp.
  return (
    <span
      title={title}
      className={cn('min-w-0 leading-5', lineLimit !== 1 && clampClass(lineLimit), className)}
    >
      <span
        className={cn(
          'block [&>*]:max-w-full [&>*]:align-middle [&>*:not(:last-child)]:me-1',
          lineLimit === 1 && 'truncate',
        )}
      >
        {children}
      </span>
    </span>
  )
}

/** A number against its target: the bar or the ring is full when the number reaches it. */
function Progress({
  value,
  target,
  ring,
  text,
  className,
}: {
  value: number
  target: number
  ring: boolean
  text: string
  className?: string
}) {
  const share = Math.min(1, Math.max(0, value / target))
  return (
    <span className={cn('flex w-full min-w-0 items-center gap-2', className)}>
      {ring ? (
        <svg aria-hidden viewBox="0 0 16 16" className="size-4 shrink-0 -rotate-90">
          <circle cx="8" cy="8" r="6" fill="none" strokeWidth="3" className="stroke-muted" />
          {share > 0 ? (
            <circle
              cx="8"
              cy="8"
              r="6"
              fill="none"
              strokeWidth="3"
              pathLength={1}
              strokeDasharray={`${share} 1`}
              className="stroke-secondary"
            />
          ) : null}
        </svg>
      ) : (
        <span aria-hidden className="h-1.5 min-w-8 flex-1 overflow-hidden rounded-full bg-muted">
          <span
            className="block h-full rounded-full bg-secondary"
            style={{ width: `${share * 100}%` }}
          />
        </span>
      )}
      <span className="shrink-0 tabular-nums">{text}</span>
    </span>
  )
}

/** How a cell reads, for every property type. Editing happens elsewhere. A value that does not
 * fit its type arrives empty and reads as empty. */
export const CellDisplay = memo(function CellDisplay({
  prop,
  value,
  ctx,
  agent,
  wrap = false,
  lineLimit,
  stacked = false,
  onOpenRelation,
  className,
}: CellDisplayProps) {
  const { t } = useTranslation('databases')
  const line = wrap ? 'whitespace-pre-wrap break-words' : 'truncate'
  const tableLine =
    lineLimit === undefined
      ? line
      : cn(clampClass(lineLimit), lineLimit !== 1 && 'wrap-anywhere whitespace-pre-wrap')
  switch (prop.type) {
    case 'title':
    case 'text':
      return typeof value === 'string' && value ? (
        <span
          className={cn('min-w-0', tableLine, className)}
          title={lineLimit !== undefined ? value : undefined}
        >
          {value}
        </span>
      ) : null
    case 'number':
      if (
        typeof value === 'number' &&
        (prop.config.show_as === 'bar' || prop.config.show_as === 'ring')
      )
        return (
          <Progress
            value={value}
            target={typeof prop.config.target === 'number' ? prop.config.target : 100}
            ring={prop.config.show_as === 'ring'}
            text={formatNumber(value, prop.config, ctx.locale)}
            className={className}
          />
        )
      return typeof value === 'number' ? (
        <span className={cn('ml-auto truncate tabular-nums', className)}>
          {formatNumber(value, prop.config, ctx.locale)}
        </span>
      ) : null
    case 'unique_id':
      return typeof value === 'number' ? (
        <span className={cn('ml-auto truncate tabular-nums', className)}>
          {cellText(prop, value, ctx)}
        </span>
      ) : null
    case 'select':
    case 'status': {
      const option = optionById(prop, value)
      if (!option) return null
      if (lineLimit !== undefined) {
        const multiline = lineLimit !== 1
        return (
          <OptionPill
            option={option}
            title={option.name}
            className={cn(multiline && 'h-auto min-h-5 py-0.5 leading-4', className)}
            labelClassName={multiline ? tableLine : undefined}
          />
        )
      }
      return <OptionPill option={option} status={prop.type === 'status'} className={className} />
    }
    case 'multi_select': {
      if (!Array.isArray(value)) return null
      const options = value
        .map((id) => optionById(prop, id))
        .filter((option): option is SelectOption => option !== undefined)
      return (
        <ChipList
          lineLimit={lineLimit}
          title={
            lineLimit !== undefined ? options.map((option) => option.name).join(', ') : undefined
          }
          defaultClassName={cn('flex min-w-0 gap-1', wrap ? 'flex-wrap py-1' : 'overflow-hidden')}
          className={className}
        >
          {options.map((option) => (
            <OptionPill key={option.id} option={option} className="shrink-0" />
          ))}
        </ChipList>
      )
    }
    case 'checkbox':
      return <CheckboxGlyph checked={value === true} className={className} />
    case 'date':
      return isDateValue(value) ? (
        <span className={cn('truncate text-fg-muted tabular-nums', className)}>
          {formatDate(value as DateValue, prop.config, ctx.locale)}
        </span>
      ) : null
    case 'created_time':
    case 'last_edited_time':
      return typeof value === 'string' ? (
        <span className={cn('truncate text-fg-muted tabular-nums', className)}>
          {cellText(prop, value, ctx)}
        </span>
      ) : null
    case 'place': {
      const place = parsePlace(value)
      if (!place) return null
      const Pin = place.lat === null ? MapPinOff : MapPin
      return (
        <span
          title={typeof value === 'string' ? value : undefined}
          className={cn('flex min-w-0 items-center gap-1.5', className)}
        >
          <Pin aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
          <span className={wrap ? 'break-words' : 'truncate'}>{placeLabel(value)}</span>
        </span>
      )
    }
    case 'url':
    case 'email':
    case 'phone': {
      if (typeof value !== 'string' || !value) return null
      const href =
        prop.type === 'email'
          ? `mailto:${value}`
          : prop.type === 'phone'
            ? `tel:${value.replace(/[^\d+]/g, '')}`
            : /^[a-z][a-z0-9+.-]*:/i.test(value)
              ? value
              : `https://${value}`
      return (
        <a
          href={href}
          title={lineLimit !== undefined ? value : undefined}
          target={prop.type === 'url' ? '_blank' : undefined}
          rel="noreferrer noopener"
          onClick={(event) => event.stopPropagation()}
          onDoubleClick={(event) => event.stopPropagation()}
          className={cn(
            'min-w-0 text-fg underline decoration-border-strong underline-offset-2 hover:decoration-fg',
            lineLimit !== undefined ? tableLine : 'truncate',
            className,
          )}
        >
          {prop.type === 'url' ? value.replace(/^https?:\/\/(www\.)?/, '') : value}
        </a>
      )
    }
    case 'person':
    case 'created_by':
    case 'last_edited_by': {
      const ids = Array.isArray(value)
        ? value.map(String)
        : typeof value === 'string'
          ? [value]
          : []
      if (!ids.length) return null
      const people = ids.map((id) => ({ id, name: ctx.userName(id) ?? t('cell.someone') }))
      const via = agent && prop.type !== 'person' ? agentLabel(agent, t) : null
      return (
        <ChipList
          lineLimit={lineLimit}
          title={
            lineLimit !== undefined
              ? [people.map((person) => person.name).join(', '), via].filter(Boolean).join(' ')
              : undefined
          }
          defaultClassName={cn('flex min-w-0 items-center gap-2', wrap && 'flex-wrap')}
          className={className}
        >
          {people.map(({ id, name }) => {
            const waiting = ctx.invited?.(id)
            if (waiting) return <InvitedTag key={id} person={waiting} name={name} />
            return (
              <span key={id} className="inline-flex min-w-0 items-center gap-1.5 text-fg-muted">
                <Avatar name={name} userId={id} size="xs" decorative />
                <span className="truncate">{name}</span>
                {via ? <span className="truncate text-fg-subtle">{via}</span> : null}
              </span>
            )
          })}
        </ChipList>
      )
    }
    case 'pull_requests': {
      const pulls = Array.isArray(value) ? (value as PullRequestValue[]) : []
      return pulls.length ? (
        <span className={cn('flex min-w-0 gap-x-2 gap-y-1', wrap && 'flex-wrap', className)}>
          {pulls.map((pull) => (
            <PullRequestLink key={pull.id} pull={pull} />
          ))}
        </span>
      ) : null
    }
    case 'files': {
      const files = Array.isArray(value) ? (value as FileValue[]) : []
      if (!files.length) return null
      return (
        <span
          className={cn('flex min-w-0 gap-1', wrap ? 'flex-wrap' : 'overflow-hidden', className)}
        >
          {files.map((file) => (
            <a
              key={file.id}
              href={attachmentUrl(file.id)}
              target="_blank"
              rel="noreferrer"
              onClick={(event) => event.stopPropagation()}
              className="inline-flex h-5 max-w-40 shrink-0 items-center gap-1 rounded-xs bg-muted px-1.5 text-xs font-medium text-fg-muted hover:text-fg"
            >
              <Paperclip aria-hidden className="size-3" />
              <span className="truncate">{file.file_name}</span>
            </a>
          ))}
        </span>
      )
    }
    case 'relation':
    case 'page': {
      const rows = Array.isArray(value) ? (value as RelationValue[]) : []
      if (!rows.length) return null
      return (
        <ChipList
          lineLimit={lineLimit}
          title={
            lineLimit !== undefined
              ? rows.map((row) => row.title || t('untitled')).join(', ')
              : undefined
          }
          defaultClassName={cn(
            'flex min-w-0 gap-1.5',
            stacked ? 'flex-col items-start' : wrap ? 'flex-wrap' : 'overflow-hidden',
          )}
          className={className}
        >
          {rows.map((row) => (
            <button
              type="button"
              key={row.id}
              tabIndex={-1}
              onClick={(event) => {
                event.stopPropagation()
                onOpenRelation?.(row)
              }}
              className={cn(
                'inline-flex shrink-0 cursor-pointer items-center gap-1 text-sm font-medium text-fg underline decoration-border-strong underline-offset-2 hover:decoration-fg',
                lineLimit === undefined && (stacked ? 'max-w-full' : 'max-w-48'),
              )}
            >
              {row.icon ? (
                <span aria-hidden className="text-xs">
                  {row.icon}
                </span>
              ) : (
                <FileText aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
              )}
              <span className="truncate">{row.title || t('untitled')}</span>
            </button>
          ))}
        </ChipList>
      )
    }
    case 'mention': {
      const items = Array.isArray(value) ? (value as MentionValue[]) : []
      if (!items.length) return null
      return (
        <ChipList
          lineLimit={lineLimit}
          title={
            lineLimit !== undefined
              ? items.map((item) => item.title || t('untitled')).join(', ')
              : undefined
          }
          defaultClassName={cn(
            'flex min-w-0 items-center gap-1.5',
            wrap ? 'flex-wrap' : 'overflow-hidden',
          )}
          className={className}
        >
          {items.map((item) => (
            <MentionChip key={item.id} item={item} onOpen={onOpenRelation} />
          ))}
        </ChipList>
      )
    }
    case 'formula':
    case 'rollup': {
      const computed = value as ComputedValue | undefined
      if (!computed) return null
      if ('error' in computed && computed.code === 'too_large') {
        // Not broken: the relation or the rollup reads too many rows to compute here.
        return (
          <Tooltip content={t('cell.tooLargeHelp')}>
            <span
              tabIndex={-1}
              className={cn('min-w-0 truncate text-xs text-fg-subtle italic', className)}
            >
              {t('cell.tooLarge')}
            </span>
          </Tooltip>
        )
      }
      if ('error' in computed) {
        return (
          <span
            title={computed.error}
            className={cn(
              'inline-flex min-w-0 items-center gap-1 text-xs text-danger-text',
              className,
            )}
          >
            <TriangleAlert aria-hidden className="size-3.5 shrink-0" />
            <span className="truncate">{t('cell.formulaError')}</span>
          </span>
        )
      }
      if (computed.type === 'boolean') {
        return (
          <CellDisplay
            prop={{ ...prop, type: 'checkbox' }}
            value={computed.value === true}
            ctx={ctx}
          />
        )
      }
      const text = cellText(prop, computed, ctx)
      const ignored = computed.ignored ?? 0
      if (isEmptyValue(text) && !ignored) return null
      if (
        !ignored &&
        typeof computed.value === 'number' &&
        (prop.config.show_as === 'bar' || prop.config.show_as === 'ring')
      )
        return (
          <Progress
            value={computed.value}
            target={typeof prop.config.target === 'number' ? prop.config.target : 100}
            ring={prop.config.show_as === 'ring'}
            text={text}
            className={className}
          />
        )
      return (
        <span
          className={cn(
            'min-w-0',
            line,
            computed.type === 'number' && 'ml-auto tabular-nums',
            computed.type === 'date' && 'text-fg-muted',
            className,
          )}
        >
          {ignored > 0 && (
            // Some related values had the wrong type for the function and were left out.
            <Tooltip content={t('cell.ignoredHelp', { count: ignored })}>
              <span
                tabIndex={-1}
                role="img"
                aria-label={t('cell.ignoredHelp', { count: ignored })}
                className="mr-1 inline-block align-middle text-fg-subtle"
              >
                <Info aria-hidden className="size-3" />
              </span>
            </Tooltip>
          )}
          {text}
        </span>
      )
    }
    default:
      return null
  }
})

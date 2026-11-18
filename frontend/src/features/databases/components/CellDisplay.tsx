import { Check, FileText, Paperclip, TriangleAlert } from 'lucide-react'
import { memo } from 'react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Tooltip } from '@/components/ui/Tooltip'
import { attachmentUrl } from '@/features/pages/page/upload'
import { cn } from '@/lib/cn'
import type { CellContext } from '../model/values'
import { cellText, formatDate, formatNumber, isEmptyValue, optionById } from '../model/values'
import type {
  ComputedValue,
  DateValue,
  FileValue,
  Property,
  RelationValue,
  SelectOption,
} from '../model/types'
import { OptionPill } from './look'

interface CellDisplayProps {
  prop: Property
  value: unknown
  ctx: CellContext
  /** Lines wrap instead of being cut, as in cards and the wrap option of tables. */
  wrap?: boolean
  /** Opens a related row. */
  onOpenRelation?: (row: RelationValue) => void
  className?: string
}

function isDateValue(value: unknown): value is DateValue {
  return Boolean(value) && typeof (value as DateValue).start === 'string'
}

/** How a cell reads, for every property type. Editing happens elsewhere. A value that does not
 * fit its type arrives empty and reads as empty. */
export const CellDisplay = memo(function CellDisplay({
  prop,
  value,
  ctx,
  wrap = false,
  onOpenRelation,
  className,
}: CellDisplayProps) {
  const { t } = useTranslation('databases')
  const line = wrap ? 'whitespace-pre-wrap break-words' : 'truncate'
  switch (prop.type) {
    case 'title':
    case 'text':
      return typeof value === 'string' && value ? (
        <span className={cn('min-w-0', line, className)}>{value}</span>
      ) : null
    case 'number':
    case 'unique_id':
      return typeof value === 'number' ? (
        <span className={cn('ml-auto truncate tabular-nums', className)}>
          {prop.type === 'number'
            ? formatNumber(value, prop.config, ctx.locale)
            : cellText(prop, value, ctx)}
        </span>
      ) : null
    case 'select':
    case 'status': {
      const option = optionById(prop, value)
      return option ? (
        <OptionPill option={option} status={prop.type === 'status'} className={className} />
      ) : null
    }
    case 'multi_select': {
      if (!Array.isArray(value)) return null
      const options = value
        .map((id) => optionById(prop, id))
        .filter((option): option is SelectOption => option !== undefined)
      return (
        <span
          className={cn(
            'flex min-w-0 gap-1',
            wrap ? 'flex-wrap py-1' : 'overflow-hidden',
            className,
          )}
        >
          {options.map((option) => (
            <OptionPill key={option.id} option={option} className="shrink-0" />
          ))}
        </span>
      )
    }
    case 'checkbox':
      return (
        <span
          aria-label={value === true ? t('cell.checked') : t('cell.unchecked')}
          role="img"
          className={cn(
            'grid size-4 shrink-0 place-items-center rounded-xs border-[1.5px] transition-colors duration-(--duration-fast) ease-out',
            value === true
              ? 'border-secondary bg-secondary text-on-secondary'
              : 'border-border-control bg-surface',
            className,
          )}
        >
          {value === true ? <Check aria-hidden className="size-3 stroke-[2.4]" /> : null}
        </span>
      )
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
          target={prop.type === 'url' ? '_blank' : undefined}
          rel="noreferrer noopener"
          onClick={(event) => event.stopPropagation()}
          onDoubleClick={(event) => event.stopPropagation()}
          className={cn(
            'min-w-0 truncate text-fg underline decoration-border-strong underline-offset-2 hover:decoration-fg',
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
      return (
        <span className={cn('flex min-w-0 items-center gap-2', wrap && 'flex-wrap', className)}>
          {ids.map((id) => {
            const name = ctx.userName(id) ?? t('cell.someone')
            return (
              <span key={id} className="inline-flex min-w-0 items-center gap-1.5 text-fg-muted">
                <Avatar name={name} userId={id} size="xs" decorative />
                <span className="truncate">{name}</span>
              </span>
            )
          })}
        </span>
      )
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
    case 'relation': {
      const rows = Array.isArray(value) ? (value as RelationValue[]) : []
      if (!rows.length) return null
      return (
        <span
          className={cn('flex min-w-0 gap-1.5', wrap ? 'flex-wrap' : 'overflow-hidden', className)}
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
              className="inline-flex max-w-48 shrink-0 cursor-pointer items-center gap-1 text-sm font-medium text-fg underline decoration-border-strong underline-offset-2 hover:decoration-fg"
            >
              {row.icon ? (
                <span aria-hidden className="text-xs">
                  {row.icon}
                </span>
              ) : (
                <FileText aria-hidden className="size-3.5 text-fg-subtle" />
              )}
              <span className="truncate">{row.title || t('untitled')}</span>
            </button>
          ))}
        </span>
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
      if (isEmptyValue(text)) return null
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
          {text}
        </span>
      )
    }
    default:
      return null
  }
})

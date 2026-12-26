import { FileText, Lock, Paperclip, UserRound } from 'lucide-react'
import { createContext, Fragment, useContext, useEffect, useId, useRef, useState } from 'react'
import type { MouseEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { Link, useSearchParams } from 'react-router'
import type { Schemas } from '@/api/client'
import { Select } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { Tooltip } from '@/components/ui/Tooltip'
import { CheckboxGlyph, OptionPill, TypeIcon } from '@/features/databases/components/look'
import { parseIso } from '@/features/databases/model/dates'
import { BOARD_COLUMN_WIDTHS, defaultColumnWidth } from '@/features/databases/model/layout'
import { OPTION_COLORS, WRAPPABLE_TYPES } from '@/features/databases/model/types'
import type { WrapLimit } from '@/features/databases/model/types'
import { formatDate } from '@/features/databases/model/values'
import { cn } from '@/lib/cn'
import type { SiteView } from './api'
import { useRowParam } from './RowDialog'

type SiteColumn = Schemas['SiteColumn']
type SiteCell = Schemas['SiteCell']
type SiteViewDefinition = Schemas['SiteViewDefinition']
/** The address of a page or row the reader serves. */
type ItemHref = (id: string) => string

/** Opens a row over its table; none for a link that goes to its own page. */
type RowOpener = (id: string) => ((event: MouseEvent<HTMLAnchorElement>) => void) | undefined
const RowOpenerContext = createContext<RowOpener>(() => undefined)

/** The rows of a table that open over the page, in a dialog the page shows. */
export interface SiteRows {
  isRow: (id: string) => boolean
}

const CHIP_LIMIT = 2
const CHIP_ICONS = {
  relation: FileText,
  page: FileText,
  sub_pages: FileText,
  person: UserRound,
  files: Paperclip,
  created_by: UserRound,
  last_edited_by: UserRound,
} as const

const CHIP =
  'inline-flex min-h-5 min-w-0 items-center gap-1 rounded-xs bg-muted px-1.5 text-xs font-medium text-fg'
const VALUE_FOCUS =
  'rounded-xs focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus'
const TEXT_LINES: Record<WrapLimit, string> = {
  1: 'block truncate',
  2: 'line-clamp-2 whitespace-pre-wrap wrap-anywhere',
  3: 'line-clamp-3 whitespace-pre-wrap wrap-anywhere',
  all: 'block whitespace-pre-wrap wrap-anywhere',
}

export function PrivateContent() {
  const { t } = useTranslation('sites')
  return (
    <span
      className="inline-flex max-w-full items-center gap-1.5 text-sm text-fg-muted"
      title={t('privateContent')}
    >
      <Lock aria-hidden className="size-3.5 shrink-0" />
      <span className="truncate">{t('privateContent')}</span>
    </span>
  )
}

/** The label of a column; a relation to a database the reader does not serve is not named. */
function columnName(column: SiteColumn, t: TFunction<'sites'>) {
  return column.name_hidden ? t('relationColumn') : column.name
}

function columnWidth(column: SiteColumn) {
  const type = column.type ?? 'text'
  const minimum =
    type === 'title' ||
    type === 'relation' ||
    type === 'page' ||
    type === 'mention' ||
    type === 'multi_select' ||
    type === 'files' ||
    type === 'person'
      ? 144
      : type === 'checkbox' || type === 'number' || type === 'unique_id'
        ? 80
        : 112
  return Math.max(minimum, column.width ?? defaultColumnWidth(type))
}

function RowLink({ itemHref, rowId }: { itemHref: ItemHref; rowId: string }) {
  const { t } = useTranslation('sites')
  const opener = useContext(RowOpenerContext)
  return (
    <Link
      to={itemHref(rowId)}
      onClick={opener(rowId)}
      className={cn(VALUE_FOCUS, 'inline-block font-medium underline-offset-2 hover:underline')}
    >
      {t('openRow')}
    </Link>
  )
}

function displayDate(value: string, column: SiteColumn, locale: string) {
  const [start, end = null] = value.split(' - ')
  if (!start || [start, end].some((part) => part !== null && !Number.isFinite(+parseIso(part)))) {
    return value
  }
  return formatDate({ start, end }, column, locale)
}

function CellValue({
  cells,
  column,
  itemHref,
  full = false,
  limit = 1,
}: {
  cells: SiteCell[]
  column: SiteColumn
  itemHref: ItemHref
  full?: boolean
  limit?: WrapLimit
}) {
  const { t, i18n } = useTranslation('sites')
  const opener = useContext(RowOpenerContext)
  const type = column.type
  if (type === 'checkbox' && !cells[0]?.placeholder) {
    return <CheckboxGlyph checked={cells[0]?.text === '✓'} className="my-0.5" />
  }

  const name = (cell: SiteCell) =>
    cell.placeholder ? t('privateContent') : cell.text || (cell.target ? t('untitled') : '')
  const values = cells.filter((cell) => name(cell))
  if (!values.length)
    return (
      <span aria-hidden className="text-fg-subtle">
        —
      </span>
    )

  const cell = values[0]!
  const option = type === 'select' || type === 'multi_select' || type === 'status'
  const Icon = type && type in CHIP_ICONS ? CHIP_ICONS[type as keyof typeof CHIP_ICONS] : null
  if (option || Icon) {
    const publicValues = values.filter((cell) => !cell.placeholder)
    const shown = full ? publicValues : publicValues.slice(0, CHIP_LIMIT)
    const omitted = publicValues.slice(shown.length)
    const restricted = values.some((cell) => cell.placeholder)
    const compact = !full && limit === 1
    const moreValues = t('moreValues', { count: omitted.length })
    return (
      <div className={cn('flex min-w-0 items-start gap-1', !compact && 'flex-wrap')}>
        {shown.map((cell, index) => {
          const label = name(cell)
          const labelClass = TEXT_LINES[full ? 'all' : limit]
          if (option) {
            const color = OPTION_COLORS.find((color) => color === cell.color) ?? 'default'
            return (
              <OptionPill
                key={index}
                option={{ name: label, color, group: cell.status_group ?? undefined }}
                status={type === 'status'}
                className={compact ? undefined : 'h-auto min-h-5 py-0.5 leading-4'}
                labelClassName={labelClass}
                title={label}
              />
            )
          }
          const body = (
            <>
              {Icon && <Icon aria-hidden className="size-3 shrink-0 text-fg-muted" />}
              <span className={labelClass}>{label}</span>
            </>
          )
          const link = cell.target ? (
            <Link
              key={index}
              to={itemHref(cell.target)}
              onClick={opener(cell.target)}
              title={label}
              className={cn(CHIP, VALUE_FOCUS, 'hover:bg-accent-soft hover:text-accent-text')}
            >
              {body}
            </Link>
          ) : null
          if (link && full) return link
          return link ? (
            <Tooltip key={index} content={label} className="wrap-anywhere">
              {link}
            </Tooltip>
          ) : (
            <span key={index} className={CHIP} title={label}>
              {body}
            </span>
          )
        })}
        {restricted && (
          <span className={CHIP} title={t('privateContent')}>
            <Lock aria-hidden className="size-3 shrink-0 text-fg-muted" />
            <span className="truncate">{t('privateContent')}</span>
          </span>
        )}
        {omitted.length > 0 && (
          <Popover>
            <PopoverTrigger
              type="button"
              aria-label={moreValues}
              className={cn(
                CHIP,
                VALUE_FOCUS,
                'shrink-0 cursor-pointer text-fg-muted tabular-nums hover:bg-accent-soft hover:text-accent-text',
              )}
            >
              +{omitted.length}
            </PopoverTrigger>
            <PopoverContent
              aria-label={moreValues}
              className="max-h-[min(--spacing(48),var(--radix-popover-content-available-height))] w-56 overflow-y-auto p-1.5"
            >
              <ul className="grid gap-0.5 text-xs">
                {omitted.map((cell, index) => (
                  <li key={index} className="min-w-0">
                    {cell.target ? (
                      <Link
                        to={itemHref(cell.target)}
                        onClick={opener(cell.target)}
                        className={cn(
                          VALUE_FOCUS,
                          'block px-1.5 py-1 wrap-anywhere hover:bg-accent-soft hover:text-accent-text',
                        )}
                      >
                        {name(cell)}
                      </Link>
                    ) : (
                      <span className="block px-1.5 py-1 wrap-anywhere">{name(cell)}</span>
                    )}
                  </li>
                ))}
              </ul>
            </PopoverContent>
          </Popover>
        )}
      </div>
    )
  }

  const raw = values.map(name).join(', ')
  const value =
    type === 'date' && !cell.placeholder
      ? displayDate(raw, column, i18n.resolvedLanguage ?? 'en')
      : raw
  const className = cn(
    TEXT_LINES[full ? 'all' : limit],
    VALUE_FOCUS,
    type === 'date' && 'text-fg-muted tabular-nums',
    type === 'number' && 'text-end tabular-nums',
  )
  const body = cell.placeholder ? (
    <PrivateContent />
  ) : cell.target ? (
    <Link
      to={itemHref(cell.target)}
      onClick={opener(cell.target)}
      title={value}
      className={cn(className, 'font-medium underline-offset-2 hover:underline')}
    >
      {value}
    </Link>
  ) : (
    <span title={full ? undefined : value} tabIndex={full ? undefined : 0} className={className}>
      {value}
    </span>
  )
  return full || cell.placeholder ? (
    body
  ) : (
    <Tooltip content={<span className="whitespace-pre-wrap wrap-anywhere">{value}</span>}>
      {body}
    </Tooltip>
  )
}

function HorizontalScroll({
  name,
  stickyWidth,
  table = false,
  children,
}: {
  name: string
  stickyWidth?: string
  table?: boolean
  children: ReactNode
}) {
  const ref = useRef<HTMLDivElement>(null)
  const content = useRef<HTMLDivElement>(null)
  const [edges, setEdges] = useState({ start: false, end: false, vertical: false })
  useEffect(() => {
    const element = ref.current!
    function update() {
      const position = Math.abs(element.scrollLeft)
      const start = position > 1
      const end = element.scrollWidth - element.clientWidth - position > 1
      const vertical = element.scrollHeight - element.clientHeight > 1
      setEdges((prev) =>
        prev.start === start && prev.end === end && prev.vertical === vertical
          ? prev
          : { start, end, vertical },
      )
    }
    update()
    element.addEventListener('scroll', update, { passive: true })
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    observer?.observe(element)
    if (content.current) observer?.observe(content.current)
    return () => {
      observer?.disconnect()
      element.removeEventListener('scroll', update)
    }
  }, [])
  const overflowing = edges.start || edges.end || edges.vertical
  return (
    <div className="@container relative isolate min-w-0">
      <div
        ref={ref}
        role="region"
        aria-label={name}
        tabIndex={overflowing ? 0 : undefined}
        style={{ scrollPaddingInlineStart: stickyWidth }}
        className={cn(
          'overflow-x-auto overscroll-x-contain rounded-md focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus',
          table &&
            'overflow-y-hidden border border-border lg:max-h-[65dvh] lg:overflow-y-auto lg:scroll-pt-10',
        )}
      >
        <div ref={content} className="w-max">
          {children}
        </div>
      </div>
      {edges.start && (
        <div
          aria-hidden
          data-scroll-edge="start"
          style={{ insetInlineStart: stickyWidth }}
          className={cn(
            'pointer-events-none absolute inset-y-0 z-2 w-4 bg-linear-to-r from-fg/20 to-transparent rtl:bg-linear-to-l',
            !stickyWidth && 'start-0',
          )}
        />
      )}
      {edges.end && (
        <div
          aria-hidden
          data-scroll-edge="end"
          className="pointer-events-none absolute inset-y-0 end-0 z-2 w-6 rounded-e-md bg-linear-to-l from-fg/20 to-transparent rtl:bg-linear-to-r"
        />
      )}
    </div>
  )
}

function SiteTable({ view, itemHref, name }: { view: SiteView; itemHref: ItemHref; name: string }) {
  const { t } = useTranslation('sites')
  const title = view.columns.find((column) => column.type === 'title' || column.id === 'title')
  const columns = title
    ? [title, ...view.columns.filter((column) => column !== title)]
    : view.columns
  if (!columns.length) return <p className="text-sm text-fg-muted">{t('noRows')}</p>

  const grouped = view.groups.some((group) => group.name)
  const widths = columns.map(columnWidth)
  // Leave space for the scrolling columns, even if the saved title is wider than the phone.
  const stickyWidth = `min(${widths[0]}px, ${columns.length > 1 ? 50 : 100}cqi)`
  const tableWidth = `calc(${widths.slice(1).reduce((sum, width) => sum + width, 0)}px + ${stickyWidth})`
  return (
    <HorizontalScroll name={t('tableScroll', { name })} stickyWidth={stickyWidth} table>
      <table
        aria-label={name}
        style={{ width: tableWidth }}
        className="table-fixed border-separate border-spacing-0 text-start text-sm leading-5"
      >
        <colgroup>
          {columns.map((column, index) => (
            <col key={column.id} style={{ width: index === 0 ? stickyWidth : widths[index] }} />
          ))}
        </colgroup>
        <thead className="text-fg-muted">
          <tr>
            {columns.map((column, index) => (
              <th
                scope="col"
                key={column.id}
                className={cn(
                  'border-e border-b border-border bg-subtle px-2.5 py-2 text-start font-medium lg:sticky lg:top-0',
                  index === 0 ? 'sticky start-0 z-3' : 'lg:z-2',
                )}
              >
                <span className="flex min-w-0 items-center gap-1.5" title={columnName(column, t)}>
                  {column.type && <TypeIcon type={column.type} className="shrink-0" />}
                  <span className="truncate">{columnName(column, t)}</span>
                </span>
              </th>
            ))}
          </tr>
        </thead>
        {view.groups.map((group, index) => (
          <tbody key={index}>
            {grouped && (
              <tr>
                <th
                  scope="rowgroup"
                  colSpan={columns.length}
                  className="border-e border-b border-border bg-subtle px-2 py-1.5 text-start font-semibold"
                >
                  <span
                    className="sticky start-2 inline-block max-w-full truncate align-middle"
                    title={group.name ?? t('noGroup')}
                  >
                    {group.name ?? t('noGroup')}
                  </span>
                </th>
              </tr>
            )}
            {group.rows.map((row) => (
              <tr key={row.id} className="group/row">
                {columns.map((column, index) => {
                  const Tag = index === 0 ? 'th' : 'td'
                  return (
                    <Tag
                      key={column.id}
                      scope={index === 0 ? 'row' : undefined}
                      className={cn(
                        'border-e border-b border-border bg-surface px-2.5 py-2 text-start align-top font-normal group-hover/row:bg-subtle',
                        index === 0 && 'sticky start-0 z-1',
                      )}
                    >
                      {index === 0 && !title && <RowLink itemHref={itemHref} rowId={row.id} />}
                      <CellValue
                        cells={row.cells[column.id] ?? []}
                        column={column}
                        itemHref={itemHref}
                        limit={
                          column.type && WRAPPABLE_TYPES.has(column.type)
                            ? (column.wrap_limit ?? 1)
                            : 1
                        }
                      />
                    </Tag>
                  )
                })}
              </tr>
            ))}
          </tbody>
        ))}
      </table>
    </HorizontalScroll>
  )
}

function SiteCards({ view, itemHref, name }: { view: SiteView; itemHref: ItemHref; name: string }) {
  const { t } = useTranslation('sites')
  const id = useId()
  const board = view.layout === 'board'
  const grouped = view.groups.some((group) => group.name)
  const title = view.columns.find((column) => column.type === 'title' || column.id === 'title')
  const properties = view.columns.filter((column) => column !== title)
  const groups = (
    <div className={board ? 'flex items-start gap-3 pb-2' : 'space-y-4'}>
      {view.groups.map((group, index) => (
        <section
          key={index}
          aria-labelledby={grouped ? `${id}-${index}` : undefined}
          className={board ? 'shrink-0 rounded-lg bg-subtle p-2' : 'min-w-0'}
          style={
            board
              ? { width: `min(${BOARD_COLUMN_WIDTHS[view.card_size ?? 'medium']}px, 85cqi)` }
              : undefined
          }
        >
          {grouped && (
            <h2
              id={`${id}-${index}`}
              className="flex min-h-9 items-center px-1.5 text-sm font-semibold"
            >
              {group.name ?? t('noGroup')}
            </h2>
          )}
          <ul className={board ? 'grid gap-1.5' : 'divide-y divide-border border-y border-border'}>
            {group.rows.map((row) => (
              <li
                key={row.id}
                className={cn(
                  'min-w-0 text-sm',
                  board
                    ? 'grid gap-1.5 rounded-md border border-border bg-surface px-2.5 py-2 shadow-control hover:border-border-strong'
                    : 'flex min-h-10 flex-col gap-x-3 gap-y-1.5 px-2 py-1.5 hover:bg-subtle sm:flex-row sm:items-center',
                )}
              >
                <div className={cn('flex min-w-0 items-center gap-1.5', !board && 'sm:flex-1')}>
                  {!board && <FileText aria-hidden className="size-4 shrink-0 text-fg-subtle" />}
                  <div className="min-w-0 font-semibold">
                    {title ? (
                      <CellValue
                        cells={row.cells[title.id] ?? []}
                        column={title}
                        itemHref={itemHref}
                      />
                    ) : (
                      <RowLink itemHref={itemHref} rowId={row.id} />
                    )}
                  </div>
                </div>
                <dl
                  className={
                    board
                      ? 'grid min-w-0 gap-1.5'
                      : 'flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5'
                  }
                >
                  {properties.map((column) => {
                    const cells = row.cells[column.id]
                    if (!cells?.some((cell) => cell.text || cell.target || cell.placeholder))
                      return null
                    return (
                      <div
                        key={column.id}
                        className={cn(
                          'flex min-w-0 items-center gap-1.5 text-xs',
                          board ? 'min-h-5' : 'max-w-full sm:max-w-56',
                        )}
                      >
                        <dt
                          className={
                            board ? 'max-w-1/3 shrink-0 truncate text-fg-subtle' : 'sr-only'
                          }
                          title={columnName(column, t)}
                        >
                          {columnName(column, t)}
                        </dt>
                        <dd className="min-w-0">
                          <CellValue cells={cells} column={column} itemHref={itemHref} />
                        </dd>
                      </div>
                    )
                  })}
                </dl>
              </li>
            ))}
          </ul>
          {group.rows.length === 0 && (
            <p className="px-2 py-1.5 text-sm text-fg-muted">{t('noRows')}</p>
          )}
        </section>
      ))}
    </div>
  )
  return board ? (
    <HorizontalScroll name={t('scrollDatabase', { name })}>{groups}</HorizontalScroll>
  ) : (
    groups
  )
}

export function SiteRowProperties({
  detail,
  itemHref,
}: {
  detail: Schemas['SiteRowDetail']
  itemHref: ItemHref
}) {
  const { t } = useTranslation('sites')
  return (
    <dl className="mb-6 grid gap-2 border-b border-border pb-4 text-sm">
      {detail.columns.map((column) => (
        <div
          key={column.id}
          className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)] items-baseline gap-3"
        >
          <dt className="flex min-w-0 items-baseline gap-1.5 wrap-anywhere text-fg-muted">
            {column.type && <TypeIcon type={column.type} className="shrink-0 self-center" />}
            {columnName(column, t)}
          </dt>
          <dd className="min-w-0">
            <CellValue
              cells={detail.cells[column.id] ?? []}
              column={column}
              itemHref={itemHref}
              full
            />
          </dd>
        </div>
      ))}
    </dl>
  )
}

function withRows(view: SiteView | SiteViewDefinition): view is SiteView {
  return 'groups' in view
}

/** The rows of one view: a table, or cards for a board or a list. */
export function SiteViewRows({
  view,
  itemHref,
  name,
}: {
  view: SiteView
  itemHref: ItemHref
  name: string
}) {
  const { t } = useTranslation('sites')
  if (view.groups.length === 0) return <p className="text-sm text-fg-muted">{t('noRows')}</p>
  return view.layout === 'table' ? (
    <SiteTable view={view} itemHref={itemHref} name={name} />
  ) : (
    <SiteCards view={view} itemHref={itemHref} name={name} />
  )
}

export function SiteDatabase({
  views: allViews,
  itemHref,
  initialView,
  loadView,
  rows,
}: {
  /** The views, with their rows unless they are loaded on demand. */
  views: (SiteView | SiteViewDefinition)[]
  itemHref: ItemHref
  initialView?: string
  /** Shows a view that came without its rows. */
  loadView?: (view: SiteViewDefinition, name: string) => ReactNode
  /** Opens a row over the table, as its view asks, with the row in the `row` search parameter. */
  rows?: SiteRows
}) {
  const { t } = useTranslation('sites')
  const [params] = useSearchParams()
  const { open } = useRowParam()
  // The view of a block in a page is that block's alone, as in the app: never among the tabs.
  const own = allViews.find((view) => view.page_id && view.id === initialView)
  const views = own ? [own] : allViews.filter((view) => !view.page_id)
  const [active, setActive] = useState(() => {
    // A view in the address (a row opened from it) wins over the one the table starts on.
    const fromAddress = views.findIndex((view) => view.id === params.get('view'))
    if (fromAddress >= 0) return fromAddress
    return Math.max(
      0,
      views.findIndex((view) => view.id === initialView),
    )
  })
  const view = views[active] ?? views[0]
  if (!view) return <p className="text-sm text-fg-muted">{t('noRows')}</p>
  const overTable = !!rows && view.row_open !== 'full'
  const opener: RowOpener = (id) =>
    overTable && rows.isRow(id)
      ? (event) => {
          if (
            event.defaultPrevented ||
            event.button !== 0 ||
            event.metaKey ||
            event.ctrlKey ||
            event.shiftKey ||
            event.altKey
          )
            return
          event.preventDefault()
          open(id, event.currentTarget, active > 0 ? view.id : null)
        }
      : undefined
  const name = (index: number) => views[index]?.name ?? t('databaseView', { number: index + 1 })
  return (
    <RowOpenerContext value={opener}>
      <div className="min-w-0 space-y-3 text-sm">
        {views.length > 1 && (
          <Select
            aria-label={t('databaseViews')}
            value={active}
            className="w-auto max-w-full"
            onChange={(event) => setActive(Number(event.currentTarget.value))}
          >
            {views.map((_, index) => (
              <option key={index} value={index}>
                {name(index)}
              </option>
            ))}
          </Select>
        )}
        {withRows(view) ? (
          <SiteViewRows key={active} view={view} itemHref={itemHref} name={name(active)} />
        ) : (
          <Fragment key={active}>{loadView?.(view, name(active))}</Fragment>
        )}
      </div>
    </RowOpenerContext>
  )
}

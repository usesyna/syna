import { useState } from 'react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { useParams } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Input, Select } from '@/components/ui/Input'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { OptionPill } from '@/features/databases/components/look'
import { parseIso } from '@/features/databases/model/dates'
import { formatNumber } from '@/features/databases/model/values'
import { useDebouncedValue } from '@/features/search/api'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { formatDate, formatDateTime, formatNumber as formatCount } from '@/lib/format'
import { useLinkedDatabase, useLinkedRows } from './api'
import type { LinkedCell, LinkedProperty, LinkedRow } from './api'
import { isChoice, isPerson, optionsOf, peopleOf } from './cells'
import { useServer } from './context'
import { LinkedTrouble, OpenThere } from './LinkedTrouble'
import { linkedPaths, useAddressThere } from './paths'
import { RowDialog } from './RowDialog'

/** A database of a linked server: its rows in the order of a view, one opened at a time. */
export function LinkedDatabase() {
  const { t, i18n } = useTranslation('linked')
  const server = useServer()
  const { databaseId = '' } = useParams()
  const database = useLinkedDatabase(server.id, databaseId)
  const [view, setView] = useState('')
  const [search, setSearch] = useState('')
  const words = useDebouncedValue(search.trim(), 300)
  const shownView = view || database.data?.views[0]?.id
  const rows = useLinkedRows(server.id, databaseId, {
    view: shownView,
    search: words,
    // The first view is known with the database: its filter and order hold from the start.
    enabled: database.data !== undefined,
  })
  // The row itself: it stays open also when it leaves the list.
  const [open, setOpen] = useState<LinkedRow | null>(null)
  const href = useAddressThere(server, database.data, databaseId)
  const title = database.data ? database.data.title || t('untitled') : ''
  usePageTitle({ label: server.name, href: linkedPaths.home(server.id) }, title)
  if (database.isError)
    return (
      <LinkedTrouble
        server={server}
        error={database.error}
        onRetry={() => void database.refetch()}
      />
    )
  if (!database.data) return <ListLoading rows={8} />
  const { views, can_edit } = database.data
  const titleName = database.data.properties.find((property) => property.type === 'title')?.name
  const properties = database.data.properties.filter((property) => property.type !== 'title')
  const all = rows.data?.pages.flatMap((page) => page.rows) ?? []
  return (
    <>
      <h1 className="font-display text-3xl leading-tight font-bold tracking-display text-balance wrap-anywhere">
        {database.data.icon ? <span className="mr-2">{database.data.icon}</span> : null}
        {title}
      </h1>
      <div className="mt-3 mb-5 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-fg-muted">
        <span className="min-w-0 flex-1 basis-64">
          {t(can_edit ? 'databaseEdit' : 'databaseRead', { name: server.name })}
        </span>
        <OpenThere server={server} href={href} />
      </div>
      <div className="mb-3 flex flex-wrap gap-2">
        {views.length > 1 ? (
          <Select
            aria-label={t('view')}
            value={shownView}
            onChange={(event) => setView(event.target.value)}
            className="w-52 max-[480px]:w-full"
          >
            {views.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </Select>
        ) : null}
        <Input
          type="search"
          aria-label={t('findRow')}
          placeholder={t('findRow')}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          className="w-64 max-[480px]:w-full"
        />
      </div>
      {rows.isError ? (
        <LinkedTrouble server={server} error={rows.error} onRetry={() => void rows.refetch()} />
      ) : !rows.data ? (
        <ListLoading rows={6} />
      ) : !all.length ? (
        <EmptyState title={t('noRows.title')} description={t('noRows.body')} />
      ) : (
        <>
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <tr>
                  <TableHead>{titleName ?? t('rowTitle')}</TableHead>
                  {properties.map((property) => (
                    <TableHead key={property.id} numeric={property.type === 'number'}>
                      {property.name}
                    </TableHead>
                  ))}
                </tr>
              </TableHeader>
              <TableBody>
                {all.map((row) => (
                  <TableRow key={row.id}>
                    <TableCell>
                      <button
                        type="button"
                        onClick={() => setOpen(row)}
                        className="block max-w-72 min-w-32 cursor-pointer truncate rounded-xs py-2 text-left font-semibold hover:underline"
                      >
                        {row.icon ? <span className="mr-1.5">{row.icon}</span> : null}
                        {row.title || t('untitled')}
                      </button>
                    </TableCell>
                    {properties.map((property) => (
                      <TableCell
                        key={property.id}
                        variant={property.type === 'number' ? 'num' : 'default'}
                      >
                        <span className="inline-block max-w-64 truncate align-middle">
                          <Cell property={property} row={row} />
                        </span>
                      </TableCell>
                    ))}
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <div className="mt-3 flex flex-wrap items-center gap-3 text-sm text-fg-muted">
            {t('rows', {
              count: rows.data.pages[0]!.total,
              total: formatCount(rows.data.pages[0]!.total, i18n.language),
            })}
            {rows.hasNextPage ? (
              <Button
                size="sm"
                loading={rows.isFetchingNextPage}
                onClick={() => void rows.fetchNextPage()}
              >
                {t('more')}
              </Button>
            ) : null}
          </div>
        </>
      )}
      {open ? (
        <RowDialog
          key={open.id}
          server={server}
          row={open}
          properties={database.data.properties}
          canEdit={can_edit}
          onClose={() => setOpen(null)}
        />
      ) : null}
    </>
  )
}

// An option of the other server; a colour it has and this one does not is drawn plain.
type PillOption = ComponentProps<typeof OptionPill>['option']

/** A value to read. An address is a link only when it is one of the web. */
export function Cell({ property, row }: { property: LinkedProperty; row: LinkedRow }) {
  const { t, i18n } = useTranslation('linked')
  const cell = row.cells[property.id]
  if (!cell) return null
  if (isChoice(property))
    return (
      <span className="inline-flex gap-1">
        {optionsOf(property, cell).map((option) => (
          <OptionPill
            key={option.id}
            option={{ ...option, group: option.group ?? undefined } as PillOption}
            status={property.type === 'status'}
          />
        ))}
      </span>
    )
  if (isPerson(property)) return <>{peopleOf(property, row).join(', ')}</>
  if (cell.checked != null) return <>{t(cell.checked ? 'yes' : 'no')}</>
  if (cell.number != null) {
    // A formula or a rollup has no format of its own.
    const { number_format: format, precision } = property
    return <>{formatNumber(cell.number, { format, precision }, i18n.language)}</>
  }
  if (cell.start) return <>{dates(cell, i18n.language)}</>
  if (cell.names) return <>{cell.names.map((name) => name || t('untitled')).join(', ')}</>
  if (property.type === 'url' && cell.text && /^https?:\/\//i.test(cell.text))
    return (
      <a
        href={cell.text}
        target="_blank"
        rel="noopener noreferrer nofollow"
        className="text-secondary-text hover:underline"
      >
        {cell.text}
      </a>
    )
  return <>{cell.text}</>
}

function dates(cell: LinkedCell, language: string): string {
  const one = (value: string) => {
    const date = parseIso(value)
    if (Number.isNaN(date.getTime())) return value
    return value.length > 10 ? formatDateTime(date, language) : formatDate(date, language)
  }
  return [cell.start, cell.end]
    .filter((value) => value != null)
    .map(one)
    .join(' → ')
}

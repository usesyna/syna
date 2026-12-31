import { useId, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { SearchField, Select } from '@/components/ui/Input'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { pageLink } from '@/features/grants/paths'
import { useDebouncedValue } from '@/features/search/api'
import { formatNumber } from '@/lib/format'
import { useReport, useReportTotals } from './api'
import type { AtlassianImport, Outcome, OutcomeState, ReportFilter, Total } from './api'
import { MadeAgain } from './MadeAgain'
import { headingClasses } from './model'
import { StateDot } from './StateDot'
import { kindName, onPage, unnamed } from './words'

const STATES: OutcomeState[] = ['missing', 'changed', 'same']
const add = (rows: Total[]) => rows.reduce((sum, row) => sum + row.count, 0)

/** What became of every element of the backup: counted first, then one by one. */
export function Report({ row, slug }: { row: AtlassianImport; slug: string }) {
  const { t, i18n } = useTranslation('atlassianImport')
  const totals = useReportTotals(row.id)
  const number = (value: number) => formatNumber(value, i18n.language)
  if (totals.isError) {
    return (
      <LoadError
        error={totals.error}
        onRetry={() => void totals.refetch()}
        className="p-0 sm:p-0"
      />
    )
  }
  if (!totals.data) return <ListLoading />
  const of = (state: OutcomeState, kind?: string) =>
    add(totals.data.filter((one) => one.state === state && (!kind || one.kind === kind)))
  const kinds = [...new Set(totals.data.map((one) => one.kind))]
  return (
    <>
      <section aria-labelledby="outcome" className="grid gap-4">
        <h2 id="outcome" className="sr-only">
          {t('report.counts')}
        </h2>
        <p className="max-w-(--measure) text-md">
          {t('report.lead', { same: number(of('same')), total: number(add(totals.data)) })}{' '}
          {of('changed')
            ? t('report.changed', {
                count: of('changed'),
                formatted: number(of('changed')),
              })
            : null}{' '}
          {of('missing')
            ? t('report.missing', {
                count: of('missing'),
                formatted: number(of('missing')),
              })
            : null}
        </p>
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>{t('report.kind')}</TableHead>
              {(['same', 'changed', 'missing'] as const).map((state) => (
                <TableHead key={state} numeric className="whitespace-normal">
                  {t(`report.states.${state}`)}
                </TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {kinds.map((kind) => (
              <TableRow key={kind}>
                <TableCell className="h-9 whitespace-normal">{kindName(kind, t)}</TableCell>
                {(['same', 'changed', 'missing'] as const).map((state) => (
                  <TableCell key={state} variant="num" className="h-9">
                    {of(state, kind) ? (
                      number(of(state, kind))
                    ) : (
                      <span className="text-fg-subtle">0</span>
                    )}
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </section>
      <Rows row={row} totals={totals.data} slug={slug} />
    </>
  )
}

function Rows({ row, totals, slug }: { row: AtlassianImport; totals: Total[]; slug: string }) {
  const { t, i18n } = useTranslation('atlassianImport')
  const id = useId()
  const lost = totals.some((one) => one.state === 'missing')
  // What is not there is what people look for; when nothing is missing, all of it.
  const [filter, setFilter] = useState<ReportFilter>(lost ? { state: 'missing' } : {})
  const [query, setQuery] = useState('')
  const q = useDebouncedValue(query.trim(), 250)
  const report = useReport(row.id, { ...filter, q: q || undefined })
  const number = (value: number) => formatNumber(value, i18n.language)
  const reasons = useMemo(
    () => new Map(totals.flatMap((one) => (one.code ? [[one.code, one.text]] : []))),
    [totals],
  )
  const names = new Map(row.analysis?.places.map((place) => [place.id, place.name || place.key]))
  /** The rows each choice of a filter would leave, with the other filters as they are. */
  const left = (name: keyof ReportFilter) =>
    totals.filter((one) =>
      (['kind', 'state', 'code'] as const).every(
        (key) => key === name || !filter[key] || one[key] === filter[key],
      ),
    )
  const choices = (name: 'kind' | 'state' | 'code') => {
    const counts = new Map<string, number>()
    for (const one of left(name)) {
      const value = one[name]
      if (value) counts.set(value, (counts.get(value) ?? 0) + one.count)
    }
    // What is chosen stays in the list, even when nothing is left of it.
    if (filter[name] && !counts.has(filter[name])) counts.set(filter[name], 0)
    return [...counts].sort((a, b) => b[1] - a[1])
  }
  const change = (patch: ReportFilter) => setFilter({ ...filter, ...patch })
  const rows = report.data?.pages.flatMap((page) => page.items) ?? []
  const count = add(
    totals.filter((one) =>
      (['kind', 'state', 'code'] as const).every((key) => !filter[key] || one[key] === filter[key]),
    ),
  )
  return (
    <section aria-labelledby={id} className="grid gap-3">
      <h2 id={id} className={headingClasses}>
        {t('report.title')}
      </h2>
      <div className="grid gap-2 sm:grid-cols-2">
        <Select
          aria-label={t('report.byState')}
          value={filter.state ?? ''}
          onChange={(event) =>
            change({ state: (event.target.value || undefined) as OutcomeState, code: undefined })
          }
        >
          <option value="">{t('report.anyState')}</option>
          {STATES.filter((state) => choices('state').some(([value]) => value === state)).map(
            (state) => (
              <option key={state} value={state}>
                {`${t(`report.states.${state}`)} (${number(
                  choices('state').find(([value]) => value === state)![1],
                )})`}
              </option>
            ),
          )}
        </Select>
        <Select
          aria-label={t('report.byKind')}
          value={filter.kind ?? ''}
          onChange={(event) => change({ kind: event.target.value || undefined, code: undefined })}
        >
          <option value="">{t('report.anyKind')}</option>
          {choices('kind').map(([kind, left]) => (
            <option key={kind} value={kind}>
              {`${kindName(kind, t)} (${number(left)})`}
            </option>
          ))}
        </Select>
        <Select
          aria-label={t('report.byCode')}
          value={filter.code ?? ''}
          onChange={(event) => change({ code: event.target.value || undefined })}
        >
          <option value="">{t('report.anyCode')}</option>
          {choices('code').map(([code, left]) => (
            <option key={code} value={code}>
              {`${reasons.get(code) ?? code} (${number(left)})`}
            </option>
          ))}
        </Select>
        <SearchField
          label={t('report.find')}
          placeholder={t('report.find')}
          value={query}
          onValueChange={setQuery}
        />
      </div>
      {report.isError && !rows.length ? (
        <LoadError
          error={report.error}
          onRetry={() => void report.refetch()}
          className="p-0 sm:p-0"
        />
      ) : report.isPending ? (
        <ListLoading />
      ) : (
        <>
          <p role="status" className="text-sm text-fg-muted tabular-nums">
            {!rows.length
              ? t('report.none')
              : q
                ? t(report.hasNextPage ? 'report.foundMore' : 'report.found', {
                    count: rows.length,
                  })
                : t('report.shown', { shown: number(rows.length), total: number(count) })}
          </p>
          {rows.length ? (
            <ul className="divide-y divide-border border-y border-border">
              {rows.map((one) => (
                <OutcomeRow
                  key={`${one.kind}:${one.source_id}`}
                  one={one}
                  place={one.place ? names.get(one.place) : undefined}
                  slug={slug}
                />
              ))}
            </ul>
          ) : null}
          {report.isFetchNextPageError ? (
            <LoadError
              error={report.error}
              onRetry={() => void report.fetchNextPage()}
              className="p-0 sm:p-0"
            />
          ) : report.hasNextPage ? (
            <div>
              <Button
                loading={report.isFetchingNextPage}
                onClick={() => void report.fetchNextPage()}
              >
                {t('more')}
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  )
}

function OutcomeRow({
  one,
  place,
  slug,
}: {
  one: Outcome
  place: string | undefined
  slug: string
}) {
  const { t } = useTranslation('atlassianImport')
  // Its name here, or in the source, such as that of a macro, when the report has one.
  const named = one.name ?? (typeof one.detail.name === 'string' ? one.detail.name : null)
  const page = one.on_page ?? (one.page_id ? { id: one.page_id, title: one.title } : null)
  const title = page
    ? page.title || t('report.untitled')
    : (named ?? unnamed(one.kind, one.source_id, t))
  const about = [
    kindName(one.kind, t),
    // A space is not told by itself.
    one.kind === 'space' || one.kind === 'project' ? null : place,
    title === one.source_id ? null : one.source_id,
    one.detail.enabled === false ? t('report.off') : null,
  ]
  // Of what is on a page the title says the kind, and its name comes first.
  if (one.on_page) about.splice(0, 1, named)
  return (
    // Thousands of rows cost nothing until they are looked at.
    <li className="grid gap-0.5 py-2.5 text-sm [contain-intrinsic-size:auto_3.5rem] [content-visibility:auto] sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] sm:gap-4">
      <span className="grid min-w-0 content-start gap-0.5">
        <span className="min-w-0 font-medium wrap-anywhere">
          {page ? (
            <Link
              to={pageLink(page.id)}
              className="rounded-xs text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
            >
              {one.on_page ? onPage(one.kind, title, t) : title}
            </Link>
          ) : (
            title
          )}
        </span>
        <span className="text-xs wrap-anywhere text-fg-muted">
          {about.filter(Boolean).join(' · ')}
        </span>
      </span>
      <span className="flex min-w-0 items-baseline gap-2 text-fg-muted">
        <StateDot state={one.state} />
        <span className="min-w-0 wrap-anywhere">
          <span className={one.state === 'missing' ? 'font-medium text-fg' : undefined}>
            {t(`report.states.${one.state}`)}
          </span>
          {one.text ? `: ${one.text}` : null}
          <MadeAgain code={one.code} slug={slug} />
        </span>
      </span>
    </li>
  )
}

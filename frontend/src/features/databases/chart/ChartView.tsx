import { Lock } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { cn } from '@/lib/cn'
import { flattenRows, useChart, useChartRows } from '../api'
import { useDatabaseContext } from '../context'
import type { ChartBucket, Row } from '../model/types'
import { DEFAULT_CHART } from '../model/types'
import type { QuerySpec } from '../model/viewState'
import { useViewControls } from '../viewContext'
import { ChartGraphic } from './ChartGraphic'
import { ChartSettings } from './ChartSettings'

function ChartDrill({
  spec,
  bucket,
  onClose,
  onOpen,
}: {
  spec: QuerySpec
  bucket: ChartBucket
  onClose: () => void
  onOpen: (row: Row) => void
}) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const query = useChartRows(database.id, spec, { axis: bucket.axis, series: bucket.series })
  const rows = flattenRows(query.data)
  const error = query.data?.pages[0]?.chart?.error
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <DialogContent>
        <DialogHeader title={t('chart.openRows')} />
        <DialogDescription className="sr-only">{t('chart.access')}</DialogDescription>
        <DialogBody className="max-h-[65dvh] overflow-y-auto">
          {query.isPending ? <p role="status">{t('rows.loading')}</p> : null}
          {query.isError ? (
            <Button variant="secondary" onClick={() => void query.refetch()}>
              {t('chart.retry')}
            </Button>
          ) : null}
          {error ? <p role="status">{t(`chart.errors.${error}`)}</p> : null}
          {query.isSuccess && !rows.length && !error ? <p>{t('chart.noRows')}</p> : null}
          <ul className="grid gap-1">
            {rows.map((row) => (
              <li key={row.id}>
                <Button
                  variant="ghost"
                  className="w-full justify-start"
                  onClick={() => onOpen(row)}
                >
                  <span className="truncate">{row.title || t('untitled')}</span>
                </Button>
              </li>
            ))}
          </ul>
          {query.hasNextPage ? (
            <Button
              variant="secondary"
              disabled={query.isFetchingNextPage}
              onClick={() => void query.fetchNextPage()}
            >
              {t('chart.moreRows')}
            </Button>
          ) : null}
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}

export function ChartView(props: { open?: boolean; onClose?: () => void; embedded?: boolean }) {
  const { view } = useViewControls()
  return <ChartContent key={view.id} {...props} />
}

function ChartContent({
  open,
  onClose,
  embedded = false,
}: {
  open?: boolean
  onClose?: () => void
  embedded?: boolean
}) {
  const { t } = useTranslation('databases')
  const { database, openRow } = useDatabaseContext()
  const { view, config, spec } = useViewControls()
  const [bucket, setBucket] = useState<ChartBucket | null>(null)
  const chartConfig = config.chart ?? DEFAULT_CHART
  const chartSpec = { ...spec, view_id: view.id, group_by: null }
  const query = useChart(database.id, chartSpec, chartConfig)
  const chart = query.data?.chart
  return (
    // No paragraphs: in a page the editor gives them the size of its text.
    <div className={cn('@container min-w-0', !embedded && 'px-4 sm:px-0')}>
      <div
        className={cn(
          'grid min-w-0 items-start gap-4',
          open && '@min-[40rem]:grid-cols-[minmax(0,1fr)_18rem]',
        )}
      >
        <section
          className={cn(
            'grid min-w-0 gap-3 py-4',
            embedded && 'rounded-lg border border-border bg-surface px-4',
          )}
        >
          {query.isPending ? (
            <div role="status" className="text-sm text-fg-muted">
              {t('chart.loading')}
            </div>
          ) : null}
          {chart && !query.isError ? (
            <ChartGraphic
              title={view.name}
              untitled={embedded}
              chart={chart}
              onSelect={setBucket}
            />
          ) : null}
          {query.isError ? (
            <div role="status" className="flex items-center gap-2 text-sm text-fg-muted">
              {t('chart.loadError')}
              <Button variant="secondary" size="sm" onClick={() => void query.refetch()}>
                {t('chart.retry')}
              </Button>
            </div>
          ) : null}
          <div className="flex items-center gap-2 text-xs text-fg-subtle">
            <Lock aria-hidden className="size-3.5 shrink-0" />
            {t('chart.access')}
          </div>
        </section>
        {open && onClose ? (
          <ChartSettings key={view.id} config={chartConfig} onClose={onClose} embedded={embedded} />
        ) : null}
      </div>
      {bucket ? (
        <ChartDrill
          spec={chartSpec}
          bucket={bucket}
          onClose={() => setBucket(null)}
          onOpen={(row) => {
            setBucket(null)
            openRow(row)
          }}
        />
      ) : null}
    </div>
  )
}

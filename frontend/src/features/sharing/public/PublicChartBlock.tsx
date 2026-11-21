import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Schemas } from '@/api/client'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { ChartGraphic } from '@/features/databases/chart/ChartGraphic'

export function PublicChartBlock({
  data,
  pageHref,
  pageTitle,
}: {
  data: Schemas['PublicChart']
  pageHref: (id: string) => string | null
  pageTitle: (id: string) => string | null
}) {
  const { t } = useTranslation('databases')
  const [selected, setSelected] = useState<string[] | null>(null)
  return (
    <div className="min-w-0 rounded-lg border border-border bg-surface p-4">
      <ChartGraphic
        title={data.title}
        chart={data.chart}
        onSelect={(bucket) => setSelected(bucket.row_ids ?? [])}
      />
      {selected ? (
        <Dialog
          open
          onOpenChange={(open) => {
            if (!open) setSelected(null)
          }}
        >
          <DialogContent>
            <DialogHeader title={t('chart.openRows')} />
            <DialogDescription className="sr-only">{t('chart.access')}</DialogDescription>
            <DialogBody className="max-h-[65dvh] overflow-y-auto">
              {selected.length ? (
                <ul className="grid gap-1">
                  {selected.map((id) => {
                    const href = pageHref(id)
                    return href ? (
                      <li key={id}>
                        <Link
                          to={href}
                          className="block rounded-sm px-2 py-1 text-fg hover:bg-subtle"
                          onClick={() => setSelected(null)}
                        >
                          {pageTitle(id) || t('untitled')}
                        </Link>
                      </li>
                    ) : null
                  })}
                </ul>
              ) : (
                <p>{t('chart.noRows')}</p>
              )}
            </DialogBody>
          </DialogContent>
        </Dialog>
      ) : null}
    </div>
  )
}

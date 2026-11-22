import { Lock } from 'lucide-react'
import { Fragment, useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Schemas } from '@/api/client'
import { Select } from '@/components/ui/Input'
import { sitePath } from './api'
import type { SiteView } from './api'

export function PrivateContent() {
  const { t } = useTranslation('sites')
  return (
    <span className="inline-flex items-center gap-1.5 text-sm text-fg-muted">
      <Lock aria-hidden className="size-3.5 shrink-0" />
      {t('privateContent')}
    </span>
  )
}

function Cells({ cells, slug }: { cells: Schemas['SiteCell'][]; slug: string }) {
  return cells.map((cell, index) => (
    <Fragment key={index}>
      {index > 0 && <span aria-hidden>, </span>}
      {cell.placeholder ? (
        <PrivateContent />
      ) : cell.target ? (
        <Link
          to={sitePath(slug, cell.target)}
          className="font-medium text-accent-text underline-offset-2 hover:underline"
        >
          {cell.text}
        </Link>
      ) : (
        cell.text
      )}
    </Fragment>
  ))
}

export function SiteDatabase({
  views,
  slug,
  initialView,
}: {
  views: SiteView[]
  slug: string
  initialView?: string
}) {
  const { t } = useTranslation('sites')
  const id = useId()
  const [active, setActive] = useState(() =>
    Math.max(
      0,
      views.findIndex((view) => view.id === initialView),
    ),
  )
  const view = views[active] ?? views[0]
  if (!view) return <p className="text-sm text-fg-muted">{t('noRows')}</p>
  const labels = view.columns
  const grouped = view.groups.some((group) => group.name)
  const name = (index: number) => views[index]?.name ?? t('databaseView', { number: index + 1 })
  return (
    <div className="min-w-0 space-y-3">
      {views.length > 1 ? (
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
      ) : null}
      {view.groups.length === 0 ? (
        <p className="text-sm text-fg-muted">{t('noRows')}</p>
      ) : view.layout === 'table' ? (
        <div className="overflow-x-auto rounded-md border border-border">
          <table aria-label={name(active)} className="w-full border-collapse text-left text-sm">
            <thead className="bg-subtle text-fg-muted">
              <tr>
                {labels.map((column) => (
                  <th scope="col" key={column.id} className="min-w-28 px-3 py-2 font-medium">
                    {column.name}
                  </th>
                ))}
              </tr>
            </thead>
            {view.groups.map((group, index) => (
              <tbody key={index}>
                {grouped && (
                  <tr>
                    <th scope="rowgroup" colSpan={labels.length} className="bg-subtle px-3 py-2">
                      {group.name ?? t('noGroup')}
                    </th>
                  </tr>
                )}
                {group.rows.map((row) => (
                  <tr key={row.id} className="border-t border-border">
                    {labels.map((column) => (
                      <td key={column.id} className="px-3 py-2 align-top">
                        <Cells cells={row.cells[column.id] ?? []} slug={slug} />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            ))}
          </table>
        </div>
      ) : (
        <div
          className={
            view.layout === 'board' ? 'flex items-start gap-3 overflow-x-auto pb-2' : 'space-y-4'
          }
        >
          {view.groups.map((group, index) => (
            <section
              key={index}
              aria-labelledby={grouped ? `${id}-${index}` : undefined}
              className={
                view.layout === 'board'
                  ? 'w-64 shrink-0 space-y-2 rounded-md bg-subtle p-3'
                  : 'space-y-2'
              }
            >
              {grouped && (
                <h2 id={`${id}-${index}`} className="text-sm font-semibold">
                  {group.name ?? t('noGroup')}
                </h2>
              )}
              <ul className="divide-y divide-border rounded-md border border-border bg-surface">
                {group.rows.map((row) => (
                  <li key={row.id} className="px-3 py-2 text-sm">
                    <dl className="space-y-1">
                      {labels.map((column, cell) => (
                        <div
                          className={
                            cell === 0 ? 'font-medium' : 'flex flex-wrap gap-x-2 text-fg-muted'
                          }
                          key={column.id}
                        >
                          <dt className={cell === 0 ? 'sr-only' : undefined}>{column.name}</dt>
                          <dd>
                            <Cells cells={row.cells[column.id] ?? []} slug={slug} />
                          </dd>
                        </div>
                      ))}
                    </dl>
                  </li>
                ))}
              </ul>
              {group.rows.length === 0 && <p className="text-sm text-fg-muted">{t('noRows')}</p>}
            </section>
          ))}
        </div>
      )}
    </div>
  )
}

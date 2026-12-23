import { useQuery } from '@tanstack/react-query'
import { Suspense, memo, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { pageKeys } from '@/features/pages/api'
import { PageReferencesProvider } from '@/features/pages/editor/references'
import { cn } from '@/lib/cn'
import { CellDisplay } from '../components/CellDisplay'
import { Sections } from '../components/Sections'
import { tintOf } from '../components/look'
import { useDatabaseContext } from '../context'
import type { Property, Row } from '../model/types'
import { cellValue, isEmptyValue, rowAgent } from '../model/values'
import { useViewControls } from '../viewContext'

const RevisionDocument = lazyWithRecovery(() => import('@/features/pages/editor/RevisionDocument'))

// Properties that are actions, not something to read.
const SILENT = new Set<Property['type']>(['title', 'button', 'sub_pages'])
// A longer text is cut here, until the reader asks for the rest.
const FOLDED_HEIGHT = 420

/** The feed layout: the rows one under the other, each with the text of its page. */
export function FeedView() {
  const { visible } = useViewControls()
  const properties = visible.filter((prop) => !SILENT.has(prop.type))
  return (
    <div className="mx-auto max-w-[720px] px-4 pt-2 sm:px-0">
      <Sections
        skeleton={
          <div className="grid gap-4">
            {Array.from({ length: 3 }, (_, index) => (
              <Skeleton key={index} className="h-48 rounded-md" />
            ))}
          </div>
        }
        render={(rows) => (
          <div>
            {rows.map((row) => (
              <FeedEntry key={row.id} row={row} properties={properties} />
            ))}
          </div>
        )}
      />
    </div>
  )
}

const FeedEntry = memo(function FeedEntry({
  row,
  properties,
}: {
  row: Row
  properties: Property[]
}) {
  const { t } = useTranslation('databases')
  const { cells, openRow } = useDatabaseContext()
  const entry = useRef<HTMLElement>(null)
  const [near, setNear] = useState(false)
  // The text of a row is read when its entry comes close to the window.
  useEffect(() => {
    if (near || !entry.current) return
    const observer = new IntersectionObserver(
      (found) => {
        if (found.some((item) => item.isIntersecting)) setNear(true)
      },
      { rootMargin: '600px' },
    )
    observer.observe(entry.current)
    return () => observer.disconnect()
  }, [near])
  const shown = properties.filter((prop) => !isEmptyValue(cellValue(row, prop)))
  return (
    <article
      ref={entry}
      data-feed-entry=""
      data-database-row-id={row.id}
      aria-label={row.title || t('untitled')}
      className={cn('border-b border-border py-6 last:border-b-0', tintOf(row, 'row'))}
    >
      <h3 className="font-display text-xl leading-tight font-semibold tracking-heading">
        <button
          type="button"
          onClick={() => openRow(row)}
          className="cursor-pointer rounded-xs text-left break-words hover:underline"
        >
          {row.icon ? (
            <span aria-hidden className="mr-2">
              {row.icon}
            </span>
          ) : null}
          {row.title || t('untitled')}
        </button>
      </h3>
      {shown.length ? (
        <dl className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {shown.map((prop) => (
            <div key={prop.id} className="flex min-w-0 items-center gap-1.5">
              <dt className="shrink-0 text-xs text-fg-subtle">{prop.name}</dt>
              <dd className="min-w-0">
                <CellDisplay
                  prop={prop}
                  value={cellValue(row, prop)}
                  ctx={cells}
                  agent={rowAgent(row, prop)}
                  wrap
                  onOpenRelation={(target) => openRow(target, 'page')}
                />
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {near ? <EntryText rowId={row.id} /> : null}
    </article>
  )
})

function EntryText({ rowId }: { rowId: string }) {
  const { t } = useTranslation('databases')
  const { workspace } = useDatabaseContext()
  const [open, setOpen] = useState(false)
  const [tall, setTall] = useState(false)
  const inner = useRef<HTMLDivElement>(null)
  const page = useQuery({
    queryKey: [...pageKeys.page(rowId), 'feed'],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/pages/{page_id}/content', {
          params: { path: { page_id: rowId } },
          signal,
        }),
      ),
    staleTime: 30_000,
  })
  const text = page.data?.content || page.data?.text.trim()
  useEffect(() => {
    if (!inner.current) return
    const observer = new ResizeObserver(([size]) =>
      setTall(size!.contentRect.height > FOLDED_HEIGHT),
    )
    observer.observe(inner.current)
    return () => observer.disconnect()
  }, [text])
  if (page.isPending) return <Skeleton className="mt-4 h-16" />
  if (page.isError)
    return (
      <Button size="sm" variant="ghost" className="mt-3" onClick={() => void page.refetch()}>
        {t('feed.retry')}
      </Button>
    )
  if (!text) return null
  const folded = tall && !open
  return (
    <>
      <div
        className={cn(
          'mt-4 leading-relaxed',
          !open && 'overflow-hidden',
          folded && 'syna-feed-fold',
        )}
        style={open ? undefined : { maxHeight: FOLDED_HEIGHT }}
      >
        <div ref={inner}>
          <PageReferencesProvider pageId={rowId} workspace={workspace} canEdit={false}>
            <Suspense fallback={<Skeleton className="h-16" />}>
              <RevisionDocument content={page.data.content ?? null} text={page.data.text} />
            </Suspense>
          </PageReferencesProvider>
        </div>
      </div>
      {tall ? (
        <Button
          size="sm"
          variant="ghost"
          aria-expanded={open}
          className="mt-2 -ml-2"
          onClick={() => setOpen(!open)}
        >
          {open ? t('feed.less') : t('feed.more')}
        </Button>
      ) : null}
    </>
  )
}

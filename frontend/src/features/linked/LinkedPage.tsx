import { Table2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useParams } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { EmptyState } from '@/components/ui/EmptyState'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { PublicDocument } from '@/features/sharing/public/Document'
import type { DocNode } from '@/features/sharing/public/Document'
import '@/features/sharing/public/public.css'
import { formatDateTime, formatRelative } from '@/lib/format'
import { isAway, troubleOf, useLinkedPage } from './api'
import type { LinkedServer } from './api'
import { useServer } from './context'
import { LinkedTrouble, OpenThere } from './LinkedTrouble'
import { Nodes } from './Nodes'
import { linkedPaths, useAddressThere } from './paths'

const READ_HERE = ['doc', 'row']

/** A page of a linked server, to read: it is written on its own server. */
export function LinkedPage() {
  const { t, i18n } = useTranslation('linked')
  const server = useServer()
  const { pageId = '' } = useParams()
  const page = useLinkedPage(server.id, pageId)
  const href = useAddressThere(server, page.data, pageId)
  const title = page.data ? page.data.title || t('untitled') : ''
  usePageTitle({ label: server.name, href: linkedPaths.home(server.id) }, title)
  if (page.isError && (!page.data || !isAway(page.error)))
    return <LinkedTrouble server={server} error={page.error} onRetry={() => void page.refetch()} />
  if (!page.data) return <ListLoading rows={8} />
  if (page.data.kind === 'database')
    return <Navigate to={linkedPaths.database(server.id, page.data.id)} replace />
  const { content, children, mentions, breadcrumbs } = page.data
  // When what is on screen was read: said whenever it is not what that server has now.
  const time = formatDateTime(new Date(page.dataUpdatedAt), i18n.language)
  const readable = READ_HERE.includes(page.data.kind)
  return (
    <article className="mx-auto max-w-200">
      {breadcrumbs.length ? (
        <nav
          aria-label={t('above')}
          className="mb-2 flex flex-wrap gap-x-1.5 text-sm text-fg-muted"
        >
          {breadcrumbs.map((crumb) => (
            <span key={crumb.id} className="flex min-w-0 gap-1.5">
              <Link
                to={linkedPaths.page(server.id, crumb.id)}
                className="truncate hover:text-fg hover:underline"
              >
                {crumb.title || t('untitled')}
              </Link>
              <span aria-hidden>/</span>
            </span>
          ))}
        </nav>
      ) : null}
      <h1 className="font-display text-3xl leading-tight font-bold tracking-display text-balance wrap-anywhere">
        {page.data.icon ? <span className="mr-2">{page.data.icon}</span> : null}
        {title}
      </h1>
      {page.isError ? (
        <div role="alert" className="mt-4">
          <Callout
            tone="warning"
            label={t(`trouble.${troubleOf(page.error)}.title`, { name: server.name })}
          >
            {t('stale.was', { time })}
          </Callout>
          <Button
            size="sm"
            className="mt-2"
            loading={page.isFetching}
            onClick={() => void page.refetch()}
          >
            {t('retry')}
          </Button>
        </div>
      ) : null}
      <div className="mt-3 mb-7 flex flex-wrap items-center gap-x-4 gap-y-2 text-sm text-fg-muted">
        <span className="min-w-0 flex-1 basis-64">
          {page.isError
            ? null
            : page.isFetching
              ? t('stale.checking', { time, name: server.name })
              : t('readOnly', {
                  name: server.name,
                  when: formatRelative(page.data.updated_at, i18n.language),
                })}
        </span>
        <OpenThere server={server} href={href} />
      </div>
      {readable ? (
        <PublicDocument
          doc={content as DocNode | null}
          pageHref={(id) => linkedPaths.page(server.id, id)}
          pageTitle={(id) =>
            mentions[id] ?? children.find((child) => child.id === id)?.title ?? null
          }
          subpages={children.map((child) => child.id)}
          embed={(id, kind) => <Elsewhere server={server} href={href} id={id} kind={kind} />}
        />
      ) : (
        <EmptyState
          title={t('elsewhere.title')}
          description={t('elsewhere.body', { name: server.name })}
        />
      )}
      {readable && children.length ? (
        <section className="mt-10 border-t border-border pt-4">
          <h2 className="mb-1 text-sm font-semibold text-fg-muted">{t('subpages')}</h2>
          <Nodes server={server} nodes={children} />
        </section>
      ) : null}
    </article>
  )
}

/** In the place of a block only its own server draws. */
function Elsewhere({
  server,
  href,
  id,
  kind,
}: {
  server: LinkedServer
  href: string
  id: string
  kind: string
}) {
  const { t } = useTranslation('linked')
  const className =
    'syna-card flex min-h-11 items-center gap-2 rounded-md border border-border px-3 py-2 text-md text-fg-muted no-underline hover:bg-subtle hover:text-fg'
  if (kind === 'database' && id)
    return (
      <Link to={linkedPaths.database(server.id, id)} className={className}>
        <Table2 aria-hidden />
        {t('blocks.database')}
      </Link>
    )
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className}>
      {t('blocks.elsewhere', { host: server.host })}
    </a>
  )
}

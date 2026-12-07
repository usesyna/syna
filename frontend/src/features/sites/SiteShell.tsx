import { ChevronRight, Globe, Menu, Moon, Search, Sun, X } from 'lucide-react'
import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { HtmlFrame, htmlDocumentUrl } from '@/features/htmlPages/HtmlFrame'
import { PageIcon } from '@/features/pages/PageIcon'
import { PublicDocument, listsSubpages, publicPageIsWide } from '@/features/sharing/public/Document'
import type { DocNode } from '@/features/sharing/public/Document'
import { PublicOutdated } from '@/features/sharing/public/Outdated'
import { isApiError } from '@/api/client'
import { cn } from '@/lib/cn'
import {
  recordVisit,
  sitePath,
  usePublicSite,
  usePublicSiteItem,
  usePublicSiteRefresh,
  useSiteSearch,
} from './api'
import type { SiteItem, SiteNode, SiteRead } from './api'
import { RowDialog, useRowParam } from './RowDialog'
import { PrivateContent, SiteDatabase, SiteRowProperties } from './SiteDatabase'
import '@/features/sharing/public/public.css'
import './site.css'

const Whiteboard = lazy(() =>
  import('./SiteWhiteboard').then((mod) => ({ default: mod.SiteWhiteboard })),
)

export function SiteShell() {
  const { slug = '', item } = useParams()
  return <Reader key={slug} slug={slug} selected={item} />
}

function Reader({ slug, selected }: { slug: string; selected: string | undefined }) {
  const { t } = useTranslation('sites')
  const query = usePublicSite(slug, selected)
  usePublicSiteRefresh(slug)
  const available = !!query.data && !query.isError
  const title = available ? query.data?.title : undefined
  const visited = useRef(false)
  const [chosenTheme, setTheme] = useState<'light' | 'dark' | null>(null)
  useEffect(() => {
    if (available && !visited.current) {
      visited.current = true
      recordVisit(slug)
    }
  }, [available, slug])
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [selected])
  useEffect(() => {
    if (!title) return
    const previous = document.title
    document.title = title
    return () => {
      document.title = previous
    }
  }, [title])
  if (query.isError) {
    return (
      <main className="mx-auto max-w-3xl px-5 py-12">
        {isApiError(query.error, 404) ? (
          <h1 className="font-display text-2xl">{t('unavailable')}</h1>
        ) : (
          <LoadError error={query.error} onRetry={query.refetch} />
        )}
      </main>
    )
  }
  if (!query.data) return <ListLoading className="p-5" />
  return (
    <SiteContent
      data={query.data}
      slug={slug}
      selected={selected}
      pending={query.isPlaceholderData}
      theme={chosenTheme ?? query.data.theme}
      setTheme={setTheme}
    />
  )
}

function SiteContent({
  data,
  slug,
  selected,
  pending,
  theme,
  setTheme,
}: {
  data: SiteRead
  slug: string
  selected?: string
  pending: boolean
  theme: 'light' | 'dark'
  setTheme: (value: 'light' | 'dark') => void
}) {
  const { t } = useTranslation('sites')
  const current = selected ?? data.root_id
  const nodes = new Map(data.nodes.map((node) => [node.id, node]))
  const children = new Map<string | null, SiteNode[]>()
  for (const node of data.nodes) {
    if (node.kind === 'row') continue
    const siblings = children.get(node.parent_id) ?? []
    siblings.push(node)
    children.set(node.parent_id, siblings)
  }
  const byId = (id: string) => nodes.get(id)
  const href = (id: string) =>
    byId(id) ? sitePath(slug, id === data.root_id ? undefined : id) : null
  const label = (id: string) => (nodes.has(id) ? byId(id)?.title || t('untitled') : null)
  const entry = current ? byId(current) : null
  const wide = publicPageIsWide(data.item?.full_width)
  const maxWidth = wide ? undefined : entry?.kind === 'database' ? 'max-w-6xl' : 'max-w-(--measure)'
  const crumbs = []
  for (let node = entry; node; node = node.parent_id ? byId(node.parent_id) : undefined) {
    if (node.id !== data.root_id) crumbs.unshift(node)
  }
  const roots = data.root_id ? children.get(data.root_id) : children.get(null)
  const isDatabase = (id: string) => byId(id)?.kind === 'database'
  const isRow = (id: string, databaseId: string) =>
    byId(id)?.kind === 'row' && byId(id)?.parent_id === databaseId
  const { row, close } = useRowParam()

  return (
    <div data-theme={theme} className="syna-site min-h-dvh bg-surface text-fg">
      <header className="sticky top-0 z-10 bg-surface">
        <div className="syna-site-header flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-border px-4 py-2 sm:px-6 md:flex-nowrap">
          <Link
            to={sitePath(slug)}
            className="flex min-w-0 flex-1 items-center gap-2 font-display text-lg font-semibold"
          >
            {data.icon ? (
              <span aria-hidden>{data.icon}</span>
            ) : (
              <Globe aria-hidden className="size-5 shrink-0 text-accent-text" />
            )}
            <span className="truncate">{data.title}</span>
          </Link>
          <SearchSite key={current ?? 'home'} slug={slug} />
          <IconButton
            variant="ghost"
            tooltip={false}
            label={theme === 'light' ? t('dark') : t('light')}
            icon={theme === 'light' ? <Moon aria-hidden /> : <Sun aria-hidden />}
            onClick={() => setTheme(theme === 'light' ? 'dark' : 'light')}
            className="shrink-0"
          />
        </div>
      </header>
      <div className="grid grid-cols-[minmax(0,1fr)] md:grid-cols-[--spacing(64)_minmax(0,1fr)]">
        <details key={current ?? 'home'} className="group min-w-0 border-b border-border md:hidden">
          <summary className="flex min-h-11 cursor-pointer list-none items-center gap-2 px-4 text-sm font-medium [&::-webkit-details-marker]:hidden">
            <Menu aria-hidden className="size-4" />
            {t('menu')}
            <ChevronRight aria-hidden className="ml-auto size-4 group-open:rotate-90" />
          </summary>
          <nav aria-label={t('menu')} className="overflow-x-clip px-3 pb-3">
            <Navigation nodes={roots ?? []} children={children} current={current} href={href} />
          </nav>
        </details>
        <aside className="syna-site-sidebar hidden min-w-0 border-e border-border bg-surface md:sticky md:block md:self-start">
          <nav aria-label={t('menu')} className="overflow-x-clip px-3 py-5">
            <Navigation nodes={roots ?? []} children={children} current={current} href={href} />
          </nav>
        </aside>
        <main className="@container min-w-0 px-4 pt-6 wrap-anywhere sm:px-8 md:px-10 lg:px-14">
          {pending ? (
            <ListLoading className={cn('mx-auto w-full', maxWidth)} />
          ) : (
            <article className={cn('mx-auto w-full min-w-0', maxWidth)}>
              {crumbs.length > 0 && (
                <nav aria-label={t('breadcrumb')} className="mb-5 text-sm text-fg-muted">
                  <ol className="flex flex-wrap items-center gap-1.5">
                    <li>
                      <Link to={sitePath(slug)} className="hover:underline">
                        {t('home')}
                      </Link>
                    </li>
                    {crumbs.map((node) => (
                      <li key={node.id} className="flex min-w-0 items-center gap-1.5">
                        <ChevronRight aria-hidden className="size-3.5 shrink-0" />
                        {node.id === current ? (
                          <span aria-current="page">{label(node.id)}</span>
                        ) : (
                          <Link to={href(node.id)!} className="hover:underline">
                            {label(node.id)}
                          </Link>
                        )}
                      </li>
                    ))}
                  </ol>
                </nav>
              )}
              <h1 className="mb-6 font-display text-3xl leading-tight font-bold tracking-display text-balance sm:text-4xl">
                {entry?.kind === 'whiteboard' && entry.icon ? (
                  <span aria-hidden className="mr-2">
                    {entry.icon}
                  </span>
                ) : null}
                {entry ? entry.title || t('untitled') : data.title}
              </h1>
              <PublicOutdated
                needsRedo={data.item?.needs_redo}
                possiblyStale={data.item?.possibly_stale}
                className="mb-6"
              />
              {data.item && (
                <Item
                  item={data.item}
                  slug={slug}
                  theme={theme}
                  href={href}
                  label={label}
                  isDatabase={isDatabase}
                  isRow={isRow}
                  children={children.get(data.item.id) ?? []}
                />
              )}
              {!(data.item?.content && listsSubpages(data.item.content as unknown as DocNode)) && (
                <SubpageLinks
                  nodes={children.get(current ?? null) ?? []}
                  href={href}
                  label={label}
                />
              )}
              {row && byId(row)?.kind === 'row' && (
                <SiteRowDialog
                  key={row}
                  slug={slug}
                  id={row}
                  theme={theme}
                  href={href}
                  label={label}
                  isDatabase={isDatabase}
                  isRow={isRow}
                  nodes={children.get(row) ?? []}
                  onClose={close}
                />
              )}
              <footer className="mt-12 border-t border-border py-4 text-xs text-fg-muted">
                {t('publishedWith')}
              </footer>
            </article>
          )}
        </main>
      </div>
    </div>
  )
}

/** The pages inside a page, listed under its text. */
function SubpageLinks({
  nodes,
  href,
  label,
}: {
  nodes: SiteNode[]
  href: (id: string) => string | null
  label: (id: string) => string | null
}) {
  return (
    <ul className="mt-5 divide-y divide-border">
      {nodes.map((node) => (
        <li key={node.id}>
          <Link
            to={href(node.id)!}
            className="group flex min-h-11 items-center gap-2 py-2 text-sm font-medium hover:text-accent-text"
          >
            <PageIcon kind={node.kind} icon={node.icon} className="size-4 text-fg-muted" />
            <span>{label(node.id)}</span>
            <ChevronRight aria-hidden className="ml-auto size-4 text-fg-muted" />
          </Link>
        </li>
      ))}
    </ul>
  )
}

function Navigation({
  nodes,
  children,
  current,
  href,
}: {
  nodes: SiteNode[]
  children: Map<string | null, SiteNode[]>
  current: string | null | undefined
  href: (id: string) => string | null
}) {
  const { t } = useTranslation('sites')
  return (
    <ul className="grid gap-0.5">
      {nodes.map((node) => {
        const branch = children.get(node.id)
        const active = node.id === current
        return (
          <li key={node.id}>
            <Link
              to={href(node.id)!}
              aria-current={active ? 'page' : undefined}
              className={cn(
                'flex min-h-9 items-center gap-2 rounded-sm px-2 py-1.5 text-sm hover:bg-muted',
                active ? 'bg-accent-soft font-semibold text-accent-text' : 'text-fg-muted',
              )}
            >
              <PageIcon kind={node.kind} icon={node.icon} className="size-4" />
              <span className="min-w-0 wrap-break-word">{node.title || t('untitled')}</span>
            </Link>
            {branch && (
              <div className="ml-3 border-l border-border pl-2">
                <Navigation nodes={branch} children={children} current={current} href={href} />
              </div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function Item({
  item,
  slug,
  theme,
  href,
  label,
  isDatabase,
  isRow,
  children,
  embedded = false,
  viewId,
  height,
}: {
  item: SiteItem
  slug: string
  theme: 'light' | 'dark'
  href: (id: string) => string | null
  label: (id: string) => string | null
  isDatabase?: (id: string) => boolean
  /** Whether a page is a row of the database with this id, opened over the page. */
  isRow?: (id: string, databaseId: string) => boolean
  children: SiteNode[]
  embedded?: boolean
  viewId?: string
  height?: number
}) {
  const { t } = useTranslation('sites')
  if (item.html_revision != null) {
    return (
      <HtmlFrame
        src={htmlDocumentUrl(item.id, item.html_revision, slug)}
        title={label(item.id) || t('untitled')}
        height={height}
        autoHeight={embedded && !height}
        className={embedded ? 'rounded-sm' : 'h-[70dvh] rounded-md border border-border'}
      />
    )
  }
  if (item.views)
    return (
      <SiteDatabase
        key={item.id}
        views={item.views}
        itemHref={(id) => sitePath(slug, id)}
        initialView={viewId}
        rows={isRow && { isRow: (id) => isRow(id, item.id) }}
      />
    )
  if (item.board)
    return (
      <Suspense fallback={<ListLoading />}>
        <Whiteboard key={item.id} scene={item.board} theme={theme} href={href} label={label} />
      </Suspense>
    )
  if (embedded) return <PrivateContent />
  return (
    <>
      {item.row && <SiteRowProperties detail={item.row} itemHref={(id) => sitePath(slug, id)} />}
      <PublicDocument
        doc={item.content as unknown as DocNode | null}
        pageHref={href}
        pageTitle={label}
        subpages={children.map((child) => child.id)}
        embed={(id, view, height) =>
          href(id) ? (
            <div
              className={cn(
                'my-3 min-w-0 rounded-md border border-border p-3',
                isDatabase?.(id) && 'syna-site-database-embed',
              )}
            >
              <Link
                to={href(id)!}
                className="mb-2 inline-block font-semibold text-accent-text underline-offset-2 hover:underline"
              >
                {label(id)}
              </Link>
              <EmbeddedItem
                slug={slug}
                id={id}
                viewId={view}
                height={height}
                theme={theme}
                href={href}
                label={label}
                isRow={isRow}
              />
            </div>
          ) : (
            <PrivateContent />
          )
        }
      />
    </>
  )
}

function SiteRowDialog({
  slug,
  id,
  theme,
  href,
  label,
  isDatabase,
  isRow,
  nodes,
  onClose,
}: {
  slug: string
  id: string
  theme: 'light' | 'dark'
  href: (id: string) => string | null
  label: (id: string) => string | null
  isDatabase: (id: string) => boolean
  isRow: (id: string, databaseId: string) => boolean
  nodes: SiteNode[]
  onClose: () => void
}) {
  const query = usePublicSiteItem(slug, id)
  // Only a row of the site opens here: any other page is left to its own address.
  if (query.data && !query.data.row) return null
  return (
    <RowDialog title={label(id) ?? ''} query={query} onClose={onClose}>
      {(item) => (
        <>
          <PublicOutdated
            needsRedo={item.needs_redo}
            possiblyStale={item.possibly_stale}
            className="mb-4"
          />
          <Item
            item={item}
            slug={slug}
            theme={theme}
            href={href}
            label={label}
            isDatabase={isDatabase}
            isRow={isRow}
            children={nodes}
          />
          {!(item.content && listsSubpages(item.content as unknown as DocNode)) && (
            <SubpageLinks nodes={nodes} href={href} label={label} />
          )}
        </>
      )}
    </RowDialog>
  )
}

function EmbeddedItem({
  slug,
  id,
  viewId,
  height,
  theme,
  href,
  label,
  isRow,
}: {
  slug: string
  id: string
  viewId: string
  height?: number
  theme: 'light' | 'dark'
  href: (id: string) => string | null
  label: (id: string) => string | null
  isRow?: (id: string, databaseId: string) => boolean
}) {
  const query = usePublicSiteItem(slug, id)
  if (query.isError) return <PrivateContent />
  if (!query.data) return <ListLoading />
  return (
    <Item
      item={query.data}
      slug={slug}
      theme={theme}
      href={href}
      label={label}
      isRow={isRow}
      children={[]}
      viewId={viewId}
      height={height}
      embedded
    />
  )
}

function SearchSite({ slug }: { slug: string }) {
  const { t } = useTranslation('sites')
  const [input, setInput] = useState('')
  const [search, setSearch] = useState('')
  const result = useSiteSearch(slug, search)
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setSearch(input.trim())
  }
  return (
    <div className="relative order-last w-full max-w-88 sm:order-none sm:w-72">
      <form onSubmit={submit} role="search" className="flex gap-1.5">
        <Input
          aria-label={t('search')}
          placeholder={t('search')}
          value={input}
          maxLength={200}
          type="search"
          className="min-w-0 flex-1"
          onChange={(event) => {
            setInput(event.currentTarget.value)
            if (!event.currentTarget.value) setSearch('')
          }}
          onKeyDown={(event) => {
            if (event.key === 'Escape') setSearch('')
          }}
        />
        <Button size="sm" type="submit" variant="secondary" aria-label={t('search')}>
          <Search aria-hidden />
        </Button>
      </form>
      {search && (
        <div className="absolute inset-x-0 top-full z-20 mt-2 max-h-80 overflow-y-auto rounded-md border border-border bg-surface p-2 shadow-md">
          <div className="flex justify-end">
            <IconButton
              tooltip={false}
              label={t('closeSearch')}
              variant="ghost"
              icon={<X aria-hidden />}
              onClick={() => setSearch('')}
            />
          </div>
          {result.isPending ? (
            <ListLoading />
          ) : result.isError ? (
            <LoadError error={result.error} onRetry={result.refetch} />
          ) : result.data.length ? (
            <ul className="divide-y divide-border">
              {result.data.map((entry) => (
                <li key={entry.id}>
                  <Link
                    to={sitePath(slug, entry.id)}
                    onClick={() => setSearch('')}
                    className="block rounded-sm px-2 py-2 hover:bg-subtle"
                  >
                    <span className="block text-sm font-medium">
                      {entry.title || t('untitled')}
                    </span>
                    <span className="line-clamp-2 text-xs text-fg-muted">{entry.excerpt}</span>
                  </Link>
                </li>
              ))}
            </ul>
          ) : (
            <p role="status" className="p-2 text-sm text-fg-muted">
              {t('noResults')}
            </p>
          )}
        </div>
      )}
    </div>
  )
}

import { useQuery } from '@tanstack/react-query'
import { ChevronRight, FileText, History, Link2Off } from 'lucide-react'
import createClient from 'openapi-fetch'
import { useEffect, useId } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { paths } from '@/api/schema'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { coverBackground } from '@/features/pages/coverTokens'
import { RowDialog, useRowParam } from '@/features/sites/RowDialog'
import { SiteDatabase, SiteRowProperties, SiteViewRows } from '@/features/sites/SiteDatabase'
import { cn } from '@/lib/cn'
import { applyFontPair } from '@/lib/fontPair'
import { applyPalette } from '@/lib/palette'
import { listsSubpages, PublicDocument, publicPageIsWide } from './Document'
import type { DocNode } from './Document'
import { PublicChartBlock } from './PublicChartBlock'
import { PublicFooter, PublicFrame } from './PublicFrame'
import './public.css'

type PublicPageData = Schemas['PublicPage']
type PublicNode = Schemas['PublicPageNode']
type ViewDefinition = Schemas['SiteViewDefinition']

/*
 * The public reader talks to the public endpoints only, without cookies: it
 * neither needs a session nor tells anyone whether the visitor has one.
 */
const publicApi = createClient<paths>({ baseUrl: window.location.origin, credentials: 'omit' })

function fetchShared(token: string, pageId: string | undefined): Promise<PublicPageData> {
  if (pageId) {
    return unwrap(
      publicApi.GET('/api/v1/public/shares/{token}/pages/{page_id}', {
        params: { path: { token, page_id: pageId } },
      }),
    )
  }
  return unwrap(publicApi.GET('/api/v1/public/shares/{token}', { params: { path: { token } } }))
}

function fetchView(token: string, pageId: string, viewId: string): Promise<Schemas['SiteView']> {
  return unwrap(
    publicApi.GET('/api/v1/public/shares/{token}/pages/{page_id}/views/{view_id}', {
      params: { path: { token, page_id: pageId, view_id: viewId } },
    }),
  )
}

const retryPublic = (count: number, error: unknown) =>
  count < 2 && !(isApiError(error) && error.status < 500)

export const sharePaths = {
  page: (token: string, pageId?: string) =>
    pageId
      ? `/share/${encodeURIComponent(token)}/${pageId}`
      : `/share/${encodeURIComponent(token)}`,
}

/** /share/:token and /share/:token/:pageId: a page published with a link, for anyone. */
export function PublicPage() {
  const { t } = useTranslation('sharing')
  const { token = '', pageId } = useParams()
  const shared = useQuery({
    queryKey: ['public-share', token, pageId ?? null],
    queryFn: () => fetchShared(token, pageId),
    retry: retryPublic,
    staleTime: 60_000,
  })

  // The look of the instance comes with the page: a visitor asks nothing else of the instance.
  const palette = shared.data?.appearance.palette
  const fontPair = shared.data?.appearance.font_pair
  useEffect(() => {
    if (palette) applyPalette(palette)
  }, [palette])
  useEffect(() => {
    if (fontPair) applyFontPair(fontPair)
  }, [fontPair])

  // A new page of the link starts at the top.
  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pageId])

  return (
    <div className="flex min-h-dvh flex-col bg-surface text-fg">
      <meta name="robots" content="noindex, nofollow" />
      <meta name="referrer" content="no-referrer" />
      {shared.isPending ? (
        <PublicFrame>
          <DocumentTitle value={t('public.loadingTitle')} />
          <div aria-busy className="grid gap-4 pt-2">
            <span className="sr-only">{t('public.loading')}</span>
            <Skeleton className="h-10 w-2/3" />
            <Skeleton className="mt-6 w-full" />
            <Skeleton className="w-11/12" />
            <Skeleton className="w-4/5" />
          </div>
        </PublicFrame>
      ) : shared.isError ? (
        <Unavailable throttled={isApiError(shared.error, 429)} />
      ) : (
        <SharedView token={token} data={shared.data} />
      )}
      <PublicFooter wide={shared.data && publicPageIsWide(shared.data.full_width)} />
    </div>
  )
}

/** The addresses of the pages a read serves, for the links of a page. */
function pageLinks(token: string, data: PublicPageData) {
  const known = new Map(data.pages.map((page) => [page.id, page]))
  const rootId = data.pages[0]?.id
  return {
    known,
    rootId,
    href: (id: string) =>
      known.has(id) ? sharePaths.page(token, id === rootId ? undefined : id) : null,
    // Database cells only ever point at pages of the link.
    itemHref: (id: string) => sharePaths.page(token, id === rootId ? undefined : id),
  }
}

function SharedView({ token, data }: { token: string; data: PublicPageData }) {
  const { t } = useTranslation('sharing')
  const { row } = useRowParam()
  const { known, rootId, href, itemHref } = pageLinks(token, data)
  const title = data.title || t('untitled')
  const childrenOf = (id: string) => data.pages.filter((page) => page.parent_id === id)
  const trail: PublicNode[] = []
  for (let current = known.get(data.id); current?.parent_id;) {
    const parent = known.get(current.parent_id)
    if (!parent) break
    trail.unshift(parent)
    current = parent
  }
  const subpages = childrenOf(data.id)
  const tree = data.pages.length > 1

  return (
    <PublicFrame
      wide={publicPageIsWide(data.full_width)}
      nav={
        tree ? (
          <PageTree
            token={token}
            pages={data.pages}
            currentId={
              data.kind === 'row'
                ? (data.pages.find((p) => p.id === data.id)?.parent_id ?? data.id)
                : data.id
            }
            rootId={rootId}
          />
        ) : undefined
      }
    >
      <DocumentTitle value={data.workspace_name ? `${title} · ${data.workspace_name}` : title} />
      <article>
        {data.cover ? <PublicCover cover={data.cover} /> : null}
        {data.workspace_name || trail.length ? (
          <nav
            aria-label={t('public.breadcrumb')}
            className="mb-5 flex flex-wrap items-center gap-1 text-sm text-fg-subtle"
          >
            {data.workspace_name ? <span>{data.workspace_name}</span> : null}
            {trail.map((page, index) => (
              <span key={page.id} className="inline-flex items-center gap-1">
                {data.workspace_name || index > 0 ? (
                  <ChevronRight aria-hidden className={iconSm} />
                ) : null}
                <Link to={href(page.id)!} className="hover:text-fg hover:underline">
                  {page.title || t('untitled')}
                </Link>
              </span>
            ))}
          </nav>
        ) : null}
        <h1 className="font-display text-3xl leading-tight font-bold tracking-display text-balance sm:text-4xl">
          {title}
        </h1>
        {data.description ? (
          <p className="mt-3 whitespace-pre-wrap text-fg-muted">{data.description}</p>
        ) : null}
        {data.needs_redo || data.possibly_stale ? (
          <div
            role="status"
            className="mt-4 flex items-start gap-3 rounded-lg bg-warning-soft p-3 text-sm"
          >
            <History aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0 text-warning-text')} />
            <p className="min-w-0 text-fg-muted">
              <span className="font-medium text-fg">{t('public.outdated')}</span>{' '}
              {[
                data.needs_redo ? t('public.outdatedRedo') : null,
                data.possibly_stale ? t('public.outdatedStale') : null,
              ]
                .filter(Boolean)
                .join(' ')}
            </p>
          </div>
        ) : null}
        <div className="mt-8">
          {data.row ? <SiteRowProperties detail={data.row} itemHref={itemHref} /> : null}
          {data.chart ? (
            <PublicChartBlock
              data={data.chart}
              pageHref={href}
              pageTitle={(id) => known.get(id)?.title ?? null}
            />
          ) : null}
          {data.views ? (
            <div className={cn(data.chart && 'mt-8')}>
              <SiteDatabase
                views={data.views.map((view) => (view.id === data.view?.id && data.view) || view)}
                itemHref={itemHref}
                rows={{
                  isRow: (id) =>
                    known.get(id)?.kind === 'row' && known.get(id)?.parent_id === data.id,
                }}
                loadView={(view, name) => (
                  <SharedViewRows
                    token={token}
                    pageId={data.id}
                    view={view}
                    name={name}
                    itemHref={itemHref}
                  />
                )}
              />
            </div>
          ) : null}
          {data.content ? (
            <PublicDocument
              doc={data.content as unknown as DocNode}
              pageHref={href}
              pageTitle={(id) => known.get(id)?.title ?? null}
              subpages={subpages.map((page) => page.id)}
            />
          ) : null}
        </div>
        {(data.show_subpages ?? true) &&
        !data.views &&
        subpages.length &&
        !listsSubpages(data.content as unknown as DocNode) ? (
          <SubpageList pages={subpages} href={href} />
        ) : null}
        {row && data.views && known.get(row)?.kind === 'row' ? (
          <SharedRowDialog key={row} token={token} id={row} title={known.get(row)?.title ?? ''} />
        ) : null}
      </article>
    </PublicFrame>
  )
}

/** The pages inside a page, listed under its text. */
function SubpageList({
  pages,
  href,
}: {
  pages: PublicNode[]
  href: (id: string) => string | null
}) {
  const { t } = useTranslation('sharing')
  const id = useId()
  return (
    <section aria-labelledby={id} className="mt-14 border-t border-border pt-5">
      <h2 id={id} className="mb-2 text-xs font-semibold text-fg-subtle">
        {t('public.subpages')}
      </h2>
      <ul className="grid gap-0.5">
        {pages.map((page) => (
          <li key={page.id}>
            <Link
              to={href(page.id)!}
              className="-mx-2 flex items-center gap-2 rounded-sm px-2 py-1.5 text-md font-medium hover:bg-subtle"
            >
              <FileText aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
              {page.title || t('untitled')}
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

/** The row in the address, opened over the table it belongs to. */
function SharedRowDialog({ token, id, title }: { token: string; id: string; title: string }) {
  const { close } = useRowParam()
  const row = useQuery({
    queryKey: ['public-share', token, id],
    queryFn: () => fetchShared(token, id),
    retry: retryPublic,
    staleTime: 60_000,
  })
  // Only a row of the link opens here: any other page is left to its own address.
  if (row.data && row.data.kind !== 'row') return null
  return (
    <RowDialog title={row.data?.title ?? title} query={row} onClose={close}>
      {(data) => {
        const { known, href, itemHref } = pageLinks(token, data)
        const subpages = data.pages.filter((page) => page.parent_id === data.id)
        return (
          <>
            {data.row ? <SiteRowProperties detail={data.row} itemHref={itemHref} /> : null}
            {data.content ? (
              <PublicDocument
                doc={data.content as unknown as DocNode}
                pageHref={href}
                pageTitle={(pageId) => known.get(pageId)?.title ?? null}
                subpages={subpages.map((page) => page.id)}
              />
            ) : null}
            {(data.show_subpages ?? true) &&
            subpages.length &&
            !listsSubpages(data.content as unknown as DocNode) ? (
              <SubpageList pages={subpages} href={href} />
            ) : null}
          </>
        )
      }}
    </RowDialog>
  )
}

/** Another view of a shared database: its rows are read when it is chosen. */
function SharedViewRows({
  token,
  pageId,
  view,
  name,
  itemHref,
}: {
  token: string
  pageId: string
  view: ViewDefinition
  name: string
  itemHref: (id: string) => string
}) {
  const { t } = useTranslation('sharing')
  const rows = useQuery({
    queryKey: ['public-share-view', token, pageId, view.id],
    queryFn: () => fetchView(token, pageId, view.id!),
    enabled: Boolean(view.id),
    retry: retryPublic,
    staleTime: 60_000,
  })
  // A refused read never leaves the rows of an earlier one on screen.
  if (rows.isError || !view.id)
    return <p className="text-sm text-fg-muted">{t('public.viewUnavailable')}</p>
  if (rows.data) return <SiteViewRows view={rows.data} itemHref={itemHref} name={name} />
  return (
    <div aria-busy className="grid gap-2">
      <span className="sr-only">{t('public.loading')}</span>
      <Skeleton className="h-8 w-full" />
      <Skeleton className="h-8 w-full" />
    </div>
  )
}

/** The cover above the page: a built-in colour, or the image the link serves. */
function PublicCover({ cover }: { cover: NonNullable<PublicPageData['cover']> }) {
  return (
    <div
      aria-hidden
      className="mb-6 h-36 overflow-hidden rounded-lg border border-border bg-muted sm:h-52"
      style={cover.token ? { background: coverBackground(cover.token) } : undefined}
    >
      {cover.url ? (
        <img
          src={cover.url}
          alt=""
          draggable={false}
          className="size-full object-cover"
          style={{ objectPosition: `50% ${cover.offset}%` }}
        />
      ) : null}
    </div>
  )
}

function PageTree({
  token,
  pages,
  currentId,
  rootId,
}: {
  token: string
  pages: PublicNode[]
  currentId: string
  rootId: string | undefined
}) {
  const { t } = useTranslation('sharing')
  // Rows are opened from their database's table: listing them would bury the pages.
  const listed = pages.filter((page) => page.kind !== 'row')
  const branch = (parentId: string | null, depth: number): ReactNode => {
    const level = listed.filter((page) =>
      parentId === null ? page.id === rootId : page.parent_id === parentId,
    )
    if (!level.length) return null
    return (
      <ul className={cn('grid gap-px', depth > 0 && 'ml-3 border-l border-border pl-2')}>
        {level.map((page) => (
          <li key={page.id}>
            <Link
              to={sharePaths.page(token, page.id === rootId ? undefined : page.id)}
              aria-current={page.id === currentId ? 'page' : undefined}
              className={cn(
                'block rounded-sm px-2 py-1 text-sm wrap-anywhere text-fg-muted hover:bg-subtle hover:text-fg',
                'aria-[current=page]:bg-muted aria-[current=page]:font-semibold aria-[current=page]:text-fg',
              )}
            >
              {page.title || t('untitled')}
            </Link>
            {branch(page.id, depth + 1)}
          </li>
        ))}
      </ul>
    )
  }
  return (
    <nav aria-label={t('public.pages')} className="mb-8 lg:mb-0">
      <details className="group rounded-md border border-border lg:hidden">
        <summary className="cursor-pointer px-3 py-2 text-sm font-medium">
          {t('public.pagesCount', { count: listed.length })}
        </summary>
        <div className="border-t border-border p-2">{branch(null, 0)}</div>
      </details>
      <div className="hidden lg:block">
        <p className="mb-2 px-2 text-xs font-semibold text-fg-subtle">{t('public.pages')}</p>
        {branch(null, 0)}
      </div>
    </nav>
  )
}

/** The same page whatever the reason: expired, revoked, mistyped or never there. */
function Unavailable({ throttled }: { throttled: boolean }) {
  const { t } = useTranslation('sharing')
  return (
    <PublicFrame>
      <DocumentTitle value={t('public.goneTitle')} />
      <div className="grid max-w-110 gap-3 pt-6">
        <Link2Off aria-hidden className="size-6 text-fg-subtle" />
        <h1 className="font-display text-2xl leading-snug font-semibold tracking-heading">
          {throttled ? t('public.throttledTitle') : t('public.goneTitle')}
        </h1>
        <p className="text-fg-muted">
          {throttled ? t('public.throttledBody') : t('public.goneBody')}
        </p>
      </div>
    </PublicFrame>
  )
}

/** Names the browser tab after the page read. */
function DocumentTitle({ value }: { value: string }) {
  useEffect(() => {
    document.title = value
  }, [value])
  return null
}

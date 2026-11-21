import { useQuery } from '@tanstack/react-query'
import { ChevronRight, FileText, Link2Off } from 'lucide-react'
import createClient from 'openapi-fetch'
import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useParams } from 'react-router'
import { isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { paths } from '@/api/schema'
import { iconSm } from '@/components/ui/icon'
import { Mark } from '@/components/ui/Mark'
import { Skeleton } from '@/components/ui/Skeleton'
import { coverBackground } from '@/features/pages/coverTokens'
import { cn } from '@/lib/cn'
import { applyFontPair } from '@/lib/fontPair'
import { applyPalette } from '@/lib/palette'
import { listsSubpages, PublicDocument } from './Document'
import type { DocNode } from './Document'
import { PublicChartBlock } from './PublicChartBlock'
import './public.css'

type PublicPageData = Schemas['PublicPage']
type PublicNode = Schemas['PublicPageNode']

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
    retry: (count, error) => count < 2 && !(isApiError(error) && error.status < 500),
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
        <Frame>
          <DocumentTitle value={t('public.loadingTitle')} />
          <div aria-busy className="grid gap-4 pt-2">
            <span className="sr-only">{t('public.loading')}</span>
            <Skeleton className="h-10 w-2/3" />
            <Skeleton className="mt-6 w-full" />
            <Skeleton className="w-11/12" />
            <Skeleton className="w-4/5" />
          </div>
        </Frame>
      ) : shared.isError ? (
        <Unavailable throttled={isApiError(shared.error, 429)} />
      ) : (
        <SharedView token={token} data={shared.data} />
      )}
      <footer className="mt-auto pt-16 pb-8">
        <p
          className={cn(
            'mx-auto flex w-full items-center gap-1.5 px-5 text-xs text-fg-subtle sm:px-10',
            shared.data?.full_width
              ? 'max-w-full xl:px-24'
              : 'max-w-[calc(var(--measure)+var(--space-12)*2)]',
          )}
        >
          <Mark size={14} />
          {t('public.publishedWith')}
        </p>
      </footer>
    </div>
  )
}

function Frame({
  nav,
  wide = false,
  children,
}: {
  nav?: ReactNode
  /** The page was set to full width by its editors. */
  wide?: boolean
  children: ReactNode
}) {
  return (
    <div
      className={cn(
        'mx-auto grid w-full gap-x-14 px-5 pt-10 sm:px-10 sm:pt-16',
        wide && 'max-w-full xl:px-24',
        nav
          ? [
              !wide && 'max-w-[calc(var(--measure)+16rem+var(--space-12)*2)]',
              wide
                ? 'lg:grid-cols-[13rem_minmax(0,1fr)]'
                : 'lg:grid-cols-[13rem_minmax(0,var(--measure))]',
            ]
          : !wide && 'max-w-[calc(var(--measure)+var(--space-12)*2)]',
      )}
    >
      {nav}
      <main className="min-w-0">{children}</main>
    </div>
  )
}

function SharedView({ token, data }: { token: string; data: PublicPageData }) {
  const { t } = useTranslation('sharing')
  const known = new Map(data.pages.map((page) => [page.id, page]))
  const title = data.title || t('untitled')
  const childrenOf = (id: string) => data.pages.filter((page) => page.parent_id === id)
  const trail: PublicNode[] = []
  for (let current = known.get(data.id); current?.parent_id;) {
    const parent = known.get(current.parent_id)
    if (!parent) break
    trail.unshift(parent)
    current = parent
  }
  const rootId = data.pages[0]?.id
  const href = (id: string) =>
    known.has(id) ? sharePaths.page(token, id === rootId ? undefined : id) : null
  const subpages = childrenOf(data.id)
  const tree = data.pages.length > 1

  return (
    <Frame
      wide={data.full_width}
      nav={
        tree ? (
          <PageTree token={token} pages={data.pages} currentId={data.id} rootId={rootId} />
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
        <div className="mt-8">
          {data.chart ? (
            <PublicChartBlock
              data={data.chart}
              pageHref={href}
              pageTitle={(id) => known.get(id)?.title ?? null}
            />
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
        {data.show_subpages &&
        subpages.length &&
        !listsSubpages(data.content as unknown as DocNode) ? (
          <section aria-labelledby="public-subpages" className="mt-14 border-t border-border pt-5">
            <h2 id="public-subpages" className="mb-2 text-xs font-semibold text-fg-subtle">
              {t('public.subpages')}
            </h2>
            <ul className="grid gap-0.5">
              {subpages.map((page) => (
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
        ) : null}
      </article>
    </Frame>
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
  const branch = (parentId: string | null, depth: number): ReactNode => {
    const level = pages.filter((page) =>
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
                'block truncate rounded-sm px-2 py-1 text-sm text-fg-muted hover:bg-subtle hover:text-fg',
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
          {t('public.pagesCount', { count: pages.length })}
        </summary>
        <div className="border-t border-border p-2">{branch(null, 0)}</div>
      </details>
      <div className="sticky top-16 hidden max-h-[calc(100dvh-8rem)] overflow-y-auto lg:block">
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
    <Frame>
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
    </Frame>
  )
}

/** Names the browser tab after the page read. */
function DocumentTitle({ value }: { value: string }) {
  useEffect(() => {
    document.title = value
  }, [value])
  return null
}

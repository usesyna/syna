import { createReactBlockSpec } from '@blocknote/react'
import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, CodeXml } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { iconSm } from '@/components/ui/icon'
import { HTML_HEIGHT, HtmlFrame, htmlDocumentUrl } from '@/features/htmlPages/HtmlFrame'
import { pageQueryOptions } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import i18n from '@/i18n'
import { clampHeight } from './embedState'
import { LoadFailed, failureOf, useHost, useNear } from './parts'

export const htmlPageBlockSpec = createReactBlockSpec(
  {
    type: 'htmlPage',
    propSchema: { htmlPageId: { default: '' }, height: { default: 0 } },
    content: 'none',
  },
  {
    meta: { selectable: false },
    render: ({ block, editor }) => (
      <HtmlPageEmbed
        id={block.props.htmlPageId}
        height={block.props.height}
        editable={editor.isEditable}
        onResize={(height) => editor.updateBlock(block, { props: { height } })}
      />
    ),
    toExternalHTML: ({ block }) => (
      <p>
        <a href={`/pages/${encodeURIComponent(block.props.htmlPageId)}`}>
          {i18n.t('html.label', { ns: 'embeds' })}
        </a>
      </p>
    ),
  },
)

export function HtmlPageEmbed({
  id,
  height,
  editable,
  onResize,
}: {
  id: string
  height: number
  editable: boolean
  onResize: (height: number) => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tPages } = useTranslation('pages')
  const host = useHost()
  const [ref, near] = useNear<HTMLDivElement>()
  const page = useQuery({
    ...pageQueryOptions(id),
    enabled: near && Boolean(id),
    retry: (count, error) => failureOf(error) === 'other' && count < 2,
    refetchInterval: 20_000,
  })
  const [drag, setDrag] = useState<number | null>(null)
  const frameBox = useRef<HTMLDivElement>(null)
  const start = useRef<{ y: number; height: number } | null>(null)
  const limit = (value: number) => clampHeight(value, HTML_HEIGHT.min, HTML_HEIGHT.max)
  const renderedHeight = () => frameBox.current?.clientHeight || height || HTML_HEIGHT.initial

  if (!id || failureOf(page.error) === 'hidden' || page.data?.trashed_at) return null
  if (
    page.data &&
    (page.data.kind !== 'html' || (host.workspace && page.data.workspace_id !== host.workspace.id))
  )
    return null

  if (!near || !page.data) return <div ref={ref} />

  const title = page.data.title || tPages('untitled')
  const slug = host.projectSlug(page.data.project_id)
  const href = host.workspace && slug ? pagePaths.page(host.workspace.slug, slug, id) : null
  return (
    <div ref={ref} data-embed="html" className="syna-embed w-full py-1" contentEditable={false}>
      {page.isError ? (
        <LoadFailed onRetry={() => void page.refetch()} />
      ) : (
        <figure className="m-0 grid gap-1.5">
          <figcaption className="flex min-h-7 items-center gap-2 pl-0.5 text-sm font-medium">
            <CodeXml className="size-4 text-fg-subtle" aria-hidden />
            <span className="min-w-0 flex-1 truncate">{title}</span>
            {href ? (
              <Link
                to={href}
                aria-label={t('html.open', { title })}
                className="rounded-sm p-1 text-fg-subtle hover:bg-muted hover:text-fg"
              >
                <ArrowUpRight className={iconSm} aria-hidden />
              </Link>
            ) : null}
          </figcaption>
          <div ref={frameBox} className="overflow-hidden rounded-md border border-border">
            <HtmlFrame
              src={htmlDocumentUrl(id, page.data.version)}
              title={title}
              height={drag ?? height}
              autoHeight={height === 0 && drag === null}
            />
          </div>
          {editable ? (
            <div
              role="separator"
              aria-orientation="horizontal"
              aria-label={t('html.resize')}
              aria-valuenow={drag ?? (height || HTML_HEIGHT.initial)}
              aria-valuemin={HTML_HEIGHT.min}
              aria-valuemax={HTML_HEIGHT.max}
              tabIndex={0}
              className="flex h-3 cursor-ns-resize touch-none justify-center rounded-sm focus-visible:shadow-focus focus-visible:outline-none"
              onPointerDown={(event) => {
                event.preventDefault()
                event.currentTarget.setPointerCapture(event.pointerId)
                const height = renderedHeight()
                start.current = { y: event.clientY, height }
                setDrag(height)
              }}
              onPointerMove={(event) => {
                if (start.current)
                  setDrag(limit(start.current.height + event.clientY - start.current.y))
              }}
              onPointerUp={(event) => {
                if (start.current && event.clientY !== start.current.y) {
                  onResize(limit(start.current.height + event.clientY - start.current.y))
                }
                start.current = null
                setDrag(null)
              }}
              onPointerCancel={() => {
                start.current = null
                setDrag(null)
              }}
              onKeyDown={(event) => {
                const step = event.key === 'ArrowDown' ? 40 : event.key === 'ArrowUp' ? -40 : 0
                if (!step && event.key !== 'Home') return
                event.preventDefault()
                onResize(step ? limit(renderedHeight() + step) : 0)
              }}
            >
              <span className="mt-1 h-1 w-10 rounded-full bg-border-strong" />
            </div>
          ) : null}
        </figure>
      )}
    </div>
  )
}

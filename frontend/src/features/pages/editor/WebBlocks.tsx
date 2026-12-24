/*
 * Blocks that show a page of the web: `embed` plays it in a frame when its site is a known one
 * (see embedAddress), `bookmark` is a card with the title and description read when it was added.
 */
import { createReactBlockSpec } from '@blocknote/react'
import { ExternalLink, Globe } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Input } from '@/components/ui/Input'
import { embedAddress, siteOf, webAddress } from './embedAddress'
import { takeFresh } from './freshBlocks'
import { useReferences } from './references'

export const embedBlockSpec = createReactBlockSpec(
  {
    type: 'embed',
    propSchema: { url: { default: '' }, height: { default: 400 } },
    content: 'none',
  },
  {
    render: function EmbedRender({ block, editor }) {
      const { url, height } = block.props
      if (!url)
        return (
          <LinkForm
            blockId={block.id}
            kind="embed"
            editable={editor.isEditable}
            onLink={(link, card) =>
              editor.updateBlock(
                block,
                (card
                  ? { type: 'bookmark', props: { url: link, ...card } }
                  : { type: 'embed', props: { url: link } }) as never,
              )
            }
          />
        )
      return <EmbedFrame url={url} height={height} />
    },
    toExternalHTML: ({ block }) => <LinkOut url={block.props.url} />,
  },
)

export const bookmarkBlockSpec = createReactBlockSpec(
  {
    type: 'bookmark',
    propSchema: {
      url: { default: '' },
      title: { default: '' },
      description: { default: '' },
      site: { default: '' },
      image: { default: '' },
    },
    content: 'none',
  },
  {
    render: function BookmarkRender({ block, editor }) {
      if (!block.props.url)
        return (
          <LinkForm
            blockId={block.id}
            kind="bookmark"
            editable={editor.isEditable}
            onLink={(url, card) =>
              editor.updateBlock(block, { type: 'bookmark', props: { url, ...card } })
            }
          />
        )
      return (
        <ReadCard
          blockId={block.id}
          card={block.props}
          editable={editor.isEditable}
          onRead={(card) => {
            // It may have been removed or rewritten while its page was read.
            const now = editor.getBlock(block.id)
            if (now?.type === 'bookmark' && now.props.url === block.props.url && !now.props.title)
              editor.updateBlock(block.id, { type: 'bookmark', props: card })
          }}
        />
      )
    },
    toExternalHTML: ({ block }) => <LinkOut url={block.props.url} title={block.props.title} />,
  },
)

function LinkOut({ url, title }: { url: string; title?: string }) {
  return webAddress(url) ? (
    <p>
      <a href={url}>{title || url}</a>
    </p>
  ) : (
    <p />
  )
}

interface Card {
  title: string
  description: string
  site: string
  /** A small picture, as a data address. */
  image?: string
}

/** What the page at an address says of itself; empty when it could not be read. */
async function readCard(pageId: string | undefined, url: string): Promise<Card> {
  const found = pageId
    ? await unwrap(
        api.POST('/api/v1/pages/{page_id}/link-preview', {
          params: { path: { page_id: pageId } },
          body: { url },
        }),
      ).catch(() => null)
    : null
  return {
    title: found?.title ?? '',
    description: found?.description ?? '',
    site: found?.site_name ?? '',
    image: found?.image ?? '',
  }
}

// Cards whose page was asked for since the app opened: one that says nothing is asked once.
const asked = new Set<string>()

/** A card, which reads its page when it was written without a title, as agents do. */
function ReadCard({
  blockId,
  card,
  editable,
  onRead,
}: {
  blockId: string
  card: { url: string } & Card
  editable: boolean
  onRead: (card: Card) => void
}) {
  const pageId = useReferences()?.pageId
  const bare = editable && !card.title && webAddress(card.url) !== null
  const read = useRef(onRead)
  useEffect(() => {
    read.current = onRead
  })
  useEffect(() => {
    const key = `${blockId} ${card.url}`
    if (!bare || !pageId || asked.has(key)) return
    asked.add(key)
    void readCard(pageId, card.url).then((found) => {
      if (found.title) read.current(found)
    })
  }, [bare, pageId, blockId, card.url])
  return <BookmarkCard {...card} />
}

/** Where the link of a new block is typed or pasted. */
function LinkForm({
  blockId,
  kind,
  editable,
  onLink,
}: {
  blockId: string
  kind: 'embed' | 'bookmark'
  editable: boolean
  /** With a card, the link is shown as one: always for a bookmark, else when no frame can. */
  onLink: (url: string, card: Card | null) => void
}) {
  const { t } = useTranslation('pages')
  const pageId = useReferences()?.pageId
  const input = useRef<HTMLInputElement>(null)
  const [link, setLink] = useState('')
  const [wrong, setWrong] = useState(false)
  const [reading, setReading] = useState(false)
  useEffect(() => {
    // After the "/" menu gave the focus back to the editor.
    const timer = setTimeout(() => {
      if (takeFresh(blockId)) input.current?.focus()
    }, 0)
    return () => clearTimeout(timer)
  }, [blockId])

  if (!editable) return null

  async function submit(event: FormEvent) {
    event.preventDefault()
    const url = webAddress(link)
    if (!url) {
      setWrong(true)
      return
    }
    if (kind === 'embed' && embedAddress(url)) {
      onLink(url, null)
      return
    }
    setReading(true)
    // A page that cannot be read still gets its card, with its address.
    onLink(url, await readCard(pageId, url))
  }

  return (
    <form
      contentEditable={false}
      onSubmit={(event) => void submit(event)}
      onKeyDown={(event) => event.stopPropagation()}
      className="flex w-full flex-wrap items-center gap-2 rounded-md border border-border bg-subtle p-2"
    >
      <Globe aria-hidden className={`${iconSm} ml-1 text-fg-subtle`} />
      <Input
        ref={input}
        value={link}
        inputMode="url"
        placeholder="https://"
        aria-label={t('web.link')}
        aria-invalid={wrong || undefined}
        onChange={(event) => {
          setLink(event.target.value)
          setWrong(false)
        }}
        className="min-w-0 flex-1"
      />
      <Button type="submit" size="sm" loading={reading}>
        {kind === 'embed' ? t('web.embed') : t('web.preview')}
      </Button>
      <p className="w-full px-1 text-xs text-fg-subtle" role={wrong ? 'alert' : undefined}>
        {wrong ? t('web.wrong') : kind === 'embed' ? t('web.embedNote') : t('web.previewNote')}
      </p>
    </form>
  )
}

/** A page of a known site in a frame; the link alone when its site is not one. */
export function EmbedFrame({ url, height }: { url: string; height: number }) {
  const { t } = useTranslation('pages')
  const address = embedAddress(url)
  if (!address) return <BookmarkCard url={url} title="" description="" site="" />
  const video = /youtube|vimeo|loom/.test(new URL(address).hostname)
  return (
    <figure contentEditable={false} className="m-0 w-full">
      <iframe
        src={address}
        title={t('web.frame', { site: siteOf(url) })}
        loading="lazy"
        allow="fullscreen; picture-in-picture; encrypted-media"
        referrerPolicy="strict-origin-when-cross-origin"
        sandbox="allow-scripts allow-same-origin allow-popups allow-popups-to-escape-sandbox allow-forms allow-presentation"
        className="w-full rounded-md border border-border bg-subtle"
        style={
          video
            ? { aspectRatio: '16 / 9' }
            : { height: Math.min(Math.max(Number(height) || 400, 160), 1200) }
        }
      />
      <figcaption className="mt-1 text-xs">
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          className="syna-card inline-flex items-center gap-1 text-fg-subtle no-underline hover:text-fg hover:underline"
        >
          {siteOf(url)}
          <ExternalLink aria-hidden className="size-3" />
        </a>
      </figcaption>
    </figure>
  )
}

export function BookmarkCard({ url, title, description, site, image }: { url: string } & Card) {
  const name = site || siteOf(url)
  if (!webAddress(url)) return null
  return (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      contentEditable={false}
      className="syna-card flex w-full overflow-hidden rounded-md border border-border bg-surface text-fg no-underline shadow-control hover:border-border-strong"
    >
      <span className="flex min-w-0 flex-1 flex-col gap-1 px-4 py-3">
        <span className="line-clamp-2 text-sm font-semibold break-words">{title || url}</span>
        {description ? (
          <span className="line-clamp-2 text-sm text-fg-muted">{description}</span>
        ) : null}
        <span className="flex items-center gap-1.5 text-xs text-fg-subtle">
          <Globe aria-hidden className="size-3.5" />
          <span className="truncate">{name}</span>
        </span>
      </span>
      {/* Only the small picture kept in the page: never an address of another site. */}
      {image?.startsWith('data:image/webp;base64,') ? (
        <img
          src={image}
          alt=""
          draggable={false}
          className="m-0 w-28 shrink-0 self-stretch border-l border-border object-cover sm:w-44"
        />
      ) : null}
    </a>
  )
}

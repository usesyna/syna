import { memo } from 'react'
import type { CSSProperties, KeyboardEvent, ReactNode } from 'react'
import { Skeleton } from '@/components/ui/Skeleton'
import { coverBackground } from '@/features/pages/coverTokens'
import { attachmentUrl } from '@/features/pages/page/upload'
import { RowCard } from '../components/RowCard'
import { Sections } from '../components/Sections'
import { useDatabaseContext } from '../context'
import { PAGE_COVER } from '../model/types'
import type { FileValue, Property, Row } from '../model/types'
import { useViewControls } from '../viewContext'

const SIZES = { small: 180, medium: 240, large: 320 } as const

function onGridKey(event: KeyboardEvent<HTMLElement>) {
  const keys: Record<string, number> = { ArrowRight: 1, ArrowLeft: -1 }
  const cards = Array.from(event.currentTarget.querySelectorAll<HTMLElement>('[data-gallery-card]'))
  const index = cards.indexOf(event.target as HTMLElement)
  if (index === -1) return
  let next: HTMLElement | undefined
  if (event.key in keys) next = cards[index + keys[event.key]!]
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    const columns = getComputedStyle(event.currentTarget).gridTemplateColumns.split(' ').length
    next = cards[index + (event.key === 'ArrowDown' ? columns : -columns)]
  }
  if (next) {
    event.preventDefault()
    next.focus()
  }
}

/**
 * The gallery layout: cards with a cover from a files property or the cover of the row's
 * page, or a typographic face.
 */
export function GalleryView() {
  const { config, visible } = useViewControls()
  const size = SIZES[config.card_size] ?? SIZES.medium
  const properties = visible.filter((prop) => prop.type !== 'title')
  const style = {
    gridTemplateColumns: `repeat(auto-fill, minmax(min(${size}px, 100%), 1fr))`,
  } as CSSProperties
  return (
    <div className="px-4 pt-2 sm:px-0">
      <Sections
        skeleton={
          <div className="grid gap-3" style={style}>
            {Array.from({ length: 6 }, (_, index) => (
              <Skeleton key={index} className="h-48 rounded-md" />
            ))}
          </div>
        }
        render={(rows) => (
          <div className="grid gap-3" style={style} onKeyDown={onGridKey}>
            {rows.map((row) => (
              <GalleryCard key={row.id} row={row} properties={properties} cover={config.cover} />
            ))}
          </div>
        )}
      />
    </div>
  )
}

const GalleryCard = memo(function GalleryCard({
  row,
  properties,
  cover,
}: {
  row: Row
  properties: Property[]
  cover: string | null
}) {
  const { openRow } = useDatabaseContext()
  const face = cardCover(row, cover)
  return (
    <RowCard
      row={row}
      properties={properties}
      data-gallery-card=""
      data-database-row-id={row.id}
      role="button"
      tabIndex={0}
      onClick={(event) => {
        if (!(event.target as HTMLElement).closest('a,button')) openRow(row)
      }}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault()
          openRow(row)
        }
      }}
      className="cursor-pointer hover:shadow-pop"
      cover={face}
      display={!face}
    />
  )
})

/** What the card shows above its title, or nothing for a typographic face. */
function cardCover(row: Row, cover: string | null): ReactNode {
  if (cover === PAGE_COVER) {
    const page = row.cover
    if (page?.attachment_id) {
      return <Cover src={attachmentUrl(page.attachment_id)} offset={page.offset} />
    }
    if (page?.token) {
      return (
        <div
          data-cover-token={page.token}
          className="aspect-[16/9] border-b border-border"
          style={{ background: coverBackground(page.token) }}
        />
      )
    }
    return undefined
  }
  const files =
    cover && cover !== 'body' ? (row.values[cover] as FileValue[] | undefined) : undefined
  const image = files?.find((file) => file.content_type.startsWith('image/'))
  return image ? <Cover src={attachmentUrl(image.id)} /> : undefined
}

function Cover({ src, offset = 50 }: { src: string; offset?: number }) {
  return (
    <div className="aspect-[16/9] overflow-hidden border-b border-border bg-muted">
      <img
        src={src}
        alt=""
        loading="lazy"
        decoding="async"
        className="size-full object-cover"
        style={{ objectPosition: `50% ${offset}%` }}
      />
    </div>
  )
}

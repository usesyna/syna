import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { CitationChip, CitationPreview } from '@/components/ui/Citation'
import type { CitationMemory } from '@/components/ui/Citation'
import { cn } from '@/lib/cn'

/**
 * The open citation preview laid out in flow, as in the reference, so the open
 * state hides no content. In real pages the same card is an anchored hover card.
 */
export function CitationPeek({
  memory,
  lead,
  after,
  className,
}: {
  memory: CitationMemory
  lead: ReactNode
  after: string
  /** Applied around the card, for page-level text rhythm. */
  className?: string
}) {
  const chipRef = useRef<HTMLAnchorElement>(null)
  const holderRef = useRef<HTMLDivElement>(null)
  const cardRef = useRef<HTMLDivElement>(null)
  const [place, setPlace] = useState({ left: 0, link: 12 })

  useLayoutEffect(() => {
    function measure() {
      const chip = chipRef.current?.getBoundingClientRect()
      const holder = holderRef.current?.getBoundingClientRect()
      const card = cardRef.current
      if (!chip || !holder || !card) return
      const max = Math.max(0, holder.width - card.offsetWidth)
      setPlace({
        left: Math.min(max, Math.max(0, chip.left - holder.left - 14)),
        link: holder.top - chip.bottom,
      })
    }
    measure()
    window.addEventListener('resize', measure)
    void document.fonts?.ready.then(measure)
    return () => window.removeEventListener('resize', measure)
  }, [])

  return (
    <>
      <p className="mt-2 first:mt-0">
        {lead}{' '}
        <CitationChip
          ref={chipRef}
          href={memory.url}
          source={memory.source}
          citeKey={memory.citeKey}
          title={memory.title}
          open
          linkLength={place.link}
          aria-expanded
        />
        {after}
      </p>
      <div ref={holderRef} className={cn('mt-3', className)}>
        <div ref={cardRef} style={{ marginLeft: place.left }} className="w-fit max-w-full">
          <CitationPreview memory={memory} />
        </div>
      </div>
    </>
  )
}

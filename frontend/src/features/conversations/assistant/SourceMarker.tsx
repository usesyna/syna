import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useReferences } from '@/features/pages/editor/references'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'

/** A citation inside an answer: its number, opening what it cites. */
export function SourceMarker({ itemId, number }: { itemId: string; number: ReactNode }) {
  const { t } = useTranslation('conversations')
  const references = useReferences()
  const citation = references?.data?.citations.find((entry) => entry.item_id === itemId)
  const title = citation?.item.state === 'available' ? citation.item.title : null
  const label = title
    ? t('assistant.sourceNamed', { number, title })
    : t('assistant.source', { number })
  const href = references ? paths.memory(references.workspace.slug, itemId) : null
  // Inline, not a box of its own, so that a line never breaks between the word and its chip.
  const chip =
    'ml-0.5 rounded-xs bg-muted px-1 py-0.5 align-[0.1em] text-2xs leading-none font-bold text-fg-muted tabular-nums no-underline'
  // Copied as text, the answer reads "March 3[1]." and not "March 31.".
  const content = (
    <>
      <span className="text-[0px]">[</span>
      {number}
      <span className="text-[0px]">]</span>
    </>
  )
  return href ? (
    <Link
      to={href}
      title={title ?? undefined}
      aria-label={label}
      className={cn(chip, 'hover:bg-secondary-soft hover:text-secondary-text')}
    >
      {content}
    </Link>
  ) : (
    <span className={chip}>{content}</span>
  )
}

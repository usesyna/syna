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
  const chip =
    'inline-grid h-4 min-w-4 place-items-center rounded-xs bg-muted px-0.75 align-[0.1em] text-2xs leading-none font-bold text-fg-muted tabular-nums no-underline'
  return href ? (
    <Link
      to={href}
      title={title ?? undefined}
      aria-label={label}
      className={cn(chip, 'hover:bg-secondary-soft hover:text-secondary-text')}
    >
      {number}
    </Link>
  ) : (
    <span className={chip}>{number}</span>
  )
}

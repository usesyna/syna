import { CitationChip, mentionClasses } from '@/components/ui/Citation'
import { DateChip } from '@/features/pages/editor/DateChip'
import { KIND_ICONS } from '@/features/pages/kinds'
import { cn } from '@/lib/cn'
import { useTranslation } from 'react-i18next'
import type { MentionValue, RelationValue } from '../model/types'

/** One thing a cell names, drawn as the same mention in the text of a page. */
export function MentionChip({
  item,
  onOpen,
}: {
  item: MentionValue
  /** Opens the page, the row or the database named. */
  onOpen?: (target: RelationValue) => void
}) {
  const { t } = useTranslation('databases')
  if (item.kind === 'date') {
    return (
      <span className="shrink-0 text-sm">
        <DateChip date={item.id} />
      </span>
    )
  }
  if (item.kind === 'person') {
    return (
      <span className={cn(mentionClasses, 'max-w-48 min-w-0 shrink-0 truncate text-sm')}>
        @{item.title}
      </span>
    )
  }
  return (
    <CitationChip
      role="button"
      tabIndex={-1}
      source="generic"
      icon={KIND_ICONS[item.kind]}
      glyph={
        item.icon ? (
          <span aria-hidden className="text-[1.05em] leading-none">
            {item.icon}
          </span>
        ) : undefined
      }
      citeKey={item.title || t('untitled')}
      onClick={(event) => {
        event.stopPropagation()
        onOpen?.({ id: item.id, title: item.title, icon: item.icon })
      }}
      className="mx-0 max-w-56 shrink-0 text-sm [&>span]:min-w-0 [&>span]:truncate"
    />
  )
}

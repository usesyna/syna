import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useDebouncedValue } from '@/features/search/api'
import { ItemIcon } from '@/features/memories/marks'
import { cn } from '@/lib/cn'
import { useMatches } from './api'
import type { Draft } from './draft'
import { checkDraft, draftBody } from './draft'

/** How many of the latest items are looked at: the server's most. */
export const MATCH_LIMIT = 50
const SHOWN = 4

/**
 * Examples while writing the conditions: the latest items the rule would act on,
 * among those the person (and the rule's owner) can read. The server lists the
 * items and does not count beyond the page, so a full page reads "at least".
 */
export function MatchPreview({ workspace, draft }: { workspace: Workspace; draft: Draft }) {
  const { t } = useTranslation('automations')
  // Typing a condition is not a request each: look when the hand pauses.
  const body = useDebouncedValue(draftBody(draft), 500)
  // A rule half written is refused by the server: no request until it is whole.
  const whole = checkDraft(draft).length === 0
  const matches = useMatches(workspace.id, body, MATCH_LIMIT, whole)
  if (!whole) return null
  if (matches.isPending) return <Skeleton className="h-4 w-2/3" />
  // A rule half written is refused by the server: nothing to show until it is whole.
  if (matches.isError && !matches.data) return null
  const items = matches.data?.items ?? []
  return (
    <div
      aria-live="polite"
      aria-busy={matches.isFetching || undefined}
      className={cn(
        'grid gap-1.5 text-sm transition-opacity duration-(--duration-fast)',
        matches.isFetching && 'opacity-60',
      )}
    >
      <p className="font-medium text-fg-muted">
        {items.length === 0
          ? t('matches.none')
          : items.length >= MATCH_LIMIT
            ? t('matches.atLeast', { count: items.length })
            : t('matches.count', { count: items.length })}
      </p>
      {items.length ? (
        <ul aria-label={t('matches.list')} className="grid gap-1">
          {items.slice(0, SHOWN).map((item) => (
            <li key={item.id} className="flex min-w-0 items-center gap-2 text-fg-muted">
              <ItemIcon item={item} className={cn(iconSm, 'shrink-0')} />
              <span className="truncate">{item.title || item.excerpt.slice(0, 80)}</span>
            </li>
          ))}
          {items.length > SHOWN ? (
            <li className="text-xs text-fg-subtle">
              {t('matches.more', { count: items.length - SHOWN })}
            </li>
          ) : null}
        </ul>
      ) : null}
      <p className="text-xs text-fg-subtle">{t('matches.note')}</p>
    </div>
  )
}

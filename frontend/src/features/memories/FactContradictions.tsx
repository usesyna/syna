import type { TFunction } from 'i18next'
import { GitCompareArrows } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useFactContradictions } from '@/features/review/contradictions'
import type { Contradiction } from '@/features/review/contradictions'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatDate } from '@/lib/format'
import { paths } from '@/lib/paths'

/**
 * What the review of contradicting facts says of this fact: another approved fact
 * disagrees with it, or the last decision taken on a pair of it.
 */
export function FactContradictions({ itemId }: { itemId: string }) {
  const { t, i18n } = useTranslation('memories')
  const workspace = useCurrentWorkspace()
  const openPage = useFactContradictions(itemId, 'open').data
  const open = openPage?.items ?? []
  const decided = useFactContradictions(itemId, 'resolved').data?.items ?? []
  const pair = open[0] ?? decided[0]
  if (!pair) return null
  const base = `${paths.review(workspace.slug)}/contradictions`
  const href = open.length ? `${base}?case=${pair.id}` : `${base}?view=decisions&case=${pair.id}`
  return (
    <p
      className={cn(
        'flex items-start gap-2 rounded-md px-3 py-2 text-sm leading-snug [&>svg]:mt-px [&>svg]:shrink-0',
        open.length ? 'bg-warning-soft text-warning-text' : 'bg-glass-hover text-fg-muted',
      )}
    >
      <GitCompareArrows aria-hidden />
      <span>
        {open.length
          ? opened(open, !openPage?.next_cursor, t)
          : outcome(pair, itemId, t, i18n.language)}{' '}
        <Link to={href} className="font-semibold text-secondary-text hover:underline">
          {open.length ? t('detail.contradiction.compare') : t('detail.contradiction.decision')}
        </Link>
      </span>
    </p>
  )
}

/**
 * The open pairs, said of this fact by how the others relate to it, and how many they
 * are only when every one was read.
 */
function opened(open: Contradiction[], all: boolean, t: TFunction<'memories'>): string {
  const relations = new Set(open.map((pair) => pair.relation))
  const relation = relations.size === 1 ? open[0]!.relation : 'mixed'
  return all
    ? t(`detail.contradiction.open.${relation}`, { count: open.length })
    : t(`detail.contradiction.some.${relation}`)
}

/** The decision, said of this fact. */
function outcome(
  pair: Contradiction,
  itemId: string,
  t: TFunction<'memories'>,
  language: string,
): string {
  const chosen = pair.winner_id === itemId
  const date = pair.effective_on ? formatDate(`${pair.effective_on}T12:00:00`, language) : ''
  const index = pair.facts.findIndex((fact) => fact.item.id === itemId)
  const context = (index === 0 ? pair.first_context : pair.second_context) ?? ''
  switch (pair.resolution) {
    case 'keep':
      return chosen ? t('detail.contradiction.kept') : t('detail.contradiction.setAside')
    case 'supersede':
      return chosen
        ? t('detail.contradiction.applies', { date })
        : t('detail.contradiction.replaced', { date })
    case 'both':
      return context
        ? t('detail.contradiction.holdsWhen', { when: context })
        : t('detail.contradiction.holds')
    default:
      return t('detail.contradiction.merged')
  }
}

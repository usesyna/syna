import { createElement } from 'react'
import { BadgeCheck, Shield } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useLevels } from '@/api/hooks'
import { LevelTag, defaultLevelKey } from '@/components/LevelTag'
import { AutoExtractedBadge, Badge, LevelBadge } from '@/components/ui/Badge'
import { iconSm, iconXs } from '@/components/ui/icon'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { itemIcon, itemTypeKey, sourceInfo, sourceVars } from './describe'

/** The level of an item by rank, as the workspace names it. */
export function ItemLevel({
  rank,
  plain = false,
  workspaceId,
  chevron = false,
  className,
}: {
  rank: number
  /** Without the fill, for dense rows where every item shows its level. */
  plain?: boolean
  /** The workspace the item lives in, when it is not the current one. */
  workspaceId?: string
  /** With a chevron, inside a button that changes the level. */
  chevron?: boolean
  className?: string
}) {
  const { t } = useTranslation()
  const workspace = useCurrentWorkspace()
  const level = useLevels(workspaceId ?? workspace.id).data?.find((item) => item.rank === rank)
  if (!level) {
    return (
      <Badge icon={<Shield aria-hidden className={iconXs} />} className={className}>
        {t('levels.label')} {rank}
      </Badge>
    )
  }
  const key = defaultLevelKey(level)
  if (plain && key) {
    return <LevelBadge level={key} plain className={cn('text-xs', className)} />
  }
  return <LevelTag level={level} plain={plain} chevron={chevron} className={className} />
}

/** The name of a source, in its own words for products and in plain words otherwise. */
export function useSourceName() {
  const { t } = useTranslation('memories')
  return (sourceType: string) => {
    const info = sourceInfo(sourceType)
    return info.brand ?? t(`source.${info.key ?? 'other'}`)
  }
}

/** What an item is: "Issue", "Note", "Fact"… */
export function useTypeName() {
  const { t } = useTranslation('memories')
  return (item: { kind?: string | null; item_type?: string | null }) => {
    if (item.kind === 'fact') return t('type.fact')
    if (item.kind === 'page') return t('type.page')
    const key = itemTypeKey(item.item_type ?? '')
    return key ? t(`type.${key}` as 'type.note') : (item.item_type ?? '').replace(/_/g, ' ')
  }
}

/** The glyph of an item in the hue of its source. */
export function ItemIcon({
  item,
  className,
}: {
  item: { kind?: string | null; source_type?: string | null }
  className?: string
}) {
  return createElement(itemIcon(item), {
    'aria-hidden': true,
    className: cn(
      sourceVars(item.source_type ?? ''),
      item.kind === 'fact' ? 'text-fg-subtle' : 'text-(--source)',
      className,
    ),
  })
}

/** Verified by a person, or produced by a machine and not confirmed yet. Facts only. */
export function TrustMark({
  item,
  compact = false,
}: {
  item: { kind?: string | null; verified?: boolean | null; origin?: string | null }
  compact?: boolean
}) {
  const { t } = useTranslation('memories')
  if (item.kind !== 'fact') return null
  if (item.verified) {
    return compact ? (
      <span className="inline-flex text-success-text" title={t('trust.verified')}>
        <BadgeCheck aria-hidden className={iconSm} />
        <span className="sr-only">{t('trust.verified')}</span>
      </span>
    ) : (
      <span className="inline-flex items-center gap-1 text-xs font-semibold whitespace-nowrap text-success-text">
        <BadgeCheck aria-hidden className={iconSm} />
        {t('trust.verified')}
      </span>
    )
  }
  if (item.origin === 'auto') return <AutoExtractedBadge />
  return null
}

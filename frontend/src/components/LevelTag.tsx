import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import type { Level as ApiLevel } from '@/api/hooks'
import {
  LevelBadge,
  LevelChevron,
  LevelShield,
  levelPlainClasses,
  levelTagClasses,
} from '@/components/ui/Badge'
import type { Level, ShieldFill } from '@/components/ui/Badge'
import { cn } from '@/lib/cn'

/** The names of the levels every workspace starts with, by rank, as the API names them. */
export const DEFAULT_NAMES: Record<number, string> = {
  0: 'Public',
  10: 'Internal',
  20: 'Restricted',
  30: 'Confidential',
}

const DEFAULT_LEVELS: Record<string, Level> = {
  '0:Public': 'public',
  '10:Internal': 'internal',
  '20:Restricted': 'restricted',
  '30:Confidential': 'confidential',
}

// The colors the API gives the default levels. They only tell an untouched level
// from a recolored one: untouched levels are drawn with the theme's level colors.
const DEFAULT_COLORS: Record<number, string> = {
  0: '#16a34a',
  10: '#2563eb',
  20: '#d97706',
  30: '#dc2626',
}

/** The design-system level of a workspace level, while it keeps its default name. */
export function defaultLevelKey(level: Pick<ApiLevel, 'rank' | 'name'>): Level | undefined {
  return DEFAULT_LEVELS[`${level.rank}:${level.name}`]
}

/** The name of a level in the current language; renamed levels keep their own name. */
export function levelName(level: Pick<ApiLevel, 'rank' | 'name'>, t: TFunction): string {
  const key = defaultLevelKey(level)
  return key ? t(`levels.${key}`) : level.name
}

/** The shield step of a rank: the default ranks 0, 10, 20 and 30 fill it a step each. */
export function shieldFill(rank: number): ShieldFill {
  return Math.max(0, Math.min(3, Math.floor(rank / 10))) as ShieldFill
}

interface LevelTagProps {
  level: Pick<ApiLevel, 'rank' | 'name'> & Partial<Pick<ApiLevel, 'color'>>
  /** Drops the fill, for dense lists. */
  plain?: boolean
  /** Adds a chevron, for the tag inside a button that changes the level. */
  chevron?: boolean
  className?: string
}

/**
 * A confidentiality level tag for a level of a workspace. A default level
 * keeps the theme's colors; a renamed, recolored or added one shows its own
 * color on the shield, next to its name.
 */
export function LevelTag({ level, plain = false, chevron = false, className }: LevelTagProps) {
  const { t } = useTranslation()
  const key = defaultLevelKey(level)
  if (key && (!level.color || level.color.toLowerCase() === DEFAULT_COLORS[level.rank])) {
    return <LevelBadge level={key} plain={plain} chevron={chevron} className={className} />
  }
  return (
    <span
      className={cn(
        plain ? levelPlainClasses : cn(levelTagClasses, 'bg-muted'),
        'text-fg-muted',
        className,
      )}
      title={t('levels.label')}
    >
      <LevelShield fill={shieldFill(level.rank)} style={{ color: level.color }} />
      <span data-level-label>{levelName(level, t)}</span>
      {chevron ? <LevelChevron /> : null}
    </span>
  )
}

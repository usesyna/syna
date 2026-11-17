import type { TFunction } from 'i18next'
import { Shield } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { Level as ApiLevel } from '@/api/hooks'
import { Badge, LevelBadge } from '@/components/ui/Badge'
import type { Level } from '@/components/ui/Badge'
import { iconXs } from '@/components/ui/icon'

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

/** The design-system level of a workspace level, while it keeps its default name. */
export function defaultLevelKey(level: Pick<ApiLevel, 'rank' | 'name'>): Level | undefined {
  return DEFAULT_LEVELS[`${level.rank}:${level.name}`]
}

/** The name of a level in the current language; renamed levels keep their own name. */
export function levelName(level: Pick<ApiLevel, 'rank' | 'name'>, t: TFunction): string {
  const key = defaultLevelKey(level)
  return key ? t(`levels.${key}`) : level.name
}

/** A confidentiality level badge for a level of a workspace. */
export function LevelTag({ level, className }: { level: ApiLevel; className?: string }) {
  const { t } = useTranslation()
  const key = defaultLevelKey(level)
  if (key) return <LevelBadge level={key} className={className} />
  return (
    <Badge
      icon={<Shield aria-hidden className={iconXs} />}
      className={className}
      title={t('levels.label')}
    >
      {level.name}
    </Badge>
  )
}

import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Level } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { aboveLimit } from './reach'
import type { ReachProject } from './reach'
import { Segments } from './Segments'
import { useReachWords } from './words'

/** How confidential a thing somebody reads can be. Nobody gives more than they read. */
export function LimitChoice({
  levels,
  value,
  mine,
  onChoose,
  disabled,
  children,
}: {
  levels: Level[]
  value: number
  /** The limit of who is choosing. */
  mine: number
  onChoose: (rank: number) => void
  disabled?: boolean
  /** What the choice means, in a sentence. */
  children: ReactNode
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const highest = levels.filter((level) => level.rank <= mine).at(-1)
  const capped = levels.some((level) => level.rank > mine && level.rank !== value)
  return (
    <div className="grid gap-1.5">
      <Segments
        label={t('wsPeople.limit.title')}
        value={String(value)}
        disabled={disabled}
        onChoose={(rank) => onChoose(Number(rank))}
        options={levels.map((level) => ({
          value: String(level.rank),
          label: levelName(level, tCommon),
          blocked:
            level.rank > mine && level.rank !== value ? t('wsPeople.limit.above') : undefined,
        }))}
      />
      <p className="text-sm text-pretty text-fg-muted">
        {children}
        {capped && highest
          ? ` ${t('wsPeople.limit.most', { level: levelName(highest, tCommon) })}`
          : null}
      </p>
    </div>
  )
}

/** Says when somebody opens a project and could not read what is born there. */
export function LimitClash({
  projects,
  levels,
  rank,
  mine,
  voice,
  onRaise,
  disabled,
}: {
  /** The projects they open. */
  projects: ReachProject[]
  levels: Level[]
  rank: number
  mine: number
  voice: 'will' | 'sees'
  onRaise: (rank: number) => void
  disabled?: boolean
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const { naming } = useReachWords()
  const hit = aboveLimit(projects, rank)
  if (!hit.length) return null
  const top = Math.max(...hit.map((project) => project.default_level_rank))
  const level = levels.find((item) => item.rank === top)
  if (!level) return null
  const name = levelName(level, tCommon)
  return (
    <span>
      {t(`wsPeople.limit.${hit.length > 1 ? 'clashMany' : 'clash'}.${voice}`, {
        projects: naming(hit),
        level: name,
      })}{' '}
      {top <= mine ? (
        <button
          type="button"
          disabled={disabled}
          onClick={() => onRaise(top)}
          className="cursor-pointer rounded-xs font-semibold underline underline-offset-3 outline-none focus-visible:shadow-focus"
        >
          {t('wsPeople.limit.raise', { level: name })}
        </button>
      ) : null}
    </span>
  )
}

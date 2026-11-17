import { Eye, ShieldAlert, Users } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { Level, Project, Workspace } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Switch } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { iconSm } from '@/components/ui/icon'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useMembers } from '@/features/people/api'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import type { Audience } from './api'

export interface Target {
  projectId: string
  levelRank: number
  private: boolean
}

/** Levels a person may give: up to their own clearance. */
export function assignableLevels(levels: Level[], workspace: Workspace): Level[] {
  return levels.filter((level) => level.rank <= workspace.clearance_rank)
}

/**
 * The level a new connection starts with: the project's own, or a higher one
 * for connectors that import sensitive content, when the person may give it.
 */
export function defaultLevel(
  project: Project | undefined,
  levels: Level[],
  sensitive = false,
): number | undefined {
  if (!project) return levels[0]?.rank
  const base = project.default_level_rank
  if (!sensitive) return base
  const higher = levels.find((level) => level.rank > base)
  return higher?.rank ?? base
}

interface TargetFieldsProps {
  workspace: Workspace
  projects: Project[]
  levels: Level[]
  value: Target
  onChange: (value: Target) => void
  /** Personal connections may keep what they import for their owner alone. */
  canBePrivate: boolean
  disabled?: boolean
  /** A hint under the level, such as why a higher one was chosen. */
  levelNote?: string
}

/** Where a connection imports: the project, the level, and for personal ones, who reads it. */
export function TargetFields({
  workspace,
  projects,
  levels,
  value,
  onChange,
  canBePrivate,
  disabled,
  levelNote,
}: TargetFieldsProps) {
  const { t } = useTranslation('sources')
  const { t: tCommon } = useTranslation()
  const project = projects.find((item) => item.id === value.projectId)
  const level = levels.find((item) => item.rank === value.levelRank)
  const personalSpace = workspace.kind === 'personal'
  const levelHelp = value.private
    ? t('target.privateHelp')
    : level && project
      ? t('target.levelHelp', { level: levelName(level, tCommon), project: project.name })
      : undefined
  return (
    <div className="grid gap-5">
      {projects.length > 1 || !personalSpace ? (
        <FormField label={t('target.project')} help={t('target.projectHelp')}>
          <Select
            value={value.projectId}
            disabled={disabled}
            onChange={(event) => {
              const next = projects.find((item) => item.id === event.target.value)
              onChange({
                ...value,
                projectId: event.target.value,
                levelRank: next?.default_level_rank ?? value.levelRank,
              })
            }}
          >
            {projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </Select>
        </FormField>
      ) : null}
      {canBePrivate && !personalSpace ? (
        <div className="grid gap-1">
          <Switch
            label={<span className="text-sm font-semibold">{t('target.private')}</span>}
            checked={value.private}
            onCheckedChange={(checked) => onChange({ ...value, private: checked })}
            disabled={disabled}
          />
          <p className="pl-9.5 text-xs leading-snug text-fg-subtle">
            {t('target.privateSwitchHelp')}
          </p>
        </div>
      ) : null}
      {personalSpace ? null : (
        <FormField
          label={tCommon('levels.label')}
          help={[levelHelp, levelNote].filter(Boolean).join(' ')}
        >
          <Select
            value={String(value.levelRank)}
            disabled={disabled}
            onChange={(event) => onChange({ ...value, levelRank: Number(event.target.value) })}
          >
            {levels.map((item) => (
              <option key={item.rank} value={item.rank}>
                {levelName(item, tCommon)}
              </option>
            ))}
          </Select>
        </FormField>
      )}
    </div>
  )
}

/** The audience is wide when everyone in the workspace, or the lowest level, can read it. */
export function isWide(audience: Audience, levels: Level[], memberCount: number | undefined) {
  if (audience.private || audience.total <= 1) return false
  const lowest = levels[0]?.rank
  return (
    audience.level_rank === lowest || (memberCount !== undefined && audience.total >= memberCount)
  )
}

/** Who will be able to read what a connection imports, said plainly and counted. */
export function AudiencePanel({
  audience,
  levels,
  workspace,
  className,
}: {
  audience: Audience | undefined
  levels: Level[]
  workspace: Workspace
  className?: string
}) {
  const { t, i18n } = useTranslation('sources')
  const { t: tCommon } = useTranslation()
  const members = useMembers(workspace.id, workspace.kind === 'company')
  if (!audience) {
    return (
      <div aria-busy className={cn('grid gap-2.5 py-2', className)}>
        <Skeleton className="w-3/4" />
        <Skeleton className="w-1/2" />
      </div>
    )
  }
  const wide = isWide(audience, levels, members.data?.length)
  const number = (value: number) => formatNumber(value, i18n.language)
  const restrictedLevel = levels.find((level) => level.rank === audience.restricted_level_rank)
  const sentence = audience.private
    ? audience.total
      ? t('audience.private')
      : t('audience.privateNobody')
    : audience.total
      ? t('audience.total', { count: audience.total, formatted: number(audience.total) })
      : t('audience.nobody')
  return (
    <div
      className={cn(
        'grid gap-3 rounded-md border px-4 py-3.5',
        wide ? 'border-transparent bg-warning-soft' : 'border-border bg-subtle',
        className,
      )}
    >
      <p className="flex items-start gap-2.5 font-medium text-fg">
        {wide ? (
          <ShieldAlert aria-hidden className="mt-0.5 text-warning-text" />
        ) : audience.private ? (
          <Eye aria-hidden className="mt-0.5 text-fg-subtle" />
        ) : (
          <Users aria-hidden className="mt-0.5 text-fg-subtle" />
        )}
        <span>{sentence}</span>
      </p>
      {wide ? <p className="pl-6.5 text-sm text-warning-text">{t('audience.wide')}</p> : null}
      {!audience.private && audience.total > 0 ? (
        <dl className="grid gap-x-6 gap-y-2 pl-6.5 text-sm sm:grid-cols-2">
          <div>
            <dt className="text-xs font-semibold text-fg-subtle">{t('audience.byRole')}</dt>
            <dd className="mt-1 grid gap-0.5">
              {audience.by_role.map((row) => (
                <span key={row.role} className="flex justify-between gap-4 tabular-nums">
                  <span className="text-fg-muted">
                    {tCommon(`roles.${row.role}`, { defaultValue: row.role })}
                  </span>
                  {number(row.count)}
                </span>
              ))}
            </dd>
          </div>
          <div>
            <dt className="text-xs font-semibold text-fg-subtle">{t('audience.byClearance')}</dt>
            <dd className="mt-1 grid gap-0.5">
              {audience.by_clearance.map((row) => {
                const level = levels.find((item) => item.rank === row.level_rank)
                return (
                  <span
                    key={row.level_rank ?? 'unlimited'}
                    className="flex justify-between gap-4 tabular-nums"
                  >
                    <span className="text-fg-muted">
                      {row.level_rank === null
                        ? t('audience.unlimited')
                        : level
                          ? levelName(level, tCommon)
                          : row.level_name}
                    </span>
                    {number(row.count)}
                  </span>
                )
              })}
            </dd>
          </div>
        </dl>
      ) : null}
      {!audience.private && audience.total > 0 ? (
        <p className="flex items-start gap-2.5 text-sm text-fg-muted">
          <ShieldAlert aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0 text-fg-subtle')} />
          {t('audience.restricted', {
            level: restrictedLevel
              ? levelName(restrictedLevel, tCommon)
              : audience.restricted_level_name,
            count: audience.restricted_total,
            formatted: number(audience.restricted_total),
          })}
        </p>
      ) : null}
    </div>
  )
}

import { Eye, EyeOff } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import type { Level, Role } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'

const NAMED = 4

interface AccessSummaryProps {
  role: Role
  /** The highest level they read; unlimited for an owner. */
  clearanceRank: number
  levels: Level[]
  projects: ProjectAccess[]
}

export interface ProjectAccess {
  name: string
  /** What they can do there; null when they cannot open it. */
  role: Role | null
}

/** In plain words, what someone with this role, this clearance and these projects gets. */
export function AccessSummary({ role, clearanceRank, levels, projects }: AccessSummaryProps) {
  const { t, i18n } = useTranslation('people')
  const { t: tCommon } = useTranslation()
  if (role === 'guest') return null
  const list = (names: string[]) =>
    new Intl.ListFormat(i18n.language).format(
      names.length > NAMED + 1
        ? [...names.slice(0, NAMED), t('summary.others', { count: names.length - NAMED })]
        : names,
    )
  const named = (value: Role | null) =>
    projects.filter((project) => project.role === value).map((project) => project.name)
  const hidden = named(null)
  // First where the role of the workspace applies, then the projects with a role of their own.
  const seen = [role, ...(['admin', 'editor', 'viewer'] as const).filter((item) => item !== role)]
    .map((value) => ({ value, names: named(value) }))
    .filter(({ names }) => names.length > 0)
  const above = role === 'owner' ? [] : levels.filter((level) => level.rank > clearanceRank)

  return (
    <div
      role="status"
      aria-label={t('summary.title')}
      className="grid gap-1.5 rounded-md bg-subtle px-3 py-2.5 text-sm"
    >
      <p className="flex gap-2">
        <Eye aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
        <span>
          {seen.length > 0
            ? seen
                .map(({ value, names }) =>
                  t(
                    value === 'admin' && role !== 'admin'
                      ? 'summary.manages'
                      : `summary.can.${value}`,
                    { count: names.length, projects: list(names) },
                  ),
                )
                .join(' ')
            : t('summary.noProjects')}
        </span>
      </p>
      {hidden.length > 0 || above.length > 0 ? (
        <p className="flex gap-2 text-fg-muted">
          <EyeOff aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
          <span>
            {[
              hidden.length > 0 ? t('summary.notProjects', { projects: list(hidden) }) : null,
              above.length > 0
                ? t('summary.notLevels', {
                    count: above.length,
                    levels: list(above.map((level) => levelName(level, tCommon))),
                  })
                : null,
            ]
              .filter(Boolean)
              .join(' ')}
          </span>
        </p>
      ) : null}
    </div>
  )
}

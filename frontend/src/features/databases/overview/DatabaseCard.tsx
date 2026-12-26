import { ArrowRight } from 'lucide-react'
import type { FocusEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { PageIcon } from '@/features/pages/PageIcon'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { TypeIcon } from '../components/look'
import { shownColumns } from './mapLayout'
import type { MapDatabase } from './mapLayout'

/**
 * One database of the map: its name, the rows the person can read and its columns, each
 * relation with where it leads. A database of another project has only its name and project.
 * The heights are those of `mapLayout`.
 */
export function DatabaseCard({
  workspace,
  project,
  database,
  place,
  href,
  leadsTo,
  onHover,
  onFocus,
  className,
}: {
  workspace: Workspace
  project: Project
  database: MapDatabase
  /** The name of its project, when it is another one. */
  place?: string
  href: string
  /** The title of the database each relation column points to, when the person can open it. */
  leadsTo: (propertyId: string) => string | undefined
  onHover?: (over: boolean) => void
  onFocus?: (event: FocusEvent) => void
  className?: string
}) {
  const { t, i18n } = useTranslation('databases')
  const levels = useLevels(workspace.kind === 'personal' ? undefined : workspace.id)
  const { shown, more } = shownColumns(database)
  // As in the list of the project's contents: only a level other than the project's own.
  const level =
    database.level_rank !== project.default_level_rank
      ? levels.data?.find((item) => item.rank === database.level_rank)
      : undefined
  return (
    <article
      className={cn(
        'rounded-lg border bg-surface shadow-control',
        place === undefined ? 'border-border-strong' : 'border-dashed border-border-strong',
        className,
      )}
    >
      <div className="flex h-[56px] flex-col justify-center gap-0.5 px-3">
        <h3 className="min-w-0 text-sm font-semibold">
          <Link
            to={href}
            onPointerEnter={() => onHover?.(true)}
            onPointerLeave={() => onHover?.(false)}
            onFocus={(event) => {
              onHover?.(true)
              onFocus?.(event)
            }}
            onBlur={() => onHover?.(false)}
            className="pointer-events-auto -mx-1 flex min-w-0 items-center gap-2 rounded-xs px-1 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
          >
            <PageIcon kind="database" icon={database.icon} className="text-fg-muted" />
            <span className="truncate">{database.title || t('untitled')}</span>
          </Link>
        </h3>
        <p className="flex min-w-0 items-center gap-2 text-xs text-fg-subtle">
          <span className="truncate">
            {place ??
              t('databaseMap.rows', {
                count: database.rows ?? 0,
                formatted: formatNumber(database.rows ?? 0, i18n.language),
              })}
          </span>
          {level ? <LevelTag level={level} plain /> : null}
        </p>
      </div>
      {shown.length ? (
        <ul className="border-t border-border pb-[6px] text-xs">
          {shown.map((column) => {
            const target = column.type === 'relation' ? leadsTo(column.id) : undefined
            return (
              <li key={column.id} className="flex h-[26px] items-center gap-2 px-3">
                <TypeIcon type={column.type} className="shrink-0 text-fg-subtle" />
                <span className="sr-only">{t(`types.${column.type}`)}</span>
                <span className={cn('truncate', target ? 'font-medium' : 'text-fg-muted')}>
                  {column.name}
                </span>
                {target ? (
                  <span className="ml-auto flex min-w-0 shrink-[2] items-center gap-1 pl-2 text-fg-subtle">
                    <ArrowRight aria-hidden className="size-3 shrink-0" />
                    <span className="truncate">{target}</span>
                  </span>
                ) : null}
              </li>
            )
          })}
          {more ? (
            <li className="flex h-[26px] items-center px-3 pl-8.5 text-fg-subtle">
              {t('databaseMap.moreColumns', { count: more })}
            </li>
          ) : null}
        </ul>
      ) : null}
    </article>
  )
}

import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Spinner } from '@/components/ui/Spinner'
import { Viewport } from '@/features/graph/Viewport'
import { pagePaths } from '@/features/pages/paths'
import { useProjectScope } from '@/features/projects/scope'
import { ToolPage } from '@/features/shell/ToolPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { databaseKeys } from '../api'
import { DatabaseCard } from './DatabaseCard'
import { boundsOf, layoutMap, lineOf } from './mapLayout'
import type { Line, MapDatabase } from './mapLayout'

/**
 * The databases of a project on one canvas, with their columns and the relations between
 * them. It is for looking: a database opens from its name. A phone gets the same cards in a
 * column, where each relation says in words where it leads.
 */
export function DatabaseMapPage() {
  const { t } = useTranslation('databases')
  const workspace = useCurrentWorkspace()
  const project = useProjectScope()!
  const projects = useProjects(workspace.id)
  const phone = useMediaQuery(PHONE)
  usePageTitle(t('databaseMap.title'))
  const map = useQuery({
    queryKey: databaseKeys.map(project.id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/databases/map', {
          params: { path: { project_id: project.id } },
        }),
      ),
  })
  const drawing = useMemo(() => {
    if (!map.data) return null
    const databases = new Map(map.data.databases.map((database) => [database.id, database]))
    const at = layoutMap(map.data)
    return {
      databases,
      at,
      bounds: boundsOf(at.values()),
      lines: map.data.relations.map((relation) => ({
        relation,
        line: lineOf(relation, databases, at),
      })),
    }
  }, [map.data])
  const [over, setOver] = useState<string | null>(null)
  const [centerOn, setCenterOn] = useState<{ x: number; y: number; key: string } | null>(null)

  if (map.isError) return <LoadError error={map.error} onRetry={map.refetch} />
  if (!drawing || !map.data)
    return (
      <div role="status" className="grid flex-1 place-items-center py-16 text-fg-subtle">
        <Spinner className="size-5" label />
      </div>
    )
  const { databases, at, bounds, lines } = drawing
  const own = map.data.databases.filter((database) => database.project_id === project.id)
  if (!own.length)
    return (
      <div className="p-6 sm:p-10">
        <EmptyState
          titleAs="h2"
          title={t('databaseMap.emptyTitle')}
          description={t('databaseMap.emptyBody')}
          actions={
            <Button asChild>
              <Link to={paths.project(workspace.slug, project.slug)}>{t('databaseMap.back')}</Link>
            </Button>
          }
        />
      </div>
    )

  // Where each relation leads, from both of its ends.
  const leads = new Map<string, string>()
  for (const relation of map.data.relations) {
    const title = (id: string) => databases.get(id)!.title || t('untitled')
    leads.set(`${relation.database_id}.${relation.property_id}`, title(relation.to_database_id))
    if (relation.to_property_id)
      leads.set(
        `${relation.to_database_id}.${relation.to_property_id}`,
        title(relation.database_id),
      )
  }
  const card = (database: MapDatabase) => {
    const other =
      database.project_id === project.id
        ? undefined
        : projects.data?.find((item) => item.id === database.project_id)
    return {
      workspace,
      project,
      database,
      place: database.project_id === project.id ? undefined : (other?.name ?? ''),
      href: pagePaths.page(workspace.slug, (other ?? project).slug, database.id),
      leadsTo: (propertyId: string) => leads.get(`${database.id}.${propertyId}`),
    }
  }
  const header = (
    <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 pt-4 pb-3 sm:px-8">
      <h2 className="text-sm font-semibold">{t('databaseMap.title')}</h2>
      <p className="text-xs text-fg-subtle">
        {t('databaseMap.count', { count: own.length })}
        {map.data.has_more ? ` ${t('databaseMap.more')}` : ''}
      </p>
    </div>
  )

  if (phone)
    return (
      <ToolPage mode="scroll">
        {header}
        <ul className="grid gap-3 px-4 pb-24">
          {map.data.databases.map((database) => (
            <li key={database.id}>
              <DatabaseCard {...card(database)} />
            </li>
          ))}
        </ul>
      </ToolPage>
    )

  const near = new Set(
    lines.flatMap(({ relation }) =>
      relation.database_id === over || relation.to_database_id === over
        ? [relation.database_id, relation.to_database_id]
        : [],
    ),
  )
  return (
    <ToolPage mode="fixed">
      {header}
      <Viewport
        label={t('databaseMap.canvas', { name: project.name })}
        bounds={bounds}
        fitKey={map.data.databases.map((database) => database.id).join()}
        minFitZoom={0.7}
        surface="canvas"
        centerOn={centerOn}
        className="border-t border-border bg-subtle"
      >
        {(view) => (
          // Clipped, not scrolled, so that moving to a card with the keyboard never shifts it.
          <div data-surface="canvas" className="absolute inset-0 overflow-clip">
            <div
              className="pointer-events-none absolute top-0 left-0 origin-top-left"
              style={{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.k})` }}
            >
              <svg aria-hidden className="absolute top-0 left-0 size-px overflow-visible">
                {lines.map(({ relation, line }) => (
                  <RelationLine
                    key={`${relation.database_id}.${relation.property_id}`}
                    line={line}
                    both={relation.to_property_id !== null}
                    look={
                      over === null || !near.size
                        ? 'plain'
                        : relation.database_id === over || relation.to_database_id === over
                          ? 'strong'
                          : 'faint'
                    }
                  />
                ))}
              </svg>
              {map.data.databases.map((database) => {
                const box = at.get(database.id)!
                return (
                  <div
                    key={database.id}
                    className={cn(
                      'absolute transition-opacity duration-(--duration-fast)',
                      over !== null && near.size > 0 && !near.has(database.id) && 'opacity-45',
                    )}
                    style={{ left: box.x, top: box.y, width: box.width, height: box.height }}
                  >
                    <DatabaseCard
                      {...card(database)}
                      className="h-full"
                      onHover={(on) =>
                        setOver((current) =>
                          on ? database.id : current === database.id ? null : current,
                        )
                      }
                      onFocus={(event) => {
                        // Reached with the keyboard, perhaps outside the view.
                        if (event.target.matches(':focus-visible'))
                          setCenterOn({
                            x: box.x + box.width / 2,
                            y: box.y + box.height / 2,
                            key: `${database.id}:${event.timeStamp}`,
                          })
                      }}
                    />
                  </div>
                )
              })}
            </div>
          </div>
        )}
      </Viewport>
    </ToolPage>
  )
}

/** The head of a line, pointing into the card it touches. */
const headOf = ({ x, y, side }: Line['to']) => `M${x} ${y}l${side * 7} -4v8z`

function RelationLine({
  line,
  both,
  look,
}: {
  line: Line
  both: boolean
  look: 'plain' | 'strong' | 'faint'
}) {
  return (
    <g
      className={cn(
        'transition-opacity duration-(--duration-fast)',
        look === 'strong' ? 'text-secondary' : 'text-fg-subtle',
        look === 'faint' && 'opacity-30',
      )}
      fill="currentColor"
      stroke="currentColor"
    >
      <path d={line.path} fill="none" strokeWidth={look === 'strong' ? 2 : 1.25} />
      <path d={headOf(line.to)} stroke="none" />
      {both ? (
        <path d={headOf(line.from)} stroke="none" />
      ) : (
        <circle cx={line.from.x} cy={line.from.y} r={3} stroke="none" />
      )}
    </g>
  )
}

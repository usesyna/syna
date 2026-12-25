import { useQuery } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { formatRelative } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { AgentGuideSection, useAgentGuide } from '../../AgentGuideSection'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Item, Items, LineFailed, touch, useAccessTo } from '../pieces'

export function ServerGuideLine() {
  return useAccessTo('server.guide') === 'hidden' ? null : <Guide />
}

function Guide() {
  const { t } = useTranslation('settings')
  const guide = useAgentGuide({ kind: 'instance' })
  if (guide.isError && !guide.data) return <LineFailed id="server.guide" query={guide} />
  const count = guide.data?.markdown.split('\n').filter((line) => line.trim()).length
  return (
    <Line
      id="server.guide"
      full
      value={
        count === undefined
          ? undefined
          : count
            ? t('serverAgents.guide.value', { count })
            : t('serverAgents.guide.none')
      }
    >
      <div className="grid grid-cols-[minmax(0,1fr)] gap-6">
        <AgentGuideSection scope={{ kind: 'instance' }} editable standalone />
        <ProjectGuides />
      </div>
    </Line>
  )
}

/** The projects with instructions of their own, among those the person can open. */
function ProjectGuides() {
  const { t, i18n } = useTranslation('settings')
  const projects = useQuery({
    queryKey: ['agent-guide', 'projects'],
    queryFn: (): Promise<Schemas['AgentGuideProject'][]> =>
      unwrap(api.GET('/api/v1/instance/agent-guide/projects')),
  })
  const title = t('serverAgents.guide.projects')
  return (
    <div>
      <h3 className="text-sm font-semibold">{title}</h3>
      {projects.isPending ? (
        <Skeleton className="mt-2 h-11" />
      ) : projects.isError ? (
        <LoadError
          error={projects.error}
          onRetry={() => void projects.refetch()}
          className="p-0 sm:p-0"
        />
      ) : projects.data.length ? (
        <Items label={title}>
          {projects.data.map((project) => (
            <Item
              key={project.project_id}
              title={project.project_name}
              sub={[
                project.workspace_name,
                project.edited_at
                  ? t('serverAgents.guide.changed', {
                      when: formatRelative(project.edited_at, i18n.language),
                    })
                  : null,
              ]
                .filter(Boolean)
                .join(', ')}
              end={
                <Button asChild size="sm" variant="ghost" className={touch}>
                  <Link
                    to={settingsPaths.project(
                      project.workspace_slug,
                      project.project_slug,
                      'project.guide',
                    )}
                    aria-label={t('serverAgents.guide.openNamed', { name: project.project_name })}
                  >
                    {t('serverAgents.guide.open')}
                  </Link>
                </Button>
              }
            />
          ))}
        </Items>
      ) : (
        <Help className="mt-1">{t('serverAgents.guide.noProjects')}</Help>
      )}
    </div>
  )
}

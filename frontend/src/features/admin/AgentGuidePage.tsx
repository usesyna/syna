import { useQuery } from '@tanstack/react-query'
import { ArrowRight } from 'lucide-react'
import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { iconSm } from '@/components/ui/icon'
import { AgentGuideSection } from '@/features/settings/AgentGuideSection'
import { formatNumber, formatRelative } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { AdminPage } from './AdminPage'

type ProjectGuide = Schemas['AgentGuideProject']

/**
 * What every agent connected to the server reads first: the base guide of Syna, then the
 * guide of the instance, and the projects that add one of their own.
 */
export function AgentGuidePage() {
  const { t } = useTranslation('settings')
  return (
    <AdminPage title={t('shell.server.agents')} lead={t('shell.lead.server.agents')}>
      <AgentGuideSection scope={{ kind: 'instance' }} editable standalone />
      <ProjectGuides />
    </AdminPage>
  )
}

/** The projects with a guide of their own, among those the admin can open. */
function ProjectGuides() {
  const { t, i18n } = useTranslation('settings')
  const titleId = useId()
  const projects = useQuery({
    queryKey: ['agent-guide', 'projects'],
    queryFn: (): Promise<ProjectGuide[]> =>
      unwrap(api.GET('/api/v1/instance/agent-guide/projects')),
  })
  return (
    <section aria-labelledby={titleId} className="mt-12 grid gap-3">
      <h2 id={titleId} className="font-display text-xl font-semibold tracking-heading">
        {t('agentGuide.projects.title')}
      </h2>
      <p className="max-w-(--measure) text-sm text-fg-muted">{t('agentGuide.projects.help')}</p>
      {projects.isPending ? (
        <ListLoading rows={2} />
      ) : projects.isError ? (
        <LoadError error={projects.error} onRetry={() => void projects.refetch()} />
      ) : projects.data.length === 0 ? (
        <p className="text-sm text-fg-subtle">{t('agentGuide.projects.none')}</p>
      ) : (
        <ul className="divide-y divide-border rounded-md border border-border bg-surface">
          {projects.data.map((project) => (
            <li key={project.project_id}>
              <Link
                to={`${settingsPaths.project(project.workspace_slug, project.project_slug)}#agent-guide`}
                aria-label={t('agentGuide.projects.open', {
                  name: project.project_name,
                  workspace: project.workspace_name,
                })}
                className="group flex items-center gap-3 px-4 py-3 hover:bg-subtle focus-visible:bg-subtle"
              >
                <span className="grid min-w-0 flex-1 gap-0.5">
                  <span className="truncate font-medium">{project.project_name}</span>
                  <span className="truncate text-xs text-fg-muted">
                    {[
                      project.workspace_name,
                      t('agentGuide.characters', {
                        count: project.length,
                        formatted: formatNumber(project.length, i18n.language),
                      }),
                      project.edited_at
                        ? t('agentGuide.projects.changed', {
                            when: formatRelative(project.edited_at, i18n.language),
                          })
                        : null,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                </span>
                <ArrowRight
                  aria-hidden
                  className={`${iconSm} text-fg-subtle transition-transform group-hover:translate-x-0.5`}
                />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

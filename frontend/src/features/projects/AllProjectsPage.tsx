import { useQueries } from '@tanstack/react-query'
import { FolderPlus, Folders, Lock } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { isAdminRole, useLevels, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { DotSeparator } from '@/components/ui/Citation'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconXs } from '@/components/ui/icon'
import { canEditIn } from '@/features/pages/roles'
import { reviewKeys } from '@/features/review/api'
import {
  TopBarSlot,
  useCurrentWorkspace,
  useDestinationPicker,
  usePageTitle,
} from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { CreateProjectDialog } from './CreateProjectDialog'

/** `projects`: the projects this person can reach, and a new one for those who may create it. */
export function AllProjectsPage() {
  const { t } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const projects = useProjects(workspace.id)
  const [creating, setCreating] = useState(false)
  const pick = useDestinationPicker()
  const startProject = () => (pick ? pick('project') : setCreating(true))
  // Projects are created by the workspace's owners and admins.
  const canCreate = isAdminRole(workspace.role)
  const reviewed = (projects.data ?? []).filter(canEditIn)
  const counts = useQueries({
    queries: reviewed.map((project) => ({
      queryKey: reviewKeys.count(workspace.id, project.id),
      queryFn: async () =>
        (
          await unwrap(
            api.GET('/api/v1/memory/review/count', {
              params: { query: { workspace_id: workspace.id, project_id: project.id } },
            }),
          )
        ).count,
      staleTime: 30_000,
    })),
  })
  const waiting = new Map(reviewed.map((project, index) => [project.id, counts[index]?.data]))
  usePageTitle(t('all.title'))

  return (
    <div className="px-4 pt-6 pb-16 sm:px-8">
      {canCreate ? (
        <TopBarSlot slot="actions">
          <Button variant="primary" size="sm" onClick={startProject}>
            <FolderPlus aria-hidden />
            {t('all.create')}
          </Button>
        </TopBarSlot>
      ) : null}
      <h2 className="sr-only">{t('tabs.overview')}</h2>
      <div className="max-w-200">
        {projects.isPending ? (
          <ListLoading rows={3} />
        ) : projects.isError ? (
          <LoadError error={projects.error} onRetry={projects.refetch} className="p-0 sm:p-0" />
        ) : projects.data.length === 0 ? (
          <EmptyState
            icon={Folders}
            titleAs="h3"
            title={t('all.emptyTitle')}
            description={canCreate ? t('all.emptyBody') : t('all.emptyBodyMember')}
            actions={
              canCreate ? (
                <Button variant="primary" onClick={startProject}>
                  <FolderPlus aria-hidden />
                  {t('all.create')}
                </Button>
              ) : undefined
            }
          />
        ) : (
          <ul aria-label={t('all.title')} className="border-t border-border">
            {projects.data.map((project) => (
              <ProjectRow key={project.id} project={project} waiting={waiting.get(project.id)} />
            ))}
          </ul>
        )}
      </div>
      {canCreate ? (
        <CreateProjectDialog
          workspace={workspace}
          workspaceLabel={label}
          open={creating}
          onOpenChange={setCreating}
        />
      ) : null}
    </div>
  )
}

function ProjectRow({ project, waiting }: { project: Project; waiting: number | undefined }) {
  const { t } = useTranslation('projects')
  const workspace = useCurrentWorkspace()
  const isPersonal = workspace.kind === 'personal'
  const level = useLevels(isPersonal ? undefined : workspace.id).data?.find(
    (item) => item.rank === project.default_level_rank,
  )
  // Only what differs from a project's defaults: private, facts held for review, the level.
  const notes = [
    !isPersonal && project.visibility === 'private' ? (
      <span key="private" className="inline-flex items-center gap-1">
        <Lock aria-hidden className={iconXs} />
        {t('home.private')}
      </span>
    ) : null,
    project.fact_review_mode === 'queue' ? <span key="queue">{t('home.queue')}</span> : null,
    level ? <LevelTag key="level" level={level} plain /> : null,
  ].filter((note) => note !== null)
  return (
    <li className="group/row relative flex items-center gap-3 border-b border-border py-3.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle has-[a:focus-visible]:bg-subtle sm:px-2">
      <Avatar name={project.name} icon={project.icon} shape="square" size="lg" decorative />
      <div className="min-w-0 flex-1">
        <p className="flex min-w-0 items-center gap-2">
          <Link
            to={paths.project(workspace.slug, project.slug)}
            className="truncate font-semibold text-fg outline-none after:absolute after:inset-0 after:content-[''] focus-visible:after:shadow-[inset_2px_0_0_var(--color-focus)]"
          >
            {project.name}
          </Link>
          {project.is_default ? <Badge>{t('all.default')}</Badge> : null}
        </p>
        {notes.length ? (
          <p className="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-none text-fg-subtle">
            {notes.flatMap((note, index) =>
              index === 0 ? [note] : [<DotSeparator key={`dot-${index}`} />, note],
            )}
          </p>
        ) : null}
      </div>
      {waiting ? (
        // Above the row's link, so it opens the project's review inbox directly.
        <Link
          to={paths.projectTab(workspace.slug, project.slug, 'review')}
          className="relative z-1 shrink-0 rounded-sm px-1.5 py-1 text-xs font-semibold text-secondary-text tabular-nums underline-offset-2 hover:underline focus-visible:shadow-focus focus-visible:outline-none"
        >
          {t('all.toReview', { count: waiting })}
        </Link>
      ) : null}
    </li>
  )
}

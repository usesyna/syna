import { FolderPlus, Globe, Lock, ShieldCheck, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels, useProjects } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { StackedField, StackedItem, StackedList } from '@/components/StackedList'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/Table'
import { CreateProjectDialog } from '@/features/projects/CreateProjectDialog'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { SettingsPage } from './SettingsPage'

export function ProjectsPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const projects = useProjects(workspace.id)
  const narrow = useMediaQuery(NARROW_SCREEN)
  const [creating, setCreating] = useState(false)

  return (
    <SettingsPage
      title={t('projects.title')}
      lead={t('projects.lead')}
      actions={
        <Button variant="primary" onClick={() => setCreating(true)}>
          <FolderPlus aria-hidden />
          {t('projects.create')}
        </Button>
      }
    >
      {projects.isPending ? (
        <ListLoading rows={3} />
      ) : projects.isError ? (
        <LoadError error={projects.error} onRetry={projects.refetch} className="p-0 sm:p-0" />
      ) : narrow ? (
        <StackedList>
          {projects.data.map((project) => (
            <StackedItem key={project.id} title={<ProjectLink project={project} />}>
              <StackedField label={t('projects.visibility')}>
                <Visibility project={project} />
              </StackedField>
              <StackedField label={t('projects.level')}>
                <DefaultLevel project={project} />
              </StackedField>
              <StackedField label={t('projects.review')}>
                <ReviewMode project={project} />
              </StackedField>
            </StackedItem>
          ))}
        </StackedList>
      ) : (
        <div className="relative overflow-x-auto">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>{t('projects.name')}</TableHead>
                <TableHead>{t('projects.visibility')}</TableHead>
                <TableHead>{t('projects.level')}</TableHead>
                <TableHead>{t('projects.review')}</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {projects.data.map((project) => (
                <TableRow key={project.id}>
                  <TableCell>
                    <ProjectLink project={project} />
                  </TableCell>
                  <TableCell>
                    <Visibility project={project} />
                  </TableCell>
                  <TableCell>
                    <DefaultLevel project={project} />
                  </TableCell>
                  <TableCell>
                    <ReviewMode project={project} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
      <CreateProjectDialog
        workspace={workspace}
        workspaceLabel={label}
        open={creating}
        onOpenChange={setCreating}
      />
    </SettingsPage>
  )
}

function ProjectLink({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  return (
    <span className="inline-flex items-center gap-2">
      <Link
        to={paths.projectSettings(workspace.slug, project.slug)}
        className="font-semibold text-fg underline-offset-2 hover:underline"
      >
        {project.name}
      </Link>
      {project.is_default ? <Badge>{t('projects.default')}</Badge> : null}
    </span>
  )
}

export function Visibility({ project }: { project: Pick<Project, 'visibility'> }) {
  const { t } = useTranslation('settings')
  return project.visibility === 'private' ? (
    <span className="inline-flex items-center gap-1.5">
      <Lock aria-hidden className="text-fg-subtle" />
      {t('projects.private')}
    </span>
  ) : (
    <span className="inline-flex items-center gap-1.5">
      <Globe aria-hidden className="text-fg-subtle" />
      {t('projects.everyone')}
    </span>
  )
}

function DefaultLevel({ project }: { project: Project }) {
  const workspace = useCurrentWorkspace()
  const level = useLevels(workspace.id).data?.find(
    (item) => item.rank === project.default_level_rank,
  )
  return level ? <LevelTag level={level} /> : null
}

function ReviewMode({ project }: { project: Project }) {
  const { t } = useTranslation('settings')
  return project.fact_review_mode === 'queue' ? (
    <span className="inline-flex items-center gap-1.5">
      <ShieldCheck aria-hidden className="text-fg-subtle" />
      {t('projects.queue')}
    </span>
  ) : (
    <span className="inline-flex items-center gap-1.5">
      <Sparkles aria-hidden className="text-fg-subtle" />
      {t('projects.auto')}
    </span>
  )
}

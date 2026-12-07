import { ChevronRight, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, Outlet, useParams } from 'react-router'
import { isAdminRole, useProjects, useWorkspaces } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { iconSm } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { TwoStepConfirmProvider } from '@/features/account/confirmation'
import { WorkspaceTemplatesSection } from '@/features/projects/ProjectTemplates'
import { ProjectScopeContext } from '@/features/projects/scope'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { settingsPaths } from '@/lib/paths'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { AgentGuideSection } from '../AgentGuideSection'
import { ProjectPageDisplay } from '../PageDisplaySettings'
import { ProjectSettingsBody } from '../ProjectSettingsPage'
import { ReadOnlyBadge, useSettingsFrame, WorkspaceEyebrow } from './frame'
import { lastSettingsPage, rememberRecentProject } from './memory'
import { ProjectView } from './ReadOnlyViews'
import { normalise, projectAccess, showsProjects } from './registry'
import { projectLists, SettingsHome } from './SettingsIndex'

/** `/settings`: the grouped list on a phone; on a wider screen, the page of Settings seen last. */
export function SettingsIndexRoute() {
  const phone = useMediaQuery(PHONE)
  const workspace = useCurrentWorkspace()
  if (phone) return <SettingsHome appWorkspace={workspace} />
  const last = lastSettingsPage()
  const to = last && last !== settingsPaths.root ? last : settingsPaths.you('profile')
  return <Navigate to={to} replace />
}

/** A page that applies only to the person: its title, where it lives and who it applies to. */
export function YouFrame() {
  const { t } = useTranslation('settings')
  const frame = useSettingsFrame()
  const place = frame?.place
  if (!place || place.scope !== 'you') return <Outlet />
  if (place.section === 'tokens') return <Outlet />
  return (
    <Page
      eyebrow={frame.eyebrow}
      title={t(`shell.you.${place.section}`)}
      lead={t(`shell.lead.you.${place.section}`)}
      below={frame.scope}
    >
      {/* Creating a token and changing the password may ask for a code: one dialog serves both. */}
      <TwoStepConfirmProvider>
        <Outlet />
      </TwoStepConfirmProvider>
    </Page>
  )
}

function ListRow({
  to,
  icon,
  name,
  meta,
  end,
}: {
  to: string
  icon: ReactNode
  name: ReactNode
  meta?: ReactNode
  end?: ReactNode
}) {
  return (
    <li>
      <Link
        to={to}
        className="flex min-h-12 items-center gap-3 border-b border-border py-2 text-sm transition-colors duration-(--duration-fast) hover:bg-glass-hover"
      >
        <span className="grid size-7 shrink-0 place-items-center">{icon}</span>
        <span className="grid min-w-0 flex-1 leading-tight">
          <span className="truncate font-semibold">{name}</span>
          {meta ? <span className="truncate text-xs text-fg-subtle">{meta}</span> : null}
        </span>
        {end ? <span className="shrink-0 text-xs text-fg-subtle">{end}</span> : null}
        <ChevronRight aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
      </Link>
    </li>
  )
}

/** `/settings/w`: every workspace of the person, with a filter; picking one opens its settings. */
export function SpacesPage() {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const label = useWorkspaceLabel()
  const phone = useMediaQuery(PHONE)
  const workspaces = useWorkspaces()
  const [filter, setFilter] = useState('')
  const words = normalise(filter).trim()
  const listed = workspaces.filter(
    (workspace) => !words || normalise(label(workspace)).includes(words),
  )
  return (
    <Page
      title={t('shell.spaces.title')}
      lead={t('shell.spaces.lead')}
      actions={
        <Button asChild size="sm">
          <Link to={settingsPaths.trash}>
            <Trash2 aria-hidden />
            {t('trash.title')}
          </Link>
        </Button>
      }
    >
      <SearchField
        label={t('shell.filterWorkspaces', { count: workspaces.length })}
        placeholder={t('shell.filterWorkspaces', { count: workspaces.length })}
        value={filter}
        onValueChange={setFilter}
      />
      {listed.length ? (
        <ul className="mt-3 border-t border-border">
          {listed.map((workspace) => (
            <ListRow
              key={workspace.id}
              to={
                phone
                  ? `${settingsPaths.root}?w=${encodeURIComponent(workspace.slug)}`
                  : settingsPaths.workspace(workspace.slug)
              }
              icon={
                <Avatar
                  name={label(workspace)}
                  icon={workspace.icon}
                  size="md"
                  shape="square"
                  decorative
                />
              }
              name={label(workspace)}
              meta={tCommon(`roles.${workspace.role}`)}
            />
          ))}
        </ul>
      ) : (
        <p className="mt-4 text-sm text-fg-muted">
          {t('shell.noWorkspace', { query: filter.trim() })}
        </p>
      )}
    </Page>
  )
}

/** `/settings/w/<workspace>/projects`: its projects, the ones the person changes first. */
export function ProjectsListPage() {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()
  const projects = useProjects(showsProjects(workspace) ? workspace.id : undefined)
  const [filter, setFilter] = useState('')
  const [readOnly, setReadOnly] = useState(false)
  if (!showsProjects(workspace))
    return <Navigate to={settingsPaths.workspace(workspace.slug)} replace />
  const name = label(workspace)
  const lists = projectLists(projects.data ?? [], filter, i18n.language)
  const row = (project: (typeof lists.all)[number]) => (
    <ListRow
      key={project.id}
      to={settingsPaths.project(workspace.slug, project.slug)}
      icon={<Avatar name={project.name} icon={project.icon} size="md" shape="square" decorative />}
      name={project.name}
      end={projectAccess(project) === 'edit' ? undefined : t('shell.readOnly')}
    />
  )
  return (
    <Page
      eyebrow={<WorkspaceEyebrow workspace={workspace} />}
      title={t('shell.projectsPage.title', { name })}
      lead={workspace.kind === 'personal' ? undefined : t('shell.projectsPage.lead')}
    >
      {projects.isPending ? (
        <ListLoading rows={4} />
      ) : projects.isError ? (
        <LoadError
          error={projects.error}
          onRetry={() => void projects.refetch()}
          className="p-0 sm:p-0"
        />
      ) : (
        <>
          <div className="grid gap-3">
            <SearchField
              label={t('shell.filterProjects', { count: lists.all.length })}
              placeholder={t('shell.filterProjects', { count: lists.all.length })}
              value={filter}
              onValueChange={setFilter}
            />
            {lists.readOnlyTotal ? (
              <Switch
                checked={readOnly}
                onCheckedChange={setReadOnly}
                label={t('shell.showReadOnly', { count: lists.readOnlyTotal })}
                className="text-sm text-fg-muted"
              />
            ) : null}
          </div>
          <ul className="mt-3 border-t border-border">{lists.editable.map(row)}</ul>
          {readOnly && lists.readOnly.length ? (
            <>
              <p className="mt-6 text-xs font-semibold text-fg-subtle">
                {t('shell.readOnlyGroup')}
              </p>
              <ul className="mt-1 border-t border-border">{lists.readOnly.map(row)}</ul>
            </>
          ) : null}
          {!lists.editable.length && !(readOnly && lists.readOnly.length) ? (
            <p className="mt-4 text-sm text-fg-muted">
              {filter.trim()
                ? t('shell.noProjectMatch', { query: filter.trim() })
                : t('shell.noManageable', { name })}{' '}
              {lists.readOnly.length && !readOnly ? (
                <button
                  type="button"
                  onClick={() => setReadOnly(true)}
                  className="cursor-pointer font-semibold text-secondary-text hover:underline"
                >
                  {t('shell.showThem')}
                </button>
              ) : null}
            </p>
          ) : null}
        </>
      )}
      {isAdminRole(workspace.role) ? (
        <WorkspaceTemplatesSection key={workspace.id} workspaceId={workspace.id} />
      ) : null}
    </Page>
  )
}

/** `/settings/w/<workspace>/p/<project>`: a project's settings, for whoever opens it. */
export function ProjectSettingsFrame() {
  const { t } = useTranslation('settings')
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()
  const frame = useSettingsFrame()
  const projects = useProjects(showsProjects(workspace) ? workspace.id : undefined)
  const project = projects.data?.find((item) => item.slug === slug)
  useEffect(() => {
    if (project) rememberRecentProject(workspace.slug, project.slug)
  }, [project, workspace.slug])

  if (!showsProjects(workspace)) return <NotFoundPage />
  if (projects.isPending) return <ListLoading rows={4} />
  if (projects.isError) {
    return <LoadError error={projects.error} onRetry={() => void projects.refetch()} />
  }
  if (!project) return <NotFoundPage />
  const editable = projectAccess(project) === 'edit'
  return (
    <ProjectScopeContext.Provider value={project}>
      <Page
        eyebrow={frame?.eyebrow}
        title={t('shell.projectSettings', { name: project.name })}
        actions={editable ? undefined : <ReadOnlyBadge />}
        lead={
          workspace.kind === 'personal'
            ? t('project.personalLead')
            : t('shell.lead.project', { name: project.name, workspace: label(workspace) })
        }
        below={frame?.scope}
      >
        {editable ? (
          <div className="grid">
            <ProjectSettingsBody project={project} />
          </div>
        ) : (
          <>
            <ProjectView workspace={workspace} project={project} />
            <ProjectPageDisplay workspace={workspace} project={project} editable={false} />
            <AgentGuideSection
              key={`guide-${project.id}`}
              scope={{ kind: 'project', projectId: project.id }}
              editable={false}
            />
          </>
        )}
      </Page>
    </ProjectScopeContext.Provider>
  )
}

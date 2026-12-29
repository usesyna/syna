import { ArrowLeft, BookText, Copy, Ellipsis, FileArchive, Trash2 } from 'lucide-react'
import { createContext, useContext, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, NavLink, Outlet, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { Count } from '@/components/ui/Badge'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { navTabClasses } from '@/components/ui/Tabs'
import { canEditIn } from '@/features/pages/roles'
import { useRefusal } from '@/features/projects/scope'
import { columnClass } from '@/features/shell/column'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { Skill } from './api'
import { useRestoreSkill, useSkill, useTrashSkill } from './api'
import { ImportZipDialog } from './ImportZipDialog'
import { SkillRefusal, StateMark, useSkillError } from './parts'
import { skillPaths } from './paths'
import { DuplicateDialog } from './SkillsPage'

interface SkillScope {
  skill: Skill
  project: Project
  workspace: Workspace
}

const SkillContext = createContext<SkillScope | null>(null)

/** The skill open in the address, with its project and workspace. */
export function useSkillScope(): SkillScope {
  const scope = useContext(SkillContext)
  if (!scope) throw new Error('useSkillScope must be used inside a skill page')
  return scope
}

/**
 * `p/:project/skills/:skillId`: the skill's name and state above its draft, its
 * review, its versions and its usage. Whoever cannot read it gets the same page
 * as for something that does not exist.
 */
export function SkillLayout() {
  const { t } = useTranslation('skills')
  const { t: shell } = useTranslation('shell')
  const { project: slug, skillId } = useParams()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const project = projects.data?.find((item) => item.slug === slug)
  const skill = useSkill(project ? skillId : undefined)
  // A tab whose read was refused: the skill, cached as it may be, is not found until the
  // next navigation and a fresh read of it that succeeds.
  const { refused, refuse } = useRefusal(skill)
  const status =
    projects.isPending || (project && skill.isPending)
      ? 'loading'
      : projects.isError
        ? 'error'
        : !project || refused || isApiError(skill.error, 404) || isApiError(skill.error, 403)
          ? 'gone'
          : skill.isError
            ? 'error'
            : !skill.data || skill.data.project_id !== project.id
              ? 'gone'
              : 'ok'
  // The name is shown only once the skill is known to belong to the project in the address.
  usePageTitle(
    ...(status === 'gone'
      ? [shell('notFound.title')]
      : project
        ? [
            { label: project.name, href: paths.project(workspace.slug, project.slug) },
            { label: t('title'), href: skillPaths.list(workspace.slug, project.slug) },
            status === 'ok' ? (skill.data?.name ?? '') : '',
          ]
        : []),
  )

  if (status === 'loading') return <SkillSkeleton />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (status === 'error') return <LoadError error={skill.error} onRetry={skill.refetch} />
  if (status !== 'ok' || !project || !skill.data) return <NotFoundPage />

  return (
    <SkillContext.Provider value={{ skill: skill.data, project, workspace }}>
      <div className={cn('flex min-h-full flex-col', columnClass)}>
        <SkillHeader skill={skill.data} project={project} workspace={workspace} onGone={refuse} />
        <div className="flex-1">
          <SkillRefusal.Provider value={refuse}>
            <Outlet />
          </SkillRefusal.Provider>
        </div>
      </div>
    </SkillContext.Provider>
  )
}

function SkillHeader({
  skill,
  project,
  workspace,
  onGone,
}: {
  skill: Skill
  project: Project
  workspace: Workspace
  onGone: () => void
}) {
  const { t } = useTranslation('skills')
  const [duplicating, setDuplicating] = useState(false)
  const [importing, setImporting] = useState(false)
  const trash = useTrashSkill()
  const restore = useRestoreSkill()
  const toast = useToast()
  const skillError = useSkillError()
  const editor = canEditIn(project)
  const proposal = skill.open_proposal
  const base = [workspace.slug, project.slug, skill.id] as const
  const tabs = [
    { to: skillPaths.skill(...base), label: t('tabs.draft'), end: true },
    ...(proposal
      ? [
          {
            to: skillPaths.review(...base),
            label: t('tabs.review'),
            count: proposal.state === 'in_review' ? 1 : 0,
          },
        ]
      : []),
    { to: skillPaths.versions(...base), label: t('tabs.versions') },
    { to: skillPaths.usage(...base), label: t('tabs.usage') },
  ]

  return (
    <div className="shrink-0 px-4 pt-4 sm:px-8 sm:pt-6">
      <Link
        to={skillPaths.list(workspace.slug, project.slug)}
        className="inline-flex items-center gap-1 text-sm text-fg-subtle hover:text-fg"
      >
        <ArrowLeft aria-hidden className={iconSm} />
        {t('header.back', { project: project.name })}
      </Link>
      <header className="mt-3 flex flex-wrap items-start gap-x-6 gap-y-2">
        <div className="min-w-0 flex-1 basis-80">
          <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="flex min-w-0 items-center gap-2 font-display text-2xl leading-tight font-bold tracking-display">
              <BookText aria-hidden className="size-5 shrink-0 text-fg-subtle" />
              <span className="truncate">{skill.name}</span>
            </h1>
            <code className="font-mono text-sm text-fg-subtle">{skill.slug}</code>
          </div>
          {skill.description ? (
            <p className="mt-1 line-clamp-2 max-w-(--measure) text-sm text-fg-muted">
              {skill.description}
            </p>
          ) : null}
        </div>
        <div className="flex items-center gap-3 text-sm">
          <span className="text-fg-muted">
            {skill.suspended ? (
              <StateMark tone="changes">{t('state.suspended')}</StateMark>
            ) : skill.published_number ? (
              <StateMark tone="published">
                {t('header.published', { number: skill.published_number })}
              </StateMark>
            ) : (
              t('state.neverPublished')
            )}
          </span>
          {editor && !skill.trashed_at ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton
                  variant="ghost"
                  size="sm"
                  label={t('header.more')}
                  icon={<Ellipsis aria-hidden />}
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem
                  icon={<FileArchive aria-hidden />}
                  onSelect={() => setImporting(true)}
                >
                  {t('import.actionVersion')}
                </DropdownMenuItem>
                <DropdownMenuItem icon={<Copy aria-hidden />} onSelect={() => setDuplicating(true)}>
                  {t('duplicate.action')}
                </DropdownMenuItem>
                <DropdownMenuItem
                  danger
                  icon={<Trash2 aria-hidden />}
                  onSelect={() =>
                    trash.mutate(skill.id, {
                      onError: (error) => toast({ tone: 'error', title: skillError(error) }),
                    })
                  }
                >
                  {t('list.trash')}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </div>
      </header>
      {skill.trashed_at ? (
        <div
          role="status"
          className="mt-4 flex flex-wrap items-center gap-3 rounded-md border border-border bg-subtle px-4 py-3 text-sm"
        >
          <Trash2 aria-hidden className={`${iconSm} text-fg-subtle`} />
          <span className="flex-1">{t('header.trashed')}</span>
          {editor ? (
            <Button
              size="sm"
              variant="primary"
              loading={restore.isPending}
              onClick={() =>
                restore.mutate(skill.id, {
                  onError: (error) => toast({ tone: 'error', title: skillError(error) }),
                })
              }
            >
              {t('header.restore')}
            </Button>
          ) : null}
        </div>
      ) : null}
      <nav
        aria-label={t('tabs.label', { name: skill.name })}
        className="mt-4 flex gap-5 overflow-x-auto border-b border-border [scrollbar-width:none] max-sm:-mx-4 max-sm:px-4 [&::-webkit-scrollbar]:hidden"
      >
        {tabs.map((tab) => (
          <NavLink key={tab.to} to={tab.to} end={tab.end} className={navTabClasses}>
            {tab.label}
            {'count' in tab && tab.count ? <Count value={tab.count} /> : null}
          </NavLink>
        ))}
      </nav>
      {editor && !skill.trashed_at ? (
        <ImportZipDialog
          open={importing}
          onOpenChange={setImporting}
          workspace={workspace}
          project={project}
          skill={skill}
          onGone={onGone}
        />
      ) : null}
      {duplicating ? (
        <DuplicateDialog
          skill={skill}
          workspace={workspace}
          project={project}
          onClose={() => setDuplicating(false)}
        />
      ) : null}
    </div>
  )
}

function SkillSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className={cn('grid gap-4 px-4 pt-4 sm:px-8 sm:pt-6', columnClass)}>
      <span className="sr-only">{t('ui.loading')}</span>
      <Skeleton className="h-4 w-32" />
      <Skeleton className="h-7 w-64" />
      <Skeleton className="h-4 w-full max-w-120" />
    </div>
  )
}

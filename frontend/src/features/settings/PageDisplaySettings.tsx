import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, ChevronRight, FileText } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useLocation } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, queryKeys, useInstance, useProjects } from '@/api/hooks'
import type { Me, Project, Workspace } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import type { SegmentedOption } from '@/components/ui/SegmentedControl'
import { databaseKeys } from '@/features/databases/api'
import { pageKeys } from '@/features/pages/api'
import { PageIcon } from '@/features/pages/PageIcon'
import {
  displayChoice,
  displayFromChoice,
  displayOptions,
  pageDisplayFields,
  useDisplayName,
} from '@/features/pages/page/display'
import type { DisplayValue, PageDisplayField } from '@/features/pages/page/display'
import { pagePaths } from '@/features/pages/paths'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { settingsPaths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { SettingsPage } from './SettingsPage'
import { ReadOnlyBadge } from './shell/frame'

const BATCH_SIZE = 25

export function WorkspacePagesSettingsPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const name = useWorkspaceLabel()(workspace)
  const editable = isAdminRole(workspace.role)
  const projects = useProjects(workspace.id)
  const overridden = projects.data?.filter((project) =>
    pageDisplayFields.some((field) => project.page_display?.[field] != null),
  )

  return (
    <SettingsPage
      title={t('shell.workspace.pages')}
      lead={t('shell.lead.workspace.pages', { name })}
      actions={
        editable ? (
          <span className="inline-flex items-center gap-1.5 text-sm text-fg-subtle">
            <Check aria-hidden className="size-4" />
            {t('pageDisplay.autosave')}
          </span>
        ) : (
          <ReadOnlyBadge />
        )
      }
    >
      <section>
        <h2 className="mb-2 font-display text-lg font-semibold">{t('pageDisplay.opening')}</h2>
        <PageDisplayRows workspace={workspace} editable={editable} />
        <p className="mt-3 text-sm text-fg-subtle">{t('pageDisplay.existing')}</p>
      </section>
      <section className="mt-8">
        <h2 className="font-display text-lg font-semibold">{t('pageDisplay.different')}</h2>
        <p className="mt-1 mb-2 text-sm text-fg-muted">{t('pageDisplay.projectList')}</p>
        {projects.isPending ? <ListLoading rows={2} /> : null}
        {projects.isError ? (
          <LoadError error={projects.error} onRetry={() => void projects.refetch()} />
        ) : null}
        {overridden?.length ? (
          <ul className="border-t border-border">
            {overridden.map((project) => (
              <ProjectOverride key={project.id} workspace={workspace} project={project} />
            ))}
          </ul>
        ) : (
          overridden && <p className="py-2 text-sm text-fg-subtle">{t('pageDisplay.noProjects')}</p>
        )}
        <PageOverrideList workspace={workspace} />
      </section>
    </SettingsPage>
  )
}

export function ProjectPageDisplay({
  workspace,
  project,
  editable,
}: {
  workspace: Workspace
  project: Project
  editable: boolean
}) {
  const { t } = useTranslation('settings')
  const { hash } = useLocation()
  const section = useRef<HTMLElement>(null)
  useEffect(() => {
    if (hash === '#page-display') section.current?.scrollIntoView?.()
  }, [project.id, hash])
  return (
    <section
      ref={section}
      id="page-display"
      aria-labelledby="page-display-title"
      className="mt-8 scroll-mt-4"
    >
      <h2 id="page-display-title" className="font-display text-lg font-semibold">
        {t('shell.workspace.pages')}
      </h2>
      <p className="mt-1 mb-2 text-sm text-fg-muted">
        {t('pageDisplay.projectLead', { name: project.name })}
      </p>
      <PageDisplayRows workspace={workspace} project={project} editable={editable} />
      <PageOverrideList workspace={workspace} project={project} />
    </section>
  )
}

function PageDisplayRows({
  workspace,
  project,
  editable,
}: {
  workspace: Workspace
  project?: Project
  editable: boolean
}) {
  const { t } = useTranslation('settings')
  const { t: tPages } = useTranslation('pages')
  const name = useWorkspaceLabel()(workspace)
  const instanceLayout = useInstance().data?.page_layout ?? 'stacked'
  const nameOf = useDisplayName()
  const queryClient = useQueryClient()
  const notify = useToast()
  const save = useMutation({
    mutationFn: async ({
      field,
      value,
    }: {
      field: PageDisplayField
      value: DisplayValue | null
    }) => {
      if (project) {
        const updated = await unwrap(
          api.PATCH('/api/v1/projects/{project_id}', {
            params: { path: { project_id: project.id } },
            body: { page_display: { [field]: value } },
          }),
        )
        queryClient.setQueryData<Project[]>(queryKeys.projects(workspace.id), (current) =>
          current?.map((item) =>
            item.id === project.id ? { ...item, page_display: updated.page_display } : item,
          ),
        )
      } else {
        const updated = await unwrap(
          api.PATCH('/api/v1/workspaces/{workspace_id}', {
            params: { path: { workspace_id: workspace.id } },
            body: { page_display: { [field]: value } },
          }),
        )
        queryClient.setQueryData<Me | null>(
          queryKeys.me,
          (current) =>
            current && {
              ...current,
              workspaces: current.workspaces.map((item) =>
                item.id === workspace.id ? { ...item, page_display: updated.page_display } : item,
              ),
            },
        )
      }
    },
    onSuccess: () => {
      const choices = {
        predicate: ({
          queryKey,
          state,
        }: {
          queryKey: readonly unknown[]
          state: { data: unknown }
        }) => {
          const detail =
            (queryKey[0] === pageKeys.all[0] && queryKey[1] === 'page') ||
            (queryKey[0] === databaseKeys.all[0] && queryKey[2] === 'detail')
          if (!detail) return false
          const data = state.data as { workspace_id?: string; project_id?: string } | undefined
          return data?.workspace_id === workspace.id && (!project || data.project_id === project.id)
        },
      }
      queryClient.removeQueries({ ...choices, type: 'inactive' })
      return queryClient.invalidateQueries(choices)
    },
    onError: (error) =>
      notify({ tone: 'error', title: tPages('display.failed'), description: errorMessage(error) }),
  })

  return (
    <div className="border-t border-border">
      {pageDisplayFields.map((field) => {
        const isLayout = field === 'page_layout'
        const chosen = workspace.page_display?.[field] ?? null
        const workspaceValue = chosen ?? (isLayout ? instanceLayout : true)
        // A workspace answers for everything but the layout, which can follow the instance.
        const inherits = Boolean(project) || isLayout
        const value = project
          ? (project.page_display?.[field] ?? null)
          : isLayout
            ? chosen
            : workspaceValue
        const label = t(`pageDisplay.${field}.label`)
        const options: SegmentedOption<string>[] = displayOptions(field).map((option) => ({
          value: displayChoice(option),
          label: nameOf(field, option),
        }))
        const inherited = nameOf(field, project ? workspaceValue : instanceLayout)
        const inherit = project
          ? t('pageDisplay.inherit', { name })
          : t('pageDisplay.inheritInstance')
        if (inherits) {
          options.unshift({
            value: 'inherit',
            label: (
              <span className="py-1 text-left leading-tight">
                <span className="block wrap-anywhere">{inherit}</span>
                <small className="block text-xs font-normal text-fg-muted">{inherited}</small>
              </span>
            ),
          })
        }
        return (
          <div
            key={field}
            className="grid gap-x-6 gap-y-2 border-b border-border py-3 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center"
          >
            <div>
              <div className="font-medium text-fg">{label}</div>
              <p className="text-sm text-fg-subtle">{t(`pageDisplay.${field}.help`)}</p>
            </div>
            {editable ? (
              <SegmentedControl
                className="w-fit max-w-full [&>button]:h-auto [&>button]:min-h-8 [&>button]:text-wrap"
                options={options}
                label={label}
                value={displayChoice(value)}
                disabled={save.isPending}
                onValueChange={(choice) =>
                  save.mutate({ field, value: displayFromChoice(field, choice) })
                }
              />
            ) : (
              <span className="text-sm font-medium text-fg-muted">
                {value === null
                  ? t('pageDisplay.inheritedValue', {
                      inherit,
                      value: inherited.toLocaleLowerCase(),
                    })
                  : nameOf(field, value)}
              </span>
            )}
          </div>
        )
      })}
    </div>
  )
}

function ProjectOverride({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('settings')
  const { t: tPages } = useTranslation('pages')
  const nameOf = useDisplayName()
  return (
    <li className="border-b border-border">
      <Link
        className="flex min-h-(--row-height) flex-wrap items-center gap-2 rounded-sm px-1 py-2 text-sm hover:bg-subtle"
        to={`${settingsPaths.project(workspace.slug, project.slug)}#page-display`}
      >
        <Avatar name={project.name} icon={project.icon} size="xs" shape="square" decorative />
        <span className="min-w-0 flex-1 font-medium wrap-anywhere">{project.name}</span>
        <span className="text-fg-muted">
          {pageDisplayFields
            .flatMap((field) => {
              const value = project.page_display?.[field]
              return value == null
                ? []
                : [
                    t('pageDisplay.projectValue', {
                      field: tPages(`display.${field}.label`),
                      value: nameOf(field, value),
                    }),
                  ]
            })
            .join(' · ')}
        </span>
        <ChevronRight aria-hidden className="size-4 text-fg-subtle" />
      </Link>
    </li>
  )
}

export function PageOverrideList({
  workspace,
  project,
}: {
  workspace: Workspace
  project?: Project
}) {
  const { t } = useTranslation('settings')
  const { t: tPages } = useTranslation('pages')
  const [expanded, setExpanded] = useState(false)
  const projects = useProjects(workspace.id)
  const list = useInfiniteQuery({
    queryKey: [...pageKeys.all, 'display-overrides', workspace.id, project?.id],
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/page-display-overrides', {
          params: {
            path: { workspace_id: workspace.id },
            query: { project_id: project?.id, offset: pageParam, limit: BATCH_SIZE },
          },
        }),
      ),
    initialPageParam: 0,
    getNextPageParam: (last, batches) =>
      batches.length * BATCH_SIZE < last.total ? batches.length * BATCH_SIZE : undefined,
  })
  const total = list.data?.pages[0]?.total ?? 0
  if (list.isError && !list.data) {
    return <LoadError error={list.error} onRetry={() => void list.refetch()} />
  }
  if (!total) return null
  return (
    <div className="mt-3">
      <Button
        variant="ghost"
        size="sm"
        aria-expanded={expanded}
        onClick={() => setExpanded(!expanded)}
      >
        <FileText aria-hidden />
        {t('pageDisplay.pageCount', { count: total })}
        <ChevronRight aria-hidden className={expanded ? 'rotate-90' : undefined} />
      </Button>
      {expanded ? (
        <>
          <ul className="mt-1 border-t border-border">
            {list.data?.pages.flatMap((batch) =>
              batch.pages.map((page) => {
                const target = project ?? projects.data?.find((item) => item.id === page.project_id)
                if (!target) return null
                return (
                  <li key={page.id} className="border-b border-border">
                    <Link
                      className="flex items-center gap-2 rounded-sm px-2 py-2 text-sm hover:bg-subtle"
                      to={pagePaths.page(workspace.slug, target.slug, page.id)}
                    >
                      <PageIcon
                        kind={page.kind}
                        icon={page.icon}
                        className="size-4 text-fg-subtle"
                      />
                      <span className="min-w-0 flex-1 font-medium wrap-anywhere">
                        {page.title || tPages('untitled')}
                      </span>
                      {project ? null : <span className="text-fg-muted">{target.name}</span>}
                    </Link>
                  </li>
                )
              }),
            )}
          </ul>
          {list.hasNextPage ? (
            <Button
              variant="ghost"
              size="sm"
              className="mt-2"
              disabled={list.isFetchingNextPage}
              onClick={() => void list.fetchNextPage()}
            >
              {t('pageDisplay.more')}
            </Button>
          ) : null}
          {list.isFetchNextPageError ? (
            <p role="alert" className="mt-2 text-sm text-danger-text">
              {errorMessage(list.error)}
            </p>
          ) : null}
        </>
      ) : null}
    </div>
  )
}

import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query'
import { FilePlus, Table2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useCreateDatabase } from '@/features/databases/useCreateDatabase'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { invalidatePages, pageKeys } from './api'
import { PageIcon } from './PageIcon'
import { pagePaths } from './paths'
import { recentPageIds } from './recent'
import { canEditIn } from './roles'

/** Palette commands of the pages: a new page where you are, and the pages opened lately. */
export function usePageCommands(
  workspace: Workspace | undefined,
  pathname: string,
): PaletteCommand[] {
  const { t } = useTranslation('pages')
  const { t: tDb } = useTranslation('databases')
  const databases = useCreateDatabase(workspace)
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const projects = useProjects(workspace?.id).data ?? []
  const ids = workspace ? recentPageIds(workspace.id) : []
  const recents = useQueries({
    queries: ids.map((id) => ({
      queryKey: pageKeys.page(id),
      queryFn: () =>
        unwrap(api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: id } } })),
      retry: false,
      staleTime: 60_000,
    })),
  })
  const create = useMutation({
    mutationFn: (projectId: string) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/pages', {
          params: { path: { project_id: projectId } },
          body: { title: '', kind: 'doc' },
        }),
      ),
  })

  const slug = /\/p\/([^/]+)/.exec(pathname)?.[1]
  const here =
    projects.find((project) => project.slug === slug) ??
    projects.find((project) => project.is_default)
  const commands: PaletteCommand[] = []
  if (!workspace) return commands
  if (here && canEditIn(here)) {
    commands.push({
      id: 'page-new',
      label: t('palette.newPage', { project: here.name }),
      group: t('palette.group'),
      icon: <FilePlus aria-hidden />,
      keywords: ['new', 'create', 'nuova', 'crea'],
      onSelect: () =>
        create.mutate(here.id, {
          onSuccess: (page) => {
            queryClient.setQueryData(pageKeys.page(page.id), page)
            void invalidatePages(queryClient)
            void navigate(pagePaths.page(workspace.slug, here.slug, page.id), {
              state: { created: true },
            })
          },
        }),
    })
    commands.push({
      id: 'database-new',
      label: tDb('palette.newDatabase', { project: here.name }),
      group: t('palette.group'),
      icon: <Table2 aria-hidden />,
      keywords: ['new', 'create', 'database', 'table', 'nuovo', 'crea', 'tabella'],
      onSelect: () => databases.createDatabase(here, null),
    })
  }
  for (const recent of recents) {
    const page = recent.data
    const project = page && projects.find((item) => item.id === page.project_id)
    if (!page || !project || page.trashed_at) continue
    commands.push({
      id: `page-${page.id}`,
      label: page.title || t('untitled'),
      group: t('palette.recent'),
      icon: <PageIcon kind={page.kind} icon={page.icon} />,
      keywords: [project.name, ...page.breadcrumbs.map((crumb) => crumb.title)],
      hint: project.name,
      href: pagePaths.page(workspace.slug, project.slug, page.id),
      onSelect: () => void navigate(pagePaths.page(workspace.slug, project.slug, page.id)),
    })
  }
  return commands
}

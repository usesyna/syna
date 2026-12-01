import { useMutation, useQueries, useQueryClient } from '@tanstack/react-query'
import { CodeXml, FilePlus, Files, MoveHorizontal, Table2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { useToast } from '@/lib/toast'
import { errorMessage } from '@/api/errors'
import { invalidatePages, pageKeys, usePage, useUpdatePage } from './api'
import { PageIcon } from './PageIcon'
import { createdEarlyTyping, dropEarlyTyping, holdEarlyTyping } from './page/earlyTyping'
import { pagePaths } from './paths'
import { recentPageIds } from './recent'
import type { OpenGallery } from './templates/galleryContext'
import { canEdit, canEditIn } from './roles'
import { pageIdIn } from './usePageActions'

/** Palette commands of the pages: a new page where you are, and the pages opened lately. */
export function usePageCommands(
  workspace: Workspace | undefined,
  pathname: string,
  openGallery: OpenGallery,
  paletteOpen: boolean,
): PaletteCommand[] {
  const { t } = useTranslation('pages')
  const { t: tDb } = useTranslation('databases')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const projects = useProjects(workspace?.id).data ?? []
  const ids = paletteOpen && workspace ? recentPageIds(workspace.id) : []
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
    mutationFn: ({ projectId, kind }: { projectId: string; kind: 'doc' | 'html' }) =>
      unwrap(
        api.POST('/api/v1/projects/{project_id}/pages', {
          params: { path: { project_id: projectId } },
          body: { title: '', kind },
        }),
      ),
  })

  // The page in view: editors can change its width from here, on screens wide enough to matter.
  const phone = useMediaQuery(PHONE)
  const notify = useToast()
  const update = useUpdatePage()
  const viewed = usePage(paletteOpen ? (pageIdIn(pathname) ?? undefined) : undefined).data

  const slug = /\/p\/([^/]+)/.exec(pathname)?.[1]
  const here =
    projects.find((project) => project.slug === slug) ??
    projects.find((project) => project.is_default)
  const commands: PaletteCommand[] = []
  if (!workspace) return commands
  if (here && canEditIn(here)) {
    for (const kind of ['doc', 'html'] as const) {
      commands.push({
        id: kind === 'doc' ? 'page-new' : 'html-page-new',
        label: kind === 'doc' ? t('palette.newPage', { project: here.name }) : t('html.new'),
        group: t('palette.group'),
        icon: kind === 'doc' ? <FilePlus aria-hidden /> : <CodeXml aria-hidden />,
        keywords: ['new', 'create', 'nuova', 'crea', ...(kind === 'html' ? ['html'] : [])],
        onSelect: () => {
          let typing: number | undefined
          let settled = false
          // Once the palette has closed and handed focus back, the keys wait for the title.
          requestAnimationFrame(() =>
            setTimeout(() => {
              if (!settled) typing = holdEarlyTyping()
            }),
          )
          create.mutate(
            { projectId: here.id, kind },
            {
              onSuccess: (page) => {
                settled = true
                if (typing !== undefined) createdEarlyTyping(typing)
                queryClient.setQueryData(pageKeys.page(page.id), page)
                void invalidatePages(queryClient)
                void navigate(pagePaths.page(workspace.slug, here.slug, page.id), {
                  state: { created: true, typing },
                })
              },
              onError: () => {
                settled = true
                if (typing !== undefined) dropEarlyTyping(typing)
              },
            },
          )
        },
      })
    }
    commands.push({
      id: 'page-from-template',
      label: t('templates.newPage'),
      group: t('palette.group'),
      icon: <Files aria-hidden />,
      keywords: ['new', 'create', 'template', 'nuova', 'crea', 'modello'],
      onSelect: () =>
        openGallery(
          'page',
          here,
          viewed?.project_id === here.id && !viewed.trashed_at && viewed.kind !== 'database'
            ? viewed
            : undefined,
        ),
    })
    commands.push({
      id: 'database-new',
      label: tDb('palette.newDatabase', { project: here.name }),
      group: t('palette.group'),
      icon: <Table2 aria-hidden />,
      keywords: ['new', 'create', 'database', 'table', 'nuovo', 'crea', 'tabella'],
      onSelect: () => openGallery('database', here),
    })
  }
  if (viewed && viewed.kind !== 'html' && !phone && canEdit(viewed.role) && !viewed.trashed_at) {
    const next = !(viewed.full_width ?? true)
    commands.push({
      id: 'page-full-width',
      label: t(next ? 'palette.fullWidthOn' : 'palette.fullWidthOff'),
      group: t('palette.group'),
      icon: <MoveHorizontal aria-hidden />,
      keywords: ['width', 'wide', 'full screen', 'larghezza', 'schermo intero'],
      onSelect: () =>
        update.mutate(
          { pageId: viewed.id, full_width: next },
          {
            onError: (error) =>
              notify({ tone: 'error', title: t('width.failed'), description: errorMessage(error) }),
          },
        ),
    })
  }
  for (const recent of recents) {
    const page = recent.data
    const project = page && projects.find((item) => item.id === page.project_id)
    if (!recent.isSuccess || !page || !project || page.trashed_at) continue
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

import { useState } from 'react'
import { useInfiniteQuery, useQuery, useQueries } from '@tanstack/react-query'
import { CodeXml, Files, LockKeyhole, Plus, Table2, Trash2 } from 'lucide-react'
import { api, unwrap } from '@/api/client'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { fetchChildren, isPageNode, pageKeys, usePageChildren } from './api'
import { PageIcon } from './PageIcon'
import { pagePaths } from './paths'
import { canEditIn } from './roles'
import { fullDate, timeAgo } from './time'
import { usePageActions } from './usePageActions'
import { useOpenTemplateGallery } from './templates/galleryContext'

interface ProjectPagesProps {
  workspace: Workspace
  project: Project
  /** Shown while the project has no pages. */
  empty: ReactNode
}

/** The pages at the top of a project, for its home: open one or start a new one. */
export function ProjectPages({ workspace, project, empty }: ProjectPagesProps) {
  const { t, i18n } = useTranslation('pages')
  const pages = usePageChildren(project.id, null)
  const [mine, setMine] = useState(false)
  const [view, setView] = useState<'tree' | 'recent'>('tree')
  const privatePages = useQuery({
    queryKey: ['pages', 'mine', project.id],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/private-pages', {
          params: { path: { project_id: project.id } },
        }),
      ),
  })
  const filtered = mine && Boolean(privatePages.data?.length)
  const rows = filtered ? (privatePages.data ?? []) : (pages.data?.filter(isPageNode) ?? [])
  const levels = useLevels(workspace.id)
  const actions = usePageActions(workspace, project)
  const { t: tDb } = useTranslation('databases')
  const openGallery = useOpenTemplateGallery()
  const canEdit = canEditIn(project)
  const showLevels = workspace.kind !== 'personal'

  return (
    <section aria-labelledby="project-pages" className="mt-10">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <h2
          id="project-pages"
          className="font-display text-xl leading-snug font-semibold tracking-heading"
        >
          {t('project.pages')}
        </h2>
        <SegmentedControl
          className="mr-auto"
          label={t('project.view')}
          value={view}
          onValueChange={setView}
          options={[
            { value: 'tree', label: t('project.tree') },
            { value: 'recent', label: t('project.recent') },
          ]}
        />
        {view === 'tree' && privatePages.data?.length ? (
          <Button
            variant="ghost"
            size="sm"
            aria-pressed={filtered}
            onClick={() => setMine(!filtered)}
          >
            {t('privacy.mine')}
          </Button>
        ) : null}
        {canEdit ? (
          <>
            <Button asChild variant="ghost" size="sm">
              <Link to={pagePaths.trash(workspace.slug, project.slug)}>
                <Trash2 aria-hidden className={iconSm} />
                {t('project.trash')}
              </Link>
            </Button>
            <Button variant="ghost" size="sm" onClick={() => openGallery('database', project)}>
              <Table2 aria-hidden className={iconSm} />
              {tDb('database.new')}
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => actions.createHtmlPage(null)}
              disabled={actions.creating}
            >
              <CodeXml aria-hidden className={iconSm} />
              {t('html.new')}
            </Button>
            <Button variant="ghost" size="sm" onClick={() => openGallery('page', project)}>
              <Files aria-hidden className={iconSm} />
              {t('templates.newPage')}
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={actions.creating}
              onClick={() => actions.createPage(null, true)}
            >
              <LockKeyhole aria-hidden className={iconSm} />
              {t('privacy.new')}
            </Button>
            <Button
              variant="primary"
              size="sm"
              loading={actions.creating}
              onClick={() => actions.createPage(null)}
            >
              <Plus aria-hidden className={iconSm} />
              {t('project.newPage')}
            </Button>
          </>
        ) : null}
      </div>
      {view === 'recent' ? (
        <RecentPages workspace={workspace} project={project} />
      ) : pages.isPending ? (
        <div aria-busy className="grid gap-4 py-3">
          <span className="sr-only">{t('tree.loading')}</span>
          <Skeleton className="w-2/3" />
          <Skeleton className="w-1/2" />
        </div>
      ) : pages.isError ? (
        <LoadError error={pages.error} onRetry={pages.refetch} className="p-0" />
      ) : rows.length === 0 ? (
        <div className="border-t border-border pt-6">{empty}</div>
      ) : (
        <ul className="border-y border-border">
          {rows.map((page) => {
            const level = levels.data?.find((item) => item.rank === page.level_rank)
            return (
              <li key={page.id} className="border-b border-border last:border-b-0">
                <Link
                  data-navigation-intent
                  to={pagePaths.page(workspace.slug, project.slug, page.id)}
                  className="flex items-center gap-3 rounded-sm px-2 py-2.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle"
                >
                  <PageIcon kind={page.kind} icon={page.icon} className="text-fg-subtle" />
                  <span
                    className={
                      page.title ? 'min-w-0 flex-1 truncate font-medium' : 'flex-1 text-fg-subtle'
                    }
                  >
                    {page.title || t('untitled')}
                  </span>
                  {page.private ? (
                    <LockKeyhole aria-label={t('privacy.private')} className={iconSm} />
                  ) : null}
                  {filtered ? (
                    <span className="text-xs text-fg-subtle">
                      {[
                        project.name,
                        ...(
                          privatePages.data?.find((p) => p.id === page.id)?.breadcrumbs ?? []
                        ).map((c) => c.title || t('untitled')),
                      ].join(' / ')}
                    </span>
                  ) : null}
                  {showLevels && level ? <LevelTag level={level} /> : null}
                  <span className="hidden text-xs whitespace-nowrap text-fg-subtle sm:inline">
                    {timeAgo(page.updated_at, i18n.language)}
                  </span>
                </Link>
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}

/** The project's pages updated in the last seven days, most recent first. */
function RecentPages({ workspace, project }: Omit<ProjectPagesProps, 'empty'>) {
  const { t, i18n } = useTranslation('pages')
  const recent = useInfiniteQuery({
    queryKey: ['project-activity', project.id, 'recent'],
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/activity/{kind}', {
          params: {
            path: { project_id: project.id, kind: 'pages' },
            query: { cursor: pageParam, limit: 20 },
          },
          signal,
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  })
  const items = recent.data?.pages.flatMap((page) => page.items) ?? []

  if (recent.isPending) {
    return (
      <div aria-busy className="grid gap-4 py-3">
        <span className="sr-only">{t('tree.loading')}</span>
        <Skeleton className="w-2/3" />
        <Skeleton className="w-1/2" />
      </div>
    )
  }
  if (recent.isError) {
    return <LoadError error={recent.error} onRetry={recent.refetch} className="p-0" />
  }
  if (items.length === 0) {
    return (
      <p role="status" className="border-t border-border pt-6 text-fg-muted">
        {t('project.recentEmpty')}
      </p>
    )
  }
  return (
    <>
      <ul className="border-y border-border">
        {items.map((item) => (
          <li key={item.id} className="border-b border-border last:border-b-0">
            <Link
              data-navigation-intent
              to={pagePaths.page(workspace.slug, project.slug, item.id)}
              className="flex items-center gap-3 rounded-sm px-2 py-2.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle"
            >
              <span
                className={
                  item.title ? 'min-w-0 flex-1 truncate font-medium' : 'flex-1 text-fg-subtle'
                }
              >
                {item.title || t('untitled')}
              </span>
              <time
                className="text-xs whitespace-nowrap text-fg-subtle"
                dateTime={item.activity_at}
                title={fullDate(item.activity_at, i18n.language)}
              >
                {timeAgo(item.activity_at, i18n.language)}
              </time>
            </Link>
          </li>
        ))}
      </ul>
      {recent.hasNextPage ? (
        <Button
          variant="ghost"
          size="sm"
          className="mt-2"
          loading={recent.isFetchingNextPage}
          onClick={() => void recent.fetchNextPage()}
        >
          {t('project.recentMore')}
        </Button>
      ) : null}
    </>
  )
}

/**
 * Whether the workspace has at least one page this person can open, and which page requests
 * failed. With `maxRank`, only pages up to that confidentiality level count (null: any level).
 */
export function usePagesProbe(workspaceId: string, maxRank: number | null = null) {
  const projects = useProjects(workspaceId)
  const roots = useQueries({
    queries: (projects.data ?? []).map((project) => ({
      queryKey: pageKeys.children(project.id, null),
      queryFn: () => fetchChildren(project.id, null),
      staleTime: 30_000,
    })),
  })
  const within = (node: { level_rank: number }) => maxRank === null || node.level_rank <= maxRank
  return {
    found: roots.some((query) => query.data?.some(within)),
    pending: !projects.data || roots.some((query) => query.isPending),
    failed: roots.filter((query) => query.isError),
  }
}

/**
 * Whether the workspace has at least one page this person can open; undefined while unknown.
 * With `maxRank`, only pages up to that confidentiality level count (null: any level).
 */
export function useHasPages(
  workspaceId: string,
  maxRank: number | null = null,
): boolean | undefined {
  const { found, pending } = usePagesProbe(workspaceId, maxRank)
  if (found) return true
  return pending ? undefined : false
}

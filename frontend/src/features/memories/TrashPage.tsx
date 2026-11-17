import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, RotateCcw, Trash2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { formatDate, formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { memoryKeys, useInvalidateMemory } from './api'
import type { MemoryItem } from './api'
import { itemLabel, metaParts, retentionDays } from './describe'
import { ItemIcon, useSourceName, useTypeName } from './marks'
import { MemoryListSkeleton } from './MemoryList'

type TrashData = { pages: Schemas['MemoryPage'][]; pageParams: unknown[] }

/** What was deleted in the projects the person edits, with a way back. */
export function TrashPage() {
  const { t, i18n } = useTranslation('memories')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data ?? []
  const projectName = new Map(projects.map((project) => [project.id, project.name]))
  const sourceName = useSourceName()
  const typeName = useTypeName()
  const notify = useToast()
  const queryClient = useQueryClient()
  const invalidate = useInvalidateMemory()
  usePageTitle(t('title'), t('trash.title'))

  const trash = useInfiniteQuery({
    queryKey: memoryKeys.trash(workspace.id),
    queryFn: ({ pageParam }) =>
      unwrap(
        api.GET('/api/v1/memory/trash', {
          params: { query: { workspace_id: workspace.id, cursor: pageParam, limit: 50 } },
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_cursor ?? undefined,
  })
  const items = trash.data?.pages.flatMap((page) => page.items) ?? []
  const days = items.length ? retentionDays(items[0]!) : null

  const restore = useMutation({
    mutationFn: (item: MemoryItem) =>
      unwrap(
        api.POST('/api/v1/memory/items/{item_id}/restore', {
          params: { path: { item_id: item.id } },
        }),
      ),
    onMutate: async (item) => {
      const key = memoryKeys.trash(workspace.id)
      await queryClient.cancelQueries({ queryKey: key })
      const before = queryClient.getQueryData<TrashData>(key)
      queryClient.setQueryData<TrashData>(key, (data) =>
        data
          ? {
              ...data,
              pages: data.pages.map((page) => ({
                ...page,
                items: page.items.filter((entry) => entry.id !== item.id),
              })),
            }
          : data,
      )
      return before
    },
    onSuccess: (_, item) =>
      notify({ title: t('trash.restored', { name: itemLabel(item) || t('list.untitled') }) }),
    onError: (error, _, before) => {
      queryClient.setQueryData(memoryKeys.trash(workspace.id), before)
      notify({ tone: 'error', title: t('detail.failed'), description: errorMessage(error) })
    },
    onSettled: () => invalidate(),
  })

  return (
    <div>
      <header className="px-4 pt-4 pb-5 sm:px-8 sm:pt-6">
        <Link
          to={paths.memories(workspace.slug)}
          className="mb-4 inline-flex items-center gap-1.5 text-sm font-medium text-fg-muted hover:text-fg"
        >
          <ArrowLeft aria-hidden />
          {t('detail.back')}
        </Link>
        <h2 className="font-display text-2xl leading-tight font-bold tracking-display">
          {t('trash.title')}
        </h2>
        <p className="mt-1.5 max-w-(--measure) text-fg-muted">
          {days ? t('trash.leadDays', { count: days }) : t('trash.lead')}
        </p>
      </header>

      {trash.isPending ? (
        <MemoryListSkeleton rows={4} />
      ) : trash.isError ? (
        <LoadError error={trash.error} onRetry={() => void trash.refetch()} />
      ) : items.length ? (
        <ul aria-label={t('trash.title')} className="border-t border-border">
          {items.map((item) => (
            <li
              key={item.id}
              className="flex items-center gap-3 border-b border-border px-4 py-2.5 text-sm sm:px-8"
            >
              <ItemIcon item={item} className={iconSm} />
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{itemLabel(item) || t('list.untitled')}</p>
                <p className="truncate text-xs text-fg-subtle">
                  {metaParts([
                    typeName(item),
                    sourceName(item.source_type),
                    projectName.get(item.project_id),
                  ]).join(' · ')}
                </p>
              </div>
              <div className="hidden text-right text-xs text-fg-subtle sm:block">
                {item.trashed_at ? (
                  <p>
                    {t('trash.deleted', { time: formatRelative(item.trashed_at, i18n.language) })}
                  </p>
                ) : null}
                {item.purge_at ? (
                  <p>{t('trash.purge', { date: formatDate(item.purge_at, i18n.language) })}</p>
                ) : null}
              </div>
              <Button size="sm" onClick={() => restore.mutate(item)}>
                <RotateCcw aria-hidden />
                {t('trash.restore')}
              </Button>
            </li>
          ))}
          {trash.hasNextPage ? (
            <li className="flex justify-center py-3">
              <Button
                size="sm"
                variant="ghost"
                loading={trash.isFetchingNextPage}
                onClick={() => void trash.fetchNextPage()}
              >
                {t('list.loadMore')}
              </Button>
            </li>
          ) : null}
        </ul>
      ) : (
        <div className="border-t border-border px-4 py-12 sm:px-8">
          <EmptyState
            icon={Trash2}
            titleAs="h2"
            title={t('trash.emptyTitle')}
            description={t('trash.emptyBody')}
            actions={
              <Button asChild variant="secondary">
                <Link to={paths.memories(workspace.slug)}>{t('detail.back')}</Link>
              </Button>
            }
          />
        </div>
      )}
    </div>
  )
}

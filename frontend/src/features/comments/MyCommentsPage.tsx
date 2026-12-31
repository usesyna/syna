import { useIsBlocked } from '@/features/blocks/api'
import { useQueries } from '@tanstack/react-query'
import { AtSign, FileText, MessageSquare } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useProjects } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { pageKeys } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { fullDate, timeAgo } from '@/features/pages/time'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { useMyThreads } from './api'
import type { CommentNode, MyCommentThread } from './api'

function plain(body: CommentNode[] | null | undefined, names: Map<string, string>): string {
  return (body ?? [])
    .map((node) =>
      node.type === 'text'
        ? node.text
        : node.type === 'hardBreak'
          ? ' '
          : node.type === 'userMention'
            ? `@${names.get(node.attrs.userId) ?? '…'}`
            : '…',
    )
    .join('')
}

/** /w/:workspace/comments: the open threads I started, replied to or was mentioned in. */
export function MyCommentsPage() {
  const { t } = useTranslation('comments')
  const workspace = useCurrentWorkspace()
  usePageTitle(t('mine.title'))
  const mine = useMyThreads(workspace.id)
  const threads = (mine.data?.items ?? []).filter((thread) => thread.target_type === 'page')

  return (
    <Page title={t('mine.title')} lead={t('mine.lead')}>
      {mine.isPending ? (
        <ListLoading rows={4} />
      ) : mine.isError ? (
        <LoadError error={mine.error} onRetry={mine.refetch} />
      ) : threads.length === 0 ? (
        <EmptyState
          icon={MessageSquare}
          title={t('mine.empty')}
          description={t('mine.emptyHint')}
        />
      ) : (
        <ThreadList threads={threads} />
      )}
    </Page>
  )
}

function ThreadList({ threads }: { threads: MyCommentThread[] }) {
  const { t, i18n } = useTranslation('comments')
  const { t: tBlocks } = useTranslation('blocks')
  const isBlocked = useIsBlocked()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data
  const pageIds = [...new Set(threads.map((thread) => thread.target_id))]
  const pages = useQueries({
    queries: pageIds.map((id) => ({
      queryKey: pageKeys.page(id),
      queryFn: () =>
        unwrap(api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: id } } })),
      staleTime: 60_000,
    })),
  })
  const details = useQueries({
    queries: threads.map((thread) => ({
      queryKey: ['comments', 'thread', thread.id],
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/comment-threads/{thread_id}', {
            params: { path: { thread_id: thread.id } },
          }),
        ),
      staleTime: 30_000,
    })),
  })
  const pageOf = new Map(pageIds.map((id, index) => [id, pages[index]]))

  return (
    <ul className="divide-y divide-border border-y border-border">
      {threads.map((thread, index) => {
        const page = pageOf.get(thread.target_id)?.data
        const detail = details[index]?.data
        const slug = projects?.find((project) => project.id === page?.project_id)?.slug
        const href =
          page && slug
            ? `${pagePaths.page(workspace.slug, slug, page.id)}?thread=${thread.id}`
            : undefined
        const first = detail?.thread.comments.find((comment) => !comment.deleted)
        const names = new Map(
          detail?.references.users.map((user) => [
            user.id,
            user.invited === 'invited' ? t('body.invited') : user.name,
          ]),
        )
        const title = page ? page.title || t('body.untitled') : null
        return (
          <li key={thread.id} className="py-3.5">
            <div className="flex items-start gap-3">
              {page?.icon ? (
                <span aria-hidden className="mt-0.5 w-4 text-center leading-none">
                  {page.icon}
                </span>
              ) : (
                <FileText aria-hidden className={`${iconSm} mt-1 text-fg-subtle`} />
              )}
              <div className="min-w-0 flex-1">
                {title === null ? (
                  <Skeleton className="w-1/3" />
                ) : href ? (
                  <Link to={href} className="font-semibold text-fg hover:underline">
                    {title}
                  </Link>
                ) : (
                  <span className="font-semibold text-fg">{title}</span>
                )}
                {detail?.thread.quote ? (
                  <p className="mt-1 line-clamp-1 border-l-2 border-warning pl-2 text-sm text-fg-muted">
                    {detail.thread.quote}
                  </p>
                ) : null}
                {first ? (
                  <p className="mt-1 line-clamp-2 text-sm text-fg-muted">
                    <span className="font-medium text-fg">
                      {first.author?.name ?? first.origin?.author ?? t('body.formerMember')}
                    </span>{' '}
                    {isBlocked(first.author?.id) ? tBlocks('comment') : plain(first.body, names)}
                  </p>
                ) : detail ? null : (
                  <Skeleton className="mt-1.5 w-2/3" />
                )}
                <p className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-fg-subtle">
                  {thread.mentioned ? (
                    <span className="inline-flex items-center gap-1 font-medium text-secondary-text">
                      <AtSign aria-hidden className="size-3" />
                      {t('mine.mentioned')}
                    </span>
                  ) : null}
                  {detail ? (
                    <span>{t('thread.count', { count: detail.thread.comment_count })}</span>
                  ) : null}
                  <time
                    dateTime={thread.last_activity_at}
                    title={fullDate(thread.last_activity_at, i18n.language)}
                  >
                    {timeAgo(thread.last_activity_at, i18n.language)}
                  </time>
                </p>
              </div>
            </div>
          </li>
        )
      })}
    </ul>
  )
}

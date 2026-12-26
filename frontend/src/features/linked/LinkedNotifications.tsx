import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { ListLoading } from '@/components/ListLoading'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { KindIcon, isProblem, kindOf } from '@/features/notifications/kinds'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { useLinkedNotifications, useReadLinkedNotifications } from './api'
import type { LinkedNotification, LinkedServer } from './api'
import { useServer } from './context'
import { LinkedTrouble } from './LinkedTrouble'
import { linkedPaths, there } from './paths'

/** What waits for the person on that server. Conversations are not part of a link. */
export function LinkedNotifications() {
  const { t } = useTranslation('linked')
  const server = useServer()
  const list = useLinkedNotifications(server.id)
  const read = useReadLinkedNotifications(server.id)
  usePageTitle({ label: server.name, href: linkedPaths.home(server.id) }, t('tabs.notifications'))
  if (list.isError)
    return <LinkedTrouble server={server} error={list.error} onRetry={() => void list.refetch()} />
  if (!list.data) return <ListLoading rows={5} />
  const items = list.data.pages.flatMap((page) => page.items)
  if (!items.length)
    return (
      <EmptyState
        title={t('notifications.none')}
        description={t('notifications.noneBody', { name: server.name })}
      />
    )
  return (
    <>
      {read.error ? <FormAlert>{errorMessage(read.error)}</FormAlert> : null}
      {!server.read_only && list.data.pages[0]!.unread_count ? (
        <Button
          size="sm"
          className="mb-3"
          loading={read.isPending}
          onClick={() => read.mutate(undefined)}
        >
          {t('notifications.readAll')}
        </Button>
      ) : null}
      <ul className="grid gap-px">
        {items.map((item) => (
          <li key={item.id}>
            <Row
              server={server}
              item={item}
              onOpen={() => {
                if (!item.read_at && !server.read_only) read.mutate(item.id)
              }}
            />
          </li>
        ))}
      </ul>
      {list.hasNextPage ? (
        <Button
          size="sm"
          className="mt-3"
          loading={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
        >
          {t('more')}
        </Button>
      ) : null}
    </>
  )
}

function Row({
  server,
  item,
  onOpen,
}: {
  server: LinkedServer
  item: LinkedNotification
  onOpen: () => void
}) {
  const { t, i18n } = useTranslation('notifications')
  const place = item.place?.trim() || null
  const sentence = t(`kinds.${kindOf(item.kind)}`, { context: place ? 'place' : undefined, place })
  const className =
    '-mx-2 flex items-start gap-3 rounded-md px-2 py-2.5 hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none'
  const body = (
    <>
      <span
        aria-hidden
        className="grid size-8 shrink-0 place-items-center rounded-full bg-muted text-fg-muted"
      >
        <KindIcon kind={item.kind} className="size-4" />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm text-fg-muted">
          {isProblem(item.kind) ? null : <b className="font-semibold text-fg">{t('someone')} </b>}
          {sentence}
        </span>
        {item.excerpt ? (
          <span className="mt-0.5 line-clamp-2 text-sm wrap-anywhere">{item.excerpt}</span>
        ) : null}
        <time dateTime={item.created_at} className="mt-0.5 block text-xs text-fg-subtle">
          {formatRelative(item.created_at, i18n.language)} · {server.name}
        </time>
      </span>
      <span
        aria-hidden
        className={cn('mt-2 size-2 shrink-0 rounded-full', !item.read_at && 'bg-secondary')}
      />
      {item.read_at ? null : <span className="sr-only">{t('unread')}</span>}
    </>
  )
  // A page opens here; anything else on its own server.
  if (item.source.type === 'page')
    return (
      <Link to={linkedPaths.page(server.id, item.source.id)} onClick={onOpen} className={className}>
        {body}
      </Link>
    )
  return (
    <a
      href={there(server, item.path)}
      target="_blank"
      rel="noopener noreferrer"
      onClick={onOpen}
      className={className}
    >
      {body}
    </a>
  )
}

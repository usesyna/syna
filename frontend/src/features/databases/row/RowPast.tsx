import { useInfiniteQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import type { Workspace } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { FoldableSection } from '@/features/pages/page/PageSections'
import { fullDate } from '@/features/pages/time'
import { useMembers } from '@/features/people/api'
import { databaseKeys, useDatabase, useRow } from '../api'

type Item = Schemas['DatabaseRowChangeItem']

// A longer value is cut until somebody asks for it: a change may be of a whole description.
const LONG = 160

/** What was changed in a row in the product it was brought in from. Asked for when opened. */
export function RowPast({ workspace, rowId }: { workspace: Workspace; rowId: string }) {
  const { t } = useTranslation('databases')
  const row = useRow(rowId)
  const [collapsed, setCollapsed] = useState(true)
  if (!row.data?.has_changes) return null
  return (
    <FoldableSection title={t('past.title')} collapsed={collapsed} onCollapsedChange={setCollapsed}>
      {collapsed ? null : (
        <Changes workspace={workspace} rowId={rowId} databaseId={row.data.database_id} />
      )}
    </FoldableSection>
  )
}

function Changes({
  workspace,
  rowId,
  databaseId,
}: {
  workspace: Workspace
  rowId: string
  databaseId: string
}) {
  const { t, i18n } = useTranslation('databases')
  const properties = useDatabase(databaseId).data?.properties
  const members = useMembers(workspace.id, workspace.kind !== 'personal').data
  const changes = useInfiniteQuery({
    queryKey: [...databaseKeys.row(rowId), 'past'],
    queryFn: ({ pageParam, signal }) =>
      unwrap(
        api.GET('/api/v1/database-rows/{row_id}/changes', {
          params: { path: { row_id: rowId }, query: { before: pageParam } },
          signal,
        }),
      ),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (page) => page.next_before ?? undefined,
    // Nothing is added to it here.
    staleTime: Infinity,
  })
  if (changes.isPending) return <ListLoading className="py-2" />
  if (!changes.data)
    return <LoadError error={changes.error} onRetry={() => void changes.refetch()} />
  const who = (change: Schemas['DatabaseRowChangeOut']) =>
    change.author_id
      ? (members?.find((member) => member.user_id === change.author_id)?.name ??
        t('past.formerMember'))
      : change.author_name
        ? t('past.fromImport', { name: change.author_name })
        : t('past.unknown')
  // By the name it has here, when it became a property: the source has its own for some.
  const named = (item: Item) =>
    properties?.find((property) => property.id === item.property_id)?.name ?? item.field
  return (
    <>
      <ol className="grid gap-3 py-1">
        {changes.data.pages
          .flatMap((page) => page.changes)
          .map((change) => (
            <li key={change.id} className="text-sm">
              <p className="text-xs text-fg-subtle">
                <span className="font-medium text-fg-muted">{who(change)}</span>{' '}
                <time dateTime={change.changed_at}>
                  {fullDate(change.changed_at, i18n.language)}
                </time>
              </p>
              <ul className="mt-0.5 grid gap-0.5">
                {change.items.map((item, index) => (
                  <Change key={index} name={named(item)} item={item} />
                ))}
              </ul>
            </li>
          ))}
      </ol>
      {changes.hasNextPage ? (
        <Button
          size="sm"
          variant="ghost"
          className="mt-1 -ml-2"
          disabled={changes.isFetchingNextPage}
          onClick={() => void changes.fetchNextPage()}
        >
          {t('past.more')}
        </Button>
      ) : null}
    </>
  )
}

function Change({ name, item }: { name: string; item: Item }) {
  const { t } = useTranslation('databases')
  const [whole, setWhole] = useState(false)
  const long = [item.old, item.new].some((words) => (words?.length ?? 0) > LONG)
  const words = (text: string) =>
    !whole && text.length > LONG ? `${text.slice(0, LONG).trimEnd()}…` : text
  return (
    <li className="break-words whitespace-pre-line text-fg-muted">
      <b className="font-medium text-fg">{name}</b>
      {': '}
      {item.old && item.new
        ? t('past.changed', { old: words(item.old), new: words(item.new) })
        : item.new
          ? words(item.new)
          : t('past.cleared', { old: words(item.old ?? '') })}
      {long ? (
        <button
          type="button"
          aria-expanded={whole}
          className="ml-1 cursor-pointer rounded-xs text-xs text-fg-subtle underline hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
          onClick={() => setWhole(!whole)}
        >
          {t(whole ? 'past.less' : 'past.whole')}
        </button>
      ) : null}
    </li>
  )
}

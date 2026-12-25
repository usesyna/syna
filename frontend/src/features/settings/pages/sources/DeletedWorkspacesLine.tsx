import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { useNow } from '@/features/sources/parts'
import { formatBytes, formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { daysLeft, useRestore, useServerTrash } from '../../trash/api'
import { Item, Items, LineFailed, touch } from '../pieces'

type Entry = Schemas['ServerTrashEntry']

/** Workspaces somebody deleted, for as long as they can come back. */
export function DeletedWorkspacesLine() {
  const { t, i18n } = useTranslation('settings')
  const trash = useServerTrash()
  const now = useNow(60_000)
  if (trash.isError) return <LineFailed id="server.deletedWorkspaces" query={trash} />
  // The one that goes first is the one to hurry for.
  const list = trash.data?.toSorted((a, b) => a.purge_at.localeCompare(b.purge_at))
  const [first] = list ?? []
  return (
    <Line
      id="server.deletedWorkspaces"
      value={
        list &&
        (!first
          ? t('serverSources.deleted.none')
          : list.length > 1
            ? t('serverSources.deleted.several', {
                count: list.length,
                date: formatDate(first.purge_at, i18n.language),
              })
            : t('serverSources.deleted.value', {
                name: first.name,
                count: daysLeft(first.purge_at, now),
              }))
      }
    >
      {list?.length ? (
        <Items>
          {list.map((entry) => (
            <Deleted key={entry.id} entry={entry} days={daysLeft(entry.purge_at, now)} />
          ))}
        </Items>
      ) : (
        <Help>{t('serverSources.deleted.empty')}</Help>
      )}
    </Line>
  )
}

function Deleted({ entry, days }: { entry: Entry; days: number }) {
  const { t, i18n } = useTranslation('settings')
  const notify = useToast()
  const restore = useRestore(true, ({ name }) =>
    notify({ title: t('serverSources.deleted.restored', { name }) }),
  )
  const expired =
    days === 0 || (isApiError(restore.error) && restore.error.code === 'trash.expired')
  const size = formatBytes(entry.size_bytes, i18n.language)
  return (
    <Item
      icon={<Avatar name={entry.name} icon={entry.icon} size="sm" shape="square" decorative />}
      title={entry.name}
      sub={
        <>
          {entry.owners.length
            ? t('serverSources.deleted.of', { name: joinNames(entry.owners, i18n.language), size })
            : t('serverSources.deleted.ofNobody', { size })}{' '}
          {expired
            ? t('serverSources.deleted.expired')
            : t('serverSources.deleted.left', { count: days })}{' '}
          <span className="block text-fg-subtle">
            {t('serverSources.deleted.when', {
              date: formatDate(entry.trashed_at, i18n.language),
            })}
          </span>
          {restore.isError && !expired ? (
            <FormAlert>{errorMessage(restore.error)}</FormAlert>
          ) : null}
        </>
      }
      end={
        <Button
          size="sm"
          className={touch}
          aria-label={t('serverSources.deleted.restoreNamed', { name: entry.name })}
          disabled={expired}
          loading={restore.isPending}
          onClick={() => restore.mutate(entry)}
        >
          {t('serverSources.deleted.restore')}
        </Button>
      }
    />
  )
}

import { Trash2, Undo2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useWorkspaces } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import { formatBytes, formatDate, formatDateTime, formatList } from '@/lib/format'
import { settingsPaths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { SettingsPage } from '../SettingsPage'
import { daysLeft, useRestore, useServerTrash, useTrash } from './api'
import type { TrashEntry } from './api'

function useNow() {
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    const interval = window.setInterval(() => setNow(Date.now()), 60_000)
    return () => window.clearInterval(interval)
  }, [])
  return now
}

function Restore({
  entry,
  days,
  server = false,
}: {
  entry: TrashEntry
  days: number
  server?: boolean
}) {
  const { t } = useTranslation('settings')
  const notify = useToast()
  const mutation = useRestore(server, (restored) =>
    notify({ title: t('trash.restored', { name: restored.name }) }),
  )
  const expired = isApiError(mutation.error) && mutation.error.code === 'trash.expired'
  return (
    <div className="grid justify-items-start gap-1 sm:justify-items-end">
      <Button
        size="sm"
        aria-label={t('trash.restoreNamed', { name: entry.name })}
        disabled={days === 0 || expired}
        loading={mutation.isPending}
        onClick={() => mutation.mutate(entry)}
      >
        <Undo2 aria-hidden />
        {t('trash.restore')}
      </Button>
      {mutation.isError ? (
        <FormAlert>{expired ? t('trash.expired') : errorMessage(mutation.error)}</FormAlert>
      ) : null}
    </div>
  )
}

function TrashCard({
  entry,
  now,
  workspaceName,
}: {
  entry: TrashEntry
  now: number
  workspaceName?: string
}) {
  const { t, i18n } = useTranslation('settings')
  const days = daysLeft(entry.purge_at, now)
  const urgent = days <= 3
  const start = Date.parse(entry.trashed_at)
  const end = Date.parse(entry.purge_at)
  const percent = Math.max(0, Math.min(100, (100 * (now - start)) / (end - start)))

  return (
    <li className="grid gap-4 rounded-lg border border-border p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <Avatar name={entry.name} icon={entry.icon} size="md" decorative shape="square" />
          <div className="min-w-0">
            <h2 className="font-semibold break-words">{entry.name}</h2>
            <p className="text-sm text-fg-muted">
              {entry.kind === 'project' && workspaceName
                ? t('trash.projectOf', { workspace: workspaceName })
                : t(`trash.kind.${entry.kind}`)}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-start gap-2">
          <span
            className={cn(
              'rounded-full px-2.5 py-1 text-sm font-semibold tabular-nums',
              urgent ? 'bg-warning-soft text-warning-text' : 'bg-muted text-fg-muted',
            )}
          >
            {days > 0 ? t('trash.days', { count: days }) : t('trash.expired')}
          </span>
          <Restore entry={entry} days={days} />
        </div>
      </div>
      <div className="grid gap-1">
        <div aria-hidden className="relative h-1.5 rounded-full bg-muted">
          <div
            className={cn('h-full rounded-full', urgent ? 'bg-warning' : 'bg-secondary')}
            style={{ width: `${percent}%` }}
          />
          <span
            className={cn(
              'absolute top-1/2 size-2 -translate-x-1/2 -translate-y-1/2 rounded-full',
              urgent ? 'bg-warning' : 'bg-secondary',
            )}
            style={{ left: `${percent}%` }}
          />
        </div>
        <div className="flex flex-wrap justify-between gap-x-3 text-xs text-fg-muted">
          <span>{t('trash.movedOn', { date: formatDate(entry.trashed_at, i18n.language) })}</span>
          <span>{t('trash.purgeOn', { date: formatDate(entry.purge_at, i18n.language) })}</span>
        </div>
      </div>
    </li>
  )
}

export function TenancyTrashPage() {
  const { t } = useTranslation('settings')
  const trash = useTrash()
  const workspaces = useWorkspaces()
  const now = useNow()
  return (
    <SettingsPage
      title={t('trash.title')}
      lead={t('trash.lead')}
      actions={
        <Button asChild size="sm" variant="ghost">
          <Link to={settingsPaths.spaces}>{t('shell.spaces.title')}</Link>
        </Button>
      }
    >
      {trash.isPending ? (
        <ListLoading rows={3} />
      ) : trash.isError ? (
        <LoadError error={trash.error} onRetry={trash.refetch} />
      ) : trash.data.length ? (
        <ul className="grid max-w-175 gap-3">
          {trash.data.map((entry) => (
            <TrashCard
              key={entry.id}
              entry={entry}
              now={now}
              workspaceName={
                workspaces.find((workspace) => workspace.id === entry.workspace_id)?.name
              }
            />
          ))}
        </ul>
      ) : (
        <p className="flex items-center gap-2 text-fg-muted">
          <Trash2 aria-hidden className="size-4" />
          {t('trash.empty')}
        </p>
      )}
      <p className="mt-5 max-w-prose text-sm text-fg-muted">{t('trash.visibility')}</p>
    </SettingsPage>
  )
}

export function ServerWorkspaceTrashPage() {
  const { t, i18n } = useTranslation('settings')
  const trash = useServerTrash()
  const now = useNow()
  const columns = ['workspace', 'owners', 'deleted', 'purge', 'size'] as const
  return (
    <SettingsPage title={t('shell.server.workspaces')} lead={t('trash.server.lead')}>
      <h2 className="font-display text-xl font-semibold tracking-heading">{t('trash.title')}</h2>
      <p className="mt-1 mb-4 text-sm text-fg-muted">{t('trash.server.restoreHelp')}</p>
      {trash.isPending ? (
        <ListLoading rows={3} />
      ) : trash.isError ? (
        <LoadError error={trash.error} onRetry={trash.refetch} />
      ) : trash.data.length ? (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-left text-sm">
            <thead className="bg-subtle text-fg-muted">
              <tr>
                {columns.map((column) => (
                  <th key={column} scope="col" className="px-3 py-2 font-semibold">
                    {t(`trash.server.columns.${column}`)}
                  </th>
                ))}
                <th scope="col" className="sr-only">
                  {t('trash.restore')}
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {trash.data.map((entry) => {
                const days = daysLeft(entry.purge_at, now)
                return (
                  <tr key={entry.id}>
                    <th scope="row" className="px-3 py-3 text-left font-semibold">
                      <span className="flex items-center gap-2">
                        <Avatar
                          name={entry.name}
                          icon={entry.icon}
                          decorative
                          size="sm"
                          shape="square"
                        />
                        {entry.name}
                      </span>
                    </th>
                    <td className="px-3 py-3">{formatList(entry.owners, i18n.language)}</td>
                    <td className="px-3 py-3 text-fg-muted">
                      {formatDateTime(entry.trashed_at, i18n.language)}
                    </td>
                    <td className="px-3 py-3">
                      <div>{formatDate(entry.purge_at, i18n.language)}</div>
                      <div
                        className={cn('text-xs', days <= 3 ? 'text-warning-text' : 'text-fg-muted')}
                      >
                        {days ? t('trash.days', { count: days }) : t('trash.expired')}
                      </div>
                    </td>
                    <td className="px-3 py-3 text-fg-muted tabular-nums">
                      {formatBytes(entry.size_bytes, i18n.language)}
                    </td>
                    <td className="px-3 py-3">
                      <Restore entry={entry} days={days} server />
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-fg-muted">{t('trash.server.empty')}</p>
      )}
    </SettingsPage>
  )
}

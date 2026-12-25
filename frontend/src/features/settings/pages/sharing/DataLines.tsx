import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { ExportPanel } from '@/features/exports/ExportPanel'
import { useSetStaleDays } from '@/features/health/api'
import { MAX_DAYS, MIN_DAYS, validDays } from '@/features/health/days'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useWorkspaceSettings } from '../../api'
import { useSaveLine } from '../../lines/context'
import { SaveField } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { useLineName } from '../../lines/names'
import { daysLeft, useRestore, useTrash } from '../../trash/api'
import type { TrashEntry } from '../../trash/api'
import { Item, Items, LineFailed, touch, useAccessTo } from '../pieces'

export function ExportLine() {
  const { t } = useTranslation('settings')
  return (
    <Line id="ws.export" value={t('wsSharing.export.value')}>
      <ExportPanel workspaceId={useCurrentWorkspace().id} />
    </Line>
  )
}

export function TrashLine() {
  return useAccessTo('ws.trash') === 'hidden' ? null : <Trash />
}

/** The deleted projects of this workspace; a deleted workspace is brought back from the menu. */
function Trash() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const trash = useTrash()
  const [now] = useState(Date.now)
  if (trash.isError) return <LineFailed id="ws.trash" query={trash} />
  const entries = trash.data
    ?.filter((entry) => entry.kind === 'project' && entry.workspace_id === workspace.id)
    .sort((a, b) => Date.parse(a.purge_at) - Date.parse(b.purge_at))
  const [first] = entries ?? []
  return (
    <Line
      id="ws.trash"
      value={
        !entries
          ? undefined
          : !first
            ? t('wsSharing.trash.empty')
            : entries.length > 1
              ? t('wsSharing.trash.many', { count: entries.length })
              : t('wsSharing.trash.one', { name: first.name, count: daysLeft(first.purge_at, now) })
      }
    >
      {entries?.length ? (
        <Items>
          {entries.map((entry) => (
            <TrashedProject key={entry.id} entry={entry} days={daysLeft(entry.purge_at, now)} />
          ))}
        </Items>
      ) : (
        <p className="text-fg-muted">{t('wsSharing.trash.nothing')}</p>
      )}
    </Line>
  )
}

function TrashedProject({ entry, days }: { entry: TrashEntry; days: number }) {
  const { t, i18n } = useTranslation('settings')
  const notify = useToast()
  const restore = useRestore(false, (restored) =>
    notify({ title: t('wsSharing.trash.back', { name: restored.name }) }),
  )
  const expired =
    days === 0 || (isApiError(restore.error) && restore.error.code === 'trash.expired')
  return (
    <Item
      icon={<Avatar name={entry.name} icon={entry.icon} size="xs" shape="square" decorative />}
      title={entry.name}
      sub={
        <>
          {expired
            ? t('trash.expired')
            : t('wsSharing.trash.line', {
                date: formatDate(entry.trashed_at, i18n.language),
                count: days,
              })}
          {restore.isError && !expired ? (
            <span role="alert" className="block text-danger-text">
              {errorMessage(restore.error)}
            </span>
          ) : null}
        </>
      }
      end={
        <Button
          size="sm"
          className={touch}
          aria-label={t('wsSharing.trash.restoreNamed', { name: entry.name })}
          disabled={expired}
          loading={restore.isPending}
          onClick={() => restore.mutate(entry)}
        >
          {t('wsSharing.trash.restore')}
        </Button>
      }
    />
  )
}

export function StaleLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.stale')
  const workspace = useCurrentWorkspace()
  const settings = useWorkspaceSettings(workspace.id)
  const change = useSetStaleDays(workspace.id)
  const { save, saving } = useSaveLine('ws.stale')
  if (settings.isError) return <LineFailed id="ws.stale" query={settings} />
  const days = settings.data?.stale_page_days
  return (
    <Line id="ws.stale" value={days && t('wsSharing.stale.value', { count: days })}>
      {days ? (
        <SaveField
          label={label}
          value={String(days)}
          inputMode="numeric"
          maxLength={4}
          className="max-w-60"
          suffix={t('wsSharing.stale.days')}
          help={t('wsSharing.stale.help')}
          validate={(text) =>
            validDays(text) === null
              ? t('wsSharing.stale.invalid', { min: MIN_DAYS, max: MAX_DAYS })
              : null
          }
          saving={saving}
          onSave={(text) =>
            void save(() => change.mutateAsync(validDays(text)!), {
              undo: () => change.mutateAsync(days),
            })
          }
        />
      ) : null}
    </Line>
  )
}

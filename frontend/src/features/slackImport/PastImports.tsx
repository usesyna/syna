import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { formatDateTime } from '@/lib/format'
import { useRemoveSlack, useSlackImports } from './api'
import type { SlackImportSummary } from './api'
import { slackPaths } from './paths'

/** The imports of the workspace. What is in one is only for who uploaded it. */
export function PastImports({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('slackImport')
  const imports = useSlackImports(workspace.id)
  if (imports.isError)
    return <LoadError error={imports.error} onRetry={() => void imports.refetch()} />
  if (!imports.data?.length) return null
  return (
    <section aria-labelledby="slack-past" className="grid gap-2">
      <h2 id="slack-past" className="text-sm font-semibold">
        {t('past.title')}
      </h2>
      <ul className="divide-y divide-border border-y border-border">
        {imports.data.map((row) => (
          <Past key={row.id} row={row} workspace={workspace} />
        ))}
      </ul>
    </section>
  )
}

function Past({ row, workspace }: { row: SlackImportSummary; workspace: Workspace }) {
  const { t, i18n } = useTranslation('slackImport')
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
      <span className="min-w-0 flex-[1_1_12rem]">
        <span className="block font-medium">{t(`state.${row.state}`)}</span>
        <span className="block text-sm text-fg-muted">
          {t('past.by', {
            name: row.mine ? t('past.you') : (row.created_by_name ?? t('past.someone')),
            date: formatDateTime(row.created_at, i18n.language),
          })}
        </span>
      </span>
      {row.mine ? (
        <Button asChild size="sm">
          <Link to={slackPaths.run(workspace.slug, row.id)}>{t('past.open')}</Link>
        </Button>
      ) : null}
      {row.can_remove ? (
        <RemoveButton workspaceId={workspace.id} importId={row.id} size="sm" />
      ) : null}
    </li>
  )
}

/** Deletes everything an import brought in, after saying what that means. */
export function RemoveButton({
  workspaceId,
  importId,
  size,
}: {
  workspaceId: string
  importId: string
  size?: 'sm'
}) {
  const { t } = useTranslation('slackImport')
  const remove = useRemoveSlack(workspaceId)
  const [asking, setAsking] = useState(false)
  return (
    <>
      <Button size={size} variant="ghost" onClick={() => setAsking(true)}>
        {t('remove.button')}
      </Button>
      <ConfirmDialog
        open={asking}
        onOpenChange={setAsking}
        title={t('remove.title')}
        confirmLabel={t('remove.confirm')}
        destructive
        pending={remove.isPending}
        error={remove.error}
        onConfirm={() => remove.mutate(importId, { onSuccess: () => setAsking(false) })}
      >
        <p>{t('remove.body')}</p>
        <p>{t('remove.kept')}</p>
      </ConfirmDialog>
    </>
  )
}

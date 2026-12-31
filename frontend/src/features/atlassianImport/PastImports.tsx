import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { formatDateTime, formatList, formatNumber } from '@/lib/format'
import { useAtlassianImports, useKept, useRemove } from './api'
import type { AtlassianImportSummary } from './api'
import { atlassianPaths, useCameFrom } from './paths'
import { kindName } from './words'

/** The imports of the workspace. What is in one is only for who started it. */
export function PastImports({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('atlassianImport')
  const imports = useAtlassianImports(workspace.id)
  if (imports.isError)
    return <LoadError error={imports.error} onRetry={() => void imports.refetch()} />
  if (!imports.data?.length) return null
  return (
    <section aria-labelledby="backup-past" className="grid gap-2">
      <h2 id="backup-past" className="text-sm font-semibold">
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

function Past({ row, workspace }: { row: AtlassianImportSummary; workspace: Workspace }) {
  const { t, i18n } = useTranslation('atlassianImport')
  const from = useCameFrom()
  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5">
      <span className="min-w-0 flex-[1_1_12rem]">
        <span className="block font-medium">
          {row.product ? `${t(`product.${row.product}`)}: ` : null}
          {t(`state.${row.state}`)}
        </span>
        <span className="block text-sm text-fg-muted">
          {t('past.by', {
            name: row.mine ? t('past.you') : (row.created_by_name ?? t('past.someone')),
            date: formatDateTime(row.created_at, i18n.language),
          })}
        </span>
      </span>
      {row.mine ? (
        <Button asChild size="sm">
          <Link to={atlassianPaths.run(workspace.slug, row.id, from)}>{t('past.open')}</Link>
        </Button>
      ) : null}
      {row.can_remove ? (
        <RemoveButton workspaceId={workspace.id} importId={row.id} size="sm" />
      ) : null}
    </li>
  )
}

/** Takes out what an import brought in, after saying what goes and what stays. */
export function RemoveButton({
  workspaceId,
  importId,
  size,
}: {
  workspaceId: string
  importId: string
  size?: 'sm'
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const remove = useRemove(workspaceId)
  const [asking, setAsking] = useState(false)
  const kept = useKept(importId, asking)
  const changed = kept.data ? keptText(kept.data, i18n.language, t) : ''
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
        <p role="status">
          {kept.isPending
            ? t('remove.looking')
            : kept.isError
              ? t('remove.kept')
              : changed
                ? t('remove.changed', { kept: changed })
                : t('remove.nothingChanged')}
        </p>
      </ConfirmDialog>
    </>
  )
}

// What Syna keeps them as, and what a person sees: a page, or nothing of its own.
const SHOWN_AS: Record<string, string | null> = {
  extra_page: 'page',
  kept_comments: 'page',
  audience: null,
  issue_key: null,
}

/** "Pages (12), Issues (3)". */
export function keptText(
  kept: Record<string, number>,
  language: string,
  t: Parameters<typeof kindName>[1],
): string {
  const shown = new Map<string, number>()
  for (const [kind, count] of Object.entries(kept)) {
    const as = kind in SHOWN_AS ? SHOWN_AS[kind] : kind
    if (as && count) shown.set(as, (shown.get(as) ?? 0) + count)
  }
  return formatList(
    [...shown].map(([kind, count]) => `${kindName(kind, t)} (${formatNumber(count, language)})`),
    language,
  )
}

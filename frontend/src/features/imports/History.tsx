import { FileArchive } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { formatDateTime, formatNumber } from '@/lib/format'
import { useProjectImports } from './api'
import type { Import, ImportState } from './api'
import { importPaths } from './paths'

const TONES: Record<ImportState, 'neutral' | 'success' | 'warning' | 'danger' | 'info'> = {
  analyzed: 'warning',
  queued: 'info',
  running: 'info',
  done: 'success',
  failed: 'danger',
  undone: 'neutral',
  cancelled: 'neutral',
}

/** The imports of a project: when, by whom, how it ended, and a way into the report. */
export function ImportHistory({
  workspaceSlug,
  project,
}: {
  workspaceSlug: string
  project: Project
}) {
  const { t } = useTranslation('imports')
  const imports = useProjectImports(project.id)

  return (
    <section aria-labelledby="import-history" className="grid gap-3">
      <h2 id="import-history" className="font-display text-xl font-semibold tracking-heading">
        {t('history.title')}
      </h2>
      {imports.isPending ? (
        <div aria-busy className="grid gap-4 py-2">
          <span className="sr-only">{t('history.loading')}</span>
          <Skeleton className="w-2/3" />
          <Skeleton className="w-1/2" />
        </div>
      ) : imports.isError ? (
        <LoadError error={imports.error} onRetry={() => void imports.refetch()} className="p-0" />
      ) : imports.data.length === 0 ? (
        <p className="border-t border-border pt-3 text-sm text-fg-muted">{t('history.empty')}</p>
      ) : (
        <ul className="border-y border-border">
          {imports.data.map((row) => (
            <HistoryRow key={row.id} row={row} workspaceSlug={workspaceSlug} project={project} />
          ))}
        </ul>
      )}
    </section>
  )
}

function HistoryRow({
  row,
  workspaceSlug,
  project,
}: {
  row: Import
  workspaceSlug: string
  project: Project
}) {
  const { t, i18n } = useTranslation('imports')
  const counts =
    row.state === 'done' || row.state === 'undone'
      ? [
          t('history.pages', {
            count: row.analysis.pages,
            formatted: formatNumber(row.analysis.pages, i18n.language),
          }),
          t('history.attachments', {
            count: row.analysis.attachments,
            formatted: formatNumber(row.analysis.attachments, i18n.language),
          }),
        ].join(', ')
      : null
  const action =
    row.state === 'analyzed'
      ? t('history.continue')
      : row.state === 'queued' || row.state === 'running'
        ? t('history.follow')
        : t('history.open')

  return (
    <li className="flex flex-wrap items-center gap-x-3 gap-y-1.5 border-b border-border py-3 last:border-b-0">
      <FileArchive aria-hidden className="shrink-0 text-fg-subtle" />
      <div className="min-w-0 flex-1 basis-56">
        <p className="truncate font-medium">{row.file_name}</p>
        <p className="text-xs text-fg-subtle">
          {t(`format.${row.format}`)} · {formatDateTime(row.created_at, i18n.language)} ·{' '}
          {t('history.byYou')}
          {counts ? ` · ${counts}` : ''}
        </p>
      </div>
      <Badge tone={TONES[row.state]}>{t(`state.${row.state}`)}</Badge>
      <Button asChild size="sm">
        <Link to={importPaths.run(workspaceSlug, project.slug, row.id)}>
          {action}
          <span className="sr-only"> {row.file_name}</span>
        </Link>
      </Button>
    </li>
  )
}

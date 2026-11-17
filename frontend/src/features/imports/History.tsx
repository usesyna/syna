import {
  CircleCheck,
  CircleDot,
  CircleMinus,
  CircleX,
  Clock,
  FileArchive,
  LoaderCircle,
  Undo2,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm } from '@/components/ui/icon'
import { cn } from '@/lib/cn'
import { formatDateTime, formatNumber } from '@/lib/format'
import { useProjectImports } from './api'
import type { Import, ImportState } from './api'
import { importPaths } from './paths'

// How each state reads in the list: a mark and a colour, like Verified on a memory.
const STATES: Record<ImportState, { icon: LucideIcon; tone: string }> = {
  analyzed: { icon: CircleDot, tone: 'text-warning-text' },
  queued: { icon: Clock, tone: 'text-info-text' },
  running: { icon: LoaderCircle, tone: 'text-info-text' },
  done: { icon: CircleCheck, tone: 'text-success-text' },
  failed: { icon: CircleX, tone: 'text-danger-text' },
  undone: { icon: Undo2, tone: 'text-fg-subtle' },
  cancelled: { icon: CircleMinus, tone: 'text-fg-subtle' },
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
        {imports.data?.length ? (
          <span
            aria-hidden
            className="ml-2 font-text text-sm font-medium text-fg-subtle tabular-nums"
          >
            {imports.data.length}
          </span>
        ) : null}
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
        <ul className="-mx-3 border-t border-border-strong">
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
  const analysis = row.analysis
  const counts =
    (row.state === 'done' || row.state === 'undone') && analysis
      ? [
          t('history.pages', {
            count: analysis.pages,
            formatted: formatNumber(analysis.pages, i18n.language),
          }),
          t('history.attachments', {
            count: analysis.attachments,
            formatted: formatNumber(analysis.attachments, i18n.language),
          }),
        ].join(', ')
      : null
  const action =
    row.state === 'analyzed'
      ? t('history.continue')
      : row.state === 'queued' || row.state === 'running'
        ? t('history.follow')
        : t('history.open')

  const state = STATES[row.state]
  const StateIcon = state.icon

  const status = (
    <span className={cn('inline-flex items-center gap-1 text-xs font-semibold', state.tone)}>
      <StateIcon aria-hidden className={iconSm} />
      {t(`state.${row.state}`)}
    </span>
  )

  return (
    <li className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 border-b border-border px-3 py-2.5 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle sm:grid-cols-[auto_minmax(0,1fr)_auto_auto]">
      <FileArchive
        aria-hidden
        className="shrink-0 text-fg-subtle max-sm:row-span-2 max-sm:mt-0.5 max-sm:self-start"
      />
      <div className="min-w-0">
        <p className="truncate font-medium">{row.file_name}</p>
        <p className="text-xs text-fg-subtle">
          {t(`format.${row.format}`)} · {formatDateTime(row.created_at, i18n.language)} ·{' '}
          {t('history.byYou')}
          {counts ? ` · ${counts}` : row.details_hidden ? ` · ${t('history.hidden')}` : ''}
        </p>
      </div>
      <div className="whitespace-nowrap max-sm:col-start-2 max-sm:row-start-2 max-sm:mt-1">
        {status}
      </div>
      <Button
        asChild
        size="sm"
        variant="ghost"
        className="max-sm:col-start-3 max-sm:row-span-2 max-sm:row-start-1"
      >
        <Link to={importPaths.run(workspaceSlug, project.slug, row.id)}>
          {action}
          <span className="sr-only"> {row.file_name}</span>
        </Link>
      </Button>
    </li>
  )
}

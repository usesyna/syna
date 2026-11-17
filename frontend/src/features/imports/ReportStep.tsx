import { ChevronRight, CircleCheck, CircleX, FileText, Undo2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import type { Project, Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { pagePaths } from '@/features/pages/paths'
import { cn } from '@/lib/cn'
import { formatDateTime, formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useCancelImport, useConfirmImport, useUndoImport } from './api'
import type { Import } from './api'
import { Counts } from './Counts'
import { disclosureRow, Issues } from './Issues'
import { importPaths } from './paths'
import { importErrorMessage } from './codes'

interface ReportStepProps {
  row: Import
  workspace: Workspace
  project: Project
}

/** Step four: how it ended. What was made, what was not, and the way back while there is one. */
export function ReportStep({ row, workspace, project }: ReportStepProps) {
  switch (row.state) {
    case 'done':
      return <DoneReport row={row} workspace={workspace} project={project} />
    case 'failed':
      return <FailedReport row={row} workspace={workspace} project={project} />
    case 'undone':
      return <Ended row={row} workspace={workspace} project={project} kind="undone" />
    default:
      return <Ended row={row} workspace={workspace} project={project} kind="cancelled" />
  }
}

function DoneReport({ row, workspace, project }: ReportStepProps) {
  const { t, i18n } = useTranslation('imports')
  const notify = useToast()
  const undo = useUndoImport(row.id)
  const [confirming, setConfirming] = useState(false)
  const report = row.report
  const root = report?.created.find((page) => page.page_id === row.root_page_id)
  const rootTitle = root?.title || t('report.untitled')
  const total = report?.created.length ?? 0

  function doUndo() {
    undo.mutate(undefined, {
      onSuccess: () => {
        setConfirming(false)
        notify({ title: t('undo.done', { title: rootTitle }) })
      },
    })
  }

  return (
    <div className="grid gap-8">
      <section aria-labelledby="made" className="grid gap-4">
        <div className="flex items-start gap-3">
          <CircleCheck aria-hidden className="mt-1 size-5 shrink-0 text-success" />
          <div className="min-w-0">
            <h2 id="made" className="font-display text-xl font-semibold tracking-heading">
              {t('report.done', { file: row.file_name })}
            </h2>
            <p className="text-sm text-fg-subtle">
              {row.finished_at
                ? t('report.finished', { date: formatDateTime(row.finished_at, i18n.language) })
                : null}
            </p>
          </div>
        </div>
        {row.details_hidden ? (
          <p className="border-y border-border py-3 text-sm text-fg-muted">{t('report.hidden')}</p>
        ) : null}
        {report ? (
          <Counts
            variant="report"
            pages={report.pages}
            databases={report.databases}
            attachments={report.attachments}
            attachmentBytes={report.attachment_bytes}
          />
        ) : null}
        {report ? (
          <div className="grid">
            <Issues
              tone="skip"
              title={t('issues.skippedDone', { count: report.skipped.length })}
              explanation={t('issues.skippedHelpDone')}
              issues={report.skipped}
            />
            <Issues
              tone="loss"
              title={t('issues.degradedDone', { count: report.degraded.length })}
              explanation={t('issues.degradedHelpDone')}
              issues={report.degraded}
            />
            {report.skipped.length + report.degraded.length === 0 ? (
              <p className="border-b border-border py-2.5 text-sm text-fg-muted">
                {t('report.allKept')}
              </p>
            ) : null}
            {total > 0 ? <CreatedPages row={row} workspace={workspace} project={project} /> : null}
          </div>
        ) : null}
      </section>

      <div className="flex flex-wrap items-center gap-2">
        {row.root_page_id ? (
          <Button asChild variant="primary">
            <Link to={pagePaths.page(workspace.slug, project.slug, row.root_page_id)}>
              {t('report.open')}
            </Link>
          </Button>
        ) : null}
        <Button asChild variant="ghost">
          <Link to={importPaths.start(workspace.slug, project.slug)}>{t('report.another')}</Link>
        </Button>
        {row.undo_until ? (
          <div className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 sm:ml-auto sm:w-auto">
            <span className="text-sm text-fg-subtle">
              {t('undo.until', { date: formatDateTime(row.undo_until, i18n.language) })}
            </span>
            <Button onClick={() => setConfirming(true)}>
              <Undo2 aria-hidden />
              {t('undo.button')}
            </Button>
          </div>
        ) : (
          <p className="text-sm text-fg-subtle sm:ml-auto">{t('undo.expired')}</p>
        )}
      </div>

      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={t('undo.title')}
        confirmLabel={t('undo.confirm')}
        destructive
        pending={undo.isPending}
        onConfirm={doUndo}
      >
        <p>
          {t(total > 1 ? 'undo.body' : 'undo.bodyAlone', {
            title: rootTitle,
            count: Math.max(0, total - 1),
            formatted: formatNumber(Math.max(0, total - 1), i18n.language),
            project: project.name,
          })}
        </p>
        <p>{t('undo.added')}</p>
        <p>{t('undo.restore')}</p>
        {undo.error ? <FormAlert>{importErrorMessage(undo.error)}</FormAlert> : null}
      </ConfirmDialog>
    </div>
  )
}

/** The pages the import made, as a tree under the one it created first. */
function CreatedPages({ row, workspace, project }: ReportStepProps) {
  const { t } = useTranslation('imports')
  const created = row.report?.created ?? []
  const SHOWN = 200
  const children = new Map<string | null, typeof created>()
  for (const page of created) {
    const key =
      page.parent_id && created.some((other) => other.page_id === page.parent_id)
        ? page.parent_id
        : null
    children.set(key, [...(children.get(key) ?? []), page])
  }
  const rows: { id: string; title: string; depth: number }[] = []
  const walk = (parent: string | null, depth: number) => {
    for (const page of children.get(parent) ?? []) {
      rows.push({ id: page.page_id, title: page.title, depth })
      walk(page.page_id, depth + 1)
    }
  }
  walk(null, 0)

  return (
    <details className="group border-b border-border">
      <summary className={disclosureRow}>
        <ChevronRight
          aria-hidden
          className="size-3.5 shrink-0 text-fg-subtle transition-transform duration-(--duration-fast) group-open:rotate-90 motion-reduce:transition-none"
        />
        {t('report.created', { count: created.length })}
      </summary>
      <ul className="-mx-1.5 max-h-80 overflow-y-auto pb-3 pl-5.5 text-sm">
        {rows.slice(0, SHOWN).map((entry) => (
          <li key={entry.id} style={{ paddingLeft: Math.min(entry.depth, 8) * 16 }}>
            <Link
              to={pagePaths.page(workspace.slug, project.slug, entry.id)}
              className={cn(
                'flex h-7.5 items-center gap-2 rounded-md px-1.5 text-fg transition-colors duration-(--duration-fast) ease-out hover:bg-subtle',
                'focus-visible:shadow-focus focus-visible:outline-none',
              )}
            >
              <FileText aria-hidden className="shrink-0 text-fg-subtle" />
              <span className="min-w-0 truncate">{entry.title || t('report.untitled')}</span>
            </Link>
          </li>
        ))}
        {rows.length > SHOWN ? (
          <li className="px-1.5 py-1 text-xs text-fg-subtle">
            {t('report.moreCreated', { count: rows.length - SHOWN })}
          </li>
        ) : null}
      </ul>
    </details>
  )
}

function FailedReport({ row, workspace, project }: ReportStepProps) {
  const { t } = useTranslation('imports')
  const navigate = useNavigate()
  const confirm = useConfirmImport(row.id)
  const cancel = useCancelImport(row.id)
  const error = confirm.error ?? cancel.error
  return (
    <div className="grid gap-6">
      <div className="flex items-start gap-3">
        <CircleX aria-hidden className="mt-0.5 size-5 shrink-0 text-danger" />
        <p className="min-w-0 text-fg-muted">{t('report.failedHelp')}</p>
      </div>
      {row.error ? (
        <Callout tone="warning" label={t('report.reason')}>
          <span lang="en">{row.error}</span>
        </Callout>
      ) : null}
      {error ? <FormAlert>{importErrorMessage(error)}</FormAlert> : null}
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" loading={confirm.isPending} onClick={() => confirm.mutate()}>
          {t('report.retry')}
        </Button>
        <Button
          variant="ghost"
          loading={cancel.isPending}
          onClick={() =>
            cancel.mutate(undefined, {
              onSuccess: () => void navigate(importPaths.start(workspace.slug, project.slug)),
            })
          }
        >
          {t('report.discard')}
        </Button>
      </div>
    </div>
  )
}

function Ended({
  row,
  workspace,
  project,
  kind,
}: ReportStepProps & { kind: 'undone' | 'cancelled' }) {
  const { t } = useTranslation('imports')
  return (
    <div className="grid gap-6">
      <p className="max-w-(--measure) text-fg-muted">
        {t(`report.${kind}Help`, { file: row.file_name, project: project.name })}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button asChild variant="primary">
          <Link to={importPaths.start(workspace.slug, project.slug)}>{t('report.another')}</Link>
        </Button>
        {kind === 'undone' ? (
          <Button asChild>
            <Link to={pagePaths.trash(workspace.slug, project.slug)}>{t('report.trash')}</Link>
          </Button>
        ) : null}
      </div>
    </div>
  )
}

import { History, Pencil } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { iconSm, iconXs } from '@/components/ui/icon'
import {
  DerivedFrom,
  RedoDialog,
  SourcesDialog,
  isOutdated,
  useConfirmSummary,
  useOutdatedReasons,
  useSummary,
  useSummaryError,
} from '@/features/memories/summary'
import type { DerivedSource } from '@/features/memories/summary'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { PageOut } from '../api'

/** Where a source of a page opens: a page or a whiteboard as itself, anything else in the memory. */
export function sourceHref(workspaceSlug: string, source: DerivedSource): string {
  if (source.page_id) return `/pages/${source.page_id}`
  if (source.whiteboard_id) return `/whiteboards/${source.whiteboard_id}`
  return paths.memory(workspaceSlug, source.item_id)
}

/**
 * The page as a summary: a notice when it may be outdated (a redo was asked, or a source
 * changed after it was written), and the items it was derived from that the reader opens.
 */
export function PageSummary({
  page,
  workspace,
  canEdit,
  editingSources,
  onEditingSourcesChange,
  askingRedo,
  onAskingRedoChange,
}: {
  page: PageOut
  workspace: Workspace
  canEdit: boolean
  editingSources: boolean
  onEditingSourcesChange: (open: boolean) => void
  askingRedo: boolean
  onAskingRedoChange: (open: boolean) => void
}) {
  const { t } = useTranslation('memories')
  const notify = useToast()
  const reasons = useOutdatedReasons()
  const target = { kind: 'page', id: page.id } as const
  const summary = useSummary(target).data
  const confirm = useConfirmSummary(target)
  const failure = useSummaryError()
  const sources = summary?.derived_from ?? []

  return (
    <>
      {summary && isOutdated(summary) ? (
        <div
          role="status"
          className="mt-3 flex items-start gap-3 rounded-lg bg-warning-soft p-3 text-sm"
        >
          <History aria-hidden className={cn(iconSm, 'mt-0.5 shrink-0 text-warning-text')} />
          <div className="min-w-0">
            <p className="font-medium text-fg">{t('summary.pageTitle')}</p>
            <p className="mt-1 text-fg-muted">{reasons(summary)}</p>
            {summary.needs_redo && summary.redo_note ? (
              <blockquote className="mt-1.5 border-l-2 border-border-strong pl-2.5 break-words text-fg-muted">
                {summary.redo_note}
              </blockquote>
            ) : null}
            <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
              {canEdit ? (
                <Button
                  size="sm"
                  loading={confirm.isPending}
                  title={t('summary.confirmHelp')}
                  onClick={() =>
                    confirm.mutate(summary.revision, {
                      onSuccess: () => notify({ title: t('summary.confirmed') }),
                      onError: (error) =>
                        notify({
                          tone: 'error',
                          title: t('summary.failed'),
                          description: failure(error),
                        }),
                    })
                  }
                >
                  {t('summary.confirm')}
                </Button>
              ) : null}
              <span className="text-xs text-fg-subtle">{t('summary.clears')}</span>
            </div>
          </div>
        </div>
      ) : null}

      {sources.length ? (
        <div className="mt-2 flex flex-wrap items-center gap-x-2">
          <DerivedFrom
            sources={sources}
            link={(source, title) => (
              <Link
                to={sourceHref(workspace.slug, source)}
                className="max-w-64 truncate rounded-xs font-medium text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
              >
                {title}
              </Link>
            )}
          />
          {canEdit ? (
            <button
              type="button"
              onClick={() => onEditingSourcesChange(true)}
              aria-label={t('summary.sources.edit')}
              title={t('summary.sources.edit')}
              className="grid size-(--control-xs) cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg focus-visible:shadow-focus focus-visible:outline-none"
            >
              <Pencil aria-hidden className={iconXs} />
            </button>
          ) : null}
        </div>
      ) : null}

      {canEdit ? (
        <SourcesDialog
          target={target}
          workspaceId={workspace.id}
          summary={summary}
          open={editingSources}
          onOpenChange={onEditingSourcesChange}
        />
      ) : null}
      {canEdit ? (
        <RedoDialog target={target} open={askingRedo} onOpenChange={onAskingRedoChange} />
      ) : null}
    </>
  )
}

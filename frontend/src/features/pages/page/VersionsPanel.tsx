import { ArrowLeft, GitCompareArrows, History, RotateCcw, X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { Suspense, useState } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Badge } from '@/components/ui/Badge'
import { Button, IconButton } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { DotSeparator } from '@/components/ui/Citation'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { useMenuReturnFocus } from '@/components/ui/DropdownMenu'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { Input } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { GroupedWrites } from '@/features/audit/GroupedWrites'
import { overlaySheetClasses, veilClasses } from '@/features/shell/DockedPanel'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useRestoreRevision, useRevision, useRevisions, useSaveVersion } from '../api'
import type { PageRevision } from '../api'
import { fullDate, timeAgo } from '../time'
import { RevisionComparison } from './RevisionComparison'
import type { ComparisonSelection } from './RevisionComparison'
import { attribution, revisionWriter, versionName } from './versionLabels'

const RevisionDocument = lazyWithRecovery(() => import('../editor/RevisionDocument'))

interface VersionsPanelProps {
  pageId: string
  canEdit: boolean
  canCompare?: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
}

/** Past versions of the page: when, by whom, what it said; restore or save one. */
export function VersionsPanel({
  pageId,
  canEdit,
  canCompare,
  open,
  onOpenChange,
}: VersionsPanelProps) {
  const { t } = useTranslation('pages')
  const [previewing, setPreviewing] = useState<PageRevision | null>(null)
  const [comparison, setComparison] = useState<ComparisonSelection | null>(null)
  // Opened from the page's menu, it gives the focus back to the menu's button.
  const returnFocus = useMenuReturnFocus()
  const revisions = useRevisions(pageId, open)
  const first = revisions.data?.[0]
  const startComparison = (revision: PageRevision) => {
    setPreviewing(null)
    setComparison({ from: revision.id, to: null })
  }
  return (
    <>
      <DialogPrimitive.Root
        open={open}
        onOpenChange={(next) => {
          if (!next) setComparison(null)
          onOpenChange(next)
        }}
      >
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className={veilClasses} />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            onCloseAutoFocus={() => returnFocus?.()}
            className={cn(
              comparison
                ? 'glass-modal fixed inset-0 z-(--z-modal) flex flex-col overflow-hidden outline-none max-sm:pt-(--safe-top) max-sm:pb-(--safe-bottom) sm:top-(--sheet-top) sm:right-(--sheet-right) sm:bottom-(--sheet-bottom) sm:left-(--sheet-left) sm:rounded-xl'
                : cn(overlaySheetClasses, 'overflow-hidden'),
            )}
          >
            <header className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-glass-divider pr-2 pl-4">
              {comparison ? (
                <IconButton
                  label={t('versions.backToVersions')}
                  icon={<ArrowLeft aria-hidden />}
                  onClick={() => setComparison(null)}
                />
              ) : (
                <History aria-hidden className="text-fg-subtle" />
              )}
              <DialogPrimitive.Title className="mr-auto font-display text-lg font-semibold tracking-heading">
                {t(comparison ? 'versions.compare' : 'versions.title')}
              </DialogPrimitive.Title>
              <DialogPrimitive.Close asChild>
                <IconButton label={t('versions.close')} icon={<X aria-hidden />} tooltip={false} />
              </DialogPrimitive.Close>
            </header>
            {open && (
              <div className="flex min-h-0 flex-1">
                <div
                  className={cn(
                    'flex min-h-0 min-w-0 flex-col',
                    comparison
                      ? 'w-(--panel-width) shrink-0 border-r border-glass-divider phone:hidden'
                      : 'flex-1',
                  )}
                >
                  {canCompare && first && !comparison && !revisions.isError && (
                    <Button className="mx-4 mt-3 self-start" onClick={() => startComparison(first)}>
                      <GitCompareArrows aria-hidden className={iconSm} />
                      {t('versions.compare')}
                    </Button>
                  )}
                  <VersionList
                    pageId={pageId}
                    canEdit={canEdit}
                    revisions={revisions}
                    comparison={comparison}
                    onPreview={(revision) => {
                      if (comparison) {
                        setComparison({
                          from: revision.id,
                          to: comparison.to === revision.id ? null : comparison.to,
                        })
                      } else setPreviewing(revision)
                    }}
                  />
                </div>
                {comparison && (
                  <RevisionComparison
                    pageId={pageId}
                    canEdit={canEdit}
                    revisions={revisions}
                    selection={comparison}
                    onSelectionChange={setComparison}
                  />
                )}
              </div>
            )}
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
      {previewing ? (
        <VersionPreview
          pageId={pageId}
          revision={previewing}
          canEdit={canEdit}
          onClose={() => setPreviewing(null)}
          onCompare={canCompare ? () => startComparison(previewing) : undefined}
          onRestored={() => {
            setPreviewing(null)
            onOpenChange(false)
          }}
        />
      ) : null}
    </>
  )
}

function VersionList({
  pageId,
  canEdit,
  revisions,
  comparison,
  onPreview,
}: {
  pageId: string
  canEdit: boolean
  revisions: ReturnType<typeof useRevisions>
  comparison: ComparisonSelection | null
  onPreview: (revision: PageRevision) => void
}) {
  const { t } = useTranslation('pages')
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      {canEdit ? <SaveVersionForm pageId={pageId} /> : null}
      <div className="px-2 py-3">
        {revisions.isPending ? (
          <div aria-busy className="grid gap-4 px-2 py-2">
            <span className="sr-only">{t('versions.loading')}</span>
            <Skeleton className="w-3/4" />
            <Skeleton className="w-2/3" />
            <Skeleton className="w-3/4" />
          </div>
        ) : revisions.isError ? (
          <LoadError error={revisions.error} onRetry={revisions.refetch} className="p-2" />
        ) : revisions.data.length === 0 ? (
          <EmptyState
            icon={History}
            title={t('versions.emptyTitle')}
            description={t('versions.emptyBody')}
            className="px-2 py-4"
          />
        ) : (
          <ol aria-label={t('versions.listLabel')} className="grid gap-px">
            {comparison && (
              <li className="px-2 py-2 text-sm font-semibold text-fg">
                {t('versions.current')}
                {!comparison.to && (
                  <Badge className="ml-2" tone="info">
                    {t('versions.to')}
                  </Badge>
                )}
              </li>
            )}
            <GroupedWrites
              items={revisions.data}
              writerOf={revisionWriter}
              summary={() => 'versions'}
            >
              {(revision) => (
                <li key={revision.id}>
                  <VersionRow
                    revision={revision}
                    onPreview={() => onPreview(revision)}
                    selected={
                      comparison?.from === revision.id
                        ? t('versions.from')
                        : comparison?.to === revision.id
                          ? t('versions.to')
                          : undefined
                    }
                  />
                </li>
              )}
            </GroupedWrites>
          </ol>
        )}
      </div>
    </div>
  )
}

export function VersionRow({
  revision,
  onPreview,
  selected,
}: {
  revision: PageRevision
  onPreview: () => void
  selected?: string
}) {
  const { t, i18n } = useTranslation('pages')
  const name = versionName(revision, t)
  const by = attribution(revision.created_by_name, revision.agent, t)
  return (
    <button
      type="button"
      onClick={onPreview}
      className={cn(
        'grid w-full cursor-pointer gap-0.5 rounded-md px-2 py-2 text-left transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover active:bg-glass-active focus-visible:outline-none focus-visible:shadow-focus',
        selected && 'bg-glass-active',
      )}
    >
      <span className="flex min-w-0 items-center gap-2 text-md font-semibold text-fg">
        {selected && <Badge tone="info">{selected}</Badge>}
        <span className="truncate">{name}</span>
      </span>
      <span className="text-xs text-fg-subtle" title={fullDate(revision.created_at, i18n.language)}>
        {timeAgo(revision.created_at, i18n.language)}
        {by ? (
          <>
            <DotSeparator className="mx-1.5 align-middle" />
            {by}
          </>
        ) : null}
      </span>
    </button>
  )
}

function SaveVersionForm({ pageId }: { pageId: string }) {
  const { t } = useTranslation('pages')
  const notify = useToast()
  const save = useSaveVersion(pageId)
  const [label, setLabel] = useState('')

  function submit(event: FormEvent) {
    event.preventDefault()
    save.mutate(label.trim() || null, {
      onSuccess: () => {
        setLabel('')
        notify({ title: t('versions.saved') })
      },
    })
  }

  return (
    <form onSubmit={submit} className="grid gap-2 border-b border-glass-divider px-4 py-4">
      <label htmlFor="version-label" className="text-sm font-semibold">
        {t('versions.saveTitle')}
      </label>
      <p className="-mt-1 text-xs leading-snug text-fg-subtle">{t('versions.saveHelp')}</p>
      {save.isError ? <FormAlert>{errorMessage(save.error)}</FormAlert> : null}
      <div className="flex gap-2">
        <Input
          id="version-label"
          value={label}
          maxLength={120}
          placeholder={t('versions.labelPlaceholder')}
          onChange={(event) => setLabel(event.target.value)}
          className="min-w-0 flex-1"
        />
        <Button type="submit" variant="primary" loading={save.isPending}>
          {t('versions.save')}
        </Button>
      </div>
    </form>
  )
}

function VersionPreview({
  pageId,
  revision,
  canEdit,
  onClose,
  onCompare,
  onRestored,
}: {
  pageId: string
  revision: PageRevision
  canEdit: boolean
  onClose: () => void
  onCompare?: () => void
  onRestored: () => void
}) {
  const { t, i18n } = useTranslation('pages')
  const notify = useToast()
  const detail = useRevision(pageId, revision.id)
  const restore = useRestoreRevision(pageId)
  const when = fullDate(revision.created_at, i18n.language)
  const by = attribution(revision.created_by_name, revision.agent, t)

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-200 flex-col">
        <DialogHeader title={versionName(revision, t)} />
        <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
          <p className="text-sm text-fg-subtle">
            {revision.agent && by
              ? t('versions.keptAttributed', { when, by })
              : revision.created_by_name
                ? t('versions.keptBy', { when, name: revision.created_by_name })
                : t('versions.kept', { when })}
          </p>
          {restore.isError ? (
            <FormAlert>
              {restore.error instanceof ApiError && restore.error.status === 413
                ? t('versions.tooLarge')
                : errorMessage(restore.error)}
            </FormAlert>
          ) : null}
          <div className="paper rounded-lg px-5 py-4 text-fg">
            {revision.title ? (
              <p className="mb-3 font-display text-2xl leading-tight font-bold tracking-display">
                {revision.title}
              </p>
            ) : null}
            {detail.isPending ? (
              <PreviewSkeleton />
            ) : detail.isError ? (
              <LoadError error={detail.error} onRetry={detail.refetch} className="p-0" />
            ) : detail.data.html != null ? (
              <pre className="overflow-x-auto text-sm">
                <code>{detail.data.html}</code>
              </pre>
            ) : (
              <Suspense fallback={<PreviewSkeleton />}>
                <RevisionDocument content={detail.data.content ?? null} text={detail.data.text} />
              </Suspense>
            )}
          </div>
          {canEdit ? <Callout tone="note">{t('versions.restoreHelp')}</Callout> : null}
        </DialogBody>
        <DialogFooter>
          {onCompare && (
            <Button variant="ghost" className="mr-auto" onClick={onCompare}>
              <GitCompareArrows aria-hidden className={iconSm} />
              {t('versions.compare')}
            </Button>
          )}
          <DialogClose asChild>
            <Button>{t('versions.closePreview')}</Button>
          </DialogClose>
          {canEdit ? (
            <Button
              variant="primary"
              loading={restore.isPending}
              onClick={() =>
                restore.mutate(revision.id, {
                  onSuccess: () => {
                    notify({ title: t('versions.restored', { when }) })
                    onRestored()
                  },
                })
              }
            >
              <RotateCcw aria-hidden className={iconSm} />
              {t('versions.restoreThis')}
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function PreviewSkeleton() {
  const { t } = useTranslation('pages')
  return (
    <div aria-busy className="grid gap-3 py-2">
      <span className="sr-only">{t('versions.loading')}</span>
      <Skeleton className="w-full" />
      <Skeleton className="w-5/6" />
      <Skeleton className="w-2/3" />
    </div>
  )
}

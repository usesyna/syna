import { ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import type { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Skeleton } from '@/components/ui/Skeleton'
import { failureOf } from '@/features/embeds/parts'
import type { PageEditor } from '@/features/pages/editor/schema'
import { cn } from '@/lib/cn'
import { formatDateTime } from '@/lib/format'
import { useToast } from '@/lib/toast'
import {
  useDetachCheck,
  useDetachSyncedBlock,
  useRestoreSyncedBlock,
  useSyncedBlockRevisions,
} from './api'
import type { SyncedBlock } from './api'
import { changedLines } from './content'
import type { LineChange } from './content'
import { useSyncedUi } from './state'
import type { SyncedPlace } from './state'

/** The dialogs a synced block opens from its menu, kept by block id outside the document. */
export function SyncedDialogs({
  block,
  place,
  editor,
}: {
  block: SyncedBlock
  place: SyncedPlace
  editor: PageEditor
}) {
  const [ui, setUi] = useSyncedUi(place)
  const { hostId: pageId, containerId: blockId } = place
  const close = () => setUi({ dialog: null })
  if (ui.dialog === 'detach') {
    return (
      <DetachDialog
        block={block}
        pageId={pageId}
        containerId={blockId}
        onClose={close}
        onRemove={() => setUi({ dialog: 'remove' })}
      />
    )
  }
  if (ui.dialog === 'remove') {
    return (
      <RemoveDialog
        onClose={close}
        onRemove={() => {
          close()
          editor.removeBlocks([blockId])
        }}
      />
    )
  }
  if (ui.dialog === 'versions') {
    return <VersionsDialog id={block.id} canEdit={block.can_edit} onClose={close} />
  }
  return null
}

function Shell({
  title,
  onClose,
  children,
  footer,
  wide,
}: {
  title: string
  onClose: () => void
  children: React.ReactNode
  footer?: React.ReactNode
  wide?: boolean
}) {
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        className={cn(wide && 'flex max-h-[min(40rem,calc(var(--screen)-2rem))] w-140 flex-col')}
      >
        <DialogHeader title={title} />
        <DialogBody className={cn(wide && 'min-h-0 overflow-y-auto')}>{children}</DialogBody>
        {footer ? <DialogFooter>{footer}</DialogFooter> : null}
      </DialogContent>
    </Dialog>
  )
}

function Notice({ title, body, icon }: { title: string; body: string; icon?: ReactNode }) {
  return (
    <div className="flex items-start gap-2 rounded-md border border-border bg-subtle p-3 text-sm leading-snug">
      {icon}
      <div className="min-w-0 flex-1">
        <b className="block font-semibold text-fg">{title}</b>
        <span>{body}</span>
      </div>
    </div>
  )
}

function DetachDialog({
  block,
  pageId,
  containerId,
  onClose,
  onRemove,
}: {
  block: SyncedBlock
  pageId: string
  containerId: string
  onClose: () => void
  onRemove: () => void
}) {
  const { t } = useTranslation('syncedBlocks')
  const notify = useToast()
  const check = useDetachCheck(block.id, pageId)
  const detach = useDetachSyncedBlock(block.id)
  const refused = (error: unknown) =>
    isApiError(error, 409) && error.code === 'synced_block.detach_refused'
  const failure = detach.error
    ? isApiError(detach.error, 409) && detach.error.code === 'synced_block.version_conflict'
      ? t('detach.changed')
      : isApiError(detach.error, 409) && detach.error.code === 'synced_block.placement_missing'
        ? t('detach.moved')
        : errorMessage(detach.error)
    : null
  const onDetach = () =>
    detach.mutate(
      { page_id: pageId, container_id: containerId, base_version: block.version },
      {
        onSuccess: () => {
          onClose()
          notify({ tone: 'success', title: t('detach.done') })
        },
        // What the server found right before the change: ask again, to show why.
        onError: (error) => (refused(error) ? void check.refetch() : undefined),
      },
    )
  if (check.isPending) {
    return (
      <Shell title={t('detach.title')} onClose={onClose}>
        <div role="status" aria-busy="true" className="grid gap-2">
          <span className="sr-only">{t('detach.checking')}</span>
          <Skeleton className="h-4 w-2/3" />
          <Skeleton className="h-12" />
        </div>
      </Shell>
    )
  }
  if (check.isError) {
    return (
      <Shell
        title={t('detach.title')}
        onClose={onClose}
        footer={
          <Button variant="primary" onClick={() => void check.refetch()}>
            {t('form.retry')}
          </Button>
        }
      >
        <p role="alert" className="m-0 text-danger-text">
          {t('detach.failed')}
        </p>
      </Shell>
    )
  }
  if (check.data.allowed && !refused(detach.error)) {
    return (
      <Shell
        title={t('detach.title')}
        onClose={onClose}
        footer={
          <>
            <Button variant="ghost" onClick={onClose}>
              {t('form.cancel')}
            </Button>
            <Button variant="primary" onClick={onDetach} loading={detach.isPending}>
              {failure ? t('form.retry') : t('detach.confirm')}
            </Button>
          </>
        }
      >
        {failure ? (
          <p role="alert" className="m-0 text-danger-text">
            {failure}
          </p>
        ) : null}
        <DialogDescription className="m-0 text-fg">{t('detach.body')}</DialogDescription>
        <Notice
          icon={<ShieldCheck aria-hidden className="mt-0.5 size-4 shrink-0 text-secondary-text" />}
          title={t('detach.verified')}
          body={t('detach.verifiedBody')}
        />
      </Shell>
    )
  }
  const told = refused(detach.error) ? (detach.error as ApiError).params.reason : check.data.reason
  const reason = told === 'public' || told === 'original' ? told : 'audience'
  return (
    <Shell
      title={t('detach.refusedTitle')}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onRemove}>
            {t('menu.remove')}
          </Button>
          <Button variant="primary" onClick={onClose}>
            {t('detach.keep')}
          </Button>
        </>
      }
    >
      <Notice title={t(`detach.${reason}`)} body={t(`detach.${reason}Body`)} />
      <DialogDescription className="m-0">{t('detach.refusedHint')}</DialogDescription>
    </Shell>
  )
}

function RemoveDialog({ onClose, onRemove }: { onClose: () => void; onRemove: () => void }) {
  const { t } = useTranslation('syncedBlocks')
  return (
    <Shell
      title={t('remove.title')}
      onClose={onClose}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            {t('form.cancel')}
          </Button>
          <Button variant="primary" onClick={onRemove}>
            {t('remove.confirm')}
          </Button>
        </>
      }
    >
      <DialogDescription className="m-0 text-fg">{t('remove.body')}</DialogDescription>
    </Shell>
  )
}

function Change({ change }: { change: LineChange }) {
  const { t } = useTranslation('syncedBlocks')
  return change.kind === 'removed' ? (
    <del className="text-danger-text">
      <span className="sr-only">{t('versions.removedLine')}</span>
      {change.text}
    </del>
  ) : (
    <ins className="text-success-text no-underline">
      <span className="sr-only">{t('versions.addedLine')}</span>
      {change.text}
    </ins>
  )
}

/** The history of a synced block, for a reader of its original only (404 to anyone else);
 * `canEdit` offers to restore a version. */
export function VersionsDialog({
  id,
  canEdit,
  onClose,
}: {
  id: string
  canEdit: boolean
  onClose: () => void
}) {
  const { t, i18n } = useTranslation('syncedBlocks')
  const restoreFailure = (error: unknown) =>
    isApiError(error, 409) && error.code === 'synced_block.version_conflict'
      ? t('versions.conflict')
      : isApiError(error, 409) && error.code === 'synced_block.revision_level'
        ? t('versions.revisionLevel')
        : errorMessage(error)
  const [opened] = useState(Date.now)
  const revisions = useSyncedBlockRevisions(id, opened)
  const restore = useRestoreSyncedBlock(id)
  const notify = useToast()
  const [chosen, setChosen] = useState(0)
  // The version of the block when the history was read: the newest listed is older when it
  // was written at a level this person does not read.
  const version = revisions.data?.version
  const list = revisions.data?.revisions ?? []
  const current = list[chosen]
  const changes = current ? changedLines(current, list[chosen + 1]) : null
  return (
    <Shell title={t('versions.title')} onClose={onClose} wide>
      <DialogDescription className="m-0">{t('versions.lead')}</DialogDescription>
      {revisions.isPending ? (
        <Skeleton className="h-24" />
      ) : revisions.isError ? (
        failureOf(revisions.error) === 'hidden' ? (
          <p className="m-0">{t('unavailable.body')}</p>
        ) : (
          <p role="alert" className="m-0 text-danger-text">
            {t('versions.failed')}
          </p>
        )
      ) : list.length === 0 ? (
        <p className="m-0">{t('versions.none')}</p>
      ) : (
        <>
          <div className="grid gap-1" role="group" aria-label={t('versions.title')}>
            {list.map((revision, index) => (
              <button
                key={revision.id}
                type="button"
                aria-pressed={index === chosen}
                onClick={() => setChosen(index)}
                className="flex cursor-pointer flex-col items-start rounded-md px-2 py-1.5 text-left hover:bg-glass-hover aria-pressed:bg-glass-accent"
              >
                <span className="text-sm font-semibold text-fg">
                  {revision.version === 1 ? t('versions.created') : t('versions.changed')}
                </span>
                <span className="text-xs text-fg-subtle">
                  {formatDateTime(revision.created_at, i18n.language)} ·{' '}
                  {revision.author_name ?? t('versions.unknownAuthor')}
                </span>
              </button>
            ))}
          </div>
          {current && changes ? (
            <div className="grid gap-2 rounded-md border border-border bg-subtle p-3 text-sm">
              {changes.title.length || changes.lines.length ? (
                <div className="grid gap-1">
                  {changes.title.length ? (
                    <span className="text-xs font-semibold text-fg-subtle">
                      {t('versions.titleLabel')}
                    </span>
                  ) : null}
                  {changes.title.map((change) => (
                    <Change key={change.kind} change={change} />
                  ))}
                  {changes.title.length && changes.lines.length ? (
                    <span className="text-xs font-semibold text-fg-subtle">
                      {t('versions.linesLabel')}
                    </span>
                  ) : null}
                  {changes.lines.map((change, index) => (
                    <Change key={index} change={change} />
                  ))}
                </div>
              ) : (
                <p className="m-0">{t('versions.unchanged')}</p>
              )}
              {canEdit && version !== undefined && current.version !== version ? (
                <>
                  <p className="m-0">{t('versions.restoreNote')}</p>
                  <div>
                    <Button
                      size="sm"
                      loading={restore.isPending}
                      onClick={() =>
                        restore.mutate(
                          { revisionId: current.id, baseVersion: version },
                          {
                            onSuccess: () => {
                              setChosen(0)
                              notify({ tone: 'success', title: t('versions.restored') })
                            },
                            onError: (error) =>
                              notify({
                                tone: 'error',
                                title: t('versions.restoreFailed'),
                                description: restoreFailure(error),
                              }),
                          },
                        )
                      }
                    >
                      {t('versions.restore')}
                    </Button>
                  </div>
                </>
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </Shell>
  )
}

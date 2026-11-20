import { History, RotateCcw, X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { lazy, Suspense, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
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
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { Input } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { overlaySheetClasses, veilClasses } from '@/features/shell/DockedPanel'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useRestoreRevision, useRevision, useRevisions, useSaveVersion } from '../api'
import type { PageRevision } from '../api'
import { fullDate, timeAgo } from '../time'

const RevisionDocument = lazy(() => import('../editor/RevisionDocument'))

interface VersionsPanelProps {
  pageId: string
  canEdit: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
}

/** Past versions of the page: when, by whom, what it said; restore or save one. */
export function VersionsPanel({ pageId, canEdit, open, onOpenChange }: VersionsPanelProps) {
  const { t } = useTranslation('pages')
  const [previewing, setPreviewing] = useState<PageRevision | null>(null)
  return (
    <>
      <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
        <DialogPrimitive.Portal>
          <DialogPrimitive.Overlay className={veilClasses} />
          <DialogPrimitive.Content
            aria-describedby={undefined}
            className={cn(overlaySheetClasses, 'overflow-hidden')}
          >
            <header className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-glass-divider pr-2 pl-4">
              <History aria-hidden className="text-fg-subtle" />
              <DialogPrimitive.Title className="mr-auto font-display text-lg font-semibold tracking-heading">
                {t('versions.title')}
              </DialogPrimitive.Title>
              <DialogPrimitive.Close asChild>
                <IconButton label={t('versions.close')} icon={<X aria-hidden />} tooltip={false} />
              </DialogPrimitive.Close>
            </header>
            {open ? (
              <VersionList pageId={pageId} canEdit={canEdit} onPreview={setPreviewing} />
            ) : null}
          </DialogPrimitive.Content>
        </DialogPrimitive.Portal>
      </DialogPrimitive.Root>
      {previewing ? (
        <VersionPreview
          pageId={pageId}
          revision={previewing}
          canEdit={canEdit}
          onClose={() => setPreviewing(null)}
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
  onPreview,
}: {
  pageId: string
  canEdit: boolean
  onPreview: (revision: PageRevision) => void
}) {
  const { t } = useTranslation('pages')
  const revisions = useRevisions(pageId)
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
            {revisions.data.map((revision) => (
              <li key={revision.id}>
                <VersionRow revision={revision} onPreview={() => onPreview(revision)} />
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  )
}

export function VersionRow({
  revision,
  onPreview,
}: {
  revision: PageRevision
  onPreview: () => void
}) {
  const { t, i18n } = useTranslation('pages')
  const name = versionName(revision, t)
  const by = attribution(revision, t)
  return (
    <button
      type="button"
      onClick={onPreview}
      className="grid w-full cursor-pointer gap-0.5 rounded-md px-2 py-2 text-left transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover active:bg-glass-active"
    >
      <span className="truncate text-md font-semibold text-fg">{name}</span>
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

type Translate = ReturnType<typeof useTranslation<'pages'>>['t']

/** Who kept the version: the person, or the agent or assistant that wrote it for them. */
export function attribution(revision: PageRevision, t: Translate): string | null {
  const name = revision.created_by_name
  if (revision.agent === 'mcp')
    return name ? t('versions.byAgent', { name }) : t('versions.byAgentNameless')
  if (revision.agent === 'assistant')
    return name ? t('versions.byAssistant', { name }) : t('versions.byAssistantNameless')
  return name
}

function versionName(revision: PageRevision, t: Translate) {
  if (revision.label) return revision.label
  if (revision.kind === 'manual') return t('versions.manual')
  if (revision.kind === 'restore') return t('versions.restore')
  return t('versions.auto')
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
  onRestored,
}: {
  pageId: string
  revision: PageRevision
  canEdit: boolean
  onClose: () => void
  onRestored: () => void
}) {
  const { t, i18n } = useTranslation('pages')
  const notify = useToast()
  const detail = useRevision(pageId, revision.id)
  const restore = useRestoreRevision(pageId)
  const when = fullDate(revision.created_at, i18n.language)
  const by = attribution(revision, t)

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-200 flex-col">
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
            ) : (
              <Suspense fallback={<PreviewSkeleton />}>
                <RevisionDocument content={detail.data.content ?? null} text={detail.data.text} />
              </Suspense>
            )}
          </div>
          {canEdit ? <Callout tone="note">{t('versions.restoreHelp')}</Callout> : null}
        </DialogBody>
        <DialogFooter>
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

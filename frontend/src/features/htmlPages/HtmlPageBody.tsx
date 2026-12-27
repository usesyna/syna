import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CodeXml, PanelTop } from 'lucide-react'
import { Suspense, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useBlocker } from 'react-router'
import { typedIn } from '@/features/app/fieldTyping'
import { keepText, unreached } from '@/features/app/waiting'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { pageKeys } from '@/features/pages/api'
import type { PageOut } from '@/features/pages/api'
import type { EditorReady } from '@/features/pages/editor/types'
import { cn } from '@/lib/cn'
import { HtmlFrame, htmlDocumentUrl } from './HtmlFrame'

const SourceEditor = lazyWithRecovery(() => import('./SourceEditor'))
const SAVE_DELAY_MS = 650

export default function HtmlPageBody({
  page,
  canEdit,
  onReady,
}: {
  page: Pick<PageOut, 'id' | 'title' | 'version' | 'trashed_at'>
  canEdit: boolean
  onReady?: EditorReady
}) {
  const { t } = useTranslation('pages')
  if (page.trashed_at) return null
  if (canEdit)
    return (
      <Editor pageId={page.id} previewTitle={page.title || t('html.preview')} onReady={onReady} />
    )
  return (
    <HtmlFrame
      src={htmlDocumentUrl(page.id, page.version)}
      title={page.title || t('html.preview')}
      className="mt-6 h-[70dvh] rounded-md border border-border"
    />
  )
}

function Editor({
  pageId,
  previewTitle,
  onReady,
}: {
  pageId: string
  previewTitle: string
  onReady?: EditorReady
}) {
  const { t } = useTranslation('pages')
  const queryClient = useQueryClient()
  const sourceKey = [...pageKeys.page(pageId), 'html-source']
  const path = { page_id: pageId }
  const source = useQuery({
    queryKey: sourceKey,
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/html-pages/{page_id}/source', { params: { path }, signal })),
    refetchInterval: 20_000,
  })
  const [draft, setDraft] = useState<Schemas['HtmlSource'] | null>(null)
  const [viewOnly, setViewOnly] = useState(false)
  const save = useMutation({
    mutationFn: (draft: Schemas['HtmlSource']) =>
      unwrap(
        api.PUT('/api/v1/html-pages/{page_id}/source', {
          params: { path },
          body: { html: draft.html, base_revision: draft.revision },
        }),
      ),
    onMutate: () => queryClient.cancelQueries({ queryKey: sourceKey }),
    onError: (error, { html }) => {
      if (!unreached(error)) return
      const typed = typedIn(html) ?? (source.data?.html ? '' : html)
      void keepText(pageId, { typed, whole: html }, false).catch(() => {})
    },
    onSuccess: (saved, sent) => {
      queryClient.setQueryData(sourceKey, saved)
      setDraft((current) => {
        if (!current || current.html === sent.html) return null
        return { ...current, revision: saved.revision }
      })
      void queryClient.invalidateQueries({ queryKey: pageKeys.page(pageId), exact: true })
      void queryClient.invalidateQueries({ queryKey: pageKeys.revisions(pageId) })
    },
  })
  const { mutate, isPending, isError, reset } = save
  const accessLost =
    source.isError && (isApiError(source.error, 403) || isApiError(source.error, 404))
  const blocker = useBlocker(Boolean(draft) && !accessLost)
  const blocked = blocker.state === 'blocked'

  useEffect(() => {
    if (!draft || accessLost || isPending || isError) return
    const timer = window.setTimeout(() => mutate(draft), blocked ? 0 : SAVE_DELAY_MS)
    return () => window.clearTimeout(timer)
  }, [accessLost, blocked, draft, isPending, isError, mutate])

  useEffect(() => {
    if (blocker.state === 'blocked' && (!draft || accessLost)) blocker.proceed()
  }, [accessLost, blocker, draft])

  useEffect(() => {
    if (!draft) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [draft])

  const stored = source.data
  // An error in place of the editor gives the title its keys back. Retrying a first load goes
  // back to pending, so the keys are held for the editor again.
  const noEditor = viewOnly || (!stored && source.isError) || accessLost
  useEffect(() => {
    if (noEditor) return onReady?.(null)
  }, [noEditor, onReady])

  if (!stored) {
    return source.isError ? (
      <LoadError error={source.error} onRetry={source.refetch} />
    ) : (
      <Skeleton className="mt-6 h-96 w-full" />
    )
  }
  if (accessLost) {
    return <LoadError error={source.error} onRetry={source.refetch} />
  }

  const conflict = isApiError(save.error, 409)
  const tooLarge = isApiError(save.error, 413)
  const reload = async () => {
    const latest = await source.refetch()
    if (latest.isSuccess) {
      setDraft(null)
      reset()
    }
  }

  return (
    <section className="mt-6 min-w-0 space-y-2">
      <div className="flex min-h-8 flex-wrap items-center justify-between gap-2">
        <span role="status" className="text-sm text-fg-subtle">
          {isError ? t('html.unsaved') : draft ? t('html.saving') : t('html.saved')}
        </span>
        <Button size="sm" variant="ghost" onClick={() => setViewOnly(!viewOnly)}>
          {viewOnly ? (
            <CodeXml aria-hidden className={iconSm} />
          ) : (
            <PanelTop aria-hidden className={iconSm} />
          )}
          {t(viewOnly ? 'html.editSource' : 'html.fullPreview')}
        </Button>
      </div>
      {isError ? (
        <FormAlert>
          {conflict ? t('html.conflict') : tooLarge ? t('html.tooLarge') : errorMessage(save.error)}
          <div className="mt-2 flex gap-2">
            {conflict ? (
              <Button size="sm" onClick={() => void reload()} loading={source.isFetching}>
                {t('html.reload')}
              </Button>
            ) : !tooLarge && draft ? (
              <Button size="sm" onClick={() => mutate(draft)}>
                {t('html.retry')}
              </Button>
            ) : null}
          </div>
        </FormAlert>
      ) : null}
      <div
        className={cn(
          'grid overflow-hidden rounded-md border border-border',
          !viewOnly && 'lg:grid-cols-2',
        )}
      >
        <div
          hidden={viewOnly}
          className="min-w-0 border-b border-border bg-surface lg:border-e lg:border-b-0"
        >
          <div className="border-b border-border px-3 py-2 text-xs font-medium text-fg-muted">
            {t('html.source')}
          </div>
          <Suspense fallback={<Skeleton className="h-96 w-full rounded-none" />}>
            <SourceEditor
              onReady={viewOnly ? undefined : onReady}
              label={t('html.source')}
              value={draft?.html ?? stored.html}
              onChange={(html) => {
                if (isError && !conflict) reset()
                setDraft((current) => ({ html, revision: current?.revision ?? stored.revision }))
              }}
            />
          </Suspense>
        </div>
        <div className="min-w-0">
          <div className="border-b border-border px-3 py-2 text-xs font-medium text-fg-muted">
            {t('html.preview')}
          </div>
          <HtmlFrame
            src={htmlDocumentUrl(pageId, stored.revision)}
            title={previewTitle}
            className={viewOnly ? 'h-[70dvh]' : 'h-96 lg:h-[min(65dvh,48rem)]'}
          />
        </div>
      </div>
      {blocker.state === 'blocked' && isError ? (
        <ConfirmDialog
          open
          onOpenChange={(open) => {
            if (!open) blocker.reset()
          }}
          title={t('html.leaveTitle')}
          confirmLabel={t('html.leave')}
          onConfirm={blocker.proceed}
          destructive
        >
          {t('html.leaveHelp')}
        </ConfirmDialog>
      ) : null}
    </section>
  )
}

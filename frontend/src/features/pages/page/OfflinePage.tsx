import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Suspense, useEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { CopyText } from '@/features/app/WaitingMessages'
import { forgetWaiting, isLive, useWaiting, writtenOf } from '@/features/app/waiting'
import { mayKeep } from '@/lib/offline'
import { inApp } from '@/lib/server'
import { pageKeys } from '../api'

const RevisionDocument = lazyWithRecovery(() => import('../editor/RevisionDocument'))

const savedQuery = (pageId: string) => ({
  queryKey: [...pageKeys.page(pageId), 'saved-content'],
  queryFn: ({ signal }: { signal: AbortSignal }) =>
    unwrap(
      api.GET('/api/v1/pages/{page_id}/content', {
        params: { path: { page_id: pageId } },
        signal,
      }),
    ),
  staleTime: 0,
  gcTime: 0,
})

// The editor reads the page through a socket, and nothing of it can be kept: a while after the
// page is open or was written in, the same is asked in the form that can.
const SETTLED_MS = 3000

/** Keeps on the device the text of a page that is open, in the app. `saved`: it is all stored. */
export function useKeepPage(pageId: string, saved: boolean) {
  const queryClient = useQueryClient()
  useEffect(() => {
    if (!inApp || !saved) return
    const timer = setTimeout(() => {
      if (mayKeep()) void queryClient.prefetchQuery(savedQuery(pageId))
    }, SETTLED_MS)
    return () => clearTimeout(timer)
  }, [queryClient, pageId, saved])
}

/** The page as it was last kept, where the editor cannot reach it. */
export function SavedDocument({
  pageId,
  fallback,
  onContentChange,
}: {
  pageId: string
  fallback: ReactNode
  onContentChange: (hasContent: boolean) => void
}) {
  const saved = useQuery({ ...savedQuery(pageId), retry: false })
  const { t } = useTranslation('app')
  if (saved.isPending) return fallback
  if (saved.isError)
    return (
      <LoadError
        title={t('away.notSaved')}
        error={saved.error}
        onRetry={() => void saved.refetch()}
      />
    )
  return (
    <Suspense fallback={fallback}>
      <RevisionDocument
        content={saved.data.content ?? null}
        text={saved.data.text}
        onContentChange={onContentChange}
      />
    </Suspense>
  )
}

/** What was being written here when the connection fell and the app was closed. */
export function KeptTyping({ pageId }: { pageId: string }) {
  const { t } = useTranslation('app')
  const { items, readable } = useWaiting()
  const here = items?.filter((item) => {
    const written = writtenOf(item)
    // While the page that wrote it is open, it is still in the editor.
    return written?.kind === 'page' && written.page_id === pageId && !isLive(item.id)
  })
  return here?.map((item) => {
    const written = writtenOf(item)
    const whole = written?.kind === 'page' ? written.whole : undefined
    // Around it there may be words of others, which only the server can say may still be read.
    const closed = whole !== undefined && !readable.includes(pageId)
    const text = (closed ? undefined : whole) ?? item.text ?? ''
    return (
      <section
        key={item.id}
        aria-label={t('typed.title')}
        className="mt-4 rounded-md border border-dashed border-border-control bg-subtle px-3 py-2.5 text-sm"
      >
        <p className="font-medium">{t('typed.title')}</p>
        <p className="mt-0.5 text-fg-muted">{t('typed.body')}</p>
        {text ? (
          <p className="mt-2 max-h-60 overflow-y-auto break-words whitespace-pre-line">{text}</p>
        ) : null}
        {closed ? <p className="mt-2 text-fg-muted">{t('typed.closed')}</p> : null}
        <div className="mt-2 flex flex-wrap gap-2">
          {text ? <CopyText text={text} /> : null}
          <Button size="sm" onClick={() => void forgetWaiting(item.id)}>
            {t('unsent.delete')}
          </Button>
        </div>
      </section>
    )
  })
}

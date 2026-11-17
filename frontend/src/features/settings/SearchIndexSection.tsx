import { RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Checkbox } from '@/components/ui/Checkbox'
import { useReindex, useSearchStatus } from '@/features/search/api'
import type { SearchIndexStatus } from '@/features/search/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'

/** The sentence that says where search stands, before any number. */
function summaryKey(status: SearchIndexStatus) {
  if (status.semantic === 'not_configured') return 'searchIndex.summaryWordsOnly' as const
  if (status.failed > 0 && status.pending === 0) return 'searchIndex.summaryFailed' as const
  if (status.pending > 0) return 'searchIndex.summaryPending' as const
  return 'searchIndex.summaryReady' as const
}

/** How far the search index is, and the way to rebuild it. Workspace admins only. */
export function SearchIndexSection() {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  // Followed closely while items wait, and for a minute after a rebuild was asked for.
  const [watching, setWatching] = useState(false)
  const [busy, setBusy] = useState(false)
  const status = useSearchStatus(workspace.id, busy || watching)
  const reindex = useReindex(workspace.id)
  const [confirming, setConfirming] = useState(false)
  const [embeddings, setEmbeddings] = useState(false)
  const waiting = Boolean(status.data && status.data.pending > 0)
  if (waiting !== busy) setBusy(waiting)
  useEffect(() => {
    if (!watching) return
    const timer = setTimeout(() => setWatching(false), 60_000)
    return () => clearTimeout(timer)
  }, [watching])
  const number = (value: number) => formatNumber(value, i18n.language)

  return (
    <section aria-labelledby="search-index-title" className="mt-12">
      <h2 id="search-index-title" className="font-display text-xl font-semibold tracking-heading">
        {t('searchIndex.title')}
      </h2>
      <p className="mt-1 max-w-(--measure) text-fg-muted">{t('searchIndex.lead')}</p>
      <div className="mt-4">
        {status.isPending ? (
          <ListLoading rows={2} />
        ) : status.isError ? (
          <LoadError error={status.error} onRetry={status.refetch} className="p-0 sm:p-0" />
        ) : (
          <div className="grid max-w-(--measure) gap-4">
            <p aria-live="polite" className="text-fg">
              {t(summaryKey(status.data), {
                model: status.data.model ?? '',
                pending: number(status.data.pending),
                failed: number(status.data.failed),
                count: status.data.pending || status.data.failed,
              })}
            </p>
            <dl className="grid grid-cols-2 gap-x-6 gap-y-3 border-y border-border py-3 text-sm sm:grid-cols-4">
              {(
                [
                  ['embedded', status.data.embedded],
                  ['pending', status.data.pending],
                  ['failed', status.data.failed],
                  ['wordsOnly', status.data.above_ceiling + status.data.not_configured],
                ] as const
              ).map(([key, value]) => (
                <div key={key}>
                  <dt className="text-xs text-fg-subtle">{t(`searchIndex.counts.${key}`)}</dt>
                  <dd className="mt-0.5 font-display text-lg font-semibold tabular-nums">
                    {number(value)}
                  </dd>
                </div>
              ))}
            </dl>
            {status.data.above_ceiling > 0 ? (
              <p className="text-sm text-fg-muted">
                {t('searchIndex.aboveCeiling', {
                  count: status.data.above_ceiling,
                  value: number(status.data.above_ceiling),
                })}
              </p>
            ) : null}
            {status.data.last_error ? (
              <Callout tone="warning" label={t('searchIndex.lastError')}>
                <span className="break-words">{status.data.last_error}</span>
              </Callout>
            ) : null}
            <div>
              <Button onClick={() => setConfirming(true)} loading={reindex.isPending}>
                <RefreshCw aria-hidden />
                {t('searchIndex.rebuild')}
              </Button>
            </div>
            <ConfirmDialog
              open={confirming}
              onOpenChange={(open) => {
                setConfirming(open)
                if (!open) reindex.reset()
              }}
              title={t('searchIndex.confirmTitle')}
              confirmLabel={t('searchIndex.confirm')}
              pending={reindex.isPending}
              error={reindex.error}
              onConfirm={() =>
                reindex.mutate(embeddings, {
                  onSuccess: () => {
                    setConfirming(false)
                    setWatching(true)
                    notify({ title: t('searchIndex.started') })
                  },
                })
              }
            >
              <p>{t('searchIndex.confirmBody')}</p>
              {status.data.semantic === 'available' ? (
                <Checkbox
                  label={t('searchIndex.embeddings')}
                  checked={embeddings}
                  onCheckedChange={(checked) => setEmbeddings(checked === true)}
                />
              ) : null}
            </ConfirmDialog>
          </div>
        )}
      </div>
    </section>
  )
}

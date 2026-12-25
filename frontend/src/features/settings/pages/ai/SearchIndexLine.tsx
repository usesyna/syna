import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { useReindex, useSearchStatus } from '@/features/search/api'
import type { SearchIndexStatus } from '@/features/search/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { formatNumber } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Ask, LineFailed, touch, useAccessTo } from '../pieces'

/** After a rebuild was asked for, how long to look whether it goes on. */
const WATCH_FOR = 120_000

export function SearchIndexLine() {
  return useAccessTo('ws.searchIndex') === 'hidden' ? null : <SearchIndex />
}

function SearchIndex() {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const [watching, setWatching] = useState(false)
  const [busy, setBusy] = useState(false)
  const status = useSearchStatus(workspace.id, busy || watching)
  const reindex = useReindex(workspace.id)
  const [asking, setAsking] = useState(false)
  const [meaning, setMeaning] = useState(false)
  const waiting = Boolean(status.data?.pending)
  if (waiting !== busy) setBusy(waiting)
  useEffect(() => {
    if (!watching) return
    const timer = setTimeout(() => setWatching(false), WATCH_FOR)
    return () => clearTimeout(timer)
  }, [watching])

  if (status.isError) return <LineFailed id="ws.searchIndex" query={status} />
  const numbers = (count: number) => ({ count, formatted: formatNumber(count, i18n.language) })

  function valueOf(index: SearchIndexStatus) {
    if (watching) return t('wsAi.index.making')
    if (index.semantic === 'not_configured') return t('wsAi.index.words')
    if (index.pending) return t('wsAi.index.waiting', numbers(index.pending))
    if (index.failed) return t('wsAi.index.failed', numbers(index.failed))
    return t('wsAi.index.fine', numbers(index.embedded + index.above_ceiling))
  }
  const index = status.data

  return (
    <>
      <Line id="ws.searchIndex" value={index && valueOf(index)}>
        {index ? (
          <div className="grid gap-3">
            {index.semantic === 'not_configured' ? <Help>{t('wsAi.index.wordsHelp')}</Help> : null}
            {index.failed ? (
              <Help>
                {t('wsAi.index.failed', numbers(index.failed))}. {t('wsAi.index.failedHelp')}
              </Help>
            ) : null}
            {index.above_ceiling ? (
              <Help>{t('wsAi.index.above', numbers(index.above_ceiling))}</Help>
            ) : null}
            {index.last_error ? (
              <p className="max-w-(--measure) text-sm wrap-anywhere text-danger-text">
                {t('wsAi.index.lastError', { error: index.last_error })}
              </p>
            ) : null}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
              <Button className={touch} disabled={watching} onClick={() => setAsking(true)}>
                {t('wsAi.index.rebuild')}
              </Button>
              <Help>{t('wsAi.index.help')}</Help>
            </div>
          </div>
        ) : null}
      </Line>
      <Ask
        open={asking}
        onOpenChange={(open) => {
          setAsking(open)
          if (!open) reindex.reset()
        }}
        title={t('wsAi.index.askTitle')}
        confirmLabel={t('wsAi.index.rebuild')}
        pending={reindex.isPending}
        error={reindex.error}
        onConfirm={() =>
          reindex.mutate(meaning, {
            onSuccess: () => {
              setAsking(false)
              setWatching(true)
              notify({ title: t('wsAi.index.started') })
            },
          })
        }
      >
        <p>{t('wsAi.index.askBody')}</p>
        {index?.semantic === 'available' ? (
          <Checkbox
            label={t('wsAi.index.askMeaning')}
            checked={meaning}
            onCheckedChange={(on) => setMeaning(on === true)}
          />
        ) : null}
      </Ask>
    </>
  )
}

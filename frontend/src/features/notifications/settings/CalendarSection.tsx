import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Input } from '@/components/ui/Input'
import { useCalendarFeed, useChangeCalendar } from './calendarApi'
import type { CalendarAction } from './calendarApi'

export function CalendarSection() {
  const { t } = useTranslation('notifications', { keyPrefix: 'settings.calendar' })
  const feed = useCalendarFeed()
  const change = useChangeCalendar()
  const [confirm, setConfirm] = useState<'regenerate' | 'revoke' | null>(null)
  const [issued, setIssued] = useState<{ url: string; generation: string } | null>(null)
  const [copyState, setCopyState] = useState<'copied' | 'copyFailed' | null>(null)

  function submit(action: CalendarAction) {
    change.mutate(action, {
      onSuccess: ({ url, generation }) => {
        setIssued(url && generation ? { url, generation } : null)
        setCopyState(null)
        setConfirm(null)
      },
    })
  }
  async function copy(value: string) {
    try {
      await navigator.clipboard.writeText(value)
      setCopyState('copied')
    } catch {
      setCopyState('copyFailed')
    }
  }

  if (feed.isPending) return <ListLoading rows={1} />
  if (feed.isError) return <LoadError error={feed.error} onRetry={() => void feed.refetch()} />
  const url =
    feed.data.active && issued && issued.generation === feed.data.generation ? issued.url : null
  return (
    <div className="grid max-w-[34rem] gap-3">
      <p className="text-sm text-fg-muted">{t('body')}</p>
      {feed.data.active && (
        <p className="text-sm text-fg-muted">{t(url ? 'shownOnce' : 'active')}</p>
      )}
      {url && (
        <div className="flex items-center gap-2">
          <Input aria-label={t('url')} value={url} readOnly onFocus={(e) => e.target.select()} />
          <Button onClick={() => void copy(url)}>{t('copy')}</Button>
        </div>
      )}
      {url && copyState && (
        <p role="status" className="text-sm text-fg-muted">
          {t(copyState)}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {feed.data.active ? (
          (['regenerate', 'revoke'] as const).map((action) => (
            <Button
              key={action}
              onClick={() => {
                change.reset()
                setConfirm(action)
              }}
            >
              {t(action)}
            </Button>
          ))
        ) : (
          <Button loading={change.isPending} onClick={() => submit('create')}>
            {t('create')}
          </Button>
        )}
      </div>
      {!confirm && change.error && <FormAlert>{errorMessage(change.error)}</FormAlert>}
      {confirm && (
        <ConfirmDialog
          open
          title={t(confirm)}
          confirmLabel={t(confirm)}
          destructive
          pending={change.isPending}
          error={change.error}
          onConfirm={() => submit(confirm)}
          onOpenChange={(open) => {
            if (!open && !change.isPending) {
              change.reset()
              setConfirm(null)
            }
          }}
        >
          <p>{t(confirm === 'revoke' ? 'confirmRevoke' : 'confirmRegenerate')}</p>
        </ConfirmDialog>
      )}
    </div>
  )
}

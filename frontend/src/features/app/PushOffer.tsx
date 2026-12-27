import { useMutation, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstance, useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { useUpdateSettings } from '@/features/notifications/api'
import { lookHere, pushSource, turnOnPush } from '@/features/notifications/push'

const LATER = 'syna.push.later'

function saidLater(): boolean {
  try {
    return localStorage.getItem(LATER) !== null
  } catch {
    return false
  }
}

/**
 * In the app, over the list of notifications: who is reading them may want them on the phone.
 * The phone asks for its permission only after a yes here, and "not now" is asked once.
 */
export function PushOffer() {
  const { t } = useTranslation('app')
  const userId = useMe().data?.user.id ?? ''
  const source = pushSource(useInstance().data)
  const [closed, setClosed] = useState(saidLater)
  const here = useQuery({
    queryKey: ['notifications', 'push', 'browser', source?.key],
    queryFn: () => lookHere(userId, source),
    staleTime: 0,
  }).data
  const update = useUpdateSettings()
  const turnOn = useMutation({
    mutationFn: async () => {
      await turnOnPush(source!, userId)
      await update.mutateAsync({ push_enabled: true })
    },
    onSuccess: () => setClosed(true),
  })
  if (closed || !source || !here?.browserCanPush || here.browserSubscribed) return null
  if (here.permission === 'denied' && !turnOn.isError) return null
  return (
    <section aria-label={t('push.title')} className="paper mb-3 grid gap-3 rounded-lg p-4">
      <div className="grid gap-1">
        <h2 className="font-semibold">{t('push.title')}</h2>
        <p className="text-sm text-fg-muted">{t('push.body')}</p>
        {turnOn.isError ? (
          <p role="alert" className="text-sm text-danger-text">
            {t('push.failed')}
          </p>
        ) : null}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button
          variant="primary"
          className="min-h-11"
          loading={turnOn.isPending}
          onClick={() => turnOn.mutate()}
        >
          {t('push.on')}
        </Button>
        <Button
          className="min-h-11"
          onClick={() => {
            try {
              localStorage.setItem(LATER, new Date().toISOString())
            } catch {
              // storage unavailable: it is offered again next time
            }
            setClosed(true)
          }}
        >
          {t('push.later')}
        </Button>
      </div>
    </section>
  )
}

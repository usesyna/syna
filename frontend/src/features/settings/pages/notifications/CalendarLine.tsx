import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { CopyField } from '@/components/CopyField'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { useCalendarFeed, useChangeCalendar } from '@/features/notifications/settings/calendarApi'
import type { CalendarAction } from '@/features/notifications/settings/calendarApi'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { Ask, LineFailed, touch } from '../pieces'

/** The due dates as a calendar to subscribe to. Its link is shown once, when it is made. */
export function CalendarLine() {
  const { t } = useTranslation('settings')
  const notify = useToast()
  const feed = useCalendarFeed()
  const change = useChangeCalendar()
  const [asking, setAsking] = useState<'regenerate' | 'revoke' | null>(null)
  const [issued, setIssued] = useState<{ url: string; generation: string } | null>(null)

  function submit(action: CalendarAction) {
    change.mutate(action, {
      onSuccess: ({ url, generation }) => {
        setIssued(url && generation ? { url, generation } : null)
        setAsking(null)
        if (action === 'regenerate') notify({ title: t('youNotifications.calendar.renewed') })
      },
    })
  }
  function ask(action: 'regenerate' | 'revoke') {
    change.reset()
    setAsking(action)
  }

  if (feed.isError) return <LineFailed id="you.calendar" query={feed} />
  if (feed.isPending) return <Line id="you.calendar" />
  const { active, generation } = feed.data
  // A link made anew from another window is no longer the one shown here.
  const url = active && issued && issued.generation === generation ? issued.url : null
  return (
    <>
      <Line
        id="you.calendar"
        value={t(active ? 'youNotifications.calendar.active' : 'youNotifications.calendar.none')}
      >
        <div className="grid max-w-130 gap-3">
          {url ? (
            <CopyField key={url} value={url} label={t('youNotifications.calendar.link')} />
          ) : null}
          <Help>
            {t(
              url
                ? 'youNotifications.calendar.once'
                : active
                  ? 'youNotifications.calendar.later'
                  : 'youNotifications.calendar.text',
            )}
          </Help>
          <div className="flex flex-wrap gap-2">
            {active ? (
              <>
                <Button className={touch} onClick={() => ask('regenerate')}>
                  {t('youNotifications.calendar.renew')}
                </Button>
                <Button variant="ghost" className={touch} onClick={() => ask('revoke')}>
                  {t('youNotifications.calendar.off')}
                </Button>
              </>
            ) : (
              <Button className={touch} loading={change.isPending} onClick={() => submit('create')}>
                {t('youNotifications.calendar.create')}
              </Button>
            )}
          </div>
          {!asking && change.error ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
        </div>
      </Line>
      {asking ? (
        <Ask
          open
          destructive
          title={t(
            asking === 'revoke'
              ? 'youNotifications.calendar.offTitle'
              : 'youNotifications.calendar.renewTitle',
          )}
          confirmLabel={t(
            asking === 'revoke'
              ? 'youNotifications.calendar.off'
              : 'youNotifications.calendar.renew',
          )}
          pending={change.isPending}
          error={change.error}
          onConfirm={() => submit(asking)}
          onOpenChange={(open) => {
            if (open || change.isPending) return
            change.reset()
            setAsking(null)
          }}
        >
          <p>
            {t(
              asking === 'revoke'
                ? 'youNotifications.calendar.offText'
                : 'youNotifications.calendar.renewText',
            )}
          </p>
        </Ask>
      ) : null}
    </>
  )
}

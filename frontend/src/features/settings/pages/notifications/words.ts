import { useTranslation } from 'react-i18next'
import { formatDate } from '@/lib/format'

/** After how long the email leaves, in words. */
export function useDelayName(): (minutes: number) => string {
  const { t } = useTranslation('settings')
  return (minutes) =>
    minutes === 30
      ? t('youNotifications.email.halfHour')
      : minutes === 60
        ? t('youNotifications.email.hour')
        : minutes === 180
          ? t('youNotifications.email.threeHours')
          : t('youNotifications.email.minutes', { count: minutes })
}

/** Until when the notifications are paused, in words. */
export function usePauseText(): (until: Date, now: Date) => string {
  const { t, i18n } = useTranslation('settings')
  return (until, now) => {
    const time = new Intl.DateTimeFormat(i18n.language, { timeStyle: 'short' }).format(until)
    const tomorrow = new Date(now)
    tomorrow.setDate(now.getDate() + 1)
    if (until.toDateString() === now.toDateString())
      return t('youNotifications.pause.untilToday', { time })
    return until.toDateString() === tomorrow.toDateString()
      ? t('youNotifications.pause.untilTomorrow', { time })
      : t('youNotifications.pause.untilDay', { day: formatDate(until, i18n.language), time })
  }
}

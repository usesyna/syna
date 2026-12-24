import { Clock } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { browserZone, zonedParts } from '../scheduled/time'

/** What the clock of someone in `zone` shows; null when it shows what the one here does. */
export function clockElsewhere(
  now: Date,
  zone: string,
  here: string,
  language: string,
): string | null {
  const [there, mine] = [zonedParts(now, zone), zonedParts(now, here)]
  const sameDay = there.day === mine.day
  if (sameDay && there.hour === mine.hour && there.minute === mine.minute) return null
  return new Intl.DateTimeFormat(language, {
    timeZone: zone,
    weekday: sameDay ? undefined : 'long',
    hour: 'numeric',
    minute: '2-digit',
  }).format(now)
}

/** Above the composer of a direct conversation: what time it is for who will read it. */
export function PeerClock({ name, zone }: { name: string; zone: string }) {
  const { t, i18n } = useTranslation('conversations')
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 30_000)
    return () => clearInterval(timer)
  }, [])
  const time = clockElsewhere(now, zone, browserZone(), i18n.language)
  if (!time) return null
  return (
    <p className="mb-1.5 flex items-center gap-1.5 px-3 text-xs text-fg-subtle">
      <Clock aria-hidden className="size-3.5 shrink-0" />
      <span className="min-w-0 truncate">{t('composer.localTime', { name, time })}</span>
    </p>
  )
}

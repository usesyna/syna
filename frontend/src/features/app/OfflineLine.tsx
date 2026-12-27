import { CloudOff } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation } from 'react-router'
import { formatRelative } from '@/lib/format'
import { useAway, useSavedAt } from '@/lib/offline'

/** In the app without its server: that it is so, how old what is shown is, what one cannot do. */
export function OfflineLine() {
  const away = useAway()
  const { pathname } = useLocation()
  const at = useSavedAt(pathname)
  const { t, i18n } = useTranslation('app')
  const [now, setNow] = useState(Date.now)
  useEffect(() => {
    if (!away) return
    const look = () => setNow(Date.now())
    look()
    const timer = setInterval(look, 60_000)
    return () => clearInterval(timer)
  }, [away])
  if (!away) return null
  // Under a minute the seconds would stand still.
  const recent = now - at < 60_000
  return (
    <div
      role="status"
      className="flex shrink-0 items-start gap-2 border-t border-border bg-subtle px-4 py-2 text-xs text-fg-muted"
    >
      <CloudOff aria-hidden className="mt-0.5 size-3.5 shrink-0" />
      <p>
        <span className="font-semibold text-fg">{t(`away.${away}`)}</span>{' '}
        {recent
          ? t('away.recent')
          : t('away.saved', { when: formatRelative(new Date(at), i18n.language, now) })}{' '}
        {t('away.readOnly')}
      </p>
    </div>
  )
}

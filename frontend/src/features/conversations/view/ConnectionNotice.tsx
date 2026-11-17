import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useRealtimeStatus } from '@/api/RealtimeProvider'
import { Spinner } from '@/components/ui/Spinner'

// A blip shorter than this is not worth a word.
const QUIET_MS = 2_000

/** A quiet line while live updates are interrupted; nothing when all is well. */
export function ConnectionNotice() {
  const { t } = useTranslation('conversations')
  const status = useRealtimeStatus()
  const down = status === 'reconnecting' || status === 'connecting'
  const [shown, setShown] = useState(false)
  useEffect(() => {
    if (!down) return
    const timer = setTimeout(() => setShown(true), QUIET_MS)
    return () => {
      clearTimeout(timer)
      setShown(false)
    }
  }, [down])
  return (
    <div role="status" aria-live="polite" className="contents">
      {shown ? (
        // Over the list, so that nothing moves when it comes and goes.
        <p className="absolute top-2 left-1/2 z-10 flex h-7 -translate-x-1/2 items-center gap-2 rounded-sm border border-border-strong bg-raised px-2.5 text-xs whitespace-nowrap text-fg-muted shadow-pop">
          <Spinner />
          {t('connection.reconnecting')}
        </p>
      ) : null}
    </div>
  )
}

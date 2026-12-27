import { Check } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation, useSearchParams } from 'react-router'
import { useMe } from '@/api/hooks'
import { BootSkeleton } from '@/components/BootSkeleton'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { MarkTile } from '@/components/ui/Mark'
import { paths } from '@/lib/paths'
import { CaptureForm } from './CaptureForm'
import { LIMITS } from './draft'
import { capturePaths } from './paths'

/**
 * The page the bookmarklet and the share target open, usually in a small window of their own:
 * the link, title and selection arrive in the address, the person adds a note and saves. It
 * runs on the app's own address and uses the person's session, so nothing secret travels in the
 * page being captured.
 */
export function NewCapturePage() {
  const { t } = useTranslation('capture')
  const location = useLocation()
  const me = useMe()
  const [params] = useSearchParams()
  const [saved, setSaved] = useState(false)

  useEffect(() => {
    document.title = `${t('popup.title')} · ${t('popup.app')}`
  }, [t])

  if (me.isPending) return <BootSkeleton />
  if (me.isError) return <LoadError error={me.error} onRetry={() => void me.refetch()} />
  if (!me.data) {
    const next = `${location.pathname}${location.search}`
    return <Navigate to={paths.login(next)} replace />
  }

  const initial = Object.fromEntries(
    (Object.keys(LIMITS) as (keyof typeof LIMITS)[])
      .map((key) => [key, params.get(key)?.slice(0, LIMITS[key]) ?? ''] as const)
      .filter(([, value]) => value),
  )
  const incoming = Object.keys(initial).length > 0
  const client = !incoming ? 'web' : window.name === 'syna_capture' ? 'bookmarklet' : 'share'

  return (
    <div className="canvas-ambient flex min-h-dvh items-start justify-center px-3 pt-[calc(--spacing(4)+var(--safe-top))] pb-[calc(--spacing(4)+var(--safe-bottom))] sm:items-center">
      <div className="paper w-full max-w-130 overflow-hidden rounded-xl text-fg">
        <div className="flex items-center gap-2.5 px-5 pt-5">
          <MarkTile />
          <h1 className="font-display text-xl leading-tight font-semibold tracking-heading">
            {saved ? t('popup.savedTitle') : t('popup.title')}
          </h1>
        </div>
        {saved ? (
          <div className="grid gap-4 px-5 pt-3 pb-5">
            <p className="flex items-center gap-2 text-fg-muted">
              <Check aria-hidden className="size-4 text-success-text" />
              {t('popup.savedBody')}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button variant="primary" onClick={() => window.close()}>
                {t('popup.close')}
              </Button>
              <Button asChild>
                <Link to={capturePaths.inbox}>{t('popup.openInbox')}</Link>
              </Button>
            </div>
          </div>
        ) : (
          <CaptureForm initial={initial} client={client} onSaved={() => setSaved(true)} />
        )}
      </div>
    </div>
  )
}

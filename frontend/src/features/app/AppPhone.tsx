import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { queryKeys } from '@/api/hooks'
import { router } from '@/app/router'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { refreshInboxes } from '@/features/capture/api'
import { beginCapture } from '@/features/capture/events'
import { capturePaths } from '@/features/capture/paths'
import { applyMessage } from '@/features/conversations/events'
import { useUploadLimit } from '@/features/files/useUploadLimit'
import { isAway, mayShow, onForget, roundNow } from '@/lib/offline'
import { phone, servers } from '@/lib/server'
import { useToast } from '@/lib/toast'
import { serverName } from './model'
import { closeOld, doubtReadable, onWritten, refusals, sendWaiting } from './waiting'

// How often the server is asked again what its administrator allows, while the app is open.
const SETTING_MS = 5 * 60_000

/** What the phone brings while the person is signed in: things shared to Syna, and links. */
export function AppPhone() {
  useSharedThings()
  return <OpenedLink />
}

function useSharedThings() {
  const { t } = useTranslation('app')
  const toast = useToast()
  const queryClient = useQueryClient()
  const maxBytes = useUploadLimit()
  useEffect(() => {
    const look = () => {
      if (document.visibilityState !== 'visible') return
      const before = refusals()
      sendWaiting(maxBytes, (message) => applyMessage(queryClient, message)).then(
        (count) => {
          // Where it was written may no longer open.
          if (refusals() > before)
            toast({
              tone: 'error',
              title: t('unsent.refusedTitle'),
              description: t('unsent.refusedBody'),
              action: {
                label: t('waiting.open'),
                onClick: () => void router.navigate('/settings/you/security'),
              },
            })
          if (!count) return
          void refreshInboxes(queryClient)
          toast({
            title: t('waiting.sent', { count }),
            action: {
              label: t('waiting.open'),
              onClick: () => void router.navigate(capturePaths.inbox),
            },
          })
        },
        // Still on the phone: the next time tries again.
        () => {},
      )
    }
    look()
    // What its administrator allows may have changed too: whether anything is kept here.
    const again = () => {
      if (document.visibilityState === 'visible')
        void queryClient.invalidateQueries({ queryKey: queryKeys.instance })
      look()
    }
    document.addEventListener('visibilitychange', again)
    window.addEventListener('online', look)
    const doubt = () => {
      if (!isAway() || !mayShow(roundNow())) doubtReadable()
      if (!isAway()) look()
    }
    const stops = [onForget(doubt), onWritten(look)]
    // A server that was only busy. Without one, only the days go on.
    const timer = setInterval(() => (isAway() ? void closeOld().catch(() => {}) : look()), 60_000)
    // No answer that is asked for anyway says whether the app may keep what it reads.
    const setting = setInterval(() => {
      if (document.visibilityState === 'visible')
        void queryClient.invalidateQueries({ queryKey: queryKeys.instance })
    }, SETTING_MS)
    return () => {
      stops.forEach((stop) => stop())
      clearInterval(timer)
      clearInterval(setting)
      document.removeEventListener('visibilitychange', again)
      window.removeEventListener('online', look)
    }
  }, [maxBytes, queryClient, t, toast])
}

/** A link that opened the app leads to its page. One of an unknown server is only asked about. */
function OpenedLink() {
  const { t } = useTranslation('app')
  const [unknown, setUnknown] = useState<string | null>(null)
  const look = useCallback(() => {
    void phone()
      .link()
      .then(({ path, unknown, start }) => {
        if (path) void router.navigate(path)
        if (start) beginCapture(start)
        setUnknown(unknown ?? null)
      })
  }, [])
  useEffect(() => {
    look()
    const listening = phone().addListener('link', look)
    return () => listening.remove()
  }, [look])
  return (
    <ConfirmDialog
      open={unknown !== null}
      onOpenChange={(open) => {
        if (open) return
        setUnknown(null)
        void phone().forgetLink()
      }}
      title={t('link.title', { server: unknown ? serverName(unknown) : '' })}
      confirmLabel={t('link.add')}
      cancelLabel={t('link.not')}
      // The list of the servers has the link too, and writes its address in the form.
      onConfirm={() => void servers().activate({})}
    >
      {t('link.body')}
    </ConfirmDialog>
  )
}

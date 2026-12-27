import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { queryKeys, useInstance, useMe } from '@/api/hooks'
import { clearReadData } from '@/api/session'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { AuthLayout } from '@/features/auth/AuthLayout'
import { framed } from '@/lib/frame'
import { useExpired } from '@/lib/offline'
import {
  appServer,
  nativePush,
  openInBrowser,
  servers,
  signedOut,
  signInExpired,
} from '@/lib/server'
import type { AppServer } from '@/lib/server'
import { useToast } from '@/lib/toast'
import { AppPhone } from './AppPhone'
import { AppPush } from './AppPush'
import { ClosedWords } from './closedWords'
import { refusalOf, serverName } from './model'
import type { Refusal } from './model'
import { ServersScreen } from './ServersScreen'
import { useAppSignIn } from './useAppSignIn'

/**
 * In the native app, what comes before Syna itself: choosing a server, signing in to it, and
 * saying why one cannot be used. Past it everything is as in the browser.
 */
export function AppGate({ children }: { children: ReactNode }) {
  if (!appServer) return <ServersScreen />
  return (
    <>
      <Admit server={appServer}>{children}</Admit>
      <ClosedWords />
    </>
  )
}

/** Says that a file did not open: the native side opens it, and knows no language. */
function useFailedFiles() {
  const { t } = useTranslation('app')
  const toast = useToast()
  useEffect(() => {
    if (framed) return
    const listening = servers().addListener('fileFailed', () =>
      toast({ title: t('errors.file'), tone: 'error' }),
    )
    return () => listening.remove()
  }, [t, toast])
}

type Reason = Refusal | 'signedOut' | 'expired' | 'unreachable' | 'tooOld'

function Admit({ server, children }: { server: AppServer; children: ReactNode }) {
  const instance = useInstance()
  const me = useMe()
  const tooOld = useExpired()
  const queryClient = useQueryClient()
  useFailedFiles()
  const reason = ((): Reason | null => {
    // Also over what is on screen: what the page has of it is as old.
    if (tooOld) return 'tooOld'
    if (instance.data) {
      const refusal = refusalOf(instance.data.app_contract)
      if (refusal) return refusal
    }
    if (isApiError(me.error, 403) && me.error.code === 'app.disabled') return 'off'
    if (me.data === null) return signInExpired() ? 'expired' : 'signedOut'
    // No answer, or that of a proxy while the server starts.
    if (
      me.data === undefined &&
      isApiError(me.error) &&
      [0, 502, 503, 504].includes(me.error.status)
    )
      return 'unreachable'
    return null
  })()
  const out = me.data === null
  useEffect(() => {
    // Nobody is there to have something unread.
    if (!out || framed) return
    void nativePush().unread({ count: 0 })
    signedOut()
  }, [out])
  useEffect(() => {
    if (!tooOld || framed) return
    // The pages are closed by now: nobody holds what they had read.
    clearReadData(queryClient)
    void queryClient.resetQueries({ queryKey: queryKeys.me, exact: true })
  }, [tooOld, queryClient])
  // The half beside follows the first one, which shows the reason.
  if (framed) return children
  if (!reason)
    return (
      <>
        {me.data ? <AppPush /> : null}
        {children}
        {me.data ? <AppPhone /> : null}
      </>
    )
  return (
    <Stopped
      server={server}
      reason={reason}
      retrying={me.isFetching || instance.isFetching}
      onRetry={() => void Promise.all([instance.refetch(), me.refetch()])}
    />
  )
}

function Stopped({
  server,
  reason,
  retrying,
  onRetry,
}: {
  server: AppServer
  reason: Reason
  retrying: boolean
  onRetry: () => void
}) {
  const { t } = useTranslation('app')
  const signIn = useAppSignIn()
  const name = serverName(server.url)
  return (
    <AuthLayout
      title={t(`blocked.${reason}Title`, { server: name })}
      documentTitle={t(`blocked.${reason}Title`, { server: name })}
      lead={t(`blocked.${reason}Body`, { server: name })}
    >
      <div className="grid gap-2">
        {signIn.failure ? <FormAlert className="mb-2">{signIn.failure}</FormAlert> : null}
        {reason === 'signedOut' || reason === 'expired' ? (
          <Button
            variant="primary"
            size="lg"
            loading={signIn.isPending}
            onClick={() => signIn.mutate(server.url)}
          >
            {t('blocked.signIn')}
          </Button>
        ) : (
          <Button variant="primary" size="lg" loading={retrying} onClick={onRetry}>
            {t('blocked.retry')}
          </Button>
        )}
        {reason === 'old' || reason === 'off' ? (
          <Button size="lg" onClick={() => openInBrowser('/')}>
            {t('blocked.browser')}
          </Button>
        ) : null}
        <Button size="lg" onClick={() => void servers().activate({})}>
          {t('blocked.others')}
        </Button>
      </div>
    </AuthLayout>
  )
}

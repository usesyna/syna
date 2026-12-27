import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, Navigate, useLocation, useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useInstance, useMe } from '@/api/hooks'
import { useSignOut } from '@/api/session'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { isCancelled, TwoStepConfirmProvider, useConfirmed } from '@/features/account/confirmation'
import { AuthLayout, AuthLoading } from '@/features/auth/AuthLayout'
import { paths } from '@/lib/paths'
import { appCallback, appRequest, refusalOf, signsInForApp, signedInForApp } from './model'
import type { AppRequest } from './model'

/**
 * The app opened the browser to be let in: whoever is signed in here says yes, and the browser
 * hands the app a code that is good for one minute and only for the app that asked.
 */
export function AuthorizePage() {
  const [callback, setCallback] = useState<string | null>(null)
  if (callback) return <Done callback={callback} />
  return <Ask onAllowed={setCallback} />
}

function Ask({ onAllowed }: { onAllowed: (callback: string) => void }) {
  const { pathname, search } = useLocation()
  const [params] = useSearchParams()
  const instance = useInstance()
  const me = useMe()
  const request = appRequest(params)
  // Saying yes takes one click: never inside a frame another page could lay over it.
  if (!request || window.self !== window.top) return <Stopped reason="gone" />
  if (instance.isPending || me.isPending) return <AuthLoading />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  if (me.isError) return <LoadError error={me.error} onRetry={me.refetch} />
  if (refusalOf(instance.data.app_contract) === 'off') return <Stopped reason="off" />
  if (!me.data) {
    signsInForApp(request)
    return <Navigate to={paths.login(`${pathname}${search}`)} replace />
  }
  return (
    <TwoStepConfirmProvider>
      <Authorize request={request} email={me.data.user.email} onAllowed={onAllowed} />
    </TwoStepConfirmProvider>
  )
}

function Done({ callback }: { callback: string }) {
  const { t } = useTranslation('app')
  return (
    <AuthLayout
      title={t('authorize.doneTitle')}
      documentTitle={t('authorize.documentTitle')}
      lead={t('authorize.doneBody')}
    >
      <Button asChild variant="primary">
        <a href={callback}>{t('authorize.open')}</a>
      </Button>
    </AuthLayout>
  )
}

function Stopped({ reason }: { reason: 'gone' | 'off' }) {
  const { t } = useTranslation('app')
  return (
    <AuthLayout
      title={t(`authorize.${reason}Title`)}
      documentTitle={t('authorize.documentTitle')}
      lead={t(`authorize.${reason}Body`)}
    >
      <Button asChild>
        <Link to={paths.root}>{t('authorize.home')}</Link>
      </Button>
    </AuthLayout>
  )
}

function Authorize({
  request,
  email,
  onAllowed,
}: {
  request: AppRequest
  email: string
  onAllowed: (callback: string) => void
}) {
  const { t } = useTranslation('app')
  const { pathname, search } = useLocation()
  const confirmed = useConfirmed()
  const signOut = useSignOut()
  const allow = useMutation({
    mutationFn: async () => {
      const { challenge, name, platform } = request
      const body = { challenge, name, platform, only_for_app: signedInForApp(request) }
      const { code } = await confirmed(() => unwrap(api.POST('/api/v1/auth/app/codes', { body })))
      return appCallback(request.state, code)
    },
    onSuccess: (address) => {
      onAllowed(address)
      window.location.assign(address)
    },
  })

  const failure = allow.error ?? signOut.error
  return (
    <AuthLayout
      title={t('authorize.title')}
      documentTitle={t('authorize.documentTitle')}
      lead={t('authorize.lead', { name: request.name })}
      footer={t('authorize.stays')}
    >
      <div className="grid gap-5">
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-2 border-y border-border py-4 text-sm">
          <dt className="text-fg-muted">{t('authorize.account')}</dt>
          <dd className="font-semibold wrap-anywhere">{email}</dd>
          <dt className="text-fg-muted">{t('authorize.device')}</dt>
          <dd className="font-semibold wrap-anywhere">
            {request.name.includes(t(`platform.${request.platform}`))
              ? request.name
              : `${request.name}, ${t(`platform.${request.platform}`)}`}
          </dd>
        </dl>
        <p className="text-sm text-fg-muted">{t('authorize.warning')}</p>
        {failure && !isCancelled(failure) ? <FormAlert>{errorMessage(failure)}</FormAlert> : null}
        <div className="grid gap-2">
          <Button
            variant="primary"
            size="lg"
            loading={allow.isPending}
            onClick={() => allow.mutate()}
          >
            {t('authorize.allow')}
          </Button>
          <Button asChild size="lg">
            <a href={appCallback(request.state)}>{t('authorize.deny')}</a>
          </Button>
        </div>
        <Button
          variant="ghost"
          size="sm"
          className="justify-self-center"
          loading={signOut.isPending}
          onClick={() => {
            signsInForApp(request)
            signOut.mutate(paths.login(`${pathname}${search}`))
          }}
        >
          {t('authorize.other')}
        </Button>
      </div>
    </AuthLayout>
  )
}

import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link, useLocation, useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useInstance, useMe } from '@/api/hooks'
import { useSignOut } from '@/api/session'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { AuthLayout, AuthLoading } from '@/features/auth/AuthLayout'
import { paths } from '@/lib/paths'
import { appCallback, appRequest, refusalOf } from './model'
import type { AppRequest } from './model'

/**
 * The app opened the browser to be let in: whoever is signed in here says yes, and the browser
 * hands the app a code that is good for one minute and only for the app that asked.
 */
export function AuthorizePage() {
  const [params] = useSearchParams()
  const instance = useInstance()
  const request = appRequest(params)
  // Saying yes takes one click: never inside a frame another page could lay over it.
  if (!request || window.self !== window.top) return <Stopped reason="gone" />
  if (instance.isPending) return <AuthLoading />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  if (refusalOf(instance.data.app_contract) === 'off') return <Stopped reason="off" />
  return <Authorize request={request} />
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

function Authorize({ request }: { request: AppRequest }) {
  const { t } = useTranslation('app')
  const { pathname, search } = useLocation()
  const me = useMe().data?.user
  const signOut = useSignOut()
  const allow = useMutation({
    mutationFn: async () => {
      const { challenge, name, platform } = request
      const { code } = await unwrap(
        api.POST('/api/v1/auth/app/codes', { body: { challenge, name, platform } }),
      )
      return appCallback(request.state, code)
    },
    onSuccess: (address) => window.location.assign(address),
  })

  if (allow.isSuccess)
    return (
      <AuthLayout
        title={t('authorize.doneTitle')}
        documentTitle={t('authorize.documentTitle')}
        lead={t('authorize.doneBody')}
      >
        <Button asChild variant="primary">
          <a href={allow.data}>{t('authorize.open')}</a>
        </Button>
      </AuthLayout>
    )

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
          <dd className="font-semibold wrap-anywhere">{me?.email}</dd>
          <dt className="text-fg-muted">{t('authorize.device')}</dt>
          <dd className="font-semibold wrap-anywhere">
            {request.name.includes(t(`platform.${request.platform}`))
              ? request.name
              : `${request.name}, ${t(`platform.${request.platform}`)}`}
          </dd>
        </dl>
        <p className="text-sm text-fg-muted">{t('authorize.warning')}</p>
        {failure ? <FormAlert>{errorMessage(failure)}</FormAlert> : null}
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
          onClick={() => signOut.mutate(paths.login(`${pathname}${search}`))}
        >
          {t('authorize.other')}
        </Button>
      </div>
    </AuthLayout>
  )
}

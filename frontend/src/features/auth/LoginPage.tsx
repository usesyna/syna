import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Fingerprint } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useNavigate, useSearchParams } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import type { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useInstance, useMe } from '@/api/hooks'
import type { Me } from '@/api/hooks'
import { CodeEntry } from '@/components/CodeEntry'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { signsInForApp } from '@/features/app/model'
import { paths, safeNext } from '@/lib/paths'
import { isEmail } from '@/lib/validation'
import { getPasskey, passkeyFailure, passkeysSupported } from '@/lib/webauthn'
import { AuthLayout, AuthLoading } from './AuthLayout'
import { formatWait, recallSsoNext, rememberSsoNext, ssoErrorKey, ssoStartUrl } from './sso'
import { useCountdown } from './useCountdown'

interface Challenge {
  token: string
  expiresAt: number
  email: string
}

/** The challenge a password sign-in answers with when the account has two-step verification. */
function challengeOf(error: unknown, email: string): Challenge | null {
  if (!isApiError(error, 401) || error.code !== 'auth.two_step_required') return null
  const token = error.params.challenge
  const expires = Date.parse(String(error.params.expires_at))
  if (typeof token !== 'string') return null
  return { token, expiresAt: Number.isFinite(expires) ? expires : Date.now() + 5 * 60_000, email }
}

export function LoginPage() {
  const { t } = useTranslation('auth')
  const [params] = useSearchParams()
  const ssoError = params.get('sso_error')
  // The page asked for, which a failed single sign-on no longer carries in the address.
  const requested = safeNext(params.get('next')) ?? (ssoError ? safeNext(recallSsoNext()) : null)
  const next = requested ?? paths.root
  const forApp = { params: { query: signsInForApp(requested) } }
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const instance = useInstance()
  const me = useMe()
  const status = useQuery({
    queryKey: ['auth', 'status'],
    queryFn: () => unwrap(api.GET('/api/v1/auth/status')),
    staleTime: 30_000,
  })
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showErrors, setShowErrors] = useState(false)
  const [challenge, setChallenge] = useState<Challenge | null>(null)
  const [expired, setExpired] = useState(false)
  const [signedIn, setSignedIn] = useState(false)
  const wait = useCountdown()

  function finish(data: Me) {
    setSignedIn(true)
    queryClient.setQueryData(queryKeys.me, data)
    void navigate(next, { replace: true })
  }

  const login = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/auth/login', { ...forApp, body: { email: email.trim(), password } }),
      ),
    onSuccess: finish,
    onError: (error) => {
      const pending = challengeOf(error, email.trim())
      if (pending) {
        // The password has done its job: do not keep it around while the code is typed.
        setPassword('')
        setExpired(false)
        setChallenge(pending)
      } else if (isApiError(error) && error.retryAfter) {
        wait.start(error.retryAfter)
      }
    },
  })

  const verify = useMutation({
    mutationFn: (code: string) =>
      unwrap(
        api.POST('/api/v1/auth/login/two-step', {
          ...forApp,
          body: { challenge: challenge!.token, code },
        }),
      ),
    onSuccess: finish,
    onError: (error) => {
      if (isApiError(error, 401) && error.code === 'auth.two_step_challenge_invalid') {
        backToPassword(true)
      } else if (isApiError(error) && error.retryAfter) {
        wait.start(error.retryAfter)
      }
    },
  })

  // A passkey names the account itself: nothing is typed. The browser shows its own prompt.
  const passkey = useMutation({
    mutationFn: async () => {
      const { options } = await unwrap(api.POST('/api/v1/auth/login/passkey/begin'))
      const answer = await getPasskey(options)
      return unwrap(api.POST('/api/v1/auth/login/passkey/finish', { ...forApp, body: answer }))
    },
    onMutate: () => login.reset(),
    onSuccess: finish,
    onError: (error) => {
      if (isApiError(error) && error.retryAfter) wait.start(error.retryAfter)
    },
  })

  function passkeyError(error: unknown): string {
    const failure = passkeyFailure(error)
    if (failure) return t(failure === 'cancelled' ? 'passkey.cancelled' : 'passkey.unavailable')
    if (isApiError(error, 401) && error.code === 'auth.passkey_refused') return t('passkey.unknown')
    return errorMessage(error)
  }

  function backToPassword(withNotice: boolean) {
    setChallenge(null)
    setExpired(withNotice)
    wait.clear()
    login.reset()
    verify.reset()
  }

  // The challenge lives five minutes: when it runs out, start over with an explanation.
  const expiresAt = challenge?.expiresAt
  useEffect(() => {
    if (expiresAt === undefined) return
    const timer = window.setTimeout(
      () => {
        setChallenge(null)
        setExpired(true)
      },
      Math.max(0, expiresAt - Date.now()),
    )
    return () => window.clearTimeout(timer)
  }, [expiresAt])

  if (instance.isPending || me.isPending) return <AuthLoading />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  if (instance.data.setup_required) return <Navigate to={paths.setup} replace />
  // Already signed in, for example after the back button.
  if (me.data && !signedIn) return <Navigate to={next} replace />

  if (challenge) {
    const waiting = wait.remaining > 0
    return (
      <AuthLayout
        title={t('twoStep.title')}
        documentTitle={t('twoStep.title')}
        lead={t('twoStep.lead', { email: challenge.email })}
        footer={
          <button
            type="button"
            onClick={() => backToPassword(false)}
            className="rounded-xs font-medium text-secondary-text underline-offset-2 hover:underline"
          >
            {t('twoStep.back')}
          </button>
        }
      >
        <CodeEntry
          allowRecovery
          submitLabel={t('twoStep.submit')}
          pending={verify.isPending}
          disabled={waiting}
          error={verify.error}
          errorText={waiting ? t('throttledWait', { time: formatWait(wait.remaining) }) : undefined}
          onSubmit={(code) => verify.mutate(code)}
          block
        />
      </AuthLayout>
    )
  }

  const emailError = !showErrors
    ? undefined
    : !email.trim()
      ? t('emailRequired')
      : !isEmail(email)
        ? t('emailInvalid')
        : undefined
  const passwordError = showErrors && !password ? t('passwordRequired') : undefined
  const waiting = wait.remaining > 0
  const providers = status.data?.identity_providers ?? []
  // Offered where the browser can use one and the instance signs people in with a password.
  const offersPasskey =
    passkeysSupported() && instance.data.auth_providers.some((item) => item.kind === 'password')

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!email.trim() || !isEmail(email) || !password || waiting) return
    login.mutate()
  }

  return (
    <AuthLayout
      title={t('title')}
      documentTitle={t('submit')}
      lead={t(params.has('deleted') ? 'deletedLead' : 'lead')}
      footer={
        <div className="grid gap-2">
          <p>{t('noAccount')}</p>
          <p>{t('forgot')}</p>
        </div>
      }
    >
      <form onSubmit={submit} noValidate className="grid gap-4">
        {expired ? <FormAlert>{t('twoStep.expired')}</FormAlert> : null}
        {ssoError ? <FormAlert>{t(`ssoError.${ssoErrorKey(ssoError)}`)}</FormAlert> : null}
        {passkey.isError ? (
          <FormAlert>
            {waiting
              ? t('throttledWait', { time: formatWait(wait.remaining) })
              : passkeyError(passkey.error)}
          </FormAlert>
        ) : null}
        {login.isError && !challengeOf(login.error, '') ? (
          <FormAlert>
            {waiting
              ? t('throttledWait', { time: formatWait(wait.remaining) })
              : errorMessage(login.error as ApiError)}
          </FormAlert>
        ) : null}
        <FormField label={t('email')} error={emailError}>
          <Input
            type="email"
            autoComplete="username"
            autoFocus
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </FormField>
        <FormField label={t('password')} error={passwordError}>
          <PasswordInput
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </FormField>
        <Button
          type="submit"
          variant="primary"
          size="lg"
          loading={login.isPending}
          disabled={waiting}
          className="mt-2"
        >
          {t('submit')}
        </Button>
      </form>
      {offersPasskey ? (
        <Button
          size="lg"
          loading={passkey.isPending}
          disabled={waiting}
          onClick={() => passkey.mutate()}
          className="mt-3 w-full"
        >
          <Fingerprint aria-hidden />
          {t('passkey.button')}
        </Button>
      ) : null}
      {providers.length > 0 ? (
        <div role="group" aria-label={t('sso.group')} className="mt-6 grid gap-3">
          <div aria-hidden className="flex items-center gap-3 text-xs text-fg-subtle">
            <span className="h-px flex-1 bg-border" />
            {t('sso.divider')}
            <span className="h-px flex-1 bg-border" />
          </div>
          {providers.map((provider) => (
            <Button key={provider.id} asChild size="lg">
              <a
                href={ssoStartUrl(provider.id, requested)}
                onClick={() => rememberSsoNext(requested)}
              >
                {t('sso.continueWith', { name: provider.name })}
              </a>
            </Button>
          ))}
        </div>
      ) : null}
    </AuthLayout>
  )
}

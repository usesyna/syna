import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useNavigate, useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useInstance, useMe } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { paths, safeNext } from '@/lib/paths'
import { isEmail } from '@/lib/validation'
import { AuthLayout, AuthLoading } from './AuthLayout'

export function LoginPage() {
  const { t } = useTranslation('auth')
  const [params] = useSearchParams()
  const next = safeNext(params.get('next')) ?? paths.root
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const instance = useInstance()
  const me = useMe()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showErrors, setShowErrors] = useState(false)

  const login = useMutation({
    mutationFn: () =>
      unwrap(api.POST('/api/v1/auth/login', { body: { email: email.trim(), password } })),
    onSuccess: (data) => {
      queryClient.setQueryData(queryKeys.me, data)
      void navigate(next, { replace: true })
    },
  })

  if (instance.isPending || me.isPending) return <AuthLoading />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  if (instance.data.setup_required) return <Navigate to={paths.setup} replace />
  // Already signed in, for example after the back button.
  if (me.data && !login.isPending && !login.isSuccess) return <Navigate to={next} replace />

  const emailError = !showErrors
    ? undefined
    : !email.trim()
      ? t('emailRequired')
      : !isEmail(email)
        ? t('emailInvalid')
        : undefined
  const passwordError = showErrors && !password ? t('passwordRequired') : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!email.trim() || !isEmail(email) || !password) return
    login.mutate()
  }

  return (
    <AuthLayout
      title={t('title')}
      documentTitle={t('submit')}
      lead={t('lead')}
      footer={
        <div className="grid gap-2">
          <p>{t('noAccount')}</p>
          <p>{t('forgot')}</p>
        </div>
      }
    >
      <form onSubmit={submit} noValidate className="grid gap-4">
        {login.isError ? <FormAlert>{errorMessage(login.error)}</FormAlert> : null}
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
          className="mt-2"
        >
          {t('submit')}
        </Button>
      </form>
    </AuthLayout>
  )
}

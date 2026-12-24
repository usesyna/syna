import { useMutation, useQueryClient } from '@tanstack/react-query'
import { KeyRound } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { personalWorkspace, queryKeys, useInstance } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { AuthLayout, AuthLoading } from '@/features/auth/AuthLayout'
import { paths } from '@/lib/paths'
import { isEmail, isStrongEnough } from '@/lib/validation'

export function SetupPage() {
  const { t } = useTranslation('setup')
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const instance = useInstance()
  const [form, setForm] = useState({ token: '', name: '', email: '', password: '' })
  const [showErrors, setShowErrors] = useState(false)

  const setup = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/auth/setup', {
          body: {
            setup_token: form.token.trim(),
            name: form.name.trim(),
            email: form.email.trim(),
            password: form.password,
          },
        }),
      ),
    onSuccess: (me) => {
      queryClient.setQueryData(queryKeys.me, me)
      void queryClient.invalidateQueries({ queryKey: queryKeys.instance })
      const home = personalWorkspace(me.workspaces)
      void navigate(home ? paths.workspace(home.slug) : paths.root, { replace: true })
    },
  })

  if (instance.isPending) return <AuthLoading />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  if (!instance.data.setup_required && !setup.isSuccess) return <Navigate to={paths.root} replace />

  const errors = showErrors
    ? {
        token: form.token.trim() ? undefined : t('tokenRequired'),
        name: form.name.trim() ? undefined : t('nameRequired'),
        email: !form.email.trim()
          ? t('emailRequired')
          : isEmail(form.email)
            ? undefined
            : t('emailInvalid'),
        password: !form.password
          ? t('passwordRequired')
          : isStrongEnough(form.password)
            ? undefined
            : t('passwordShort'),
      }
    : {}

  function update(field: keyof typeof form) {
    return (event: { target: { value: string } }) =>
      setForm((current) => ({ ...current, [field]: event.target.value }))
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    const valid =
      form.token.trim() && form.name.trim() && isEmail(form.email) && isStrongEnough(form.password)
    if (valid) setup.mutate()
  }

  return (
    <AuthLayout title={t('title')} documentTitle={t('documentTitle')} lead={t('lead')} wide>
      <form onSubmit={submit} noValidate className="grid gap-4">
        {setup.isError ? <FormAlert>{errorMessage(setup.error)}</FormAlert> : null}
        <FormField label={t('token')} help={t('tokenHelp')} error={errors.token}>
          <Input
            autoFocus
            autoComplete="off"
            spellCheck={false}
            className="font-mono text-sm"
            value={form.token}
            onChange={update('token')}
          />
        </FormField>
        <section
          aria-labelledby="setup-token-where"
          className="-mt-1 rounded-md border border-border bg-subtle px-3.5 py-3 text-sm text-fg-muted"
        >
          <h2
            id="setup-token-where"
            className="mb-1 flex items-center gap-1.5 font-semibold text-fg"
          >
            <KeyRound aria-hidden className="text-fg-subtle" />
            {t('where.title')}
          </h2>
          <p>{t('where.log')}</p>
          <p className="mt-1">
            {t('where.command')}{' '}
            <code className="rounded-xs bg-muted px-1 py-0.5 font-mono text-xs text-fg">
              docker compose exec api syna admin setup-token
            </code>
          </p>
          <p className="mt-1">{t('where.env')}</p>
        </section>
        <FormField label={t('name')} error={errors.name}>
          <Input
            autoComplete="name"
            placeholder={t('namePlaceholder')}
            value={form.name}
            onChange={update('name')}
            maxLength={120}
          />
        </FormField>
        <FormField label={t('email')} help={t('emailHelp')} error={errors.email}>
          <Input type="email" autoComplete="email" value={form.email} onChange={update('email')} />
        </FormField>
        <FormField label={t('password')} help={t('passwordHelp')} error={errors.password}>
          <PasswordInput
            autoComplete="new-password"
            value={form.password}
            onChange={update('password')}
          />
        </FormField>
        <Button
          type="submit"
          variant="primary"
          size="lg"
          loading={setup.isPending}
          className="mt-2"
        >
          {t('submit')}
        </Button>
      </form>
    </AuthLayout>
  )
}

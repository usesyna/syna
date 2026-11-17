import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { useToast } from '@/lib/toast'
import { isStrongEnough, PASSWORD_MIN_LENGTH } from '@/lib/validation'
import { isCancelled, useConfirmed } from './confirmation'

/** Change the password, or set the first one for an account created through single sign-on. */
export function PasswordSection() {
  const { t } = useTranslation('account')
  const hasPassword = useMe().data?.user.has_password ?? true
  const confirmed = useConfirmed()
  const notify = useToast()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [repeat, setRepeat] = useState('')
  const [showErrors, setShowErrors] = useState(false)

  const change = useMutation({
    mutationFn: () =>
      confirmed(() =>
        unwrap(
          api.POST('/api/v1/auth/me/password', {
            body: { current_password: hasPassword ? current : null, new_password: next },
          }),
        ),
      ),
    onSuccess: () => {
      setCurrent('')
      setNext('')
      setRepeat('')
      setShowErrors(false)
      notify({ title: hasPassword ? t('password.changed') : t('password.set') })
    },
  })

  const currentError =
    showErrors && hasPassword && !current ? t('password.currentRequired') : undefined
  const nextError = !showErrors
    ? undefined
    : !next
      ? t('password.newRequired')
      : !isStrongEnough(next)
        ? t('password.tooShort', { min: PASSWORD_MIN_LENGTH })
        : undefined
  const repeatError = showErrors && next && repeat !== next ? t('password.mismatch') : undefined

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if ((hasPassword && !current) || !isStrongEnough(next) || repeat !== next) return
    change.mutate()
  }

  return (
    <form onSubmit={submit} noValidate className="grid max-w-96 gap-4">
      {!hasPassword ? <p className="text-sm text-fg-muted">{t('password.noneYet')}</p> : null}
      {change.isError && !isCancelled(change.error) ? (
        <FormAlert>{errorMessage(change.error)}</FormAlert>
      ) : null}
      {hasPassword ? (
        <FormField label={t('password.current')} error={currentError}>
          <PasswordInput
            autoComplete="current-password"
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
          />
        </FormField>
      ) : null}
      <FormField
        label={t('password.new')}
        help={t('password.help', { min: PASSWORD_MIN_LENGTH })}
        error={nextError}
      >
        <PasswordInput
          autoComplete="new-password"
          value={next}
          onChange={(event) => setNext(event.target.value)}
        />
      </FormField>
      <FormField label={t('password.repeat')} error={repeatError}>
        <PasswordInput
          autoComplete="new-password"
          value={repeat}
          onChange={(event) => setRepeat(event.target.value)}
        />
      </FormField>
      <p className="text-sm text-fg-subtle">{t('password.effect')}</p>
      <div>
        <Button type="submit" variant="primary" loading={change.isPending}>
          {hasPassword ? t('password.submit') : t('password.setSubmit')}
        </Button>
      </div>
    </form>
  )
}

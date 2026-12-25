import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useMe } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { twoStepKeys } from '@/features/account/twoStep'
import { useToast } from '@/lib/toast'
import { isStrongEnough, PASSWORD_MIN_LENGTH } from '@/lib/validation'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { touch } from '../pieces'

export function PasswordLine() {
  const { t } = useTranslation('settings')
  const has = useMe().data!.user.has_password
  return (
    <Line id="you.password" value={t(`youSecurity.password.${has ? 'set' : 'none'}`)}>
      {(close) => <PasswordForm has={has} onDone={close} />}
    </Line>
  )
}

/** Changes the password, or sets the first one of an account made by the company sign-in. */
function PasswordForm({ has, onDone }: { has: boolean; onDone: () => void }) {
  const { t } = useTranslation('settings')
  const queryClient = useQueryClient()
  const confirmed = useConfirmed()
  const notify = useToast()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [checked, setChecked] = useState(false)
  const change = useMutation({
    mutationFn: () =>
      confirmed(() =>
        unwrap(
          api.POST('/api/v1/auth/me/password', {
            body: { current_password: has ? current : null, new_password: next },
          }),
        ),
      ),
    onSuccess: () => {
      notify({ title: t(`youSecurity.password.${has ? 'changed' : 'created'}`) })
      onDone()
      void queryClient.invalidateQueries({ queryKey: queryKeys.me })
      void queryClient.invalidateQueries({ queryKey: twoStepKeys.sessions })
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setChecked(true)
    if ((has && !current) || !isStrongEnough(next)) return
    change.mutate()
  }

  return (
    <form
      onSubmit={submit}
      noValidate
      className="grid max-w-85 gap-4 max-[760px]:max-w-none max-[760px]:[&_input]:h-11"
    >
      {has ? null : <Help>{t('youSecurity.password.noneHelp')}</Help>}
      {has ? (
        <FormField
          label={t('youSecurity.password.current')}
          error={checked && !current ? t('youSecurity.password.currentMissing') : undefined}
        >
          <PasswordInput
            autoComplete="current-password"
            value={current}
            onChange={(event) => setCurrent(event.target.value)}
          />
        </FormField>
      ) : null}
      <FormField
        label={t('youSecurity.password.new')}
        help={t('youSecurity.password.help', { count: PASSWORD_MIN_LENGTH })}
        error={
          checked && !isStrongEnough(next)
            ? t('youSecurity.password.tooShort', { count: PASSWORD_MIN_LENGTH })
            : undefined
        }
      >
        <PasswordInput
          autoComplete="new-password"
          value={next}
          onChange={(event) => setNext(event.target.value)}
        />
      </FormField>
      {change.isError && !isCancelled(change.error) ? (
        <FormAlert>{errorMessage(change.error)}</FormAlert>
      ) : null}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <Button type="submit" variant="primary" className={touch} loading={change.isPending}>
          {t(`youSecurity.password.${has ? 'change' : 'create'}`)}
        </Button>
        <Help>{t('youSecurity.password.effect')}</Help>
      </div>
    </form>
  )
}

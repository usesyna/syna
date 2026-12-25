import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Fingerprint } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { FormAlert } from '@/components/FormAlert'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { Spinner } from '@/components/ui/Spinner'
import { useToast } from '@/lib/toast'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { createPasskey, passkeyFailure } from '@/lib/webauthn'
import { defaultPasskeyName, passkeyErrorMessage, passkeyKeys } from './passkeys'
import type { Passkey } from './passkeys'
import { PasswordAndCode } from './TwoStepDialogs'

interface Confirmation {
  password: string
  code?: string
}

interface ConfirmStepProps {
  /** Two-step verification is on: a code is asked for with the password. */
  withCode: boolean
  lead: ReactNode
  leadWithCode: ReactNode
  submitLabel: ReactNode
  destructive?: boolean
  pending: boolean
  error: unknown
  onSubmit: (values: Confirmation) => void
  onCancel: () => void
}

/** The person proves again who they are: the password and, with two-step on, a code. */
function ConfirmStep({
  withCode,
  lead,
  leadWithCode,
  submitLabel,
  destructive,
  pending,
  error,
  onSubmit,
  onCancel,
}: ConfirmStepProps) {
  const { t } = useTranslation('account')
  const [password, setPassword] = useState('')
  const [missing, setMissing] = useState(false)
  const message = error ? passkeyErrorMessage(error, t) : undefined

  if (withCode) {
    return (
      <PasswordAndCode
        lead={leadWithCode}
        submitLabel={submitLabel}
        destructive={destructive}
        pending={pending}
        error={error}
        errorText={message}
        onSubmit={onSubmit}
        onCancel={onCancel}
      />
    )
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!password) {
      setMissing(true)
      return
    }
    onSubmit({ password })
  }

  return (
    <DialogBody className="space-y-4">
      <DialogDescription>{lead}</DialogDescription>
      <form onSubmit={submit} noValidate className="grid gap-4">
        {message ? <FormAlert>{message}</FormAlert> : null}
        <FormField
          label={t('passkeys.password')}
          error={missing && !password ? t('passkeys.passwordRequired') : undefined}
        >
          <PasswordInput
            autoFocus
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </FormField>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant={destructive ? 'destructive' : 'primary'} loading={pending}>
            {submitLabel}
          </Button>
          <Button onClick={onCancel}>{t('passkeys.cancel')}</Button>
        </div>
      </form>
    </DialogBody>
  )
}

type AddStep = 'confirm' | 'browser' | 'name'

interface AddPasskeyDialogProps {
  withCode: boolean
  onClose: () => void
}

/**
 * Adding a passkey in three steps: confirm it's you, answer the browser's own prompt, name
 * the passkey. Mount it only while it is open, so every attempt starts from the first step.
 */
export function AddPasskeyDialog({ withCode, onClose }: AddPasskeyDialogProps) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const device = useMediaQuery(PHONE) ? 'phone' : 'computer'
  const [step, setStep] = useState<AddStep>('confirm')
  const [options, setOptions] = useState<Record<string, unknown> | null>(null)
  const [added, setAdded] = useState<Passkey | null>(null)
  const [name, setName] = useState('')

  // The browser's prompt, then the answer of the device goes to the API under a first name.
  const make = useMutation({
    mutationFn: async (publicKey: Record<string, unknown>) => {
      const answer = await createPasskey(publicKey)
      return unwrap(
        api.POST('/api/v1/auth/passkeys/registration/finish', {
          body: { ...answer, name: defaultPasskeyName(t('passkeys.defaultName')) },
        }),
      )
    },
    onSuccess: async (passkey) => {
      setAdded(passkey)
      setName(passkey.name)
      setStep('name')
      await queryClient.invalidateQueries({ queryKey: passkeyKeys.list })
    },
  })

  const begin = useMutation({
    mutationFn: (body: Confirmation) =>
      unwrap(api.POST('/api/v1/auth/passkeys/registration/begin', { body })),
    onSuccess: ({ options: publicKey }) => {
      setOptions(publicKey)
      setStep('browser')
      make.mutate(publicKey)
    },
  })

  const rename = useMutation({
    mutationFn: (next: string) =>
      unwrap(
        api.PATCH('/api/v1/auth/passkeys/{passkey_id}', {
          params: { path: { passkey_id: added!.id } },
          body: { name: next },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: passkeyKeys.list }),
  })

  function finish() {
    notify({ title: t(`passkeys.addDialog.added.${device}`) })
    onClose()
  }

  function saveName(event: FormEvent) {
    event.preventDefault()
    const next = name.trim()
    if (!next || next === added?.name) {
      finish()
      return
    }
    rename.mutate(next, { onSuccess: finish })
  }

  // A prompt that was closed can be shown again: its challenge is still unused. Once the API
  // has answered, the challenge is spent, so the person confirms again. A device that already
  // holds a passkey would only say so again.
  const failure = passkeyFailure(make.error)
  function retry() {
    if (failure && options) {
      make.mutate(options)
      return
    }
    make.reset()
    begin.reset()
    setStep('confirm')
  }

  // Once the passkey exists, closing the dialog keeps it under its first name.
  const close = () => (step === 'name' ? finish() : onClose())
  const title: Record<AddStep, string> = {
    confirm: t(`passkeys.addDialog.titles.${device}`),
    browser: make.isError
      ? t(`passkeys.addDialog.titles.${device}`)
      : t('passkeys.addDialog.waitingTitle'),
    name: t('passkeys.addDialog.nameTitle'),
  }

  return (
    <Dialog open onOpenChange={(open) => !open && close()}>
      <DialogContent className="w-130">
        <DialogHeader title={title[step]} />
        {step === 'confirm' ? (
          <ConfirmStep
            withCode={withCode}
            lead={t('passkeys.addDialog.lead')}
            leadWithCode={t('passkeys.addDialog.leadWithCode')}
            submitLabel={t('passkeys.addDialog.continue')}
            pending={begin.isPending}
            error={begin.error}
            onSubmit={(values) => begin.mutate(values)}
            onCancel={onClose}
          />
        ) : null}
        {step === 'browser' ? (
          <DialogBody className="space-y-4">
            {make.isError ? (
              <>
                <FormAlert>{passkeyErrorMessage(make.error, t)}</FormAlert>
                <div className="flex flex-wrap gap-2">
                  {failure === 'alreadyAdded' ? null : (
                    <Button variant="primary" onClick={retry}>
                      {t('passkeys.addDialog.tryAgain')}
                    </Button>
                  )}
                  <Button onClick={onClose}>
                    {t(failure === 'alreadyAdded' ? 'passkeys.addDialog.done' : 'passkeys.cancel')}
                  </Button>
                </div>
              </>
            ) : (
              <div className="flex items-start gap-3">
                <Fingerprint aria-hidden className="mt-0.5 size-5 shrink-0 text-fg-subtle" />
                <DialogDescription className="flex-1">
                  {t('passkeys.addDialog.waiting')}
                </DialogDescription>
                <Spinner />
              </div>
            )}
          </DialogBody>
        ) : null}
        {step === 'name' ? (
          <DialogBody className="space-y-4">
            <DialogDescription>{t('passkeys.addDialog.nameLead')}</DialogDescription>
            <form onSubmit={saveName} noValidate className="grid gap-4">
              {rename.isError ? (
                <FormAlert>{passkeyErrorMessage(rename.error, t)}</FormAlert>
              ) : null}
              <FormField label={t('passkeys.name')}>
                <Input
                  autoFocus
                  maxLength={120}
                  value={name}
                  onFocus={(event) => event.target.select()}
                  onChange={(event) => setName(event.target.value)}
                />
              </FormField>
              <div>
                <Button type="submit" variant="primary" loading={rename.isPending}>
                  {t('passkeys.addDialog.done')}
                </Button>
              </div>
            </form>
          </DialogBody>
        ) : null}
      </DialogContent>
    </Dialog>
  )
}

interface RemovePasskeyDialogProps {
  passkey: Passkey
  withCode: boolean
  onClose: () => void
}

/** Removing a passkey asks for the same proof as adding one. */
export function RemovePasskeyDialog({ passkey, withCode, onClose }: RemovePasskeyDialogProps) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const remove = useMutation({
    mutationFn: (body: Confirmation) =>
      unwrap(
        api.POST('/api/v1/auth/passkeys/{passkey_id}/remove', {
          params: { path: { passkey_id: passkey.id } },
          body,
        }),
      ),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: passkeyKeys.list })
      notify({ title: t('passkeys.removeDialog.done') })
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-130">
        <DialogHeader title={t('passkeys.removeDialog.title', { name: passkey.name })} />
        <ConfirmStep
          withCode={withCode}
          lead={t('passkeys.removeDialog.lead', { name: passkey.name })}
          leadWithCode={t('passkeys.removeDialog.leadWithCode', { name: passkey.name })}
          submitLabel={t('passkeys.removeDialog.submit')}
          destructive
          pending={remove.isPending}
          error={remove.error}
          onSubmit={(values) => remove.mutate(values)}
          onCancel={onClose}
        />
      </DialogContent>
    </Dialog>
  )
}

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { queryKeys, useMe } from '@/api/hooks'
import { CodeEntry } from '@/components/CodeEntry'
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
import { useToast } from '@/lib/toast'
import { RecoveryCodes } from './RecoveryCodes'
import { twoStepKeys } from './twoStep'

interface PasswordAndCodeProps {
  lead: ReactNode
  submitLabel: ReactNode
  destructive?: boolean
  pending: boolean
  error: unknown
  /** Replaces the sentence derived from `error`. */
  errorText?: ReactNode
  onSubmit: (values: { password: string; code: string }) => void
  onCancel: () => void
}

/**
 * The password and a code, asked together for the changes that weaken or reset two-step, or
 * add a way to sign in.
 */
export function PasswordAndCode({
  lead,
  submitLabel,
  destructive,
  pending,
  error,
  errorText,
  onSubmit,
  onCancel,
}: PasswordAndCodeProps) {
  const { t } = useTranslation('account')
  const [password, setPassword] = useState('')
  const [missing, setMissing] = useState(false)
  return (
    <DialogBody className="space-y-4">
      <DialogDescription>{lead}</DialogDescription>
      <CodeEntry
        allowRecovery
        destructive={destructive}
        submitLabel={submitLabel}
        pending={pending}
        error={error}
        errorText={errorText}
        before={
          <FormField
            label={t('password.current')}
            error={missing && !password ? t('password.currentRequired') : undefined}
          >
            <PasswordInput
              autoFocus
              autoComplete="current-password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
          </FormField>
        }
        autoFocus={false}
        onSubmit={(code) => {
          if (!password) {
            setMissing(true)
            return
          }
          onSubmit({ password, code })
        }}
        secondary={<Button onClick={onCancel}>{t('twoStep.cancel')}</Button>}
      />
    </DialogBody>
  )
}

/** New backup codes in place of the old ones, shown once. */
export function RegenerateDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const email = useMe().data?.user.email ?? ''
  const regenerate = useMutation({
    mutationFn: (body: { password: string; code: string }) =>
      unwrap(api.POST('/api/v1/auth/two-step/recovery-codes', { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: twoStepKeys.status }),
  })
  const codes = regenerate.data?.recovery_codes
  return (
    <Dialog open onOpenChange={(open) => !open && !codes && onClose()}>
      <DialogContent
        className="w-130"
        onEscapeKeyDown={(event) => codes && event.preventDefault()}
        onPointerDownOutside={(event) => codes && event.preventDefault()}
        onInteractOutside={(event) => codes && event.preventDefault()}
      >
        <DialogHeader
          title={codes ? t('regenerate.doneTitle') : t('regenerate.title')}
          closable={!codes}
        />
        {codes ? (
          <DialogBody className="space-y-4">
            <DialogDescription>{t('regenerate.doneLead')}</DialogDescription>
            <RecoveryCodes
              codes={codes}
              email={email}
              doneLabel={t('enrol.codes.done')}
              onDone={() => {
                notify({ title: t('regenerate.done', { count: codes.length }) })
                onClose()
              }}
            />
          </DialogBody>
        ) : (
          <PasswordAndCode
            lead={t('regenerate.lead')}
            submitLabel={t('regenerate.submit')}
            pending={regenerate.isPending}
            error={regenerate.error}
            onSubmit={(values) => regenerate.mutate(values)}
            onCancel={onClose}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}

/** Turns the code off, with the password and one last code. */
export function DisableDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const notify = useToast()
  const disable = useMutation({
    mutationFn: (body: { password: string; code: string }) =>
      unwrap(api.POST('/api/v1/auth/two-step/disable', { body })),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.me }),
        queryClient.invalidateQueries({ queryKey: twoStepKeys.status }),
      ])
      notify({ title: t('disable.done') })
      onClose()
    },
  })
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="w-130">
        <DialogHeader title={t('disable.title')} />
        <PasswordAndCode
          lead={t('disable.lead')}
          submitLabel={t('disable.submit')}
          destructive
          pending={disable.isPending}
          error={disable.error}
          onSubmit={(values) => disable.mutate(values)}
          onCancel={onClose}
        />
      </DialogContent>
    </Dialog>
  )
}

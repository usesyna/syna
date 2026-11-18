import { useMutation, useQueryClient } from '@tanstack/react-query'
import { KeyRound, ShieldCheck, ShieldOff } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { queryKeys, useMe } from '@/api/hooks'
import { CodeEntry } from '@/components/CodeEntry'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { formatDate } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { EnrolDialog } from './EnrolDialog'
import { RecoveryCodes } from './RecoveryCodes'
import { twoStepKeys, useTwoStepStatus } from './twoStep'

/** Below this many unused recovery codes, the section asks for new ones. */
const LOW_CODES = 3

interface TwoStepSectionProps {
  /** Opens the enrolment as soon as the page shows, as when a workspace asks for two-step. */
  startEnrolling?: boolean
  /** Where to go once the recovery codes are saved. */
  returnTo?: string | null
}

export function TwoStepSection({ startEnrolling = false, returnTo = null }: TwoStepSectionProps) {
  const { t, i18n } = useTranslation('account')
  const me = useMe().data
  const status = useTwoStepStatus()
  const navigate = useNavigate()
  const [enrolling, setEnrolling] = useState(startEnrolling)
  const [regenerating, setRegenerating] = useState(false)
  const [disabling, setDisabling] = useState(false)

  if (!me) return null
  if (status.isPending) return <ListLoading rows={2} />
  if (status.isError) {
    return <LoadError error={status.error} onRetry={status.refetch} className="p-0 sm:p-0" />
  }

  const { enabled, enabled_at, recovery_codes_left } = status.data
  const held = me.workspaces_requiring_two_step
  const canEnrol = me.user.has_password

  return (
    <div className="grid gap-4">
      {enabled ? (
        <>
          <div className="flex items-start gap-3">
            <ShieldCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-success" />
            <div className="grid gap-1">
              <p className="font-semibold text-fg">{t('twoStep.on')}</p>
              <p className="text-sm text-fg-muted">
                {enabled_at
                  ? t('twoStep.since', { date: formatDate(enabled_at, i18n.language) })
                  : t('twoStep.onBody')}
              </p>
            </div>
          </div>
          <p className="flex items-center gap-2 text-sm text-fg-muted">
            <KeyRound aria-hidden className="text-fg-subtle" />
            {recovery_codes_left === 0
              ? t('twoStep.noCodes')
              : t('twoStep.codesLeft', { count: recovery_codes_left })}
          </p>
          {recovery_codes_left <= LOW_CODES ? (
            <Callout tone="warning" label={t('twoStep.lowLabel')}>
              {recovery_codes_left === 0 ? t('twoStep.noCodesHelp') : t('twoStep.lowHelp')}
            </Callout>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => setRegenerating(true)}>{t('twoStep.regenerate')}</Button>
            <Button onClick={() => setDisabling(true)}>
              <ShieldOff aria-hidden />
              {t('twoStep.turnOff')}
            </Button>
          </div>
        </>
      ) : (
        <>
          <p className="text-fg-muted">{t('twoStep.offBody')}</p>
          {held.length > 0 ? (
            <Callout tone="warning" label={t('twoStep.heldLabel')}>
              {t('twoStep.held', {
                names: held.map((item) => item.name).join(', '),
                count: held.length,
              })}
            </Callout>
          ) : null}
          {canEnrol ? null : <Callout tone="note">{t('twoStep.needsPassword')}</Callout>}
          <div>
            <Button variant="primary" disabled={!canEnrol} onClick={() => setEnrolling(true)}>
              {t('twoStep.turnOn')}
            </Button>
          </div>
        </>
      )}

      {enrolling ? (
        <EnrolDialog
          onClose={() => setEnrolling(false)}
          finishLabel={returnTo ? t('enrol.codes.continue') : t('enrol.codes.done')}
          onFinished={() => {
            setEnrolling(false)
            if (returnTo) void navigate(returnTo, { replace: true })
          }}
        />
      ) : null}
      {regenerating ? <RegenerateDialog onClose={() => setRegenerating(false)} /> : null}
      {disabling ? <DisableDialog onClose={() => setDisabling(false)} /> : null}
    </div>
  )
}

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

function RegenerateDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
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
              onDone={onClose}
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

function DisableDialog({ onClose }: { onClose: () => void }) {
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

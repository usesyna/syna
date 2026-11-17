import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, Copy, TriangleAlert } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useMe } from '@/api/hooks'
import { CodeEntry } from '@/components/CodeEntry'
import { FormAlert } from '@/components/FormAlert'
import { PasswordInput } from '@/components/PasswordInput'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { QrCode } from './QrCode'
import { RecoveryCodes } from './RecoveryCodes'
import { groupSecret, twoStepKeys } from './twoStep'

type Step = 'password' | 'scan' | 'code' | 'codes'
const STEPS: Step[] = ['password', 'scan', 'code', 'codes']

interface EnrolDialogProps {
  /** Closes the dialog. Not offered once the recovery codes are shown. */
  onClose: () => void
  /** The person saved their recovery codes and leaves the last step. */
  onFinished: () => void
  /** Wording of the last button, for example when it also leads back to a workspace. */
  finishLabel: ReactNode
}

/**
 * Turning on two-step verification in four steps: password, scan, first code, recovery codes.
 * Mount it only while it is open, so every attempt starts from the first step.
 */
export function EnrolDialog({ onClose, onFinished, finishLabel }: EnrolDialogProps) {
  const { t } = useTranslation('account')
  const [step, setStep] = useState<Step>('password')
  const [setup, setSetup] = useState<{ secret: string; uri: string } | null>(null)
  const [codes, setCodes] = useState<string[]>([])
  const locked = step === 'codes'

  // The codes are shown once: reloading the page now would lose them.
  useEffect(() => {
    if (!locked) return
    const guard = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', guard)
    return () => window.removeEventListener('beforeunload', guard)
  }, [locked])

  const index = STEPS.indexOf(step)
  const title: Record<Step, string> = {
    password: t('enrol.password.title'),
    scan: t('enrol.scan.title'),
    code: t('enrol.code.title'),
    codes: t('enrol.codes.title'),
  }

  return (
    <Dialog open onOpenChange={(open) => !open && !locked && onClose()}>
      <DialogContent
        className="flex max-h-[calc(100dvh-2rem)] w-130 flex-col"
        onEscapeKeyDown={(event) => locked && event.preventDefault()}
        onPointerDownOutside={(event) => locked && event.preventDefault()}
        onInteractOutside={(event) => locked && event.preventDefault()}
      >
        <DialogHeader title={title[step]} closable={!locked} />
        <div className="px-5 pt-1">
          <p className="sr-only">{t('enrol.progress', { step: index + 1, total: STEPS.length })}</p>
          <div aria-hidden className="flex gap-1.5">
            {STEPS.map((item, position) => (
              <span
                key={item}
                className={
                  position <= index
                    ? 'h-1 flex-1 rounded-full bg-secondary transition-colors duration-(--duration-base)'
                    : 'h-1 flex-1 rounded-full bg-muted transition-colors duration-(--duration-base)'
                }
              />
            ))}
          </div>
        </div>
        <div
          key={step}
          className="min-h-0 overflow-y-auto transition-[opacity,translate] duration-(--duration-base) ease-out starting:translate-y-1 starting:opacity-0"
        >
          {step === 'password' ? (
            <PasswordStep
              onCancel={onClose}
              onStarted={(started) => {
                setSetup(started)
                setStep('scan')
              }}
            />
          ) : null}
          {step === 'scan' && setup ? (
            <ScanStep
              setup={setup}
              onBack={() => setStep('password')}
              onContinue={() => setStep('code')}
            />
          ) : null}
          {step === 'code' ? (
            <CodeStep
              onBack={() => setStep('scan')}
              onEnabled={(recoveryCodes) => {
                setCodes(recoveryCodes)
                setStep('codes')
              }}
            />
          ) : null}
          {step === 'codes' ? (
            <CodesStep codes={codes} finishLabel={finishLabel} onFinished={onFinished} />
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  )
}

function PasswordStep({
  onCancel,
  onStarted,
}: {
  onCancel: () => void
  onStarted: (setup: { secret: string; uri: string }) => void
}) {
  const { t } = useTranslation('account')
  const [password, setPassword] = useState('')
  const [showErrors, setShowErrors] = useState(false)
  const start = useMutation({
    mutationFn: () => unwrap(api.POST('/api/v1/auth/two-step/setup', { body: { password } })),
    onSuccess: (data) => onStarted({ secret: data.secret, uri: data.otpauth_uri }),
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (password) start.mutate()
  }

  return (
    <form onSubmit={submit} noValidate>
      <DialogBody className="space-y-4">
        <DialogDescription>{t('enrol.password.lead')}</DialogDescription>
        {start.isError ? <FormAlert>{errorMessage(start.error)}</FormAlert> : null}
        <FormField
          label={t('enrol.password.label')}
          help={t('enrol.password.help')}
          error={showErrors && !password ? t('enrol.password.required') : undefined}
        >
          <PasswordInput
            autoFocus
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </FormField>
      </DialogBody>
      <DialogFooter>
        <Button onClick={onCancel}>{t('enrol.cancel')}</Button>
        <Button type="submit" variant="primary" loading={start.isPending}>
          {t('enrol.continue')}
        </Button>
      </DialogFooter>
    </form>
  )
}

function ScanStep({
  setup,
  onBack,
  onContinue,
}: {
  setup: { secret: string; uri: string }
  onBack: () => void
  onContinue: () => void
}) {
  const { t } = useTranslation('account')
  const [copied, setCopied] = useState<'idle' | 'copied' | 'failed'>('idle')

  async function copy() {
    try {
      await navigator.clipboard.writeText(setup.secret)
      setCopied('copied')
    } catch {
      setCopied('failed')
    }
  }

  return (
    <>
      <DialogBody className="space-y-4">
        <DialogDescription>{t('enrol.scan.lead')}</DialogDescription>
        <div className="flex flex-wrap items-start gap-5">
          <QrCode value={setup.uri} label={t('enrol.scan.qrLabel')} className="shrink-0" />
          <div className="grid min-w-0 flex-1 basis-48 gap-2">
            <h3 className="text-sm font-semibold text-fg">{t('enrol.scan.manualTitle')}</h3>
            <p className="text-sm text-fg-muted">{t('enrol.scan.manual')}</p>
            <div className="grid justify-items-start gap-2">
              <code
                aria-label={t('enrol.scan.secretLabel')}
                className="grid grid-cols-4 gap-x-3 gap-y-0.5 rounded-sm bg-subtle px-2.5 py-1.5 font-mono text-sm select-all"
              >
                {groupSecret(setup.secret)
                  .split(' ')
                  .map((group, index) => (
                    <span key={index}>{group}</span>
                  ))}
              </code>
              <Button size="sm" onClick={() => void copy()}>
                {copied === 'copied' ? <Check aria-hidden /> : <Copy aria-hidden />}
                {copied === 'copied' ? t('enrol.scan.copied') : t('enrol.scan.copy')}
              </Button>
            </div>
            <p aria-live="polite" className="text-xs text-danger-text empty:hidden">
              {copied === 'failed' ? t('enrol.scan.copyFailed') : ''}
            </p>
            <p className="text-sm text-fg-muted">
              {t('enrol.scan.samePhone')}{' '}
              <a
                href={setup.uri}
                className="font-medium text-secondary-text underline underline-offset-2"
              >
                {t('enrol.scan.openApp')}
              </a>
            </p>
          </div>
        </div>
        <p className="text-sm text-fg-subtle">{t('enrol.scan.apps')}</p>
      </DialogBody>
      <DialogFooter>
        <Button onClick={onBack}>{t('enrol.back')}</Button>
        <Button variant="primary" onClick={onContinue}>
          {t('enrol.continue')}
        </Button>
      </DialogFooter>
    </>
  )
}

function CodeStep({
  onBack,
  onEnabled,
}: {
  onBack: () => void
  onEnabled: (codes: string[]) => void
}) {
  const { t } = useTranslation('account')
  const queryClient = useQueryClient()
  const enable = useMutation({
    mutationFn: (code: string) =>
      unwrap(api.POST('/api/v1/auth/two-step/enable', { body: { code } })),
    onSuccess: async (data) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: queryKeys.me }),
        queryClient.invalidateQueries({ queryKey: twoStepKeys.status }),
      ])
      onEnabled(data.recovery_codes)
    },
  })
  return (
    <DialogBody className="space-y-4">
      <DialogDescription>{t('enrol.code.lead')}</DialogDescription>
      <CodeEntry
        submitLabel={t('enrol.code.submit')}
        pending={enable.isPending}
        error={enable.error}
        help={t('enrol.code.help')}
        onSubmit={(code) => enable.mutate(code)}
        secondary={<Button onClick={onBack}>{t('enrol.back')}</Button>}
      />
    </DialogBody>
  )
}

function CodesStep({
  codes,
  finishLabel,
  onFinished,
}: {
  codes: string[]
  finishLabel: ReactNode
  onFinished: () => void
}) {
  const { t } = useTranslation('account')
  const email = useMe().data?.user.email ?? ''
  return (
    <DialogBody className="space-y-4">
      <DialogDescription className="flex items-start gap-2 rounded-md bg-warning-soft px-3 py-2.5 text-sm text-warning-text">
        <TriangleAlert aria-hidden className="mt-px" />
        {t('enrol.codes.lead')}
      </DialogDescription>
      <RecoveryCodes codes={codes} email={email} doneLabel={finishLabel} onDone={onFinished} />
    </DialogBody>
  )
}

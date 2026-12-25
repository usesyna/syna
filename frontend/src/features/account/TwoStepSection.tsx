import { KeyRound, ShieldCheck, ShieldOff } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { useMe } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { formatDate } from '@/lib/format'
import { EnrolDialog } from './EnrolDialog'
import { useTwoStepStatus } from './twoStep'
import { DisableDialog, RegenerateDialog } from './TwoStepDialogs'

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

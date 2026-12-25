import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import type { Schemas } from '@/api/client'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { EnrolDialog } from '@/features/account/EnrolDialog'
import { useTwoStepStatus } from '@/features/account/twoStep'
import { DisableDialog, RegenerateDialog } from '@/features/account/TwoStepDialogs'
import { useSearching } from '../../lines/context'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { LineFailed, touch } from '../pieces'

/** With this many backup codes left or fewer, the line asks for new ones. */
const LOW_CODES = 3

interface TwoStepProps {
  /** Opens the dialog as soon as the page shows. */
  setup: boolean
  /** Where to go once the backup codes are saved. */
  returnTo: string | null
}

export function TwoStepLine(props: TwoStepProps) {
  const status = useTwoStepStatus()
  if (status.data) return <Loaded status={status.data} {...props} />
  if (status.isError) return <LineFailed id="you.twoStep" query={status} />
  return <Line id="you.twoStep" />
}

function Loaded({ status, setup, returnTo }: TwoStepProps & { status: Schemas['TwoStepStatus'] }) {
  const { t } = useTranslation('settings')
  const { t: tAccount } = useTranslation('account')
  const navigate = useNavigate()
  const me = useMe().data!
  const searching = useSearching()
  const { enabled, recovery_codes_left: left } = status
  const [dialog, setDialog] = useState<'enrol' | 'renew' | 'disable' | null>(
    setup && !searching && !enabled && me.user.has_password ? 'enrol' : null,
  )
  const held = me.workspaces_requiring_two_step
  return (
    <>
      <Line
        id="you.twoStep"
        value={
          enabled ? t('youSecurity.twoStep.on', { count: left }) : t('youSecurity.twoStep.off')
        }
        why={
          !enabled && held.length ? (
            <span className="text-warning-text">
              {tAccount('twoStep.held', {
                names: held.map((item) => item.name).join(', '),
                count: held.length,
              })}
            </span>
          ) : undefined
        }
      >
        {enabled ? (
          <div className="grid gap-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <p className="font-semibold">{t('youSecurity.twoStep.codes', { count: left })}</p>
                <Help>{t('youSecurity.twoStep.codesHelp')}</Help>
              </div>
              <Button size="sm" className={touch} onClick={() => setDialog('renew')}>
                {t('youSecurity.twoStep.renew')}
              </Button>
            </div>
            {left <= LOW_CODES ? (
              <p className="max-w-(--measure) text-sm text-warning-text">
                {t('youSecurity.twoStep.low')}
              </p>
            ) : null}
            <Button
              variant="ghost"
              className={`-ml-3 justify-self-start text-danger-text ${touch}`}
              onClick={() => setDialog('disable')}
            >
              {t('youSecurity.twoStep.turnOff')}
            </Button>
          </div>
        ) : (
          <div className="grid justify-items-start gap-3">
            <Help>
              {me.user.has_password
                ? t('youSecurity.twoStep.about')
                : tAccount('twoStep.needsPassword')}
            </Help>
            {me.user.has_password ? (
              <Button variant="primary" className={touch} onClick={() => setDialog('enrol')}>
                {t('youSecurity.twoStep.turnOn')}
              </Button>
            ) : null}
          </div>
        )}
      </Line>
      {dialog === 'enrol' ? (
        <EnrolDialog
          onClose={() => setDialog(null)}
          finishLabel={tAccount(returnTo ? 'enrol.codes.continue' : 'enrol.codes.done')}
          onFinished={() => {
            setDialog(null)
            if (returnTo) void navigate(returnTo, { replace: true })
          }}
        />
      ) : null}
      {dialog === 'renew' ? <RegenerateDialog onClose={() => setDialog(null)} /> : null}
      {dialog === 'disable' ? <DisableDialog onClose={() => setDialog(null)} /> : null}
    </>
  )
}

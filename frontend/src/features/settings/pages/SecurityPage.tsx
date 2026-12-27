import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { safeNext } from '@/lib/paths'
import { inApp } from '@/lib/server'
import { Section } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'
import { BlockedLine } from './account/BlockedLine'
import { DeleteAccountLine } from './account/DeleteAccountLine'
import { LockLine } from './phone/LockLine'
import { WaitingLine } from './phone/WaitingLine'
import { PasskeysLine } from './security/PasskeysLine'
import { PasswordLine } from './security/PasswordLine'
import { Sessions } from './security/Sessions'
import { TwoStepLine } from './security/TwoStepLine'

/**
 * How the person signs in, and where they are. `?setup=1` opens the code from the phone and
 * `next` is where to go afterwards: a workspace that requires the code sends people here.
 */
export default function SecurityPage() {
  const { t } = useTranslation('settings')
  const [params] = useSearchParams()
  const setup = params.get('setup') === '1'
  return (
    <SettingsPage page="you.security" start={setup ? 'you.twoStep' : undefined}>
      <Section title={t('youSecurity.sections.signIn')}>
        <PasswordLine />
        <TwoStepLine setup={setup} returnTo={safeNext(params.get('next'))} />
        <PasskeysLine />
      </Section>
      <Section title={t('youSecurity.sections.where')}>
        <Sessions />
      </Section>
      {inApp ? (
        <Section title={t('youPhone.title')}>
          <LockLine />
          <WaitingLine />
        </Section>
      ) : null}
      <Section title={t('youSecurity.sections.account')}>
        <BlockedLine />
        <DeleteAccountLine start={params.get('delete') === '1'} />
      </Section>
    </SettingsPage>
  )
}

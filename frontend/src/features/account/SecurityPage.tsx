import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { usePageTitle } from '@/features/shell/WorkspaceContext'
import { safeNext } from '@/lib/paths'
import { AccountSection } from './Section'
import { PasskeysSection } from './PasskeysSection'
import { PasswordSection } from './PasswordSection'
import { SessionsSection } from './SessionsSection'
import { TwoStepSection } from './TwoStepSection'

/**
 * Password, passkeys, two-step verification and sessions. `?setup=1` opens the two-step enrolment, and
 * `next` is where to go afterwards: this is where a workspace that requires it sends people.
 */
export function SecurityPage() {
  const { t } = useTranslation('account')
  const [params] = useSearchParams()
  usePageTitle(t('title'), t('tabs.security'))
  return (
    <div>
      <AccountSection title={t('twoStep.title')} lead={t('twoStep.lead')}>
        <TwoStepSection
          startEnrolling={params.get('setup') === '1'}
          returnTo={safeNext(params.get('next'))}
        />
      </AccountSection>
      <AccountSection title={t('passkeys.title')} lead={t('passkeys.lead')}>
        <PasskeysSection />
      </AccountSection>
      <AccountSection title={t('password.title')} lead={t('password.lead')}>
        <PasswordSection />
      </AccountSection>
      <AccountSection title={t('sessions.title')} lead={t('sessions.lead')}>
        <SessionsSection />
      </AccountSection>
    </div>
  )
}

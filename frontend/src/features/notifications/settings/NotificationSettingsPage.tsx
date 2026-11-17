import { useTranslation } from 'react-i18next'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { AccountSection } from '@/features/account/Section'
import { useNotificationSettings } from '../api'
import { ConversationLevels } from './ConversationLevels'
import { EmailSection } from './EmailSection'
import { PushSection } from './PushSection'
import { QuietSection } from './QuietSection'
import { TextSection } from './TextSection'

/** What reaches the person and when: email, push on this device, quiet hours, and each conversation. */
export function NotificationSettingsPage() {
  const { t } = useTranslation('notifications')
  const settings = useNotificationSettings()

  if (settings.isPending) return <ListLoading rows={5} />
  if (settings.isError) {
    return <LoadError error={settings.error} onRetry={() => void settings.refetch()} />
  }
  const data = settings.data
  return (
    <div>
      <AccountSection title={t('settings.inApp.title')} lead={t('settings.inApp.lead')}>
        <p className="max-w-[60ch] text-sm text-fg-muted">{t('settings.inApp.body')}</p>
      </AccountSection>
      <AccountSection title={t('settings.email.title')} lead={t('settings.email.lead')}>
        <EmailSection settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.push.title')} lead={t('settings.push.lead')}>
        <PushSection settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.quiet.title')} lead={t('settings.quiet.lead')}>
        {/* Keyed by the saved hours, so a change from another device shows here. */}
        <QuietSection key={`${data.quiet_from}|${data.quiet_until}`} settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.text.title')} lead={t('settings.text.lead')}>
        <TextSection settings={data} />
      </AccountSection>
      <AccountSection title={t('settings.levels.title')} lead={t('settings.levels.lead')}>
        <ConversationLevels />
      </AccountSection>
    </div>
  )
}

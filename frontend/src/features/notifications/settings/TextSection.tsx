import { useTranslation } from 'react-i18next'
import { ChoiceList } from '@/components/ChoiceList'
import type { Settings } from '../api'
import { useSave } from './useChange'

type Choice = 'default' | 'summary' | 'full'

/** Whether e-mails and push notifications carry the text of messages, or only who and where. */
export function TextSection({ settings }: { settings: Settings }) {
  const { t } = useTranslation('notifications')
  const { save } = useSave()
  const value: Choice = settings.message_text ?? 'default'
  return (
    <div className="grid max-w-[34rem] gap-3">
      <ChoiceList<Choice>
        legend={t('settings.text.legend')}
        value={value}
        onValueChange={(next) => save({ message_text: next === 'default' ? null : next })}
        choices={[
          {
            value: 'default',
            label: t('settings.text.default'),
            description: t('settings.text.defaultHelp'),
          },
          {
            value: 'summary',
            label: t('settings.text.summary'),
            description: t('settings.text.summaryHelp'),
          },
          {
            value: 'full',
            label: t('settings.text.full'),
            description: t('settings.text.fullHelp'),
          },
        ]}
      />
      <p className="text-xs text-fg-subtle">{t('settings.text.ceiling')}</p>
    </div>
  )
}

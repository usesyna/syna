import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'

export function ConversationsLoadError({ retry, busy }: { retry: () => void; busy: boolean }) {
  const { t } = useTranslation(['sidebar', 'common'])
  return (
    <div className="flex flex-wrap items-center gap-x-2 text-xs text-fg-muted">
      <span role="alert">{t('conversationsError')}</span>
      <Button size="xs" variant="ghost" disabled={busy} onClick={retry}>
        {t('common:load.retry')}
      </Button>
    </div>
  )
}

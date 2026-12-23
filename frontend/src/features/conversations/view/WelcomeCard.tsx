import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { useToast } from '@/lib/toast'
import { useSetPreferences } from '../api'
import type { Conversation } from '../api'

/** What the managers wrote for who joins the channel, until the person closes it. */
export function WelcomeCard({ conversation }: { conversation: Conversation }) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const preferences = useSetPreferences(conversation.id)
  return (
    <section
      aria-label={t('welcome.title', { name: conversation.name })}
      className="mb-2 grid gap-2 rounded-xl glass px-4 py-3 text-sm"
    >
      <h2 className="font-semibold">{t('welcome.title', { name: conversation.name })}</h2>
      <p className="max-h-60 overflow-y-auto whitespace-pre-line break-words text-fg-muted">
        {conversation.welcome}
      </p>
      <div>
        <Button
          size="sm"
          loading={preferences.isPending}
          onClick={() =>
            preferences.mutate(
              { welcome_seen: true },
              {
                onError: (error) =>
                  notify({
                    tone: 'error',
                    title: t('header.preferencesFailed'),
                    description: errorMessage(error),
                  }),
              },
            )
          }
        >
          {t('welcome.close')}
        </Button>
      </div>
    </section>
  )
}

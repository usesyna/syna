import { useId } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Switch } from '@/components/ui/Checkbox'
import { useInstanceSettings, useUpdateInstanceSettings } from './api'

/**
 * Whether Ask Syna may answer in agent mode on this instance: it reads with Syna's tools and
 * every change it proposes waits for the person's confirmation. Off, it answers from passages.
 */
export function AgentModeSection() {
  const { t } = useTranslation('admin')
  const settings = useInstanceSettings()
  const update = useUpdateInstanceSettings()
  const titleId = useId()
  const helpId = useId()
  if (!settings.data) return null
  return (
    <section
      aria-labelledby={titleId}
      className="mb-6 flex items-start justify-between gap-4 rounded-md bg-subtle px-4 py-3 shadow-[inset_0_0_0_1px_var(--color-border)]"
    >
      <div className="min-w-0">
        <h2 id={titleId} className="text-sm font-semibold text-fg">
          {t('agentMode.title')}
        </h2>
        <p id={helpId} className="mt-0.5 text-xs text-fg-muted">
          {t('agentMode.help')}
        </p>
        {update.isError ? (
          <p role="alert" className="mt-1 text-xs text-danger-text">
            {errorMessage(update.error)}
          </p>
        ) : null}
      </div>
      <Switch
        aria-labelledby={titleId}
        aria-describedby={helpId}
        checked={settings.data.ask_agent_mode}
        disabled={update.isPending}
        onCheckedChange={(checked) => update.mutate({ ask_agent_mode: checked })}
        className="mt-0.5"
      />
    </section>
  )
}

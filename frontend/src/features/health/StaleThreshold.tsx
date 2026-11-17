import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { useWorkspaceSettings } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { useSetStaleDays } from './api'
import { MAX_DAYS, validDays } from './days'

/** After how many days without an edit or a review a page is listed for review. */
export function StaleThreshold() {
  const workspace = useCurrentWorkspace()
  const settings = useWorkspaceSettings(workspace.id)
  if (!settings.data) return <Skeleton className="h-(--control-md) w-40" />
  // A new key starts the form from the saved number each time it changes elsewhere.
  return (
    <DaysForm
      key={settings.data.stale_page_days}
      saved={settings.data.stale_page_days}
      workspaceId={workspace.id}
    />
  )
}

function DaysForm({ saved, workspaceId }: { saved: number; workspaceId: string }) {
  const { t } = useTranslation('health')
  const notify = useToast()
  const [value, setValue] = useState(String(saved))
  const [showErrors, setShowErrors] = useState(false)
  const change = useSetStaleDays(workspaceId)
  const days = validDays(value)

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (days === null) return
    change.mutate(days, { onSuccess: () => notify({ title: t('threshold.saved') }) })
  }

  return (
    <form onSubmit={submit} noValidate className="grid max-w-110 gap-4">
      {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
      <FormField
        label={t('threshold.label')}
        help={t('threshold.help')}
        error={showErrors && days === null ? t('threshold.invalid', { max: MAX_DAYS }) : undefined}
      >
        <Input
          inputMode="numeric"
          className="w-32"
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </FormField>
      <div>
        <Button
          type="submit"
          variant="primary"
          loading={change.isPending}
          disabled={days === saved}
        >
          {t('threshold.save')}
        </Button>
      </div>
    </form>
  )
}

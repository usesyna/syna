import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { browserZone } from '@/features/conversations/scheduled/time'
import { timeZones } from '@/features/notifications/preferences'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { settingsKeys } from './api'

const spoken = (zone: string) => zone.replace(/_/g, ' ')

/** What "9:00" means in the workspace: for its schedules and for the times agents write. */
export function TimeZoneSetting() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const here = browserZone()
  const change = useMutation({
    mutationFn: (time_zone: string) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspace.id } },
          body: { time_zone },
        }),
      ),
    onSuccess: async (updated) => {
      queryClient.setQueryData(settingsKeys.settings(workspace.id), updated)
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
      notify({ title: t('general.timeZoneSaved', { zone: spoken(updated.time_zone) }) })
    },
  })
  const current = change.isPending ? change.variables : workspace.time_zone

  return (
    <div className="mt-8 grid max-w-110 justify-items-start gap-3">
      {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
      <FormField className="w-full" label={t('general.timeZone')} help={t('general.timeZoneHelp')}>
        <Select
          value={current}
          disabled={change.isPending}
          onChange={(event) => change.mutate(event.target.value)}
        >
          {timeZones(current).map((zone) => (
            <option key={zone} value={zone}>
              {spoken(zone)}
            </option>
          ))}
        </Select>
      </FormField>
      {current !== here ? (
        <Button size="sm" disabled={change.isPending} onClick={() => change.mutate(here)}>
          {t('general.timeZoneHere', { zone: spoken(here) })}
        </Button>
      ) : null}
    </div>
  )
}

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { Skeleton } from '@/components/ui/Skeleton'
import { settingsKeys, useWorkspaceSettings } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'

type GuestsMode = 'off' | 'admins' | 'managers'
const MODES: GuestsMode[] = ['off', 'admins', 'managers']

/** Who may invite guests into the channels of the workspace: for owners and admins. */
export function GuestsSetting() {
  const { t } = useTranslation('guests')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const settings = useWorkspaceSettings(workspace.id)
  const change = useMutation({
    mutationFn: (guests: GuestsMode) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspace.id } },
          body: { guests },
        }),
      ),
    onSuccess: async (updated) => {
      queryClient.setQueryData(settingsKeys.settings(workspace.id), updated)
      notify({ title: t(`setting.saved.${updated.guests}`) })
      // The workspace carries the setting to the conversation screens.
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
    },
  })
  return (
    <section aria-labelledby="guests-setting-title" className="mt-10 grid max-w-140 gap-3">
      <div>
        <h2
          id="guests-setting-title"
          className="font-display text-xl font-semibold tracking-heading"
        >
          {t('setting.title')}
        </h2>
        <p className="text-sm text-fg-subtle">{t('setting.lead')}</p>
      </div>
      {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
      {settings.isPending ? (
        <Skeleton className="w-1/2" />
      ) : settings.isError ? (
        <FormAlert>{errorMessage(settings.error)}</FormAlert>
      ) : (
        <ChoiceList<GuestsMode>
          legend={t('setting.who')}
          value={settings.data.guests}
          onValueChange={(mode) => change.mutate(mode)}
          choices={MODES.map((mode) => ({
            value: mode,
            label: t(`setting.modes.${mode}`),
            description: t(`setting.modes.${mode}Help`),
          }))}
        />
      )}
    </section>
  )
}

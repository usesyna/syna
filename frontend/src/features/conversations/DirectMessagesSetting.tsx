import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Switch } from '@/components/ui/Checkbox'
import { Skeleton } from '@/components/ui/Skeleton'
import { settingsKeys, useWorkspaceSettings } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'

/** The workspace switch for direct messages in memory, explained in one honest sentence. */
export function DirectMessagesSetting() {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const settings = useWorkspaceSettings(workspace.id)
  const change = useMutation({
    mutationFn: (value: boolean) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspace.id } },
          body: { index_direct_messages: value },
        }),
      ),
    onSuccess: (updated) => {
      queryClient.setQueryData(settingsKeys.settings(workspace.id), updated)
      notify({
        title: updated.index_direct_messages ? t('settings.on') : t('settings.off'),
      })
    },
  })
  const value = settings.data?.index_direct_messages ?? true
  return (
    <section className="mt-10 grid max-w-140 gap-2 border-t border-border pt-6">
      <h2 className="font-display text-xl font-semibold tracking-heading">{t('settings.title')}</h2>
      {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
      {settings.isPending ? (
        <Skeleton className="w-1/2" />
      ) : (
        <Switch
          checked={value}
          disabled={change.isPending}
          onCheckedChange={(next) => change.mutate(next)}
          label={t('settings.label')}
        />
      )}
      <p className="text-sm text-fg-muted">
        {value ? t('settings.onHelp') : t('settings.offHelp')}
      </p>
    </section>
  )
}

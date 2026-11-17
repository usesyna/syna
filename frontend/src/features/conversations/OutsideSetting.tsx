import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { ChoiceList } from '@/components/ChoiceList'
import { FormAlert } from '@/components/FormAlert'
import { Switch } from '@/components/ui/Checkbox'
import { Skeleton } from '@/components/ui/Skeleton'
import { settingsKeys, useWorkspaceSettings } from '@/features/settings/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'

type Change = Schemas['WorkspaceSettingsInput']
type Text = 'summary' | 'full'
const TEXTS: Text[] = ['summary', 'full']

/**
 * What of the conversations reaches beyond the app: how much e-mails and push notifications
 * show, and whether links get a preview fetched by the server. For owners and admins.
 */
export function OutsideSetting() {
  const { t } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const settings = useWorkspaceSettings(workspace.id)
  const change = useMutation({
    mutationFn: (body: Change) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
          params: { path: { workspace_id: workspace.id } },
          body,
        }),
      ),
    onSuccess: (updated) => {
      queryClient.setQueryData(settingsKeys.settings(workspace.id), updated)
      notify({ title: t('outside.saved') })
    },
  })
  const data = settings.data
  return (
    <section
      aria-labelledby="outside-title"
      className="mt-10 grid max-w-140 gap-5 border-t border-border pt-6"
    >
      <div>
        <h2 id="outside-title" className="font-display text-xl font-semibold tracking-heading">
          {t('outside.title')}
        </h2>
        <p className="text-sm text-fg-subtle">{t('outside.lead')}</p>
      </div>
      {change.isError ? <FormAlert>{errorMessage(change.error)}</FormAlert> : null}
      {settings.isPending ? (
        <Skeleton className="w-1/2" />
      ) : settings.isError || !data ? (
        <FormAlert>{errorMessage(settings.error)}</FormAlert>
      ) : (
        <>
          <ChoiceList<Text>
            legend={t('outside.limit')}
            value={data.notification_text_limit}
            // Lowering the ceiling brings the default down with it.
            onValueChange={(limit) =>
              change.mutate(
                limit === 'summary'
                  ? { notification_text_limit: limit, notification_text: limit }
                  : { notification_text_limit: limit },
              )
            }
            choices={TEXTS.map((value) => ({
              value,
              label: t(`outside.texts.${value}`),
              description: t(`outside.limitHelp.${value}`),
            }))}
          />
          {data.notification_text_limit === 'full' ? (
            <ChoiceList<Text>
              legend={t('outside.default')}
              value={data.notification_text}
              onValueChange={(text) => change.mutate({ notification_text: text })}
              choices={TEXTS.map((value) => ({
                value,
                label: t(`outside.texts.${value}`),
                description: t(`outside.defaultHelp.${value}`),
              }))}
            />
          ) : null}
          <div className="grid gap-1">
            <Switch
              checked={data.link_previews}
              disabled={change.isPending}
              onCheckedChange={(next) => change.mutate({ link_previews: next })}
              label={t('outside.previews')}
            />
            <p className="text-sm text-fg-muted">{t('outside.previewsHelp')}</p>
          </div>
          {data.link_previews ? (
            <div className="grid gap-1">
              <Switch
                checked={data.integration_link_previews}
                disabled={change.isPending}
                onCheckedChange={(next) => change.mutate({ integration_link_previews: next })}
                label={t('outside.integrationPreviews')}
              />
              <p className="text-sm text-fg-muted">{t('outside.integrationPreviewsHelp')}</p>
            </div>
          ) : null}
        </>
      )}
    </section>
  )
}

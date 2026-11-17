import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ShieldCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Callout } from '@/components/ui/Callout'
import { Switch } from '@/components/ui/Checkbox'
import { isCancelled, TwoStepConfirmProvider, useConfirmed } from '@/features/account/confirmation'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { settingsKeys, useWorkspaceSettings } from './api'

/**
 * Asks every member of the workspace for two-step verification. The API does not say who has
 * turned it on yet, so the page explains the effect instead of listing people.
 */
/** Turning it off may ask for a fresh code first: the shared dialog serves the switch. */
export function TwoStepRequirement() {
  return (
    <TwoStepConfirmProvider>
      <Requirement />
    </TwoStepConfirmProvider>
  )
}

function Requirement() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const user = useMe().data?.user
  const confirmed = useConfirmed()
  const settings = useWorkspaceSettings(workspace.id)
  const [confirming, setConfirming] = useState(false)

  const update = useMutation({
    mutationFn: (required: boolean) =>
      confirmed(() =>
        unwrap(
          api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
            params: { path: { workspace_id: workspace.id } },
            body: { require_two_step: required },
          }),
        ),
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData(settingsKeys.settings(workspace.id), saved)
      setConfirming(false)
      notify({
        title: saved.require_two_step ? t('twoStep.nowRequired') : t('twoStep.nowOptional'),
      })
    },
  })

  if (settings.isPending) return <ListLoading rows={2} />
  if (settings.isError) {
    return <LoadError error={settings.error} onRetry={settings.refetch} className="p-0 sm:p-0" />
  }

  const required = settings.data.require_two_step
  // The API refuses to require it from someone who would lose access themselves.
  const satisfied = user ? user.two_step_enabled || !user.has_password : false
  const blocked = !required && !satisfied

  return (
    <div className="grid max-w-(--measure) gap-4">
      <div className="flex items-start gap-3">
        <ShieldCheck aria-hidden className="mt-0.5 size-5 shrink-0 text-fg-subtle" />
        <div className="grid gap-1.5">
          <Switch
            label={<span className="font-semibold">{t('twoStep.label')}</span>}
            checked={required}
            disabled={blocked || update.isPending}
            onCheckedChange={(checked) => (checked ? setConfirming(true) : update.mutate(false))}
          />
          <p className="text-fg-muted">{t('twoStep.effect')}</p>
          <p className="text-sm text-fg-subtle">{t('twoStep.advice')}</p>
        </div>
      </div>
      {blocked ? (
        <Callout tone="warning" label={t('twoStep.firstLabel')}>
          {t('twoStep.first')}{' '}
          <Link to={paths.security} className="font-medium underline underline-offset-2">
            {t('twoStep.firstLink')}
          </Link>
        </Callout>
      ) : null}
      {update.isError && !confirming && !isCancelled(update.error) ? (
        <FormAlert>{errorMessage(update.error)}</FormAlert>
      ) : null}
      <ConfirmDialog
        open={confirming}
        onOpenChange={(open) => {
          if (!open) {
            update.reset()
            setConfirming(false)
          }
        }}
        title={t('twoStep.confirmTitle')}
        confirmLabel={t('twoStep.confirm')}
        pending={update.isPending}
        error={update.isError ? update.error : undefined}
        onConfirm={() => update.mutate(true)}
      >
        <p>{t('twoStep.confirmBody')}</p>
        <p>{t('twoStep.confirmKeep')}</p>
      </ConfirmDialog>
    </div>
  )
}

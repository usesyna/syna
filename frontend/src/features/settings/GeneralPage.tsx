import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { DirectMessagesSetting } from '@/features/conversations/DirectMessagesSetting'
import { OutsideSetting } from '@/features/conversations/OutsideSetting'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { IconField } from './IconField'
import { SettingsPage } from './SettingsPage'
import { TimeZoneSetting } from './TimeZoneSetting'
import { TwoStepRequirement } from './TwoStepRequirement'
import { WorkspaceTrashLink } from './trash/DeleteTenancy'

export function GeneralPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const isPersonal = workspace.kind === 'personal'
  return (
    <SettingsPage
      title={t('general.title')}
      lead={isPersonal ? t('general.leadPersonal') : t('general.lead')}
    >
      {/* A new key per workspace starts the form from its current name. */}
      <NameForm key={workspace.id} />
      <TimeZoneSetting />
      {isPersonal ? null : (
        <section aria-labelledby="security-title" className="mt-12 border-t border-border pt-8">
          <h2 id="security-title" className="font-display text-xl font-semibold tracking-heading">
            {t('general.securityTitle')}
          </h2>
          <p className="mt-1 mb-5 text-fg-muted">{t('general.securityLead')}</p>
          <TwoStepRequirement />
        </section>
      )}
      {isPersonal ? null : <DirectMessagesSetting />}
      {isPersonal ? null : <OutsideSetting />}
      <WorkspaceTrashLink />
    </SettingsPage>
  )
}

function NameForm() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [name, setName] = useState(workspace.name)
  const [icon, setIcon] = useState<string | null>(workspace.icon ?? null)
  const [showErrors, setShowErrors] = useState(false)
  const trimmed = name.trim()

  const rename = useMutation({
    mutationFn: (value: { name: string; icon: string | null }) =>
      unwrap(
        api.PATCH('/api/v1/workspaces/{workspace_id}', {
          params: { path: { workspace_id: workspace.id } },
          body: {
            name: value.name !== workspace.name ? value.name : undefined,
            icon: value.icon !== (workspace.icon ?? null) ? value.icon : undefined,
          },
        }),
      ),
    onSuccess: async (updated) => {
      await queryClient.invalidateQueries({ queryKey: queryKeys.me })
      notify({ title: t('general.saved', { name: updated.name }) })
    },
  })

  function submit(event: FormEvent) {
    event.preventDefault()
    setShowErrors(true)
    if (!trimmed) return
    rename.mutate({ name: trimmed, icon })
  }

  return (
    <form onSubmit={submit} noValidate className="grid max-w-110 gap-5">
      {rename.isError ? <FormAlert>{errorMessage(rename.error)}</FormAlert> : null}
      <FormField
        label={t('general.name')}
        help={workspace.kind === 'personal' ? t('general.nameHelpPersonal') : t('general.nameHelp')}
        error={showErrors && !trimmed ? t('general.nameRequired') : undefined}
      >
        <Input
          value={name}
          maxLength={200}
          autoComplete="off"
          onChange={(event) => setName(event.target.value)}
        />
      </FormField>
      <IconField value={icon} onChange={setIcon} help={t('general.iconHelp')} />
      <div>
        <Button
          type="submit"
          variant="primary"
          loading={rename.isPending}
          disabled={trimmed === workspace.name && icon === (workspace.icon ?? null)}
        >
          {t('general.save')}
        </Button>
      </div>
    </form>
  )
}

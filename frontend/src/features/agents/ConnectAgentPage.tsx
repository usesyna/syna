import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useMe, useWorkspaces } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { TwoStepConfirmProvider } from '@/features/account/confirmation'
import { useTokens } from '@/features/account/tokens'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { AgentCapabilities } from './AgentCapabilities'
import { AgentLimits } from './AgentLimits'
import { agentKeys, useClientConfig } from './api'
import { ClientStep } from './ClientStep'
import type { ClientId } from './snippets'
import { Step } from './Step'
import { TokenStep } from './TokenStep'
import type { TokenChoice } from './TokenStep'
import { TryStep } from './TryStep'

/**
 * `settings/agents`: three calm steps from nothing to an assistant that works in the company's
 * knowledge, then what it can and can never do, as a section of the workspace settings.
 */
export function ConnectAgentPage() {
  const { t } = useTranslation('agents')
  const config = useClientConfig()

  return (
    <SettingsPage title={t('title')} lead={t('lead')}>
      {config.isPending ? (
        <div aria-busy className="grid gap-4 py-2">
          <Skeleton className="w-1/2" />
          <Skeleton className="w-2/3" />
          <Skeleton className="w-1/3" />
        </div>
      ) : config.isError ? (
        <LoadError error={config.error} onRetry={config.refetch} className="p-0 sm:p-0" />
      ) : !config.data.enabled ? (
        <ServerOff />
      ) : (
        // Creating a token may ask for a fresh code from the authenticator app.
        <TwoStepConfirmProvider>
          <Steps url={config.data.url} />
        </TwoStepConfirmProvider>
      )}
    </SettingsPage>
  )
}

function Steps({ url }: { url: string }) {
  const { t } = useTranslation('agents')
  const [params] = useSearchParams()
  const current = useCurrentWorkspace()
  const workspaces = useWorkspaces()
  const tokens = useTokens()
  const start = workspaces.find((item) => item.slug === params.get('workspace')) ?? current
  const [choice, setChoice] = useState<TokenChoice>({
    mode: 'new',
    created: null,
    existingId: null,
  })
  const [client, setClient] = useState<ClientId>('claude-code')

  const picked = tokens.data?.find((token) => token.id === choice.existingId)
  const tokenId = choice.created?.id ?? picked?.id ?? null
  const ready = tokenId !== null

  return (
    <div className="grid gap-10">
      <div>
        <Step number={1} title={t('token.title')} lead={t('token.lead')} done={ready}>
          {tokens.isPending ? (
            <Skeleton className="w-2/3" />
          ) : (
            <TokenStep
              choice={choice}
              onChange={setChoice}
              tokens={tokens.data ?? []}
              workspaceId={start.id}
            />
          )}
        </Step>
        <Step number={2} title={t('client.title')} lead={t('client.lead')} locked={!ready}>
          <ClientStep
            client={client}
            onClientChange={setClient}
            url={url}
            secret={choice.created?.token}
          />
        </Step>
        <Step number={3} title={t('try.title')} locked={!ready}>
          <TryStep
            client={client}
            url={url}
            tokenId={tokenId}
            startCalls={picked?.mcp_calls ?? 0}
            secret={choice.created?.token}
          />
        </Step>
      </div>
      <AgentCapabilities />
      <AgentLimits />
    </div>
  )
}

/** The instance setting that switches the agent server off; an instance admin can flip it here. */
function ServerOff() {
  const { t } = useTranslation('agents')
  const queryClient = useQueryClient()
  const isAdmin = useMe().data?.user.is_instance_admin ?? false
  const switchOn = useMutation({
    mutationFn: () =>
      unwrap(api.PATCH('/api/v1/instance/settings', { body: { mcp_enabled: true } })),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: agentKeys.config }),
        queryClient.invalidateQueries({ queryKey: queryKeys.instance }),
      ]),
  })
  return (
    <div className="grid max-w-(--measure) justify-items-start gap-2">
      <h2 className="font-display text-xl font-semibold tracking-heading">{t('off.title')}</h2>
      <p className="text-fg-muted">{t('off.body')}</p>
      {switchOn.isError ? (
        <FormAlert>
          {t('off.failed')}. {errorMessage(switchOn.error)}
        </FormAlert>
      ) : null}
      {isAdmin ? (
        <Button
          variant="primary"
          className="mt-2"
          loading={switchOn.isPending}
          onClick={() => switchOn.mutate()}
        >
          {t('off.switchOn')}
        </Button>
      ) : (
        <p className="text-sm text-fg-subtle">{t('off.ask')}</p>
      )}
    </div>
  )
}

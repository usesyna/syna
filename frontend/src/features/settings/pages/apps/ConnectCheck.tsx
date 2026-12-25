import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { tokenKeys, useTokens } from '@/features/account/tokens'
import { agentActivityKey, claudeBindingsKey, useClaudeBindings } from '@/features/agents/api'
import { fetchTools, McpError } from '@/features/agents/mcpClient'
import type { ClientId } from '@/features/agents/snippets'
import { touch } from '../pieces'

const EVERY = 4000

/** What tells that the assistant arrived. */
export type Arrival =
  /** An app that connects by itself: it shows up in the list of the person's apps. */
  | { kind: 'app' }
  /** Claude Code: the installation finished in the terminal shows up. */
  | { kind: 'claude-code' }
  /** A key: its first call after the count it had. */
  | { kind: 'key'; tokenId: string; calls: number; secret?: string }

/** Whether something new arrived since the steps were opened. */
function useArrived(arrival: Arrival, waiting: boolean): boolean {
  const every = waiting ? EVERY : undefined
  const tokens = useTokens({ refetchInterval: every })
  const code = arrival.kind === 'claude-code'
  const bindings = useClaudeBindings(code, every)
  const query = code ? bindings : tokens
  const ids = code
    ? bindings.data?.map((binding) => binding.token_id)
    : tokens.data?.filter((token) => token.oauth).map((token) => token.id)
  // Only a list read after the steps opened: an older one could lack an app of before.
  const [known, setKnown] = useState<string[] | null>(null)
  if (!known && ids && query.isFetchedAfterMount) setKnown(ids)
  if (!waiting) return false
  if (arrival.kind === 'key')
    return (
      (tokens.data?.find((token) => token.id === arrival.tokenId)?.mcp_calls ?? 0) > arrival.calls
    )
  return Boolean(known && ids?.some((id) => !known.includes(id)))
}

/** The last step: the person says it is done, and the page waits for the assistant to arrive. */
export function ConnectCheck({
  app,
  url,
  client,
  arrival,
  mcp = true,
  onDone,
}: {
  /** The assistant, as its name reads in a sentence. */
  app: string
  url: string
  /** Whose words say how to make the first call, when it does not come by itself. */
  client?: ClientId
  arrival: Arrival
  /** False when only the hooks of Claude Code can work, without the tools. */
  mcp?: boolean
  onDone: () => void
}) {
  const { t } = useTranslation('settings')
  const { t: agents } = useTranslation('agents')
  const queryClient = useQueryClient()
  const [waiting, setWaiting] = useState(false)
  const arrived = useArrived(arrival, waiting)
  const secret = arrival.kind === 'key' ? arrival.secret : undefined
  const probe = useMutation({ mutationFn: () => fetchTools(url, secret!) })
  const failure =
    probe.error instanceof McpError ? probe.error.failure : probe.isError ? 'invalid' : null
  // Without its key an assistant cannot arrive: there is nothing to wait for.
  const refused = failure === 'unauthorized' || failure === 'disabled' || failure === 'rate_limited'

  useEffect(() => {
    if (!arrived) return
    for (const queryKey of [tokenKeys.all, claudeBindingsKey, agentActivityKey])
      void queryClient.invalidateQueries({ queryKey })
  }, [arrived, queryClient])

  if (arrived)
    return (
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p role="status" className="flex min-w-0 flex-1 basis-60 gap-2 text-fg">
          <Check aria-hidden className="mt-0.5 size-4 shrink-0 text-success-text" />
          {t(mcp ? 'youApps.connect.connected' : 'youApps.connect.connectedOnly', {
            app: app.charAt(0).toUpperCase() + app.slice(1),
          })}
        </p>
        <Button variant="primary" className={touch} onClick={onDone}>
          {t('page.done')}
        </Button>
      </div>
    )
  return (
    <div className="grid justify-items-start gap-2">
      {failure ? (
        <p role="alert" className="text-sm text-danger-text">
          {agents(`try.${failure}`)}
        </p>
      ) : null}
      {waiting && !refused ? (
        <>
          <p role="status" className="flex items-center gap-2 text-fg">
            <Spinner />
            {t('youApps.connect.waiting')}
          </p>
          {probe.data ? (
            <p className="text-sm">{agents('try.ok', { count: probe.data.length })}</p>
          ) : null}
          {client ? <p className="text-sm">{agents(`try.verify.${client}`)}</p> : null}
        </>
      ) : (
        <Button
          variant="primary"
          className={touch}
          loading={probe.isPending}
          onClick={() => {
            setWaiting(true)
            if (secret) probe.mutate()
          }}
        >
          {t('youApps.connect.check')}
        </Button>
      )}
    </div>
  )
}

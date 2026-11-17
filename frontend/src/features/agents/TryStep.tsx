import { useMutation } from '@tanstack/react-query'
import { Check } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Spinner } from '@/components/ui/Spinner'
import { useTokens } from '@/features/account/tokens'
import { fetchTools } from './mcpClient'
import { McpError } from './mcpClient'
import type { ClientId } from './snippets'

interface TryStepProps {
  client: ClientId
  url: string
  /** The token the agent will use, and its secret while the person holds it. */
  tokenId: string | null
  /** How many calls the token had made when it was picked: 0 for one just created. */
  startCalls: number
  secret?: string
}

/**
 * Checks the connection from the browser while the secret is in hand, otherwise says how to check
 * from the client.
 */
export function TryStep({ client, url, tokenId, startCalls, secret }: TryStepProps) {
  const { t } = useTranslation('agents')
  const check = useMutation({
    mutationFn: () => fetchTools(url, secret!),
  })
  const tools = check.data
  const failure =
    check.error instanceof McpError ? check.error.failure : check.isError ? 'invalid' : null

  return (
    <div className="grid gap-3">
      {secret ? (
        <>
          <p className="max-w-(--measure) text-sm text-fg-muted">{t('try.leadLive')}</p>
          <div className="flex flex-wrap items-center gap-3">
            <Button onClick={() => check.mutate()} loading={check.isPending}>
              {check.isPending ? t('try.running') : t('try.run')}
            </Button>
            <p
              role="status"
              className="flex items-center gap-1.5 text-sm text-success-text empty:hidden"
            >
              {tools ? (
                <>
                  <Check aria-hidden className={iconSm} />
                  {t('try.ok', { count: tools.length })}
                </>
              ) : null}
            </p>
          </div>
          {failure ? (
            <p role="alert" className="max-w-(--measure) text-sm text-danger-text">
              {t(`try.${failure}`)}
            </p>
          ) : null}
        </>
      ) : (
        <p className="max-w-(--measure) text-sm text-fg-muted">
          {t('try.leadClient')} {t(`try.verify.${client}`)}
        </p>
      )}
      {tokenId ? <FirstCall key={tokenId} tokenId={tokenId} startCalls={startCalls} /> : null}
    </div>
  )
}

/** Watches the token for its first call from an agent, which is the surest sign it works. */
function FirstCall({ tokenId, startCalls }: { tokenId: string; startCalls: number }) {
  const { t } = useTranslation('agents')
  const tokens = useTokens({ refetchInterval: 4000 })
  // The count when the person got here: only calls made after that are the agent's first.
  const [start] = useState(startCalls)
  const calls = tokens.data?.find((token) => token.id === tokenId)?.mcp_calls ?? start
  const reached = calls > start

  return (
    <p role="status" className="flex items-center gap-2 text-sm text-fg-muted">
      {reached ? (
        <>
          <Check aria-hidden className={`${iconSm} text-success-text`} />
          <span className="font-medium text-success-text">{t('try.reached')}</span>
        </>
      ) : (
        <>
          <Spinner />
          {t('try.waiting')}
        </>
      )}
    </p>
  )
}

import { useMutation } from '@tanstack/react-query'
import { Check } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { Spinner } from '@/components/ui/Spinner'
import { useTokens } from '@/features/account/tokens'
import { KNOWN_TOOLS, WRITE_TOOLS, fetchTools, firstSentence, isKnownTool } from './mcpClient'
import type { McpTool } from './mcpClient'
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
 * from the client, then lists what the agent can use: the server's own list when it was reached.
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
    <div className="grid gap-6">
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

      <ToolList tools={tools} />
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

function ToolList({ tools }: { tools: McpTool[] | undefined }) {
  const { t } = useTranslation('agents')
  const rows = tools
    ? tools.map((tool) => ({
        name: tool.name,
        writes: tool.writes,
        sentence: isKnownTool(tool.name)
          ? t(`tools.${tool.name}`)
          : firstSentence(tool.description),
      }))
    : KNOWN_TOOLS.map((name) => ({
        name,
        writes: WRITE_TOOLS.includes(name),
        sentence: t(`tools.${name}`),
      }))
  return (
    <div>
      <h3 className="font-semibold">{t('tools.title')}</h3>
      <p className="mt-0.5 text-sm text-fg-subtle">
        {tools ? t('tools.leadLive', { count: tools.length }) : t('tools.leadStatic')}
      </p>
      <ul className="mt-3 border-y border-border">
        {rows.map((row) => (
          <li
            key={row.name}
            className="grid gap-x-4 gap-y-0.5 border-b border-border py-2.5 text-sm last:border-b-0 sm:grid-cols-[10.5rem_1fr]"
          >
            <code className="font-mono text-[0.8125rem] font-medium text-fg">{row.name}</code>
            <span className="text-fg-muted">
              {row.sentence}
              {!tools && row.writes ? (
                <span className="ml-2 text-xs text-fg-subtle">{t('tools.writeOnly')}</span>
              ) : null}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

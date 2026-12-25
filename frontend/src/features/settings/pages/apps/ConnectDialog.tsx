import { RadioGroup } from 'radix-ui'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useWorkspaces } from '@/api/hooks'

import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
} from '@/components/ui/Dialog'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { isCancelled } from '@/features/account/confirmation'
import { isExpired, useTokens } from '@/features/account/tokens'
import type { Token } from '@/features/account/tokens'
import { useClaudeBindings, useClientConfig } from '@/features/agents/api'
import { CodeSnippet } from '@/features/agents/CodeSnippet'
import { headerFor, snippetFor } from '@/features/agents/snippets'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { touch } from '../pieces'
import { ClaudeCodeSteps } from './ClaudeCodeSteps'
import { ConnectCheck } from './ConnectCheck'
import { Copyable } from './Copyable'
import { Fold } from './Fold'
import { KeyFields, KeyName, MissingProjects, useCreateKey, useKeyDraft } from './keys'
import type { CreatedKey } from './keys'
import { useTokenReach } from './reach'
import { ServerOff } from './ServerOff'
import { Step, Steps } from './Steps'

const APPS = ['claude', 'chatgpt', 'claude-code', 'cursor', 'other'] as const
type App = (typeof APPS)[number]
/** The assistants that need a key: they cannot ask for access by themselves. */
type Keyed = 'claude-desktop' | 'cursor' | 'other'

/** What the address, or the button pressed, asks to connect. */
export interface ConnectStart {
  client?: string | null
  /** The slug of the workspace to start from. */
  workspace?: string | null
  /** The key of the Claude Code installation to change. */
  token?: string | null
}

/** Claude and ChatGPT on the web call Syna from outside: they need a public https address. */
function reachableFromTheWeb(url: string): boolean {
  const { protocol, hostname } = new URL(url)
  return (
    protocol === 'https:' &&
    hostname.includes('.') &&
    !/^(127\.|10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.)|\.(local|localhost|internal|lan)$/.test(
      hostname,
    )
  )
}

const textLink =
  'cursor-pointer rounded-xs text-left font-semibold text-secondary-text underline underline-offset-2 outline-none focus-visible:shadow-focus max-[760px]:min-h-11'

/** From the choice of the assistant to its first call, with everything it needs on the way. */
export function ConnectDialog({ start, onClose }: { start: ConnectStart; onClose: () => void }) {
  const { t } = useTranslation('settings')
  const config = useClientConfig()
  const bindings = useClaudeBindings(Boolean(start.token))
  const binding = bindings.data?.find((item) => item.token_id === start.token)
  const failed = config.isError ? config : start.token && bindings.isError ? bindings : null
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent
        className="flex max-h-[calc(100dvh-2rem)] w-170 flex-col"
        // The key just made is shown only here: a click beside the dialog must not lose it.
        onInteractOutside={(event) => event.preventDefault()}
      >
        <DialogHeader title={t(binding ? 'youApps.code.changeTitle' : 'youApps.connect.title')} />
        <DialogBody className="grid min-h-0 grid-cols-[minmax(0,1fr)] gap-5 space-y-0 overflow-y-auto">
          <DialogDescription>{t('youApps.connect.lead')}</DialogDescription>
          {failed ? (
            <LoadError
              error={failed.error}
              onRetry={() => void failed.refetch()}
              className="p-0 sm:p-0"
            />
          ) : !config.data || (start.token && bindings.isPending) ? (
            <div aria-busy className="grid gap-3">
              <Skeleton className="w-2/3" />
              <Skeleton className="w-1/2" />
            </div>
          ) : !config.data.enabled ? (
            <ServerOff />
          ) : (
            <Choose url={config.data.url} start={start} binding={binding} onDone={onClose} />
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}

function Choose({
  url,
  start,
  binding,
  onDone,
}: {
  url: string
  start: ConnectStart
  binding?: NonNullable<ReturnType<typeof useClaudeBindings>['data']>[number]
  onDone: () => void
}) {
  const { t } = useTranslation('settings')
  const current = useCurrentWorkspace()
  const asked = useWorkspaces().find((item) => item.slug === start.workspace)
  const [app, setApp] = useState<App>(
    start.client === 'claude-desktop'
      ? 'claude'
      : (APPS.find((item) => item === start.client) ?? 'claude'),
  )
  const [desktop, setDesktop] = useState(
    start.client === 'claude-desktop' || !reachableFromTheWeb(url),
  )
  const https = url.toLowerCase().startsWith('https://')
  const keyed: Keyed | null =
    app === 'cursor' || app === 'other'
      ? app
      : app === 'claude' && desktop
        ? 'claude-desktop'
        : null

  return (
    <>
      {binding ? null : (
        <RadioGroup.Root
          aria-label={t('youApps.connect.which')}
          value={app}
          onValueChange={(next) => setApp(next as App)}
          className="grid grid-cols-2 gap-2 min-[561px]:grid-cols-6"
        >
          {APPS.map((item, index) => (
            <RadioGroup.Item
              key={item}
              value={item}
              className={`grid cursor-pointer content-start gap-0.5 rounded-md border border-border-strong px-3 py-2.5 text-left outline-none hover:bg-subtle focus-visible:shadow-focus data-[state=checked]:border-secondary data-[state=checked]:bg-secondary-soft data-[state=checked]:shadow-[inset_0_0_0_1px_var(--color-secondary)] ${index < 2 ? 'min-[561px]:col-span-3' : 'min-[561px]:col-span-2'} ${item === 'other' ? 'max-[560px]:col-span-2' : ''}`}
            >
              <span className="font-semibold text-fg">{t(`youApps.connect.names.${item}`)}</span>
              <span className="text-xs leading-snug text-fg-muted">
                {t(`youApps.connect.hints.${item}`)}
              </span>
            </RadioGroup.Item>
          ))}
        </RadioGroup.Root>
      )}
      {keyed ? (
        <KeyedSteps
          key={keyed}
          app={keyed}
          url={url}
          workspaceId={asked?.id}
          onDone={onDone}
          other={
            app === 'claude' ? (
              <button type="button" className={textLink} onClick={() => setDesktop(false)}>
                {t('youApps.connect.useWeb')}
              </button>
            ) : null
          }
        />
      ) : app === 'claude-code' ? (
        <>
          <ClaudeCodeSteps workspaceId={(asked ?? current).id} binding={binding} mcp={https} />
          <ConnectCheck
            app={t('youApps.connect.names.claude-code')}
            url={url}
            arrival={{ kind: 'claude-code' }}
            mcp={https}
            onDone={onDone}
          />
        </>
      ) : app === 'claude' || app === 'chatgpt' ? (
        <WebSteps
          key={app}
          app={app}
          url={url}
          onDesktop={() => setDesktop(true)}
          onDone={onDone}
        />
      ) : null}
    </>
  )
}

/** Claude and ChatGPT need only the address: they send the person back to say what to allow. */
function WebSteps({
  app,
  url,
  onDesktop,
  onDone,
}: {
  app: 'claude' | 'chatgpt'
  url: string
  onDesktop: () => void
  onDone: () => void
}) {
  const { t } = useTranslation('settings')
  return (
    <>
      <Steps>
        <Step number={1} title={t('youApps.connect.copyAddress')}>
          <Copyable value={url} label={t('youApps.connect.address')} />
        </Step>
        <Step
          number={2}
          title={t(
            app === 'claude' ? 'youApps.connect.pasteClaude' : 'youApps.connect.pasteChatgpt',
          )}
        >
          <p className="text-sm">
            {t(
              app === 'claude'
                ? 'youApps.connect.pasteClaudeHow'
                : 'youApps.connect.pasteChatgptHow',
            )}{' '}
            {t('youApps.connect.clientId')}
          </p>
          {app === 'claude' ? (
            <p className="text-sm">
              {t('youApps.connect.closed')}{' '}
              <button type="button" className={textLink} onClick={onDesktop}>
                {t('youApps.connect.useDesktop')}
              </button>
            </p>
          ) : null}
        </Step>
        <Step number={3} title={t('youApps.connect.allow')}>
          <p className="text-sm">{t('youApps.connect.allowHow')}</p>
        </Step>
      </Steps>
      <ConnectCheck
        app={t(`youApps.connect.names.${app}`)}
        url={url}
        arrival={{ kind: 'app' }}
        onDone={onDone}
      />
    </>
  )
}

/** A key to make, or one the person kept, and the text that already has it inside. */
function KeyedSteps({
  app,
  url,
  workspaceId,
  other,
  onDone,
}: {
  app: Keyed
  url: string
  workspaceId?: string
  /** The other way to connect the same assistant. */
  other: ReactNode
  onDone: () => void
}) {
  const { t } = useTranslation('settings')
  const { t: agents } = useTranslation('agents')
  const program = t('youApps.connect.yourProgram')
  const name = app === 'other' ? program : t(`youApps.connect.names.${app}`)
  const tokens = useTokens()
  const [made, setMade] = useState<CreatedKey | null>(null)
  const [kept, setKept] = useState<Token | null>(null)
  // An app that connects by itself renews its own access: its key cannot be given to another.
  const usable = (tokens.data ?? []).filter((token) => !isExpired(token) && !token.oauth)
  const secret = made?.token ?? t('youApps.connect.yourKey')
  const key = made ?? kept
  return (
    <>
      <Steps>
        <Step number={1} title={t('youApps.connect.decide')}>
          {made ? (
            <>
              <Reach token={made} />
              <p className="text-sm">{t('youApps.connect.keyMade')}</p>
            </>
          ) : kept ? (
            <KeptKey tokens={usable} token={kept} onChange={setKept} />
          ) : (
            <NewKey
              name={name.charAt(0).toUpperCase() + name.slice(1)}
              workspaceId={workspaceId}
              onCreated={setMade}
              onKeep={usable[0] ? () => setKept(usable[0]!) : undefined}
            />
          )}
        </Step>
        <Step number={2} title={t(`youApps.connect.add.${app}`)}>
          <p className="text-sm">{t(`youApps.connect.where.${app}`)}</p>
          {app === 'other' && key ? (
            <div className="grid gap-3 min-[561px]:grid-cols-2">
              <div className="grid content-start gap-1.5">
                <span className="text-sm font-semibold text-fg">
                  {t('youApps.connect.address')}
                </span>
                <Copyable value={url} label={t('youApps.connect.address')} />
              </div>
              <div className="grid content-start gap-1.5">
                <span className="text-sm font-semibold text-fg">Authorization</span>
                <Copyable
                  value={headerFor(secret).replace('Authorization: ', '')}
                  label="Authorization"
                />
              </div>
            </div>
          ) : null}
          <CodeSnippet
            title={agents(`client.file.${app}`)}
            code={snippetFor(app, url, secret)}
            copyable={Boolean(key)}
          />
        </Step>
      </Steps>
      {/* Nothing can be checked before there is a key. */}
      {key ? (
        <ConnectCheck
          key={key.id}
          app={name}
          url={url}
          client={app}
          arrival={{
            kind: 'key',
            tokenId: key.id,
            calls: made ? 0 : (kept?.mcp_calls ?? 0),
            secret: made?.token,
          }}
          onDone={onDone}
        />
      ) : null}
      {other && !made ? <p className="text-sm">{other}</p> : null}
    </>
  )
}

function Reach({ token }: { token: Token }) {
  return <p className="text-sm text-fg">{useTokenReach(token)}.</p>
}

function NewKey({
  name,
  workspaceId,
  onCreated,
  onKeep,
}: {
  name: string
  workspaceId?: string
  onCreated: (key: CreatedKey) => void
  onKeep?: () => void
}) {
  const { t } = useTranslation('settings')
  const draft = useKeyDraft({ name, workspaceId })
  const create = useCreateKey(onCreated)
  return (
    <div className="grid gap-2.5">
      <p className="text-sm text-fg">
        {t(`youApps.connect.for.${draft.expiry}`, { sentence: draft.sentence })}
      </p>
      <Fold label={t('youApps.connect.change')} hint={t('youApps.connect.changeWhat')}>
        <KeyName draft={draft} />
        <KeyFields draft={draft} />
      </Fold>
      <MissingProjects draft={draft} />
      {create.isError && !isCancelled(create.error) ? (
        <FormAlert>{errorMessage(create.error)}</FormAlert>
      ) : null}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <Button
          variant="primary"
          className={touch}
          loading={create.isPending}
          onClick={() => {
            draft.setTold(true)
            if (draft.name.trim() && draft.reaches) create.mutate(draft.body())
          }}
        >
          {t('youApps.connect.makeKey')}
        </Button>
        {onKeep ? (
          <button type="button" className={`${textLink} text-sm`} onClick={onKeep}>
            {t('youApps.connect.haveKey')}
          </button>
        ) : null}
      </div>
    </div>
  )
}

function KeptKey({
  tokens,
  token,
  onChange,
}: {
  tokens: Token[]
  token: Token
  onChange: (token: Token | null) => void
}) {
  const { t } = useTranslation('settings')
  return (
    <div className="grid gap-2.5">
      <FormField label={t('youApps.connect.whichKey')}>
        <Select
          className="max-[760px]:[&_select]:h-11"
          value={token.id}
          onChange={(event) =>
            onChange(tokens.find((item) => item.id === event.target.value) ?? token)
          }
        >
          {tokens.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
      </FormField>
      <Reach token={token} />
      <p className="text-sm">
        {t('youApps.connect.haveKeyHow', { placeholder: t('youApps.connect.yourKey') })}
      </p>
      <button
        type="button"
        className={`${textLink} justify-self-start text-sm`}
        onClick={() => onChange(null)}
      >
        {t('youApps.connect.newKey')}
      </button>
    </div>
  )
}

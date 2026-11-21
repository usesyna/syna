import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FileText, KeyRound } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { isCancelled, needsConfirmation, useConfirmed } from '@/features/account/confirmation'
import { tokenKeys } from '@/features/account/tokens'
import { agentActivityKey, claudeBindingsKey } from './api'
import type { ClaudeOptions } from './ClaudeCodePage'
import { CodeSnippet } from './CodeSnippet'

type Mode = 'command' | 'files'
type Preview = Schemas['InstallPreview']

function prepare(body: ClaudeOptions) {
  return unwrap(api.POST('/api/v1/mcp/claude-code/install', { body }))
}

function installCommand(url: string) {
  const protocol = new URL(url).protocol === 'https:' ? 'https' : 'http'
  const direct = protocol === 'http' ? " --noproxy '*'" : ''
  const bootstrap = `${url.replaceAll("'", "'\\''")}/bootstrap`
  return (
    `( script=$(mktemp) && trap 'rm -f "$script"' 0 && ` +
    `status=$(curl -q -fsS --proto '=${protocol}'${direct} -o "$script" -w '%{http_code}' '${bootstrap}') && ` +
    `[ "$status" = 200 ] && sh "$script" )`
  )
}

export function ClaudeInstall({
  options,
  tokenSummary,
}: {
  options?: ClaudeOptions
  tokenSummary?: string
}) {
  const { t } = useTranslation('agents')
  const confirmed = useConfirmed()
  const [mode, setMode] = useState<Mode>('command')
  const selection = options ? JSON.stringify(options) : undefined
  const issue = useMutation({
    scope: { id: 'claude-code-install' },
    gcTime: 0,
    mutationFn: async ({ selection, confirm }: { selection: string; confirm: boolean }) => {
      const options: ClaudeOptions = JSON.parse(selection)
      const run = () => prepare({ ...options, issue_link: true })
      return confirm ? confirmed(run) : run()
    },
  })
  const mutate = issue.mutate
  useEffect(() => {
    if (!selection) return
    const timer = window.setTimeout(() => mutate({ selection, confirm: false }), 250)
    return () => window.clearTimeout(timer)
  }, [selection, mutate])

  const matches = issue.variables?.selection === selection
  const install = matches ? issue.data : undefined
  const preview = useQuery({
    queryKey: ['claude-code', 'preview', options],
    enabled: Boolean(options) && !install,
    queryFn: () => prepare(options!),
  })
  const error =
    matches && issue.error && !needsConfirmation(issue.error) && !isCancelled(issue.error)
      ? issue.error
      : preview.error

  return (
    <aside aria-labelledby="claude-install" className="min-w-0 rounded-lg border border-border">
      <div className="grid gap-3 border-b border-border p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="claude-install" className="font-display text-lg font-semibold tracking-heading">
            {t(mode === 'command' ? 'claude.yourCommand' : 'claude.files')}
          </h2>
          <SegmentedControl
            label={t('claude.install')}
            value={mode}
            onValueChange={setMode}
            options={[
              { value: 'command', label: t('claude.command') },
              { value: 'files', label: t('claude.files') },
            ]}
          />
        </div>
        {tokenSummary ? (
          <p className="flex items-start gap-2 text-sm text-fg-muted">
            <KeyRound aria-hidden className="mt-0.5 size-4 shrink-0 text-secondary-text" />
            {tokenSummary}
          </p>
        ) : null}
      </div>
      {error ? (
        <div className="px-4 pt-3">
          <FormAlert>{errorMessage(error)}</FormAlert>
        </div>
      ) : null}
      <InstallContents
        key={install?.url ?? 'preview'}
        install={install ?? preview.data}
        mode={mode}
        repository={options?.scope !== 'global'}
        pending={Boolean(options) && (!matches || issue.isPending)}
        generate={selection ? () => mutate({ selection, confirm: true }) : undefined}
      />
      <div className="flex justify-end border-t border-border px-3 py-2">
        <Button
          variant="ghost"
          size="sm"
          onClick={() => setMode(mode === 'command' ? 'files' : 'command')}
        >
          {t(mode === 'command' ? 'claude.useFiles' : 'claude.useCommand')}
        </Button>
      </div>
    </aside>
  )
}

function InstallContents({
  install,
  mode,
  repository,
  pending,
  generate,
}: {
  install?: Preview
  mode: Mode
  repository: boolean
  pending: boolean
  generate?: () => void
}) {
  const { t } = useTranslation('agents')
  const queryClient = useQueryClient()
  const [expired, setExpired] = useState(false)
  const [downloaded, setDownloaded] = useState<string[]>([])
  const [downloading, setDownloading] = useState<string>()
  const [failed, setFailed] = useState(false)
  const expiry = install?.expires_at
  useEffect(() => {
    if (!expiry) return
    const timer = window.setTimeout(
      () => setExpired(true),
      Math.max(0, Date.parse(expiry) - Date.now()),
    )
    return () => window.clearTimeout(timer)
  }, [expiry])

  const url = expired || pending ? undefined : install?.url
  const gotToken = downloaded.includes('token') || downloaded.includes('zip')
  const files = install?.files ?? []
  async function download(file: string) {
    if (!url) return
    setFailed(false)
    setDownloading(file)
    try {
      const address = new URL(url)
      address.searchParams.set('file', file)
      const response = await fetch(address.pathname + address.search, {
        cache: 'no-store',
        credentials: 'same-origin',
        redirect: 'error',
        referrerPolicy: 'no-referrer',
      })
      if (!response.ok) throw new Error('Download failed')
      const objectUrl = URL.createObjectURL(await response.blob())
      const anchor = document.createElement('a')
      anchor.href = objectUrl
      anchor.download = file === 'zip' ? 'syna-claude-code.zip' : file
      anchor.click()
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000)
      setDownloaded((current) => [...current, file])
      if (file === 'zip' || file === 'token') {
        void queryClient.invalidateQueries({ queryKey: tokenKeys.all })
        void queryClient.invalidateQueries({ queryKey: claudeBindingsKey })
      }
    } catch {
      setFailed(true)
    } finally {
      setDownloading(undefined)
    }
  }

  return (
    <div className="grid gap-3 p-4">
      {mode === 'command' && url && !gotToken ? (
        <>
          <CodeSnippet
            title={t(repository ? 'claude.terminalRepo' : 'claude.terminalGlobal')}
            code={installCommand(url)}
          />
          <p className="text-sm text-fg-muted">{t('claude.commandApproval')}</p>
          <p className="text-sm text-fg-muted">{t('claude.commandReplacement')}</p>
        </>
      ) : null}
      {mode === 'command' && (!url || gotToken) ? (
        <p role="status" className="rounded-md bg-subtle p-3 text-sm text-fg-muted">
          {t(pending ? 'claude.pendingCommand' : expired ? 'claude.expired' : 'claude.needsLink')}
        </p>
      ) : null}
      {mode === 'files' ? (
        <>
          <ul className="divide-y divide-border">
            {files.map((file) => {
              const done = downloaded.includes(file.name)
              return (
                <li key={file.name} className="flex flex-wrap items-center gap-2 py-2.5">
                  <FileText className="size-4 shrink-0 text-fg-subtle" aria-hidden />
                  <div className="min-w-0 grow">
                    <code className="text-sm wrap-anywhere">{file.name}</code>
                    <p className="text-xs text-fg-muted wrap-anywhere">{file.destination}</p>
                  </div>
                  <Button
                    size="xs"
                    disabled={
                      !url || Boolean(downloading) || done || (file.kind === 'token' && gotToken)
                    }
                    loading={downloading === file.name}
                    aria-label={t('claude.downloadFile', { name: file.name })}
                    onClick={() => void download(file.name)}
                  >
                    {t(done ? 'claude.downloaded' : 'claude.download')}
                  </Button>
                </li>
              )
            })}
          </ul>
          <Button
            size="sm"
            variant="primary"
            className="justify-self-start"
            loading={downloading === 'zip'}
            disabled={!url || gotToken || Boolean(downloading)}
            onClick={() => void download('zip')}
          >
            <Download aria-hidden />
            {t('claude.zip')}
          </Button>
          <ol className="ms-5 grid list-decimal gap-1 text-sm text-fg-muted">
            {t('claude.manualSteps', { returnObjects: true }).map((step) => (
              <li key={step}>{step}</li>
            ))}
          </ol>
          <RevokePreviousToken currentBinding={install?.binding_id} />
          <p className="text-xs text-fg-muted">{t('claude.filesHelp')}</p>
          {failed ? <FormAlert>{t('claude.downloadError')}</FormAlert> : null}
        </>
      ) : null}
      <p className="text-xs text-fg-muted">
        {t('claude.linkHelp')} {t('claude.prerequisites')}
      </p>
      <Button
        size="sm"
        variant="ghost"
        className="-ms-2 justify-self-start"
        onClick={generate}
        disabled={!generate || pending || Boolean(downloading)}
      >
        {t('claude.generate')}
      </Button>
      {mode === 'command' && files.length ? (
        <div className="border-t border-border pt-3">
          <h3 className="mb-2 text-sm font-semibold">{t('claude.writes')}</h3>
          <ul className="grid gap-2 text-sm">
            {files
              .filter((file) => file.kind !== 'readme')
              .map((file) => (
                <li key={file.name} className="flex items-start gap-2">
                  <FileText aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
                  <div className="min-w-0">
                    <code className="text-xs wrap-anywhere">{file.destination}</code>
                    <p className="text-xs text-fg-muted">{t(`claude.fileKind.${file.kind}`)}</p>
                  </div>
                </li>
              ))}
          </ul>
        </div>
      ) : null}
      {files
        .filter((file) => file.preview)
        .map((file) => (
          <details key={file.name} className="min-w-0">
            <summary className="cursor-pointer text-sm font-medium text-secondary-text wrap-anywhere">
              {t('claude.preview', { destination: file.destination })}
            </summary>
            <pre className="mt-2 overflow-auto rounded-sm bg-subtle p-3 text-xs" tabIndex={0}>
              <code>{file.preview}</code>
            </pre>
          </details>
        ))}
    </div>
  )
}

function RevokePreviousToken({ currentBinding }: { currentBinding?: string | null }) {
  const { t } = useTranslation('agents')
  const queryClient = useQueryClient()
  const [input, setInput] = useState('')
  const id = input.trim().toLowerCase()
  const current = id === currentBinding
  const valid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(id)
  const revoke = useMutation({
    mutationFn: (binding_id: string) =>
      unwrap(
        api.DELETE('/api/v1/mcp/claude-code/bindings/{binding_id}', {
          params: { path: { binding_id } },
        }),
      ),
    onSuccess: () => {
      setInput('')
      void queryClient.invalidateQueries({ queryKey: tokenKeys.all })
      void queryClient.invalidateQueries({ queryKey: claudeBindingsKey })
      void queryClient.invalidateQueries({ queryKey: agentActivityKey })
    },
  })

  return (
    <div className="grid min-w-0 gap-2 border-t border-border pt-3">
      <h3 className="text-sm font-semibold">{t('claude.retire.title')}</h3>
      <p className="text-sm text-fg-muted">{t('claude.retire.help')}</p>
      <FormField
        label={t('claude.retire.binding')}
        error={current ? t('claude.retire.current') : undefined}
      >
        <Input
          value={input}
          disabled={revoke.isPending}
          spellCheck={false}
          autoCapitalize="none"
          onChange={(event) => {
            revoke.reset()
            setInput(event.target.value)
          }}
        />
      </FormField>
      <Button
        size="sm"
        variant="destructive"
        className="justify-self-start"
        disabled={!valid || current || revoke.isPending}
        loading={revoke.isPending}
        onClick={() => revoke.mutate(id)}
      >
        {t('claude.retire.action')}
      </Button>
      {revoke.isError ? <FormAlert>{errorMessage(revoke.error)}</FormAlert> : null}
      {revoke.isSuccess ? (
        <p role="status" className="text-sm text-fg-muted wrap-anywhere">
          {t('claude.retire.done', { id: revoke.variables })}
        </p>
      ) : null}
    </div>
  )
}

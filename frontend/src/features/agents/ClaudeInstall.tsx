import { useMutation, useQuery } from '@tanstack/react-query'
import { Download } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { isCancelled, needsConfirmation, useConfirmed } from '@/features/account/confirmation'
import { CodeSnippet } from './CodeSnippet'

export type ClaudeOptions = Schemas['InstallOptions']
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
  const { t: settings } = useTranslation('settings')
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
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3">
      {tokenSummary ? <p className="text-sm">{tokenSummary}</p> : null}
      {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
      <InstallContents
        key={install?.url ?? 'preview'}
        install={install ?? preview.data}
        mode={mode}
        repository={options?.scope !== 'global'}
        pending={Boolean(options) && (!matches || issue.isPending)}
        generate={selection ? () => mutate({ selection, confirm: true }) : undefined}
      />
      <p className="flex flex-wrap items-center gap-x-1.5 text-sm">
        {mode === 'command' ? settings('youApps.code.noCommand') : null}
        <button
          type="button"
          className="cursor-pointer rounded-xs font-semibold text-secondary-text underline underline-offset-2 outline-none focus-visible:shadow-focus max-[760px]:min-h-11"
          onClick={() => setMode(mode === 'command' ? 'files' : 'command')}
        >
          {settings(mode === 'command' ? 'youApps.code.sameFiles' : 'youApps.code.backToCommand')}
        </button>
      </p>
    </div>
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
  const { t: settings } = useTranslation('settings')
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
    } catch {
      setFailed(true)
    } finally {
      setDownloading(undefined)
    }
  }

  return (
    <div className="grid min-w-0 grid-cols-[minmax(0,1fr)] gap-3">
      {mode === 'command' && url && !gotToken ? (
        <CodeSnippet
          title={t(repository ? 'claude.terminalRepo' : 'claude.terminalGlobal')}
          code={installCommand(url)}
        />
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
                  <div className="min-w-0 grow">
                    <code className="text-sm wrap-anywhere">{file.name}</code>
                    <p className="text-xs text-fg-muted wrap-anywhere">{file.destination}</p>
                  </div>
                  <Button
                    size="sm"
                    className="max-[760px]:h-11"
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
            className="justify-self-start max-[760px]:h-11"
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
          <p className="text-xs text-fg-muted">{t('claude.filesHelp')}</p>
          {failed ? <FormAlert>{t('claude.downloadError')}</FormAlert> : null}
        </>
      ) : null}
      <p className="text-sm">
        {settings('youApps.code.good')} {t('claude.prerequisites')}
      </p>
      <Button
        size="sm"
        variant="ghost"
        className="-ms-3 justify-self-start max-[760px]:h-11"
        onClick={generate}
        disabled={!generate || pending || Boolean(downloading)}
      >
        {t('claude.generate')}
      </Button>
      {mode === 'command' && files.length ? (
        <details>
          <summary className="cursor-pointer text-sm font-semibold text-fg max-[760px]:py-3">
            {t('claude.writes')}
          </summary>
          <ul className="mt-2 grid gap-2 text-sm">
            {files
              .filter((file) => file.kind !== 'readme')
              .map((file) => (
                <li key={file.name}>
                  <code className="text-xs wrap-anywhere text-fg">{file.destination}</code>
                  <p className="text-xs text-fg-muted">{t(`claude.fileKind.${file.kind}`)}</p>
                </li>
              ))}
          </ul>
        </details>
      ) : null}
      {files
        .filter((file) => file.preview)
        .map((file) => (
          <details key={file.name} className="min-w-0">
            <summary className="cursor-pointer text-sm font-semibold text-fg wrap-anywhere max-[760px]:py-3">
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

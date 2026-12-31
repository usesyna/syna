import { useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { isAbort } from '@/api/upload'
import type { Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { ArchiveDrop } from '@/features/imports/ArchiveDrop'
import type { Upload } from '@/features/imports/ArchiveDrop'
import { formatBytes, formatDate, formatNumber } from '@/lib/format'
import { useAtlassianStart, useStartFromServer, useUploadBackup } from './api'
import type { Reading, Start } from './api'
import { Frame } from './Frame'
import { PastImports } from './PastImports'
import { atlassianPaths, useCameFrom } from './paths'
import { ReadingFields } from './ReadingFields'
import { atlassianErrorMessage } from './words'

/** /w/:workspace/atlassian-import: how to make the backup, where to give it, the imports made. */
export function StartPage() {
  const { t } = useTranslation('atlassianImport')
  return (
    <Frame title={t('title')} lead={t('lead')}>
      {(workspace) => (
        <div className="grid gap-10">
          <section aria-labelledby="backup-how" className="grid gap-3">
            <h2 id="backup-how" className="text-sm font-semibold">
              {t('how.title')}
            </h2>
            <div className="grid gap-x-8 gap-y-5 sm:grid-cols-2">
              {(['confluence', 'jira'] as const).map((product) => (
                <Steps key={product} product={product} />
              ))}
            </div>
            <p className="max-w-(--measure) text-sm text-fg-muted">{t('how.whole')}</p>
          </section>
          <Sources workspace={workspace} />
          <PastImports workspace={workspace} />
        </div>
      )}
    </Frame>
  )
}

function Steps({ product }: { product: 'confluence' | 'jira' }) {
  const { t } = useTranslation('atlassianImport')
  return (
    <div className="grid content-start gap-2">
      <h3 className="text-sm font-semibold text-fg-muted">{t(`product.${product}`)}</h3>
      <ol className="grid gap-2 text-sm text-fg-muted">
        {([1, 2, 3] as const).map((index) => (
          <li key={index} className="flex gap-3">
            <span
              aria-hidden
              className="mt-px grid size-5 shrink-0 place-items-center rounded-full bg-muted text-2xs font-bold tabular-nums"
            >
              {index}
            </span>
            <span className="min-w-0 pt-px">{t(`how.${product}.step${index}`)}</span>
          </li>
        ))}
      </ol>
    </div>
  )
}

function Sources({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('atlassianImport')
  const start = useAtlassianStart(workspace.id)
  const [reading, setReading] = useState<Reading>({ timezone: null, nested_groups: null })
  if (start.isError) {
    return (
      <LoadError error={start.error} onRetry={() => void start.refetch()} className="p-0 sm:p-0" />
    )
  }
  if (!start.data) return <ListLoading />
  return (
    <>
      <section aria-labelledby="backup-reading" className="grid gap-3">
        <h2 id="backup-reading" className="text-sm font-semibold">
          {t('reading.title')}
        </h2>
        <ReadingFields value={reading} onChange={setReading} />
      </section>
      <Drop workspace={workspace} maxMb={start.data.max_mb} reading={reading} />
      <OnServer workspace={workspace} start={start.data} reading={reading} />
    </>
  )
}

function Drop({
  workspace,
  maxMb,
  reading,
}: {
  workspace: Workspace
  maxMb: number
  reading: Reading
}) {
  const { t, i18n } = useTranslation(['atlassianImport', 'imports'])
  const navigate = useNavigate()
  const from = useCameFrom()
  const create = useUploadBackup()
  const controller = useRef<AbortController | null>(null)
  const [upload, setUpload] = useState<Upload>({ phase: 'idle' })
  const [problem, setProblem] = useState<string | null>(null)

  function start([file]: File[]) {
    if (!file || upload.phase !== 'idle') return
    setProblem(null)
    if (!/\.zip$/i.test(file.name)) {
      setProblem(t('notZip', { name: file.name }))
      return
    }
    if (file.size > maxMb * 1024 * 1024) {
      setProblem(t('tooLarge', { name: file.name, mb: formatNumber(maxMb, i18n.language) }))
      return
    }
    const abort = new AbortController()
    controller.current = abort
    setUpload({ phase: 'sending', file, fraction: 0 })
    create.mutate(
      {
        workspaceId: workspace.id,
        file,
        reading,
        signal: abort.signal,
        onProgress: (fraction) =>
          setUpload((current) =>
            current.phase === 'idle'
              ? current
              : fraction >= 1
                ? { phase: 'reading', file }
                : { phase: 'sending', file, fraction },
          ),
      },
      {
        onSuccess: (row) =>
          void navigate(atlassianPaths.run(workspace.slug, row.id, from), { replace: true }),
        onError: (error) => {
          setUpload({ phase: 'idle' })
          if (!isAbort(error)) setProblem(atlassianErrorMessage(error))
        },
      },
    )
  }

  return (
    <section aria-labelledby="backup-drop" className="grid gap-2">
      <h2 id="backup-drop" className="text-sm font-semibold">
        {t('drop.title')}
      </h2>
      <ArchiveDrop
        upload={upload}
        problem={problem}
        maxMb={maxMb}
        onFiles={start}
        onCancel={() => controller.current?.abort()}
      />
      <p className="text-sm text-fg-muted">{t('nothingYet')}</p>
    </section>
  )
}

/** A backup too large to upload, or the attachments of Jira: left in a folder of the server. */
function OnServer({
  workspace,
  start: { folder, backups, folders },
  reading,
}: {
  workspace: Workspace
  start: Start
  reading: Reading
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const navigate = useNavigate()
  const from = useCameFrom()
  const start = useStartFromServer(workspace.id)
  const id = useId()
  const [name, setName] = useState('')
  const [files, setFiles] = useState('')
  const found = backups.length + folders.length > 0

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!name) return
    start.mutate(
      { name, files: files || null, ...reading },
      {
        onSuccess: (row) =>
          void navigate(atlassianPaths.run(workspace.slug, row.id, from), { replace: true }),
      },
    )
  }

  return (
    <section aria-labelledby={id} className="grid gap-3">
      <div className="grid gap-1">
        <h2 id={id} className="text-sm font-semibold">
          {t('server.title')}
        </h2>
        <p className="max-w-(--measure) text-sm text-fg-muted">
          {folder === null
            ? t('server.none')
            : found
              ? t('server.help', { folder })
              : t('server.empty', { name: folder.split(/[\\/]/).at(-1) })}
        </p>
        {folder !== null && !found ? (
          <p className="max-w-(--measure) text-sm text-fg-muted">
            <code className="rounded-xs bg-muted px-1 py-0.5 text-xs break-all text-fg">
              {folder}
            </code>{' '}
            {t('server.then')}
          </p>
        ) : null}
      </div>
      {found ? (
        <form onSubmit={submit} className="grid gap-4">
          {start.error ? <FormAlert>{atlassianErrorMessage(start.error)}</FormAlert> : null}
          <div className="grid gap-4 sm:grid-cols-2">
            <FormField label={t('server.backup')}>
              <Select value={name} onChange={(event) => setName(event.target.value)}>
                <option value="">{t('server.choose')}</option>
                {backups.map((backup) => (
                  <option key={backup.name} value={backup.name}>
                    {`${backup.name}, ${formatBytes(backup.size_bytes, i18n.language)}, ${formatDate(backup.modified_at, i18n.language)}`}
                  </option>
                ))}
                {folders.map((one) => (
                  <option key={one} value={one}>
                    {t('server.unpacked', { name: one })}
                  </option>
                ))}
              </Select>
            </FormField>
            <FormField label={t('server.files')} help={t('server.filesHelp')}>
              <Select value={files} onChange={(event) => setFiles(event.target.value)}>
                <option value="">{t('server.noFiles')}</option>
                {[...folders, ...backups.map((backup) => backup.name)]
                  .filter((one) => one !== name)
                  .map((one) => (
                    <option key={one} value={one}>
                      {one}
                    </option>
                  ))}
              </Select>
            </FormField>
          </div>
          <div>
            <Button type="submit" disabled={!name} loading={start.isPending}>
              {t('server.read')}
            </Button>
          </div>
        </form>
      ) : null}
    </section>
  )
}

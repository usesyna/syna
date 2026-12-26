import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { isAbort } from '@/api/upload'
import type { Workspace } from '@/api/hooks'
import { ArchiveDrop } from '@/features/imports/ArchiveDrop'
import type { Upload } from '@/features/imports/ArchiveDrop'
import { useCreateSlackImport } from './api'
import { Frame } from './Frame'
import { slackPaths } from './paths'
import { PastImports } from './PastImports'
import { slackErrorMessage } from './words'

/** The server's default; a larger archive is refused there, with the same sentence. */
const MAX_ARCHIVE_MB = 500

/** /w/:workspace/slack-import: how to get the archive, where to drop it, the imports made. */
export function StartPage() {
  const { t } = useTranslation('slackImport')
  return (
    <Frame title={t('title')} lead={t('lead')}>
      {(workspace) => (
        <div className="grid gap-10">
          <section aria-labelledby="slack-export" className="grid gap-2">
            <h2 id="slack-export" className="text-sm font-semibold">
              {t('how.title')}
            </h2>
            <ol className="grid gap-2 text-sm text-fg-muted">
              {([1, 2, 3] as const).map((index) => (
                <li key={index} className="flex gap-3">
                  <span
                    aria-hidden
                    className="mt-px grid size-5 shrink-0 place-items-center rounded-full bg-muted text-2xs font-bold tabular-nums"
                  >
                    {index}
                  </span>
                  <span className="min-w-0 pt-px">{t(`how.step${index}`)}</span>
                </li>
              ))}
            </ol>
          </section>
          <Drop workspace={workspace} />
          <PastImports workspace={workspace} />
        </div>
      )}
    </Frame>
  )
}

function Drop({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation(['slackImport', 'imports'])
  const navigate = useNavigate()
  const create = useCreateSlackImport()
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
    if (file.size > MAX_ARCHIVE_MB * 1024 * 1024) {
      setProblem(t('imports:source.tooLarge', { name: file.name, mb: MAX_ARCHIVE_MB }))
      return
    }
    const abort = new AbortController()
    controller.current = abort
    setUpload({ phase: 'sending', file, fraction: 0 })
    create.mutate(
      {
        workspaceId: workspace.id,
        file,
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
          void navigate(slackPaths.run(workspace.slug, row.id), { replace: true }),
        onError: (error) => {
          setUpload({ phase: 'idle' })
          if (!isAbort(error)) setProblem(slackErrorMessage(error))
        },
      },
    )
  }

  return (
    <section aria-labelledby="slack-drop" className="grid gap-2">
      <h2 id="slack-drop" className="text-sm font-semibold">
        {t('imports:source.dropTitle')}
      </h2>
      <ArchiveDrop
        upload={upload}
        problem={problem}
        maxMb={MAX_ARCHIVE_MB}
        onFiles={start}
        onCancel={() => controller.current?.abort()}
      />
      <p className="text-sm text-fg-muted">{t('nothingYet')}</p>
    </section>
  )
}

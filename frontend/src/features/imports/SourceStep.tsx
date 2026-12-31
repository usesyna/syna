import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowRight } from 'lucide-react'
import { Link, useNavigate } from 'react-router'
import { isAbort } from '@/api/upload'
import { isAdminRole } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { atlassianPaths } from '@/features/atlassianImport/paths'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useCreateImport } from './api'
import { ArchiveDrop } from './ArchiveDrop'
import type { Upload } from './ArchiveDrop'
import type { ImportFormat } from './api'
import { importPaths } from './paths'
import { importErrorMessage } from './codes'

/** The server's default; a larger archive is refused there, with the same sentence. */
const MAX_ARCHIVE_MB = 500

const FORMATS: ImportFormat[] = ['notion', 'obsidian']

interface SourceStepProps {
  workspaceSlug: string
  project: Project
  initialSource: ImportFormat
  /** A page of the project to import into, from the pages menu. */
  parentPageId: string | null
}

/** Step one: say where the notes come from, how to export them, and drop the zip. */
export function SourceStep({
  workspaceSlug,
  project,
  initialSource,
  parentPageId,
}: SourceStepProps) {
  const { t } = useTranslation('imports')
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const create = useCreateImport()
  const controller = useRef<AbortController | null>(null)
  const [source, setSource] = useState<ImportFormat>(initialSource)
  const [upload, setUpload] = useState<Upload>({ phase: 'idle' })
  const [problem, setProblem] = useState<string | null>(null)

  const busy = upload.phase !== 'idle'
  function start(files: File[]) {
    if (busy) return
    const file = files[0]
    if (!file) return
    setProblem(null)
    if (!/\.zip$/i.test(file.name)) {
      setProblem(t('source.notZip', { name: file.name, source: t(`source.${source}.name`) }))
      return
    }
    if (file.size > MAX_ARCHIVE_MB * 1024 * 1024) {
      setProblem(t('source.tooLarge', { name: file.name, mb: MAX_ARCHIVE_MB }))
      return
    }
    const abort = new AbortController()
    controller.current = abort
    setUpload({ phase: 'sending', file, fraction: 0 })
    create.mutate(
      {
        projectId: project.id,
        file,
        format: source,
        parentPageId,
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
        onSuccess: (created) =>
          void navigate(importPaths.run(workspaceSlug, project.slug, created.id), {
            replace: true,
          }),
        onError: (error) => {
          setUpload({ phase: 'idle' })
          if (!isAbort(error)) setProblem(importErrorMessage(error))
        },
      },
    )
    if (files.length > 1) setProblem(t('source.several', { name: file.name }))
  }

  return (
    <div className="grid gap-8">
      <ChoiceList
        legend={t('source.legend')}
        value={source}
        onValueChange={(next) => {
          setSource(next)
          setProblem(null)
        }}
        choices={FORMATS.map((format) => ({
          value: format,
          label: t(`source.${format}.name`),
          description: t(`source.${format}.about`),
        }))}
      />
      {isAdminRole(workspace.role) && workspace.kind !== 'personal' ? (
        <WholeSite to={atlassianPaths.start(workspaceSlug, project.slug)} />
      ) : null}

      <section aria-labelledby="how-to-export" className="grid gap-2">
        <h2 id="how-to-export" className="text-sm font-semibold">
          {t('source.howTitle', { source: t(`source.${source}.name`) })}
        </h2>
        <ol className="grid gap-2 text-sm text-fg-muted">
          {([1, 2, 3] as const).map((index) => (
            <li key={index} className="flex gap-3">
              <span
                aria-hidden
                className="mt-px grid size-5 shrink-0 place-items-center rounded-full bg-muted text-2xs font-bold text-fg-muted tabular-nums"
              >
                {index}
              </span>
              <span className="min-w-0 pt-px">{t(`source.${source}.step${index}`)}</span>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="drop-zip" className="grid gap-2">
        <h2 id="drop-zip" className="text-sm font-semibold">
          {t('source.dropTitle')}
        </h2>
        <ArchiveDrop
          upload={upload}
          problem={problem}
          maxMb={MAX_ARCHIVE_MB}
          onFiles={start}
          onCancel={() => controller.current?.abort()}
        />
      </section>
    </div>
  )
}

/** Confluence and Jira come in whole, with their projects and who reads them: a page of its own. */
function WholeSite({ to }: { to: string }) {
  const { t } = useTranslation('imports')
  return (
    <Link
      to={to}
      className="-mt-5 flex items-center gap-3 rounded-md border border-border px-4 py-3 transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
    >
      <span className="min-w-0 flex-1">
        <span className="block font-medium">{t('source.atlassian.name')}</span>
        <span className="block text-sm text-fg-muted">{t('source.atlassian.about')}</span>
      </span>
      <ArrowRight aria-hidden className="size-4 shrink-0 text-fg-subtle" />
    </Link>
  )
}

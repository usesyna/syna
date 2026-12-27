import { FileText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels } from '@/api/hooks'
import type { Project } from '@/api/hooks'
import { levelName, LevelTag } from '@/components/LevelTag'
import { iconSm } from '@/components/ui/icon'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { kindOfName } from '@/features/files/limits'
import { canEditIn } from '@/features/pages/roles'
import { pagePaths } from '@/features/pages/paths'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { paths } from '@/lib/paths'
import { serverOrigin } from '@/lib/server'
import { fileContentUrl, useRaiseFileLevel } from './api'
import type { FileDetail, ProjectFile } from './api'
import { formatFullDate, UploaderMark, useBytes, useUploaderName } from './marks'

/** "PDF · 12 pages · 2.4 MB": what the file is, under its name. */
export function useFileMeta() {
  const { t } = useTranslation('files')
  const bytes = useBytes()
  return (file: ProjectFile) =>
    [
      t(`kind.${kindOfName(file.name)}`),
      file.extraction?.page_count ? t('detail.pages', { count: file.extraction.page_count }) : null,
      bytes(file.size_bytes),
    ]
      .filter(Boolean)
      .join(' · ')
}

/** The level a file is kept at, by its rank, as the workspace names it. */
export function FileLevel({ rank, className }: { rank: number; className?: string }) {
  const workspace = useCurrentWorkspace()
  const personal = useIsPersonal()
  const level = useLevels(personal ? undefined : workspace.id).data?.find(
    (item) => item.rank === rank,
  )
  return level ? <LevelTag level={level} className={className} /> : null
}

const sectionTitle = 'mb-1.5 text-xs font-semibold text-fg-subtle'

/** The pages the reader can open that show the file. */
export function UsedIn({
  project,
  file,
  detail,
  loading,
}: {
  project: Project
  file: ProjectFile
  detail: FileDetail | undefined
  loading: boolean
}) {
  const { t } = useTranslation('files')
  const workspace = useCurrentWorkspace()
  const pages = detail?.pages ?? []
  const readable = file.extraction?.state === 'done'
  return (
    <section>
      <h4 className={sectionTitle}>{t('library.detail.usedIn')}</h4>
      {loading && file.used_in.count > 0 ? (
        <div className="grid gap-2 py-1">
          <Skeleton className="w-3/5" />
          <Skeleton className="w-2/5" />
        </div>
      ) : pages.length ? (
        <ul className="-mx-2 grid">
          {pages.map((page) => (
            <li key={page.id}>
              <Link
                to={pagePaths.page(workspace.slug, project.slug, page.id)}
                className="flex h-8 items-center gap-2 rounded-sm px-2 text-sm text-fg transition-colors duration-(--duration-fast) hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
              >
                {page.icon ? (
                  <span aria-hidden className="grid size-3.5 place-items-center text-sm">
                    {page.icon}
                  </span>
                ) : (
                  <FileText aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
                )}
                <span className="min-w-0 flex-1 truncate">
                  {page.title || t('library.untitled')}
                </span>
              </Link>
            </li>
          ))}
          {detail && detail.page_count > pages.length ? (
            <li className="px-2 pt-1 text-xs text-fg-subtle">
              {t('library.detail.morePages', { count: detail.page_count - pages.length })}
            </li>
          ) : null}
        </ul>
      ) : (
        <p className="text-sm text-fg-muted">
          {readable ? t('library.detail.noPageRead') : t('library.detail.noPage')}
        </p>
      )}
    </section>
  )
}

function RaiseFileLevel({ project, file }: { project: Project; file: ProjectFile }) {
  const { t } = useTranslation('files')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id).data ?? []
  const higher = levels.filter(
    (level) => level.rank > file.level_rank && level.rank <= workspace.clearance_rank,
  )
  const raise = useRaiseFileLevel(project.id)
  const toast = useToast()
  if (!higher.length) return null
  return (
    <Select
      aria-label={t('library.detail.raiseLevel')}
      value=""
      disabled={raise.isPending}
      onChange={(event) =>
        raise.mutate(
          { fileId: file.id, rank: Number(event.target.value) },
          { onError: (error) => toast({ tone: 'error', title: errorMessage(error) }) },
        )
      }
    >
      <option value="" disabled>
        {t('library.detail.raiseLevel')}
      </option>
      {higher.map((level) => (
        <option key={level.rank} value={level.rank}>
          {levelName(level, tCommon)}
        </option>
      ))}
    </Select>
  )
}

/** Who uploaded, when, and who can read it. */
export function FileFacts({ project, file }: { project: Project; file: ProjectFile }) {
  const { t, i18n } = useTranslation('files')
  const name = useUploaderName()
  const personal = useIsPersonal()
  return (
    <section>
      <h4 className={sectionTitle}>{t('library.detail.details')}</h4>
      <dl className="grid grid-cols-[6rem_minmax(0,1fr)] gap-x-2.5 gap-y-1.5 text-sm">
        <dt className="text-fg-subtle">{t('library.detail.uploadedBy')}</dt>
        <dd className="flex min-w-0 items-center gap-1.5">
          <UploaderMark uploader={file.uploader} />
          <span className="truncate">{name(file.uploader, true)}</span>
        </dd>
        <dt className="text-fg-subtle">{t('library.detail.date')}</dt>
        <dd className="tabular-nums">{formatFullDate(file.created_at, i18n.language)}</dd>
        {personal ? null : (
          <>
            <dt className="text-fg-subtle">{t('library.detail.readers')}</dt>
            <dd className="flex min-w-0 flex-wrap items-center gap-1.5">
              <FileLevel rank={file.level_rank} />
              <span className="text-xs text-fg-subtle">
                {file.level_rank === project.default_level_rank
                  ? t('library.detail.levelSame')
                  : file.level_rank > project.default_level_rank
                    ? t('library.detail.levelNarrower')
                    : t('library.detail.levelWider')}
              </span>
              {canEditIn(project) && !file.trashed_at && file.origin !== 'import' ? (
                <RaiseFileLevel project={project} file={file} />
              ) : null}
            </dd>
          </>
        )}
        {file.trashed_at && file.purge_at ? (
          <>
            <dt className="text-fg-subtle">{t('library.detail.purge')}</dt>
            <dd className="tabular-nums">{formatFullDate(file.purge_at, i18n.language)}</dd>
          </>
        ) : null}
      </dl>
    </section>
  )
}

/** Copy the address of files, and download one: the actions any reader has. */
export function useShareActions(project: Project) {
  const { t } = useTranslation('files')
  const workspace = useCurrentWorkspace()
  const toast = useToast()
  const copyLinks = (files: ProjectFile[]) => {
    if (!files.length) return
    // A file in the trash is found only there: its link says so.
    const links = files.map(
      (file) =>
        `${serverOrigin}${paths.projectFile(workspace.slug, project.slug, file.id)}${
          file.trashed_at ? '?state=trash' : ''
        }`,
    )
    void navigator.clipboard?.writeText(links.join('\n')).then(
      () =>
        toast({
          title: t('library.actions.linkCopied', { count: files.length }),
          description: t('library.actions.linkHint', { project: project.name }),
        }),
      () => toast({ tone: 'error', title: t('library.actions.copyFailed') }),
    )
  }
  // The bytes of a file in the trash are not served until it is restored.
  const canDownload = (file: ProjectFile) => !file.trashed_at
  const download = (file: ProjectFile) => {
    if (!canDownload(file)) return
    const anchor = document.createElement('a')
    anchor.href = fileContentUrl(file)
    anchor.download = file.name
    anchor.rel = 'noopener'
    document.body.append(anchor)
    anchor.click()
    anchor.remove()
  }
  return { copyLinks, download, canDownload }
}

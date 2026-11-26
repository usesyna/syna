import { FileText, Link2 } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Project } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { pagePaths } from '@/features/pages/paths'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import type { ProjectFile } from './api'
import { useBytes } from './marks'
import { Thumbnail } from './Thumbnail'

/** Several files chosen: a mosaic of them, how much they weigh and the pages they are in. */
export function SelectionSummary({
  files,
  project,
  onCopyLinks,
}: {
  files: ProjectFile[]
  project: Project
  onCopyLinks: () => void
}) {
  const { t } = useTranslation('files')
  const workspace = useCurrentWorkspace()
  const bytes = useBytes()
  const total = files.reduce((sum, file) => sum + file.size_bytes, 0)
  const unused = files.filter((file) => !file.used_in.count).length
  // Each file names the page that shows it first: enough to say where the choice is used.
  const pages = new Map<string, { title: string; count: number }>()
  for (const file of files) {
    const first = file.used_in.first
    if (!first) continue
    const entry = pages.get(first.id) ?? { title: first.title, count: 0 }
    entry.count += 1
    pages.set(first.id, entry)
  }
  return (
    <div className="anim-fade">
      <div aria-hidden className="grid grid-cols-4 gap-1.5">
        {files.slice(0, 12).map((file) => (
          <span
            key={file.id}
            className="block aspect-4/3 overflow-hidden rounded-xs bg-subtle shadow-[inset_0_0_0_1px_var(--color-border)]"
          >
            <Thumbnail file={file} size="film" />
          </span>
        ))}
      </div>
      <h2 className="mt-3.5 font-display text-xl leading-tight font-semibold tracking-heading">
        {t('library.bulk.count', { count: files.length, formatted: files.length })}
      </h2>
      <p className="mt-0.5 text-xs text-fg-subtle tabular-nums">
        {bytes(total)} · {t('library.multi.unused', { count: unused })}
      </p>
      <div className="mt-3.5 flex flex-wrap gap-1.5">
        <Button size="sm" onClick={onCopyLinks}>
          <Link2 aria-hidden />
          {t('library.bulk.copyLinks', { count: files.length })}
        </Button>
      </div>
      <h3 className="mt-5 mb-1.5 text-xs font-semibold text-fg-subtle">
        {t('library.multi.usedIn')}
      </h3>
      {pages.size ? (
        <ul className="-mx-2 grid">
          {[...pages].map(([id, page]) => (
            <li key={id}>
              <Link
                to={pagePaths.page(workspace.slug, project.slug, id)}
                className="flex h-8 items-center gap-2 rounded-sm px-2 text-sm text-fg hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
              >
                <FileText aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
                <span className="min-w-0 flex-1 truncate">
                  {page.title || t('library.untitled')}
                </span>
                <span className="text-xs text-fg-subtle tabular-nums">
                  {t('library.multi.files', { count: page.count })}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-fg-muted">{t('library.multi.none')}</p>
      )}
    </div>
  )
}

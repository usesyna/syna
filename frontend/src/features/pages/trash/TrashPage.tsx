import { Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useParams } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useLevels, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { LoadError } from '@/components/LoadError'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { DotSeparator } from '@/components/ui/Citation'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { NotFoundPage } from '@/features/shell/NotFoundPage'
import { useWhiteboardTrash } from '@/features/whiteboards/api'
import type { TrashedWhiteboard } from '@/features/whiteboards/api'
import {
  PurgeWhiteboardDialog,
  WhiteboardTrashRow,
} from '@/features/whiteboards/trash/WhiteboardTrashRow'
import { restoreFailure, useRestoreTrashedRows } from '@/features/databases/bulkRestore'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { usePurgePage, useRestorePage, useTrash } from '../api'
import type { TrashedPage } from '../api'
import { PageIcon } from '../PageIcon'
import { pagePaths } from '../paths'
import { fullDate, shortDate, timeAgo } from '../time'

/** /w/:workspace/p/:project/trash */
export function TrashPage() {
  const { t } = useTranslation('pages')
  const { project: slug } = useParams()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const project = projects.data?.find((item) => item.slug === slug)
  usePageTitle(
    ...(project
      ? [{ label: project.name, href: paths.project(workspace.slug, project.slug) }]
      : []),
    t('trash.title'),
  )

  if (projects.isPending) return <TrashSkeleton />
  if (projects.isError) return <LoadError error={projects.error} onRetry={projects.refetch} />
  if (!project) return <NotFoundPage />
  return <ProjectTrash workspace={workspace} project={project} />
}

function ProjectTrash({ workspace, project }: { workspace: Workspace; project: Project }) {
  const { t } = useTranslation('pages')
  const { t: tDb } = useTranslation('databases')
  const pages = useTrash(project.id)
  const boards = useWhiteboardTrash(project.id)
  const projectHref = paths.project(workspace.slug, project.slug)
  const canPurge = isAdminRole(project.role)
  const [purging, setPurging] = useState<TrashedPage | null>(null)
  const [purgingBoard, setPurgingBoard] = useState<TrashedWhiteboard | null>(null)
  const [selected, setSelected] = useState<Set<string>>(() => new Set())
  // Pages and whiteboards together, the most recently trashed first.
  const trash = pages.isError ? pages : boards.isError ? boards : pages.isPending ? pages : boards
  const items = [
    ...(pages.data ?? []).map((page) => ({ kind: 'page' as const, page, at: page.trashed_at })),
    ...(boards.data ?? []).map((board) => ({
      kind: 'board' as const,
      board,
      at: board.trashed_at,
    })),
  ].sort((a, b) => b.at.localeCompare(a.at))

  // Rows of databases can be restored together; they are the ones with a checkbox.
  const rowIds = (pages.data ?? []).filter((page) => page.kind === 'row').map((page) => page.id)
  const chosen = rowIds.filter((id) => selected.has(id))

  let content
  if (trash.isPending) {
    content = <TrashSkeleton inline />
  } else if (trash.isError) {
    content = isApiError(trash.error, 403) ? (
      <EmptyState
        icon={Trash2}
        titleAs="h2"
        title={t('trash.forbiddenTitle')}
        description={t('trash.forbidden')}
        actions={
          <Button asChild>
            <Link to={projectHref}>{t('trash.back', { project: project.name })}</Link>
          </Button>
        }
      />
    ) : (
      <LoadError error={trash.error} onRetry={trash.refetch} className="p-0" />
    )
  } else if (items.length === 0) {
    content = (
      <EmptyState
        icon={Trash2}
        titleAs="h2"
        title={t('trash.emptyTitle')}
        description={t('trash.emptyBody')}
        actions={
          <Button asChild>
            <Link to={projectHref}>{t('trash.back', { project: project.name })}</Link>
          </Button>
        }
      />
    )
  } else {
    content = (
      <ul aria-label={t('trash.listLabel')} className="border-y border-border">
        {items.map((item) =>
          item.kind === 'page' ? (
            <TrashRow
              key={item.page.id}
              workspace={workspace}
              project={project}
              page={item.page}
              canPurge={canPurge}
              onPurge={() => setPurging(item.page)}
              selection={
                rowIds.length
                  ? item.page.kind === 'row'
                    ? {
                        checked: selected.has(item.page.id),
                        onChange: (checked) =>
                          setSelected((current) => {
                            const next = new Set(current)
                            if (checked) next.add(item.page.id)
                            else next.delete(item.page.id)
                            return next
                          }),
                      }
                    : 'none'
                  : undefined
              }
            />
          ) : (
            <WhiteboardTrashRow
              key={item.board.id}
              workspace={workspace}
              project={project}
              board={item.board}
              canPurge={canPurge}
              onPurge={() => setPurgingBoard(item.board)}
            />
          ),
        )}
      </ul>
    )
  }

  return (
    <Page
      eyebrow={
        <Link to={projectHref} className="hover:text-fg">
          {project.name}
        </Link>
      }
      title={t('trash.title')}
      lead={t('trash.lead')}
    >
      {content}
      {chosen.length ? (
        <RowsRestoreBar ids={chosen} onDone={() => setSelected(new Set())} />
      ) : rowIds.length > 1 ? (
        <p className="mt-3">
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set(rowIds))}>
            {tDb('trash.selectRows', { count: rowIds.length })}
          </Button>
        </p>
      ) : null}
      {purging ? <PurgeDialog page={purging} onClose={() => setPurging(null)} /> : null}
      {purgingBoard ? (
        <PurgeWhiteboardDialog board={purgingBoard} onClose={() => setPurgingBoard(null)} />
      ) : null}
    </Page>
  )
}

function TrashRow({
  workspace,
  project,
  page,
  canPurge,
  onPurge,
  selection,
}: {
  workspace: Workspace
  project: Project
  page: TrashedPage
  canPurge: boolean
  onPurge: () => void
  /** A checkbox for rows of databases, which can be restored together; `none` keeps the others aligned. */
  selection?: { checked: boolean; onChange: (checked: boolean) => void } | 'none'
}) {
  const { t, i18n } = useTranslation('pages')
  const { t: tDb } = useTranslation('databases')
  const notify = useToast()
  const navigate = useNavigate()
  const levels = useLevels(workspace.id)
  const restore = useRestorePage()
  const title = page.title || t('untitled')
  const level = levels.data?.find((item) => item.rank === page.level_rank)
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-border py-3 last:border-b-0">
      {selection === 'none' ? (
        <span aria-hidden className="size-4 shrink-0" />
      ) : selection ? (
        <Checkbox
          aria-label={tDb('trash.selectLabel', { title })}
          checked={selection.checked}
          onCheckedChange={(value) => selection.onChange(value === true)}
        />
      ) : null}
      <PageIcon kind={page.kind} icon={page.icon} className="text-fg-subtle" />
      <div className="grid min-w-0 flex-1 basis-60 gap-0.5">
        <span className="flex min-w-0 items-center gap-2">
          <span className={page.title ? 'truncate font-semibold' : 'truncate text-fg-subtle'}>
            {title}
          </span>
          {level && workspace.kind !== 'personal' ? <LevelTag level={level} /> : null}
        </span>
        <span className="text-xs text-fg-subtle">
          <span title={fullDate(page.trashed_at, i18n.language)}>
            {t('trash.trashedAgo', { time: timeAgo(page.trashed_at, i18n.language) })}
          </span>
          <DotSeparator className="mx-1.5 align-middle" />
          <span title={fullDate(page.purge_at, i18n.language)}>
            {t('trash.purgedOn', { date: shortDate(page.purge_at, i18n.language) })}
          </span>
        </span>
      </div>
      <div className="flex gap-2">
        <Button
          size="sm"
          loading={restore.isPending}
          aria-label={t('trash.restoreLabel', { title })}
          onClick={() =>
            restore.mutate(page.id, {
              onSuccess: () =>
                notify({
                  title: t('trash.restored', { title }),
                  action: {
                    label: t('trash.open'),
                    onClick: () =>
                      void navigate(pagePaths.page(workspace.slug, project.slug, page.id)),
                  },
                }),
              onError: (error) =>
                notify({
                  tone: 'error',
                  title: t('trash.restoreFailed'),
                  description: errorMessage(error),
                }),
            })
          }
        >
          {t('trash.restore')}
        </Button>
        {canPurge ? (
          <Button
            size="sm"
            variant="ghost"
            aria-label={t('trash.purgeLabel', { title })}
            onClick={onPurge}
            className="text-danger-text hover:not-disabled:text-danger-text"
          >
            {t('trash.purge')}
          </Button>
        ) : null}
      </div>
    </li>
  )
}

/** Restores the rows chosen in the list together, all or none, and says why when it cannot. */
function RowsRestoreBar({ ids, onDone }: { ids: string[]; onDone: () => void }) {
  const { t } = useTranslation('databases')
  const notify = useToast()
  const restore = useRestoreTrashedRows()
  return (
    <div
      role="toolbar"
      aria-label={t('trash.selection', { count: ids.length })}
      className="fixed bottom-[calc(var(--space-6)+var(--bottom-inset))] left-1/2 z-40 flex -translate-x-1/2 items-center gap-1 glass rounded-lg py-1 pr-1 pl-3 text-sm motion-safe:animate-[db-rise_var(--duration-base)_var(--ease-out)]"
    >
      <span className="mr-2 font-semibold tabular-nums">
        {t('trash.selected', { count: ids.length })}
      </span>
      <Button
        size="sm"
        loading={restore.isPending}
        onClick={() =>
          // The list drops the rows as they come back, and this bar with them: say it from the promise.
          void restore.mutateAsync(ids).then(
            (count) => {
              notify({ title: t('rows.restored', { count }) })
              onDone()
            },
            (error: unknown) =>
              notify({
                tone: 'error',
                title: t('errors.restoreRows'),
                description: restoreFailure(error, t),
              }),
          )
        }
      >
        {t('trash.restoreRows')}
      </Button>
      <Button size="sm" variant="ghost" onClick={onDone}>
        {t('trash.clear')}
      </Button>
    </div>
  )
}

function PurgeDialog({ page, onClose }: { page: TrashedPage; onClose: () => void }) {
  const { t } = useTranslation('pages')
  const notify = useToast()
  const purge = usePurgePage()
  const title = page.title || t('untitled')
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent>
        <DialogHeader title={t('purge.title', { title })} />
        <DialogBody>
          <DialogDescription>{t('purge.body')}</DialogDescription>
          <p>{t('purge.final')}</p>
          {purge.isError ? <FormAlert>{errorMessage(purge.error)}</FormAlert> : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('purge.cancel')}</Button>
          </DialogClose>
          <Button
            variant="destructive"
            loading={purge.isPending}
            onClick={() =>
              purge.mutate(page.id, {
                onSuccess: () => {
                  notify({ title: t('purge.done', { title }) })
                  onClose()
                },
              })
            }
          >
            {t('purge.submit')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function TrashSkeleton({ inline = false }: { inline?: boolean }) {
  const { t } = useTranslation('pages')
  const rows = (
    <div aria-busy className="grid gap-4">
      <span className="sr-only">{t('trash.loading')}</span>
      <Skeleton className="w-3/4" />
      <Skeleton className="w-2/3" />
    </div>
  )
  if (inline) return rows
  return <div className="mx-auto w-full max-w-200 px-5 pt-12 sm:px-10">{rows}</div>
}

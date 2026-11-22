import { ArrowUpRight, X } from 'lucide-react'
import { Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe, useProjects } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { useDatabase } from '@/features/databases/api'
import { EmbeddedView } from '@/features/embeds/DatabaseViewBlock'
import { usePage, useRestorePage } from '@/features/pages/api'
import type { PageOut } from '@/features/pages/api'
import { PageReferencesProvider } from '@/features/pages/editor/references'
import type { EditorControls } from '@/features/pages/editor/types'
import { LevelControl } from '@/features/pages/page/LevelControl'
import { TrashedNotice } from '@/features/pages/page/PageNotices'
import { SyncIndicator } from '@/features/pages/page/SyncIndicator'
import { isStopped } from '@/features/pages/page/syncStatus'
import type { SyncStatus } from '@/features/pages/page/syncStatus'
import { TitleField } from '@/features/pages/page/TitleField'
import { uploadAttachment } from '@/features/pages/page/upload'
import { PageIcon } from '@/features/pages/PageIcon'
import { pagePaths } from '@/features/pages/paths'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { useToast } from '@/lib/toast'
import type { CardTarget } from './links'

const CollaborativeEditor = lazyWithRecovery(
  () => import('@/features/pages/editor/CollaborativeEditor'),
)
const RowPageProperties = lazyWithRecovery(() =>
  import('@/features/databases/row/RowProperties').then((module) => ({
    default: module.RowPageProperties,
  })),
)

// Renames, levels and trashing by other people, as on the page itself.
const REFRESH_MS = 20_000

/** Whether a key event comes from something that takes text: Escape leaves it first. */
function typingIn(target: EventTarget | null): HTMLElement | null {
  const element = target as HTMLElement | null
  return element?.closest('[contenteditable="true"], textarea, input') ?? null
}

/**
 * The page or database of a card, opened beside the board: the real page,
 * edited live with everyone else, or the database's first view. The board
 * stays where it was; Escape (once out of the text) or the close button bring
 * it back.
 */
export function CardPeek({
  target,
  workspace,
  onClose,
}: {
  target: CardTarget
  workspace: Workspace
  onClose: () => void
}) {
  const { t } = useTranslation('embeds')
  const { t: tPages } = useTranslation('pages')
  const page = usePage(target.id, { refetchInterval: REFRESH_MS })
  const projects = useProjects(workspace.id)
  const project = projects.data?.find((item) => item.id === page.data?.project_id)
  const panel = useRef<HTMLDivElement>(null)
  const gone = page.isError && (isApiError(page.error, 404) || isApiError(page.error, 403))
  const title = page.data?.title || tPages('untitled')

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key !== 'Escape') return
    const field = typingIn(event.target)
    if (field) {
      // Out of the text first, as the whiteboard over a page does; the next Escape closes.
      event.preventDefault()
      field.blur()
      panel.current?.focus({ preventScroll: true })
      return
    }
    // Unless it only closed a menu or a picker opened here.
    if (event.defaultPrevented) return
    event.preventDefault()
    onClose()
  }

  return (
    <DockedPanel
      label={title}
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <div
        ref={panel}
        tabIndex={-1}
        data-card-peek=""
        className="flex min-h-0 flex-1 flex-col outline-none"
        onKeyDown={onKeyDown}
      >
        <div className="flex h-(--topbar-height) shrink-0 items-center gap-1 border-b border-glass-divider pr-2 pl-3">
          <IconButton
            label={t('cards.close')}
            icon={<X aria-hidden />}
            onClick={onClose}
            shortcut="esc"
          />
          {page.data ? (
            <span className="ml-1 flex min-w-0 items-center gap-1.5 text-sm font-medium text-fg-muted">
              <PageIcon
                kind={page.data.kind}
                icon={page.data.icon}
                className="size-4 text-fg-subtle"
              />
              <span className="truncate">{title}</span>
            </span>
          ) : null}
          <span className="flex-1" />
          {page.data && project && workspace.kind !== 'personal' ? (
            <LevelControl
              workspace={workspace}
              page={page.data}
              canChange={roleCanEdit(page.data.role) && !page.data.trashed_at}
            />
          ) : null}
          {page.data && project ? (
            <Button size="sm" variant="ghost" asChild>
              <Link to={pagePaths.page(workspace.slug, project.slug, page.data.id)}>
                <ArrowUpRight aria-hidden className={iconSm} />
                <span className="hidden sm:inline">{t('cards.openAsPage')}</span>
              </Link>
            </Button>
          ) : null}
        </div>
        {gone ? (
          <div className="p-6">
            <EmptyState titleAs="h2" title={t('cards.goneTitle')} description={t('cards.gone')} />
          </div>
        ) : !page.data || !project ? (
          <div aria-busy className="paper m-2 mt-0 grid gap-4 rounded-lg px-6 pt-8 pb-16 sm:px-10">
            <span className="sr-only">{t('cards.peekLoading')}</span>
            <Skeleton className="h-8 w-2/3" />
            <Skeleton className="mt-4 w-1/2" />
            <Skeleton className="w-2/5" />
          </div>
        ) : page.data.kind === 'database' ? (
          <DatabaseBody workspace={workspace} project={project} databaseId={page.data.id} />
        ) : (
          <PageBody key={page.data.id} workspace={workspace} project={project} page={page.data} />
        )}
      </div>
    </DockedPanel>
  )
}

function PageBody({
  workspace,
  project,
  page,
}: {
  workspace: Workspace
  project: Project
  page: PageOut
}) {
  const { t } = useTranslation('pages')
  const notify = useToast()
  const me = useMe().data!.user
  const restore = useRestorePage()
  const controlsRef = useRef<EditorControls | null>(null)
  const focusWhenReady = useRef(false)
  const [writable, setWritable] = useState(false)
  const [status, setStatus] = useState<SyncStatus>({ kind: 'loading' })
  const onStatus = useCallback((next: SyncStatus) => setStatus(next), [])
  const onPeople = useCallback(() => undefined, [])
  const onReady = useCallback(() => {
    if (!focusWhenReady.current) return
    focusWhenReady.current = false
    controlsRef.current?.focusStart()
  }, [])
  const focusText = () => {
    if (controlsRef.current) controlsRef.current.focusStart()
    else focusWhenReady.current = true
  }
  const levelRef = useRef(page.level_rank)
  useEffect(() => {
    levelRef.current = page.level_rank
  }, [page.level_rank])
  const uploadFile = useCallback(
    async (file: File) => {
      try {
        return await uploadAttachment(
          file,
          page.project_id,
          levelRef.current,
          () => undefined,
          page.id,
        )
      } catch (error) {
        notify({
          tone: 'error',
          title: t('upload.failed', { name: file.name }),
          description: errorMessage(error),
        })
        throw error
      }
    },
    [page.project_id, page.id, notify, t],
  )
  const trashed = page.trashed_at !== null
  const mayEdit = roleCanEdit(page.role)
  const editable = mayEdit && !trashed && !isStopped(status)

  return (
    <div className="paper m-2 mt-0 min-h-0 flex-1 overflow-y-auto rounded-lg px-6 pt-8 pb-16 sm:px-10">
      {page.icon ? (
        <span aria-hidden className="mb-2 block text-4xl leading-none">
          {page.icon}
        </span>
      ) : null}
      <div className="[&_textarea]:text-3xl [&_h1]:text-3xl">
        <TitleField
          page={page}
          editable={editable}
          onEnter={focusText}
          onPendingChange={() => undefined}
        />
      </div>
      <p className="mt-2 text-sm text-fg-subtle">
        <SyncIndicator
          status={status}
          readOnly={!mayEdit || trashed || !writable}
          uploadProgress={null}
        />
      </p>
      {page.kind === 'row' ? (
        <Suspense fallback={null}>
          <RowPageProperties
            workspace={workspace}
            project={project}
            rowId={page.id}
            editable={editable}
          />
        </Suspense>
      ) : null}
      {trashed ? (
        <TrashedNotice
          canRestore={mayEdit}
          restoring={restore.isPending}
          purgeDate=""
          onRestore={() => restore.mutate(page.id)}
        />
      ) : null}
      <PageReferencesProvider
        pageId={page.id}
        workspace={workspace}
        canEdit={mayEdit && !trashed && writable}
      >
        <Suspense fallback={<Skeleton className="mt-6 w-3/4" />}>
          <div className="mt-6 text-lg leading-relaxed">
            <CollaborativeEditor
              pageId={page.id}
              user={{ id: me.id, name: me.name }}
              canEdit={mayEdit && !trashed}
              editable={editable}
              onStatus={onStatus}
              onWriteCapability={setWritable}
              onPeople={onPeople}
              controlsRef={controlsRef}
              onReady={onReady}
              uploadFile={uploadFile}
            />
          </div>
        </Suspense>
      </PageReferencesProvider>
    </div>
  )
}

function DatabaseBody({
  workspace,
  project,
  databaseId,
}: {
  workspace: Workspace
  project: Project
  databaseId: string
}) {
  const database = useDatabase(databaseId)
  if (!database.data) {
    return (
      <div aria-busy className="m-2 mt-0 grid gap-3 p-4">
        <Skeleton className="h-5 w-1/3" />
        <Skeleton className="h-40 rounded-lg" />
      </div>
    )
  }
  return (
    <div className="paper m-2 mt-0 min-h-0 flex-1 overflow-y-auto rounded-lg px-4 py-4">
      <EmbeddedView
        blockId={`card:${databaseId}`}
        databaseId={databaseId}
        viewId=""
        editable={false}
        onViewChange={() => undefined}
        onRemove={() => undefined}
        workspace={workspace}
        project={project}
        database={database.data}
        canEditPage={false}
      />
    </div>
  )
}

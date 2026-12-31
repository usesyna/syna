import { useQueryClient } from '@tanstack/react-query'
import { Copy, Ellipsis, ImagePlus, Maximize2, SmilePlus, Trash2, X } from 'lucide-react'
import { Suspense, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { KeptTyping, SavedDocument, useKeepPage } from '@/features/pages/page/OfflinePage'
import { inApp } from '@/lib/server'
import { useAway, useReadOnly } from '@/lib/offline'
import { OpenBesideItem } from '@/features/beside/OpenBesideItem'
import { pagePaths } from '@/features/pages/paths'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { useRealtime } from '@/api/RealtimeProvider'
import { LoadError } from '@/components/LoadError'
import { EmptyState } from '@/components/ui/EmptyState'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Skeleton } from '@/components/ui/Skeleton'
import { pageKeys, usePage, useUpdatePage } from '@/features/pages/api'
import { RowChat, RowChatButton } from '@/features/conversations/view/RowChat'
import type { EditorControls } from '@/features/pages/editor/types'
import { IconPicker } from '@/features/pages/IconPicker'
import { CoverPicker, PageCover } from '@/features/pages/page/Cover'
import { PageBody } from '@/features/pages/page/PageBody'
import { LevelControl } from '@/features/pages/page/LevelControl'
import { PageDisplayMenu } from '@/features/pages/page/PageDisplayMenu'
import { PageSections } from '@/features/pages/page/PageSections'
import { PageSummary } from '@/features/pages/page/PageSummary'
import { SyncIndicator } from '@/features/pages/page/SyncIndicator'
import { isStopped } from '@/features/pages/page/syncStatus'
import type { SyncStatus } from '@/features/pages/page/syncStatus'
import { useTitleFocus } from '@/features/pages/page/holdTyping'
import { TitleField } from '@/features/pages/page/TitleField'
import { uploadAttachment } from '@/features/pages/page/upload'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useHistoryShortcut } from '@/lib/historyShortcut'
import { databaseKeys, invalidateRows, useRow } from '../api'
import { databaseUndoScope, useDatabaseContext } from '../context'
import { CarryOverDialog, CarryOverItem } from './CarryOverItem'
import { SaveAsTemplateItem } from '../templates/SaveAsTemplateItem'
import { RowPast } from './RowPast'
import { RowProperties } from './RowProperties'

import { RowNavigation } from './RowNavigation'
import type { RowSurfaceProps } from './RowSurface'

/** A row's document and controls in the side or centre host. */
export default function RowPeek({
  rowId,
  mode,
  position,
  onStep,
  onClose,
}: Omit<RowSurfaceProps, 'userId'>) {
  const { t } = useTranslation('databases')
  const { workspace, project, database, openRow, actions } = useDatabaseContext()
  const queryClient = useQueryClient()
  const notify = useToast()
  const me = useMe().data!.user
  const row = useRow(rowId)
  const page = usePage(rowId)
  // A row as a summary: the warning and its sources, as on its page.
  const [editingSources, setEditingSources] = useState(false)
  const updatePage = useUpdatePage()
  useRealtime<{ database_id: string; row_id: string }>('page.renamed', (event) => {
    if (event.database_id !== database.id || event.row_id !== rowId) return
    void queryClient.invalidateQueries({ queryKey: pageKeys.page(rowId), exact: true })
    void queryClient.invalidateQueries({ queryKey: databaseKeys.row(rowId), exact: true })
    void invalidateRows(queryClient, database.id)
  })
  const controlsRef = useRef<EditorControls | null>(null)
  const [writable, setWritable] = useState(false)
  const [status, setStatus] = useState<SyncStatus>({ kind: 'loading' })
  const [bodyHidden, setBodyHidden] = useState(false)
  const [titlePending, setTitlePending] = useState(false)
  const onStatus = useCallback((next: SyncStatus) => setStatus(next), [])
  const lost = useAway() !== null
  const unsent = useRef<Uint8Array[]>([])
  const [met, setMet] = useState(false)
  if (!met && (status.kind === 'saved' || status.kind === 'saving')) setMet(true)
  useKeepPage(rowId, status.kind === 'saved')
  const onPeople = useCallback(() => undefined, [])
  const [coverOpen, setCoverOpen] = useState(false)
  const frame = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    // Another row in the side panel: the control that had focus went with the previous one.
    const element = frame.current
    const active = document.activeElement
    if (mode !== 'side' || !element) return
    if (active === document.body || active === element.closest('aside')) {
      element.focus({ preventScroll: true })
    }
  }, [mode])
  const levelRef = useRef(0)
  const level = page.data?.level_rank ?? 0
  useEffect(() => {
    levelRef.current = level
  }, [level])
  const uploadFile = useCallback(
    async (file: File) => {
      try {
        return await uploadAttachment(
          file,
          database.project_id,
          levelRef.current,
          () => undefined,
          rowId,
        )
      } catch (error) {
        notify({
          tone: 'error',
          title: t('files.failed', { name: file.name }),
          description: errorMessage(error),
        })
        throw error
      }
    },
    [database.project_id, rowId, notify, t],
  )

  const away = useReadOnly()
  const mayEdit = Boolean(page.data && roleCanEdit(page.data.role) && !page.data.trashed_at)
  const editable = mayEdit && !away
  const gone =
    (row.data && row.data.database_id !== database.id) ||
    (row.isError && (isApiError(row.error, 404) || isApiError(row.error, 403))) ||
    (page.isError && (isApiError(page.error, 404) || isApiError(page.error, 403)))
  const [chatOpen, setChatOpen] = useState(false)
  const [carrying, setCarrying] = useState(false)
  const chats = Boolean(
    !gone &&
    page.data &&
    !page.data.private &&
    !page.data.trashed_at &&
    workspace.kind !== 'personal',
  )
  const { requestFocus, onEditorReady } = useTitleFocus(editable && !isStopped(status))

  useHistoryShortcut(databaseUndoScope(database.id), actions.historyAction, {
    enabled: editable && !gone,
  })

  const navigation = <RowNavigation position={position} onStep={onStep} showPosition />
  const closeButton = (
    <IconButton
      size="sm"
      label={t('row.close')}
      icon={<X aria-hidden />}
      onClick={onClose}
      shortcut="esc"
    />
  )
  const expand = () => openRow({ id: rowId }, 'page')
  const saveStatus = titlePending && status.kind === 'saved' ? { kind: 'saving' as const } : status
  const headerAction =
    'text-fg-subtle opacity-0 transition-opacity duration-(--duration-fast) group-hover/row-header:opacity-100 group-focus-within/row-header:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100'

  return (
    <div
      ref={frame}
      tabIndex={-1}
      data-row-peek=""
      data-undo-scope={databaseUndoScope(database.id)}
      className="flex min-h-0 flex-1 flex-col outline-none"
    >
      <div className="flex h-(--topbar-height) shrink-0 items-center gap-0.5 border-b border-border px-2">
        {mode === 'side' ? (
          <>
            {closeButton}
            <IconButton
              size="sm"
              label={t('rows.openPage')}
              icon={<Maximize2 aria-hidden />}
              onClick={expand}
            />
            <span className="mx-1 h-4 w-px bg-border" />
          </>
        ) : null}
        {navigation}
        <span className="flex-1" />
        <span className="px-1 text-xs whitespace-nowrap text-fg-subtle">
          <SyncIndicator
            status={saveStatus}
            readOnly={!editable || !writable}
            uploadProgress={null}
          />
        </span>
        {mode === 'center' ? (
          <Button size="sm" variant="ghost" onClick={expand}>
            <Maximize2 aria-hidden className="size-3.5" />
            {t('rows.openPage')}
          </Button>
        ) : null}
        {chats ? (
          <RowChatButton rowId={rowId} open={chatOpen} onToggle={() => setChatOpen(!chatOpen)} />
        ) : null}
        {!gone && !page.isError && !row.isError && page.data && workspace.kind !== 'personal' ? (
          <LevelControl workspace={workspace} page={page.data} canChange={editable} />
        ) : null}
        {!gone && editable && page.data && row.data ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton size="sm" label={t('row.actions')} icon={<Ellipsis aria-hidden />} />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {project ? (
                <OpenBesideItem path={pagePaths.page(workspace.slug, project.slug, rowId)} />
              ) : null}
              <PageDisplayMenu page={page.data} projectName={project?.name} showWidth={false} />
              <DropdownMenuSeparator />
              {!database.source ? (
                <DropdownMenuItem
                  icon={<Copy aria-hidden />}
                  onSelect={() =>
                    void actions.duplicateRow(row.data!).then((copy) => {
                      if (copy) openRow(copy)
                    })
                  }
                >
                  {t('rows.duplicate')}
                </DropdownMenuItem>
              ) : null}
              <SaveAsTemplateItem
                rowId={row.data.id}
                databaseId={row.data.database_id}
                title={row.data.title}
              />
              <CarryOverItem
                rowId={row.data.id}
                onOpen={() => setTimeout(() => setCarrying(true))}
              />
              {!database.source ? (
                <>
                  <DropdownMenuSeparator />
                  <DropdownMenuItem
                    danger
                    icon={<Trash2 aria-hidden />}
                    onSelect={() => {
                      onClose()
                      void actions.trashRows([row.data!])
                    }}
                  >
                    {t('rows.trash')}
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
        {mode === 'center' ? closeButton : null}
      </div>
      {carrying && row.data ? (
        <CarryOverDialog
          rowId={row.data.id}
          title={row.data.title}
          onClose={() => setCarrying(false)}
        />
      ) : null}
      {chats && chatOpen ? (
        <Suspense fallback={<Skeleton className="m-4 h-24" />}>
          <RowChat rowId={rowId} workspace={workspace} onClose={() => setChatOpen(false)} />
        </Suspense>
      ) : null}
      <div hidden={chats && chatOpen} className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        <article
          className={cn(
            'mx-auto px-6 pt-6 pb-12',
            mode === 'center' && 'max-w-[720px] px-10 pt-8 pb-16',
          )}
        >
          {gone ? (
            <EmptyState titleAs="h2" title={t('row.goneTitle')} description={t('row.gone')} />
          ) : page.isError || row.isError ? (
            <LoadError
              error={page.error ?? row.error}
              onRetry={() => {
                void page.refetch()
                void row.refetch()
              }}
            />
          ) : !page.data || !row.data ? (
            <div aria-busy className="grid gap-4">
              <span className="sr-only">{t('row.loading')}</span>
              <Skeleton className="h-8 w-2/3" />
              <Skeleton className="mt-4 w-1/2" />
              <Skeleton className="w-2/5" />
              <Skeleton className="w-1/3" />
            </div>
          ) : (
            <>
              <PageCover
                page={page.data}
                canEdit={mayEdit}
                open={coverOpen}
                onOpenChange={setCoverOpen}
              />
              <div className="group/row-header relative">
                {editable && (!page.data.icon || !page.data.cover) ? (
                  <div className="flex h-7 items-center gap-0.5">
                    {!page.data.icon ? (
                      <IconPicker
                        value={null}
                        onChange={(icon) => updatePage.mutate({ pageId: rowId, icon })}
                      >
                        <Button size="xs" variant="ghost" className={headerAction}>
                          <SmilePlus aria-hidden className="size-3.5" />
                          {t('row.addIcon')}
                        </Button>
                      </IconPicker>
                    ) : null}
                    {!page.data.cover ? (
                      <CoverPicker page={page.data} open={coverOpen} onOpenChange={setCoverOpen}>
                        <Button size="xs" variant="ghost" className={headerAction}>
                          <ImagePlus aria-hidden className="size-3.5" />
                          {t('row.addCover')}
                        </Button>
                      </CoverPicker>
                    ) : null}
                  </div>
                ) : null}
                {page.data.icon ? (
                  editable ? (
                    <IconPicker
                      value={page.data.icon}
                      onChange={(icon) => updatePage.mutate({ pageId: rowId, icon })}
                    >
                      <button
                        type="button"
                        aria-label={t('row.changeIcon')}
                        className="mb-2 -ml-1 grid min-h-12 min-w-12 cursor-pointer place-items-center rounded-md text-4xl leading-none hover:bg-subtle"
                      >
                        {page.data.icon}
                      </button>
                    </IconPicker>
                  ) : (
                    <span aria-hidden className="mb-2 block text-4xl leading-none">
                      {page.data.icon}
                    </span>
                  )
                ) : null}
                <TitleField
                  page={page.data}
                  editable={editable && !database.source}
                  onEnter={requestFocus}
                  onPendingChange={setTitlePending}
                  className={
                    mode === 'side'
                      ? 'text-[1.5rem] leading-tight font-semibold tracking-heading'
                      : 'text-[1.75rem] leading-tight font-semibold tracking-heading'
                  }
                />
              </div>
              {page.data.trashed_at ? null : (
                <PageSummary
                  page={page.data}
                  workspace={workspace}
                  canEdit={editable}
                  editingSources={editingSources}
                  onEditingSourcesChange={setEditingSources}
                  askingRedo={false}
                  onAskingRedoChange={() => {}}
                />
              )}
              <div className="mt-4 border-b border-border pb-4">
                <RowProperties
                  row={row.data}
                  editable={editable}
                  showAddProperty
                  onBodyHidden={setBodyHidden}
                  ownLayout={page.data.display_overrides?.page_layout}
                  stacked
                />
              </div>
              <KeptTyping pageId={rowId} />
              <PageBody
                offlineUpdates={inApp ? unsent : undefined}
                replacement={
                  lost && !met ? (
                    <SavedDocument
                      pageId={rowId}
                      fallback={<Skeleton className="w-3/4" />}
                      onContentChange={() => {}}
                    />
                  ) : undefined
                }
                workspace={workspace}
                fallback={<Skeleton className="w-3/4" />}
                className={cn(
                  'mt-5 leading-relaxed',
                  mode === 'center' && 'text-lg',
                  bodyHidden && 'hidden',
                )}
                pageId={rowId}
                user={{ id: me.id, name: me.name }}
                canEdit={editable}
                editable={editable}
                onStatus={onStatus}
                onWriteCapability={setWritable}
                onPeople={onPeople}
                controlsRef={controlsRef}
                onReady={onEditorReady}
                uploadFile={uploadFile}
              />
              <PageSections workspace={workspace} page={page.data} />
              <div className="mt-6 empty:hidden">
                <RowPast workspace={workspace} rowId={rowId} />
              </div>
            </>
          )}
        </article>
      </div>
    </div>
  )
}

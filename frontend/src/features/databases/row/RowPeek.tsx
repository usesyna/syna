import { useQueryClient } from '@tanstack/react-query'
import { Copy, Ellipsis, ImagePlus, Maximize2, SmilePlus, Trash2, X } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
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
import { usePage, useUpdatePage } from '@/features/pages/api'
import type { EditorControls } from '@/features/pages/editor/types'
import { IconPicker } from '@/features/pages/IconPicker'
import { CoverPicker, PageCover } from '@/features/pages/page/Cover'
import { PageBody } from '@/features/pages/page/PageBody'
import { LevelControl } from '@/features/pages/page/LevelControl'
import { PageDisplayMenu } from '@/features/pages/page/PageDisplayMenu'
import { PageSections } from '@/features/pages/page/PageSections'
import { useProjectScope } from '@/features/projects/scope'
import { SyncIndicator } from '@/features/pages/page/SyncIndicator'
import type { SyncStatus } from '@/features/pages/page/syncStatus'
import { TitleField } from '@/features/pages/page/TitleField'
import { uploadAttachment } from '@/features/pages/page/upload'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { patchRow, useRow } from '../api'
import { useDatabaseContext } from '../context'
import { RowProperties } from './RowProperties'

import { RowHost } from './RowHost'
import { RowNavigation } from './RowNavigation'
import { useRowKeys } from './navigation'
import type { RowPosition } from './navigation'

interface RowPeekProps {
  userId: string
  rowId: string
  mode: 'side' | 'center'
  position: RowPosition
  onStep: (direction: -1 | 1) => void
  onClose: () => void
}

export function RowPeek({ userId, ...props }: RowPeekProps) {
  const { mode, rowId, onStep, onClose } = props
  useRowKeys({ active: true, step: onStep, close: mode === 'side' ? onClose : undefined })
  return (
    <RowHost mode={mode} userId={userId} onClose={onClose}>
      <RowPeekDocument key={rowId} {...props} />
    </RowHost>
  )
}

/** A row's document and controls in the side or centre host. */
function RowPeekDocument({ rowId, mode, position, onStep, onClose }: Omit<RowPeekProps, 'userId'>) {
  const { t } = useTranslation('databases')
  const { workspace, database, openRow, actions } = useDatabaseContext()
  const queryClient = useQueryClient()
  const notify = useToast()
  const me = useMe().data!.user
  const row = useRow(rowId)
  const page = usePage(rowId)
  const updatePage = useUpdatePage()
  const project = useProjectScope()
  const controlsRef = useRef<EditorControls | null>(null)
  // Enter in the title before the editor has loaded still lands in the text.
  const focusWhenReady = useRef(false)
  const onReady = useCallback(() => {
    if (!focusWhenReady.current) return
    focusWhenReady.current = false
    controlsRef.current?.focusStart()
  }, [])
  const focusText = () => {
    if (controlsRef.current) controlsRef.current.focusStart()
    else focusWhenReady.current = true
  }
  const [writable, setWritable] = useState(false)
  const [status, setStatus] = useState<SyncStatus>({ kind: 'loading' })
  const [titlePending, setTitlePending] = useState(false)
  const onStatus = useCallback((next: SyncStatus) => setStatus(next), [])
  const onPeople = useCallback(() => undefined, [])
  const [coverOpen, setCoverOpen] = useState(false)
  const frame = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    // The dialog focuses itself after its focus scope starts listening.
    if (mode === 'side') frame.current?.focus({ preventScroll: true })
  }, [mode])
  const levelRef = useRef(0)
  const level = page.data?.level_rank ?? 0
  useEffect(() => {
    levelRef.current = level
  }, [level])
  const uploadFile = useCallback(
    async (file: File) => {
      try {
        return await uploadAttachment(file, database.project_id, levelRef.current, () => undefined)
      } catch (error) {
        notify({
          tone: 'error',
          title: t('files.failed', { name: file.name }),
          description: errorMessage(error),
        })
        throw error
      }
    },
    [database.project_id, notify, t],
  )

  // A rename in the peek shows in the view at once.
  const title = page.data?.title
  const icon = page.data?.icon
  useEffect(() => {
    if (title === undefined || row.data?.database_id !== database.id || row.isError || page.isError)
      return
    patchRow(queryClient, database.id, rowId, (item) =>
      item.title === title && item.icon === (icon ?? null)
        ? item
        : { ...item, title, icon: icon ?? null },
    )
  }, [
    title,
    icon,
    queryClient,
    database.id,
    rowId,
    row.data?.database_id,
    row.isError,
    page.isError,
  ])

  const editable = Boolean(page.data && roleCanEdit(page.data.role) && !page.data.trashed_at)
  const gone =
    (row.data && row.data.database_id !== database.id) ||
    (row.isError && (isApiError(row.error, 404) || isApiError(row.error, 403))) ||
    (page.isError && (isApiError(page.error, 404) || isApiError(page.error, 403)))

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
        {!gone && !page.isError && !row.isError && page.data && workspace.kind !== 'personal' ? (
          <LevelControl workspace={workspace} page={page.data} canChange={editable} />
        ) : null}
        {!gone && editable && page.data && row.data ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton size="sm" label={t('row.actions')} icon={<Ellipsis aria-hidden />} />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <PageDisplayMenu page={page.data} projectName={project?.name} showWidth={false} />
              <DropdownMenuSeparator />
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
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
        {mode === 'center' ? closeButton : null}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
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
                canEdit={editable}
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
                  editable={editable}
                  onEnter={focusText}
                  onPendingChange={setTitlePending}
                  className={
                    mode === 'side'
                      ? 'text-[1.5rem] leading-tight font-semibold tracking-heading'
                      : 'text-[1.75rem] leading-tight font-semibold tracking-heading'
                  }
                />
              </div>
              <div className="mt-4 border-b border-border pb-4">
                <RowProperties row={row.data} editable={editable} showAddProperty />
              </div>
              <PageBody
                workspace={workspace}
                fallback={<Skeleton className="w-3/4" />}
                className={cn('mt-5 leading-relaxed', mode === 'center' && 'text-lg')}
                pageId={rowId}
                user={{ id: me.id, name: me.name }}
                canEdit={editable}
                editable={editable}
                onStatus={onStatus}
                onWriteCapability={setWritable}
                onPeople={onPeople}
                controlsRef={controlsRef}
                onReady={onReady}
                uploadFile={uploadFile}
              />
              <PageSections workspace={workspace} page={page.data} />
            </>
          )}
        </article>
      </div>
    </div>
  )
}

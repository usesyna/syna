import { useQueryClient } from '@tanstack/react-query'
import { Copy, Ellipsis, Maximize2, Trash2, X } from 'lucide-react'
import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { EmptyState } from '@/components/ui/EmptyState'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Skeleton } from '@/components/ui/Skeleton'
import { pageKeys, usePage, useUpdatePage } from '@/features/pages/api'
import type { PageOut } from '@/features/pages/api'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { PageReferencesProvider } from '@/features/pages/editor/references'
import type { EditorControls } from '@/features/pages/editor/types'
import { IconPicker } from '@/features/pages/IconPicker'
import { LevelControl } from '@/features/pages/page/LevelControl'
import { PageSubpages } from '@/features/pages/page/PageSections'
import { SubpagesItem } from '@/features/pages/page/SectionItems'
import { SyncIndicator } from '@/features/pages/page/SyncIndicator'
import type { SyncStatus } from '@/features/pages/page/syncStatus'
import { TitleField } from '@/features/pages/page/TitleField'
import { uploadAttachment } from '@/features/pages/page/upload'
import { canEdit as roleCanEdit } from '@/features/pages/roles'
import { useToast } from '@/lib/toast'
import { patchRow, useRow } from '../api'
import { useDatabaseContext } from '../context'
import { RowProperties } from './RowProperties'

const CollaborativeEditor = lazy(() => import('@/features/pages/editor/CollaborativeEditor'))

/**
 * A row opened beside its view: title, level, properties and the shared
 * content, edited live. Escape or the close button brings the view back.
 */
export function RowPeek({ rowId, onClose }: { rowId: string; onClose: () => void }) {
  const { t } = useTranslation('databases')
  const { workspace, database, openRow, actions } = useDatabaseContext()
  const queryClient = useQueryClient()
  const notify = useToast()
  const me = useMe().data!.user
  const row = useRow(rowId)
  const page = usePage(rowId)
  const updatePage = useUpdatePage()
  // The server refusing the switch is said under its row; the page goes back to what it was.
  const [subpagesRefused, setSubpagesRefused] = useState(false)
  const setShowSubpages = (next: boolean) => {
    setSubpagesRefused(false)
    updatePage.mutate(
      { pageId: rowId, show_subpages: next },
      {
        onError: () => {
          queryClient.setQueryData<PageOut>(pageKeys.page(rowId), (current) =>
            current ? { ...current, show_subpages: !next } : current,
          )
          setSubpagesRefused(true)
        },
      },
    )
  }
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
  const [status, setStatus] = useState<SyncStatus>({ kind: 'loading' })
  const [, setTitlePending] = useState(false)
  const onStatus = useCallback((next: SyncStatus) => setStatus(next), [])
  const onPeople = useCallback(() => undefined, [])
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
    if (title === undefined) return
    patchRow(queryClient, database.id, rowId, (item) =>
      item.title === title && item.icon === (icon ?? null)
        ? item
        : { ...item, title, icon: icon ?? null },
    )
  }, [title, icon, queryClient, database.id, rowId])

  const editable = Boolean(page.data && roleCanEdit(page.data.role) && !page.data.trashed_at)
  const gone =
    (row.isError && isApiError(row.error, 404)) || (page.isError && isApiError(page.error, 404))

  return (
    <DockedPanel
      label={page.data?.title || t('untitled')}
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      <div
        data-row-peek=""
        className="flex min-h-0 flex-1 flex-col"
        onKeyDown={(event) => {
          // Escape brings the view back, unless it only closed a menu or a picker opened here.
          if (event.key === 'Escape' && !event.defaultPrevented) onClose()
        }}
      >
        <div className="flex h-(--topbar-height) shrink-0 items-center gap-1 border-b border-glass-divider pr-2 pl-3">
          <IconButton
            label={t('row.close')}
            icon={<X aria-hidden />}
            onClick={onClose}
            shortcut="esc"
          />
          <IconButton
            label={t('rows.openPage')}
            icon={<Maximize2 aria-hidden />}
            onClick={() => openRow({ id: rowId }, 'page')}
          />
          <span className="flex-1" />
          {page.data && workspace.kind !== 'personal' ? (
            <LevelControl workspace={workspace} page={page.data} canChange={editable} />
          ) : null}
          {editable && row.data ? (
            <DropdownMenu onOpenChange={() => setSubpagesRefused(false)}>
              <DropdownMenuTrigger asChild>
                <IconButton label={t('row.actions')} icon={<Ellipsis aria-hidden />} />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <SubpagesItem
                  checked={page.data?.show_subpages ?? true}
                  onCheckedChange={setShowSubpages}
                  failed={subpagesRefused}
                />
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
        </div>
        <div className="paper m-2 mt-0 min-h-0 flex-1 overflow-y-auto rounded-lg px-6 pt-8 pb-16 sm:px-10">
          {gone ? (
            <EmptyState titleAs="h2" title={t('row.goneTitle')} description={t('row.gone')} />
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
              {editable ? (
                <IconPicker
                  value={page.data.icon}
                  onChange={(next) => updatePage.mutate({ pageId: rowId, icon: next })}
                >
                  <button
                    type="button"
                    aria-label={page.data.icon ? t('row.changeIcon') : t('row.addIcon')}
                    className={
                      page.data.icon
                        ? 'mb-2 -ml-1 grid min-h-12 min-w-12 cursor-pointer place-items-center rounded-md text-4xl leading-none hover:bg-subtle'
                        : 'mb-1 -ml-1 h-6 cursor-pointer rounded-sm px-1 text-xs font-medium text-fg-subtle opacity-70 hover:bg-subtle hover:opacity-100'
                    }
                  >
                    {page.data.icon ?? t('row.addIcon')}
                  </button>
                </IconPicker>
              ) : page.data.icon ? (
                <span aria-hidden className="mb-2 block text-4xl leading-none">
                  {page.data.icon}
                </span>
              ) : null}
              <div className="[&_textarea]:text-3xl [&_h1]:text-3xl">
                <TitleField
                  page={page.data}
                  editable={editable}
                  onEnter={focusText}
                  onPendingChange={setTitlePending}
                />
              </div>
              <div className="mt-5">
                <RowProperties row={row.data} editable={editable} />
              </div>
              <div className="mt-6 mb-2 flex items-center gap-2 border-t border-border pt-4 text-xs text-fg-subtle">
                <SyncIndicator status={status} readOnly={!editable} uploadProgress={null} />
              </div>
              <PageReferencesProvider pageId={rowId} workspace={workspace} canEdit={editable}>
                <Suspense fallback={<Skeleton className="w-3/4" />}>
                  <div className="text-lg leading-relaxed">
                    <CollaborativeEditor
                      pageId={rowId}
                      user={{ id: me.id, name: me.name }}
                      canEdit={editable}
                      editable={editable}
                      onStatus={onStatus}
                      onPeople={onPeople}
                      controlsRef={controlsRef}
                      onReady={onReady}
                      uploadFile={uploadFile}
                    />
                  </div>
                </Suspense>
              </PageReferencesProvider>
              {page.data.show_subpages ? (
                // Nothing to show leaves nothing behind: no rule, no room.
                <div className="mt-12 grid empty:hidden">
                  <PageSubpages workspace={workspace} page={page.data} />
                </div>
              ) : null}
            </>
          )}
        </div>
      </div>
    </DockedPanel>
  )
}

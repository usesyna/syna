import { useMutation } from '@tanstack/react-query'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { Keyboard, PenLine, Plug, SearchX, Trash2, Upload } from 'lucide-react'
import { useCallback, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { api, unwrap } from '@/api/client'
import { useMe } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Spinner } from '@/components/ui/Spinner'
import { Tooltip } from '@/components/ui/Tooltip'
import { DropOverlay, useFileDrag } from '@/features/files/FileDrop'
import { UploadDialog } from '@/features/files/UploadDialog'
import type { Arrival } from '@/features/files/UploadDialog'
import { useCurrentWorkspace, usePageTitle } from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { NARROW_SCREEN, useMediaQuery } from '@/lib/useMediaQuery'
import { useInvalidateMemory, useMemoryItems, useWritableProjects } from './api'
import type { MemoryItem } from './api'
import { FilterBar } from './FilterBar'
import { hasFilters, readFilters, writeFilters } from './filters'
import type { MemoryFilters } from './filters'
import { useShortcuts } from './keys'
import { MemoryDetail } from './MemoryDetail'
import { focusFirstVisible, MemoryList, MemoryListSkeleton } from './MemoryList'
import { NoteDialog } from './NoteDialog'
import { ShortcutsDialog } from './ShortcutsDialog'
import type { ShortcutGroup } from './ShortcutsDialog'
import { UndoToast } from './UndoToast'
import type { UndoMessage } from './UndoToast'

// The detail docks beside the list from this width, and floats over it below.
const PANEL_DOCKED = '(min-width: 80rem)'

export function MemoriesPage() {
  const { t } = useTranslation('memories')
  const { t: tFiles } = useTranslation('files')
  const workspace = useCurrentWorkspace()
  const me = useMe().data
  const navigate = useNavigate()
  const invalidate = useInvalidateMemory()
  const [params, setParams] = useSearchParams()
  const filters = readFilters(params)
  const selectedId = params.get('item')
  const narrow = useMediaQuery(NARROW_SCREEN)
  const docked = useMediaQuery(PANEL_DOCKED)
  const writable = useWritableProjects(workspace)
  const [scroller, setScroller] = useState<HTMLDivElement | null>(null)
  const [writing, setWriting] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [arrival, setArrival] = useState<Arrival | null>(null)
  const arrivals = useRef(0)
  const [showKeys, setShowKeys] = useState(false)
  const [undo, setUndo] = useState<UndoMessage | null>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  usePageTitle(t('title'))

  const list = useMemoryItems(workspace, filters, me?.user.id)
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = list
  const loadMore = useCallback(() => {
    if (hasNextPage && !isFetchingNextPage) void fetchNextPage()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage])

  // The command palette opens the note form with ?new=note.
  const writingOpen = writing || params.get('new') === 'note'
  const setWritingOpen = (open: boolean) => {
    setWriting(open)
    if (!open && params.has('new')) {
      const next = new URLSearchParams(params)
      next.delete('new')
      setParams(next, { replace: true })
    }
  }

  // The command palette opens the upload form with ?new=upload.
  const uploadingOpen = uploading || params.get('new') === 'upload'
  const setUploadingOpen = (open: boolean) => {
    setUploading(open)
    if (!open) {
      setArrival(null)
      if (params.has('new')) {
        const next = new URLSearchParams(params)
        next.delete('new')
        setParams(next, { replace: true })
      }
    }
  }

  // Files dropped anywhere on the page wait in the upload form for a project and a level.
  const dragging = useFileDrag({
    onDrop: (dropped) => {
      if (!writable.length) return
      arrivals.current += 1
      setArrival({ ...dropped, id: arrivals.current })
      setUploading(true)
    },
  })

  const setFilters = (next: MemoryFilters) =>
    setParams(writeFilters(params, next), { replace: true })

  const panelHref = (itemId: string) => {
    const next = new URLSearchParams(params)
    next.set('item', itemId)
    return `?${next.toString()}`
  }
  const hrefFor = (item: MemoryItem) =>
    narrow ? paths.memory(workspace.slug, item.id) : panelHref(item.id)

  const closePanel = useCallback(() => {
    const id = params.get('item')
    const next = new URLSearchParams(params)
    next.delete('item')
    setParams(next)
    // Back to the row it was opened from, so the keyboard keeps its place.
    requestAnimationFrame(() =>
      document.querySelector<HTMLElement>(`[data-row][href*="item=${id}"]`)?.focus(),
    )
  }, [params, setParams])

  const restore = useMutation({
    mutationFn: (itemId: string) =>
      unwrap(
        api.POST('/api/v1/memory/items/{item_id}/restore', {
          params: { path: { item_id: itemId } },
        }),
      ),
    onSettled: () => invalidate(),
  })
  const onTrashed = (item: MemoryItem) => {
    closePanel()
    setUndo({
      id: Date.now(),
      text: t('detail.trashed'),
      undo: () => restore.mutate(item.id),
    })
  }

  useShortcuts({
    n: () => writable.length && setWriting(true),
    u: () => writable.length && setUploading(true),
    '/': () => searchRef.current?.focus(),
    '?': () => setShowKeys(true),
    z: () => {
      undo?.undo()
      setUndo(null)
    },
    j: () => focusFirstVisible(scroller),
    ArrowDown: () => focusFirstVisible(scroller),
  })

  const shortcutGroups: ShortcutGroup[] = [
    {
      title: t('shortcuts.list'),
      keys: [
        { keys: ['j', 'k'], label: t('shortcuts.move') },
        { keys: ['↵'], label: t('shortcuts.open') },
        { keys: ['esc'], label: t('shortcuts.close') },
        { keys: ['/'], label: t('shortcuts.search') },
        { keys: ['n'], label: t('shortcuts.newNote') },
        { keys: ['u'], label: t('shortcuts.upload') },
        { keys: ['z'], label: t('shortcuts.undo') },
      ],
    },
    {
      title: t('shortcuts.item'),
      keys: [
        { keys: ['o'], label: t('shortcuts.openSource') },
        { keys: ['e'], label: t('shortcuts.edit') },
        { keys: ['v'], label: t('shortcuts.verify') },
        { keys: ['l'], label: t('shortcuts.level') },
      ],
    },
  ]

  const showPanel = Boolean(selectedId) && !narrow
  const detail = selectedId ? (
    <MemoryDetail
      key={selectedId}
      itemId={selectedId}
      variant="panel"
      hrefFor={panelHref}
      onClose={closePanel}
      onTrashed={onTrashed}
    />
  ) : null

  return (
    <div className="relative flex h-full min-h-0">
      <DropOverlay
        visible={dragging && !uploadingOpen}
        title={writable.length ? tFiles('drop.title') : tFiles('drop.viewerTitle')}
        hint={writable.length ? tFiles('drop.hint') : tFiles('drop.viewerHint')}
      />
      <div ref={setScroller} className="relative min-w-0 flex-1 overflow-y-auto">
        <header className="flex flex-wrap items-end gap-x-6 gap-y-3 px-5 pt-8 pb-5 sm:px-8 sm:pt-10">
          <div className="min-w-0 flex-1 basis-80">
            <h1 className="font-display text-3xl leading-tight font-bold tracking-display">
              {t('title')}
            </h1>
            <p className="mt-1.5 max-w-(--measure) text-fg-muted">{t('leadShort')}</p>
          </div>
          <div className="flex items-center gap-1.5">
            <Tooltip content={t('shortcuts.title')} shortcut="?">
              <IconButton
                tooltip={false}
                label={t('shortcuts.title')}
                icon={<Keyboard aria-hidden />}
                onClick={() => setShowKeys(true)}
                className="hidden sm:inline-flex"
              />
            </Tooltip>
            <Button asChild variant="ghost">
              <Link to={paths.memoryTrash(workspace.slug)}>
                <Trash2 aria-hidden />
                {t('trash.link')}
              </Link>
            </Button>
            {writable.length ? (
              <Tooltip content={tFiles('dialog.title')} shortcut="U">
                <Button onClick={() => setUploading(true)}>
                  <Upload aria-hidden />
                  {tFiles('dialog.title')}
                </Button>
              </Tooltip>
            ) : null}
            {writable.length ? (
              <Tooltip content={t('note.title')} shortcut="N">
                <Button variant="primary" onClick={() => setWriting(true)}>
                  <PenLine aria-hidden />
                  {t('note.new')}
                </Button>
              </Tooltip>
            ) : null}
          </div>
        </header>
        <div className="px-5 pb-4 sm:px-8">
          <FilterBar filters={filters} onChange={setFilters} searchRef={searchRef} />
        </div>

        {list.isPending ? (
          <MemoryListSkeleton />
        ) : list.isError ? (
          <LoadError error={list.error} onRetry={() => void list.refetch()} />
        ) : list.items.length ? (
          <>
            <MemoryList
              items={list.items}
              selectedId={selectedId}
              hrefFor={hrefFor}
              scrollElement={scroller}
              onEndReached={loadMore}
            />
            <footer className="flex h-14 items-center justify-center gap-2 px-5 text-xs text-fg-subtle">
              {isFetchingNextPage ? (
                <>
                  <Spinner /> {t('list.loadingMore')}
                </>
              ) : hasNextPage ? (
                <Button size="sm" variant="ghost" onClick={loadMore}>
                  {t('list.loadMore')}
                </Button>
              ) : (
                t('list.access')
              )}
            </footer>
          </>
        ) : hasFilters(filters) ? (
          <NoMatches
            onClear={() => setFilters({})}
            more={hasNextPage}
            onLoadMore={loadMore}
            loading={isFetchingNextPage}
          />
        ) : (
          <FirstRun
            canWrite={writable.length > 0}
            onWrite={() => setWriting(true)}
            onUpload={() => setUploading(true)}
          />
        )}
      </div>

      {showPanel && docked ? (
        <aside
          aria-label={t('detail.label')}
          className="w-120 shrink-0 overflow-y-auto border-l border-border bg-panel transition-[opacity,translate] duration-(--duration-base) ease-out starting:translate-x-3 starting:opacity-0 motion-reduce:transition-none"
        >
          {detail}
        </aside>
      ) : null}
      {!docked && !narrow ? (
        <DialogPrimitive.Root
          open={showPanel}
          onOpenChange={(open) => {
            if (!open) closePanel()
          }}
        >
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-overlay" />
            <DialogPrimitive.Content
              data-memory-sheet
              aria-describedby={undefined}
              className="fixed inset-y-0 right-0 z-40 w-120 max-w-full overflow-y-auto bg-panel shadow-dialog outline-none transition-[opacity,translate] duration-(--duration-base) ease-out starting:translate-x-4 starting:opacity-0 motion-reduce:transition-none"
            >
              <DialogPrimitive.Title className="sr-only">{t('detail.label')}</DialogPrimitive.Title>
              {detail}
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>
      ) : null}

      <NoteDialog
        open={writingOpen}
        onOpenChange={setWritingOpen}
        projectSlug={filters.project}
        onSaved={(note) =>
          narrow
            ? void navigate(paths.memory(workspace.slug, note.id))
            : setParams(new URLSearchParams(panelHref(note.id).slice(1)))
        }
      />
      <UploadDialog
        open={uploadingOpen}
        onOpenChange={setUploadingOpen}
        arrival={arrival}
        projectSlug={filters.project}
      />
      <ShortcutsDialog open={showKeys} onOpenChange={setShowKeys} groups={shortcutGroups} />
      <UndoToast message={undo} onDismiss={() => setUndo(null)} />
    </div>
  )
}

/** A new workspace: what memory is and the ways things get here. */
function FirstRun({
  canWrite,
  onWrite,
  onUpload,
}: {
  canWrite: boolean
  onWrite: () => void
  onUpload: () => void
}) {
  const { t } = useTranslation('memories')
  const { t: tFiles } = useTranslation('files')
  const workspace = useCurrentWorkspace()
  return (
    <div className="border-t border-border px-5 py-12 sm:px-8">
      <div className="grid max-w-(--measure) gap-8">
        <EmptyState
          titleAs="h2"
          title={t('empty.title')}
          description={t('empty.body')}
          actions={
            <>
              {canWrite ? (
                <Button variant="primary" onClick={onWrite}>
                  <PenLine aria-hidden />
                  {t('note.new')}
                </Button>
              ) : null}
              {canWrite ? (
                <Button onClick={onUpload}>
                  <Upload aria-hidden />
                  {tFiles('dialog.title')}
                </Button>
              ) : null}
              <Button asChild variant="secondary">
                <Link to={paths.sources(workspace.slug)}>
                  <Plug aria-hidden />
                  {t('empty.connect')}
                </Link>
              </Button>
            </>
          }
          className="max-w-none"
        />
        <ol className="grid gap-3 text-sm sm:grid-cols-2">
          {(['sources', 'notes', 'files', 'facts'] as const).map((way, index) => (
            <li key={way} className="border-t border-border-strong pt-3">
              <span className="font-display text-xs font-semibold text-fg-subtle tabular-nums">
                0{index + 1}
              </span>
              <p className="mt-1 font-semibold text-fg">{t(`empty.${way}Title`)}</p>
              <p className="mt-0.5 text-fg-muted">{t(`empty.${way}Body`)}</p>
            </li>
          ))}
        </ol>
        {canWrite ? null : <p className="text-sm text-fg-subtle">{t('empty.viewer')}</p>}
      </div>
    </div>
  )
}

function NoMatches({
  onClear,
  more,
  onLoadMore,
  loading,
}: {
  onClear: () => void
  more: boolean
  onLoadMore: () => void
  loading: boolean
}) {
  const { t } = useTranslation('memories')
  return (
    <div className="border-t border-border px-5 py-12 sm:px-8">
      <EmptyState
        icon={SearchX}
        titleAs="h2"
        title={t('noMatch.title')}
        description={more ? t('noMatch.bodyMore') : t('noMatch.body')}
        actions={
          <>
            <Button variant="primary" onClick={onClear}>
              {t('filters.clear')}
            </Button>
            {more ? (
              <Button loading={loading} onClick={onLoadMore}>
                {t('noMatch.searchOlder')}
              </Button>
            ) : null}
          </>
        }
      />
    </div>
  )
}

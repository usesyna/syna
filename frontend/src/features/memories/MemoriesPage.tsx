import { useMutation } from '@tanstack/react-query'
import { Keyboard, PenLine, Plug, Trash2, Upload } from 'lucide-react'
import { useCallback, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useSearchParams } from 'react-router'
import { api, isApiError, unwrap } from '@/api/client'
import { useMe } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Spinner } from '@/components/ui/Spinner'
import { Tooltip } from '@/components/ui/Tooltip'
import { DropOverlay, useFileDrag } from '@/features/files/FileDrop'
import { UploadDialog } from '@/features/files/UploadDialog'
import type { Arrival } from '@/features/files/UploadDialog'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { useShell } from '@/features/shell/ShellContext'
import { canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { TopBarSlot, useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { sourcePaths } from '@/features/sources/paths'
import { paths } from '@/lib/paths'
import { useInvalidateMemory, useMemoryItems, useWritableProjects } from './api'
import type { MemoryItem } from './api'
import { FilterBar, FilterSearch } from './FilterBar'
import { hasFilters, readFilters, writeFilters } from './filters'
import type { MemoryFilters } from './filters'
import { useShortcuts } from './keys'
import { MemoryDetail } from './MemoryDetail'
import { focusFirstVisible, MemoryList, MemoryListSkeleton } from './MemoryList'
import { SelectableMemoryList } from './SelectableMemoryList'
import { NoteDialog } from './NoteDialog'
import { ShortcutsDialog } from './ShortcutsDialog'
import type { ShortcutGroup } from './ShortcutsDialog'
import { UndoToast } from './UndoToast'
import type { UndoMessage } from './UndoToast'

export function MemoriesPage() {
  const { t, i18n } = useTranslation('memories')
  const { t: tFiles } = useTranslation('files')
  const workspace = useCurrentWorkspace()
  const me = useMe().data
  const invalidate = useInvalidateMemory()
  const [params, setParams] = useSearchParams()
  const scope = useProjectScope()
  // In a project's tab the list is fixed to it: the other filters are the person's own.
  const ownFilters: MemoryFilters = scope
    ? { ...readFilters(params), project: undefined }
    : readFilters(params)
  const filters: MemoryFilters = scope ? { ...ownFilters, project: scope.slug } : ownFilters
  const selectedId = params.get('item')
  const allWritable = useWritableProjects(workspace)
  const writable = scope ? (canEditIn(scope) ? [scope] : []) : allWritable
  // The list scrolls with the sheet, under the top bar; the detail opens in the docked panel.
  const scroller = useShell().scrollElement
  const [writing, setWriting] = useState(false)
  const [uploading, setUploading] = useState(false)
  const [arrival, setArrival] = useState<Arrival | null>(null)
  const arrivals = useRef(0)
  const [showKeys, setShowKeys] = useState(false)
  // Selecting imports to move outlasts a change of filters.
  const [selecting, setSelecting] = useState(false)
  const [undo, setUndo] = useState<UndoMessage | null>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  useScopedTitle(t('title'))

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
    setParams(writeFilters(params, scope ? { ...next, project: undefined } : next), {
      replace: true,
    })

  const panelHref = (itemId: string) => {
    const next = new URLSearchParams(params)
    next.set('item', itemId)
    return `?${next.toString()}`
  }
  const hrefFor = (item: MemoryItem) => panelHref(item.id)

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

  const listProps = {
    items: list.items,
    selectedId,
    hrefFor,
    scrollElement: scroller,
    onEndReached: loadMore,
    count: t(hasFilters(ownFilters) ? 'list.matches' : 'list.count', {
      count: list.items.length,
      shown: hasNextPage
        ? `${formatNumber(list.items.length, i18n.language)}+`
        : formatNumber(list.items.length, i18n.language),
    }),
  }
  const showPanel = Boolean(selectedId)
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
    <>
      {/* Files can be dropped anywhere on the window while this screen is open. */}
      <DropOverlay
        visible={dragging && !uploadingOpen}
        title={writable.length ? tFiles('drop.title') : tFiles('drop.viewerTitle')}
        hint={writable.length ? tFiles('drop.hint') : tFiles('drop.viewerHint')}
        className="fixed"
      />
      <TopBarSlot slot="actions">
        <Tooltip content={t('shortcuts.title')} shortcut="?">
          <IconButton
            tooltip={false}
            label={t('shortcuts.title')}
            icon={<Keyboard aria-hidden />}
            onClick={() => setShowKeys(true)}
            className="hidden sm:inline-flex"
          />
        </Tooltip>
        <Button asChild variant="ghost" size="sm" className="max-sm:hidden">
          <Link to={paths.memoryTrash(workspace.slug)}>
            <Trash2 aria-hidden />
            {t('trash.link')}
          </Link>
        </Button>
        {writable.length ? (
          <Tooltip content={tFiles('dialog.title')} shortcut="U">
            <Button size="sm" onClick={() => setUploading(true)}>
              <Upload aria-hidden />
              {tFiles('dialog.title')}
            </Button>
          </Tooltip>
        ) : null}
        {writable.length ? (
          <Tooltip content={t('note.title')} shortcut="N">
            <Button variant="primary" size="sm" onClick={() => setWriting(true)}>
              <PenLine aria-hidden />
              {t('note.new')}
            </Button>
          </Tooltip>
        ) : null}
      </TopBarSlot>
      <div className="relative min-w-0">
        {/* The text filter sits beside the title while both fit, so the chips keep one row. */}
        <header className="flex flex-wrap items-start gap-x-8 gap-y-4 px-4 pt-4 sm:px-8 sm:pt-6">
          <div className="min-w-0 flex-[1_1_22rem]">
            <h2 className="sr-only">{t('title')}</h2>
            <p className="max-w-[62ch] text-sm text-fg-muted max-sm:hidden sm:mt-1.5">
              {scope ? t('leadProject', { name: scope.name }) : t('leadShort')}
            </p>
          </div>
          <FilterSearch
            filters={ownFilters}
            onChange={setFilters}
            searchRef={searchRef}
            className="w-full sm:mt-1.5 sm:w-60"
          />
        </header>
        <div className="px-4 pt-4 pb-4 sm:px-8 sm:pt-5">
          <FilterBar filters={ownFilters} onChange={setFilters} fixedProject={Boolean(scope)} />
        </div>

        {list.isPending ? (
          <MemoryListSkeleton />
        ) : list.isError ? (
          isApiError(list.error, 422) && list.error.code === 'memory.search_needs_approved' ? (
            <p className="px-4 py-12 text-center text-fg-muted sm:px-8">
              {t('search.needsApproved')}
            </p>
          ) : (
            <LoadError error={list.error} onRetry={() => void list.refetch()} />
          )
        ) : list.items.length ? (
          <div
            aria-busy={list.refining || undefined}
            className={cn(
              'transition-opacity duration-(--duration-fast)',
              list.refining && 'opacity-60',
            )}
          >
            {scope && canEditIn(scope) && !list.refining ? (
              <SelectableMemoryList
                key={JSON.stringify([scope.id, filters])}
                projectId={scope.id}
                filters={filters}
                selecting={selecting}
                onSelectingChange={setSelecting}
                userId={me?.user.id}
                {...listProps}
              />
            ) : (
              <MemoryList {...listProps} />
            )}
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
          </div>
        ) : hasFilters(ownFilters) ? (
          <NoMatches onClear={() => setFilters({})} searching={Boolean(filters.q)} />
        ) : (
          <FirstRun
            canWrite={writable.length > 0}
            onWrite={() => setWriting(true)}
            onUpload={() => setUploading(true)}
          />
        )}
      </div>

      <DockedPanel
        label={t('detail.label')}
        open={showPanel}
        onOpenChange={(open) => {
          if (!open) closePanel()
        }}
      >
        {detail}
      </DockedPanel>

      <NoteDialog
        open={writingOpen}
        onOpenChange={setWritingOpen}
        projectSlug={filters.project}
        onSaved={(note) => setParams(new URLSearchParams(panelHref(note.id).slice(1)))}
      />
      <UploadDialog
        open={uploadingOpen}
        onOpenChange={setUploadingOpen}
        arrival={arrival}
        projectSlug={filters.project}
      />
      <ShortcutsDialog open={showKeys} onOpenChange={setShowKeys} groups={shortcutGroups} />
      <UndoToast message={undo} onDismiss={() => setUndo(null)} />
    </>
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
  const scope = useProjectScope()
  return (
    <div className="border-t border-border px-4 py-12 sm:px-8">
      <div className="grid max-w-(--measure) gap-8">
        <EmptyState
          titleAs="h3"
          title={scope ? t('empty.projectTitle') : t('empty.title')}
          description={scope ? t('empty.projectBody', { name: scope.name }) : t('empty.body')}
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
                <Link to={sourcePaths.list(workspace.slug, scope?.slug)}>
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

function NoMatches({ onClear, searching }: { onClear: () => void; searching: boolean }) {
  const { t } = useTranslation('memories')
  return (
    <div className="border-t border-border px-4 py-12 sm:px-8">
      <EmptyState
        titleAs="h2"
        title={t('noMatch.title')}
        description={searching ? t('noMatch.bodySearch') : t('noMatch.body')}
        actions={
          <Button variant="primary" onClick={onClear}>
            {t('filters.clear')}
          </Button>
        }
      />
    </div>
  )
}

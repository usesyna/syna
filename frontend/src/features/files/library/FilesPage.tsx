import { useQueryClient } from '@tanstack/react-query'
import { Download, Keyboard, Link2, Upload } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import type { Project } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Kbd } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { Tooltip } from '@/components/ui/Tooltip'
import { UploadDialog } from '@/features/files/UploadDialog'
import { ShortcutsDialog } from '@/features/memories/ShortcutsDialog'
import type { ShortcutGroup } from '@/features/memories/ShortcutsDialog'
import { canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useDebouncedValue } from '@/features/search/api'
import { useShell } from '@/features/shell/ShellContext'
import { TopBarSlot, useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { paths } from '@/lib/paths'
import {
  cachedFile,
  fileLibraryKeys,
  useFileBatches,
  useFileDetail,
  useFileList,
  useFilesSummary,
} from './api'
import type { FileBatch, ProjectFile } from './api'
import { useShareActions } from './details'
import { FilterBar } from './FilterBar'
import { FileTable, FileTableSkeleton } from './FileTable'
import { hasFilters, readFilters, summaryOrigins, toQuery, writeFilters } from './filters'
import { LENSES } from './filters'
import type { FilesFilters, Lens } from './filters'
import { initiallyOpen } from './grouping'
import { HealthStrip, LensLine } from './HealthStrip'
import { batchNav, fileNav, Ledger, LedgerSkeleton } from './Ledger'
import { useBytes } from './marks'
import { PreviewPanel, ShowOriginal } from './PreviewPanel'
import { QuickLook } from './QuickLook'
import { Thumbnail } from './Thumbnail'
import { useFileKeys } from './useFileKeys'

const TYPING_MS = 150

/** `p/:project/files`: every file of the project the reader can open. */
export function FilesPage() {
  const project = useProjectScope()
  const { t } = useTranslation('projects')
  useScopedTitle(t('tabs.files'))
  // The tab only exists under a project.
  return project ? <ProjectFiles key={project.id} project={project} /> : null
}

function ProjectFiles({ project }: { project: Project }) {
  const { t, i18n } = useTranslation('files')
  const [params, setParams] = useSearchParams()
  const filters = readFilters(params)
  const q = useDebouncedValue(filters.q, TYPING_MS)
  const query = toQuery(filters, q)
  const canEdit = canEditIn(project)
  const scroller = useShell().scrollElement
  const bytes = useBytes()
  const searchRef = useRef<HTMLInputElement>(null)
  const sentinel = useRef<HTMLDivElement>(null)
  const [uploading, setUploading] = useState(false)
  const [opened, setOpened] = useState<Set<string> | null>(null)
  const [focus, setFocus] = useState<string | null>(null)
  const [peek, setPeek] = useState<string | null>(null)
  const [barHeight, setBarHeight] = useState(53)
  const [showKeys, setShowKeys] = useState(false)
  // Bumped when the keyboard moves, so that the row it lands on scrolls into view.
  const [moved, setMoved] = useState(0)
  const share = useShareActions(project)
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const { fileId } = useParams()
  // A search lists matching files in the table, whatever the view.
  const table = filters.view === 'all' || q.trim().length > 0

  const summary = useFilesSummary(project.id, summaryOrigins(filters), query.state)
  const batches = useFileBatches(project.id, query, !table)
  const list = useFileList(project.id, query, filters.sort, filters.order, table)
  const loaded = batches.data?.pages.flatMap((page) => page.batches) ?? []
  const rows = list.data?.pages.flatMap((page) => page.files) ?? []
  const open = opened ?? new Set(initiallyOpen(loaded))
  const filtered = hasFilters(filters)
  const current = table ? list : batches
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = batches

  const forceOpen = Boolean(filters.lens || filters.type || filters.by || filters.origin)
  const isOpen = (batch: FileBatch) => forceOpen || open.has(batch.id)
  // A batch with more than 24 files lists them all once its own list has loaded.
  const filesOf = (batch: FileBatch) =>
    (batch.more
      ? queryClient.getQueryData<ProjectFile[]>(fileLibraryKeys.batch(project.id, batch.id, query))
      : undefined) ?? batch.files
  // What the keyboard walks through and Quick Look pages through, in the order shown.
  const navs = table
    ? rows.map((file) => fileNav(file.id))
    : loaded.flatMap((batch) => [
        batchNav(batch.id),
        ...(isOpen(batch) ? filesOf(batch).map((file) => fileNav(file.id)) : []),
      ])
  const shown: ProjectFile[] = table
    ? rows
    : loaded.flatMap((batch) => (isOpen(batch) ? filesOf(batch) : []))
  const here = focus ?? (table ? (navs[0] ?? null) : null)
  const focusedId = here?.startsWith('f:') ? here.slice(2) : null
  const focusedFile = focusedId
    ? (shown.find((file) => file.id === focusedId) ??
      cachedFile(queryClient, project.id, focusedId))
    : undefined

  // Quick Look is the file's own address: a copied link opens it here.
  const filesPath = paths.projectTab(workspace.slug, project.slug, 'files')
  const detail = useFileDetail(project.id, fileId, query.state)
  const looked = fileId ? (shown.find((file) => file.id === fileId) ?? detail.data) : undefined
  const openQuickLook = (file: ProjectFile) => {
    setFocus(fileNav(file.id))
    void navigate(
      { pathname: `${filesPath}/${file.id}`, search: params.toString() },
      { replace: true },
    )
  }
  const closeQuickLook = () =>
    void navigate({ pathname: filesPath, search: params.toString() }, { replace: true })

  const setFilters = (next: FilesFilters) => {
    setParams(writeFilters(params, next), { replace: true })
    setPeek(null)
  }
  const setLens = (lens: Lens | undefined) => setFilters({ ...filters, lens })

  const toggle = (batchId: string) => {
    const next = new Set(open)
    if (next.has(batchId)) next.delete(batchId)
    else next.add(batchId)
    setOpened(next)
  }

  const moveFocus = (step: number) => {
    if (!navs.length) return
    const at = here ? navs.indexOf(here) : -1
    const next = at < 0 ? navs[0] : navs[Math.max(0, Math.min(navs.length - 1, at + step))]
    if (!next) return
    if (peek && next !== fileNav(peek)) setPeek(null)
    setFocus(next)
    setMoved((count) => count + 1)
  }
  const batchAt = (nav: string | null) => loaded.find((batch) => batchNav(batch.id) === nav)
  const batchOfFile = (id: string) =>
    loaded.find((batch) => filesOf(batch).some((file) => file.id === id))
  // The files an action is about: the focused file, or every file of the focused batch.
  const targets = (): ProjectFile[] => {
    if (focusedFile) return [focusedFile]
    const batch = batchAt(here)
    return batch ? filesOf(batch) : []
  }

  useLayoutEffect(() => {
    if (!moved || !here || table) return
    document.getElementById(`files-${here}`)?.scrollIntoView({ block: 'nearest' })
  }, [moved, here, table])

  useFileKeys({
    j: () => moveFocus(1),
    ArrowDown: () => moveFocus(1),
    k: () => moveFocus(-1),
    ArrowUp: () => moveFocus(-1),
    ArrowRight: () => {
      if (!here || table) return false
      const batch = batchAt(here)
      if (batch) {
        if (!isOpen(batch)) toggle(batch.id)
        else moveFocus(1)
      } else if (focusedId) setPeek(focusedId)
    },
    Enter: () => {
      if (!here) return false
      if (table) {
        if (focusedFile) openQuickLook(focusedFile)
        return
      }
      const batch = batchAt(here)
      if (batch) {
        if (!isOpen(batch)) toggle(batch.id)
        else moveFocus(1)
      } else if (focusedId) setPeek(peek === focusedId ? null : focusedId)
    },
    ArrowLeft: () => {
      if (!here || table) return false
      const batch = batchAt(here)
      if (batch) {
        if (open.has(batch.id) && !forceOpen) toggle(batch.id)
      } else if (focusedId && peek === focusedId) setPeek(null)
      else if (focusedId) {
        const parent = batchOfFile(focusedId)
        if (parent) {
          setFocus(batchNav(parent.id))
          setMoved((count) => count + 1)
        }
      }
    },
    ' ': () => {
      if (focusedFile) return openQuickLook(focusedFile)
      const batch = batchAt(here)
      if (batch && !forceOpen) toggle(batch.id)
    },
    '/': () => searchRef.current?.focus(),
    c: () => share.copyLinks(targets()),
    d: () => {
      if (focusedFile) share.download(focusedFile)
    },
    '?': () => setShowKeys(true),
    '1': () => setLens(undefined),
    '2': () => setLens(LENSES[1]),
    '3': () => setLens(LENSES[2]),
    '4': () => setLens(LENSES[3]),
    '5': () => setLens(LENSES[4]),
    Escape: () => {
      if (peek) setPeek(null)
      else if (filters.lens) setLens(undefined)
      else if (filters.q) setFilters({ ...filters, q: '' })
      else return false
    },
    'search:ArrowDown': () => {
      searchRef.current?.blur()
      moveFocus(0)
      return true
    },
    'search:Enter': () => {
      searchRef.current?.blur()
      moveFocus(0)
      return true
    },
    'search:Escape': () => {
      searchRef.current?.blur()
      return true
    },
  })

  const shortcutGroups: ShortcutGroup[] = [
    {
      title: t('library.keys.move'),
      keys: [
        { keys: ['↑', '↓'], label: t('library.keys.upDown') },
        { keys: ['→'], label: t('library.keys.open') },
        { keys: ['←'], label: t('library.keys.close') },
        { keys: ['Space'], label: t('library.keys.quickLook') },
        { keys: ['/'], label: t('library.keys.search') },
        { keys: ['1', '2', '3', '4', '5'], label: t('library.keys.lenses') },
        { keys: ['Esc'], label: t('library.keys.escape') },
      ],
    },
    {
      title: t('library.keys.act'),
      keys: [
        { keys: ['C'], label: t('library.actions.copyLink') },
        { keys: ['D'], label: t('library.actions.download') },
      ],
    },
  ]

  const loadMoreRows = useCallback(() => {
    if (list.hasNextPage && !list.isFetchingNextPage) void list.fetchNextPage()
  }, [list])

  // Earlier uploads load as the end of the ledger comes into view.
  useEffect(() => {
    const target = sentinel.current
    if (!target || !hasNextPage) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting) && !isFetchingNextPage) {
          void fetchNextPage()
        }
      },
      { rootMargin: '400px' },
    )
    observer.observe(target)
    return () => observer.disconnect()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage])

  const peekActions = (file: ProjectFile) => (
    <>
      <Button size="sm" onClick={() => share.copyLinks([file])}>
        <Link2 aria-hidden />
        {t('library.actions.copyLink')}
        <Kbd>C</Kbd>
      </Button>
      <Button size="sm" onClick={() => share.download(file)}>
        <Download aria-hidden />
        {t('library.actions.download')}
      </Button>
    </>
  )
  const panelActions = (file: ProjectFile) => (
    <>
      <Button size="sm" onClick={() => share.copyLinks([file])}>
        <Link2 aria-hidden />
        {t('library.actions.copyLink')}
        <Kbd>C</Kbd>
      </Button>
      <IconButton
        variant="secondary"
        label={t('library.actions.download')}
        shortcut="D"
        icon={<Download aria-hidden />}
        onClick={() => share.download(file)}
      />
    </>
  )
  const rowActions = (file: ProjectFile) => (
    <IconButton
      label={t('library.actions.copyLink')}
      shortcut="C"
      icon={<Link2 aria-hidden />}
      onClick={(event) => {
        event.stopPropagation()
        share.copyLinks([file])
      }}
    />
  )
  // Both twins share the name: searching for it shows the original beside its copy.
  const copyActions = (file: ProjectFile) =>
    file.copy_of ? (
      <ShowOriginal
        onShow={() => setFilters({ ...filters, view: 'all', q: file.copy_of?.name ?? '' })}
      />
    ) : null

  const empty = summary.data?.total.count === 0 && !filters.trash && !filtered
  const reset = () =>
    setFilters({
      ...filters,
      q: '',
      lens: undefined,
      type: undefined,
      by: undefined,
      origin: undefined,
    })
  const total = summary.data?.total
  const shownBytes = rows.reduce((sum, file) => sum + file.size_bytes, 0)

  let body: ReactNode
  if (empty) {
    body = <FirstRun project={project} canEdit={canEdit} onUpload={() => setUploading(true)} />
  } else if (current.isPending) {
    body = table ? <FileTableSkeleton /> : <LedgerSkeleton />
  } else if (current.isError) {
    body = <LoadError error={current.error} onRetry={() => void current.refetch()} />
  } else if (table ? rows.length : loaded.length) {
    body = table ? (
      <FileTable
        project={project}
        files={rows}
        sort={filters.sort}
        order={filters.order}
        onSort={(sort, order) => setFilters({ ...filters, sort, order })}
        focus={here}
        onFocus={setFocus}
        moved={moved}
        onOpen={openQuickLook}
        scrollElement={scroller}
        onEndReached={loadMoreRows}
        footer={
          <p className="px-2 pt-3.5 pl-11 text-xs text-fg-subtle tabular-nums">
            {list.hasNextPage
              ? t('library.table.someShown', { count: rows.length, size: bytes(shownBytes) })
              : !filtered && total
                ? t('library.table.all', { count: total.count, size: bytes(total.bytes) })
                : t('library.table.matches', {
                    count: rows.length,
                    total: formatNumber(total?.count ?? rows.length, i18n.language),
                    size: bytes(shownBytes),
                  })}
          </p>
        }
      />
    ) : (
      <>
        <Ledger
          project={project}
          batches={loaded}
          query={query}
          forceOpen={forceOpen}
          open={open}
          onToggle={toggle}
          focus={focus}
          onFocus={setFocus}
          peek={peek}
          onPeek={setPeek}
          peekActions={peekActions}
          rowActions={rowActions}
          onQuickLook={openQuickLook}
        />
        <div
          ref={sentinel}
          className="flex h-14 items-center justify-center text-xs text-fg-subtle"
        >
          {isFetchingNextPage ? (
            <>
              <Spinner /> {t('library.ledger.loadingMore')}
            </>
          ) : hasNextPage ? (
            <Button size="sm" variant="ghost" onClick={() => void fetchNextPage()}>
              {t('library.ledger.loadMore')}
            </Button>
          ) : null}
        </div>
      </>
    )
  } else if (filters.trash && !filtered) {
    body = (
      <div className="pt-9 pl-29 max-[820px]:pl-0">
        <EmptyState
          title={t('library.empty.trashTitle')}
          description={t('library.empty.trashBody')}
        />
      </div>
    )
  } else {
    body = <NoMatch q={filters.q.trim()} onReset={reset} />
  }

  const lensLine =
    filters.lens && !filters.trash ? (
      <LensLine lens={filters.lens} summary={summary.data} onClear={() => setLens(undefined)} />
    ) : null
  const busy = current.isPlaceholderData

  return (
    <div
      className="relative min-w-0 pb-36"
      style={{ '--files-bar': `${barHeight}px` } as CSSProperties}
    >
      {filters.trash ? (
        <TrashLine />
      ) : empty ? null : (
        <HealthStrip summary={summary.data} lens={filters.lens} onLens={setLens} />
      )}
      {empty ? null : (
        <FilterBar
          filters={filters}
          onChange={setFilters}
          summary={summary.data}
          searchRef={searchRef}
          canEdit={canEdit}
          onUpload={() => setUploading(true)}
          onHeight={setBarHeight}
        />
      )}
      {table && !empty ? (
        <div className="grid grid-cols-[minmax(0,1fr)_21.25rem] items-start max-[1180px]:grid-cols-[minmax(0,1fr)_18.75rem] max-[820px]:grid-cols-1">
          <section
            aria-busy={busy || undefined}
            className={cn(
              'min-w-0 pl-4 transition-opacity duration-(--duration-fast) max-[820px]:pr-0 max-[820px]:pl-2',
              busy && 'opacity-60',
            )}
          >
            {lensLine ? <div className="mr-4 mb-2 ml-2">{lensLine}</div> : null}
            {body}
          </section>
          <PreviewPanel
            project={project}
            file={focusedFile}
            loading={list.isPending}
            onPreview={openQuickLook}
            actions={panelActions}
            copyActions={copyActions}
            preview={(file) => <Thumbnail file={file} size="panel" />}
          />
        </div>
      ) : (
        <div
          aria-busy={busy || undefined}
          className={cn(
            'max-w-270 px-4 pt-1.5 transition-opacity duration-(--duration-fast) sm:px-8',
            busy && 'opacity-60',
          )}
        >
          {lensLine}
          {body}
        </div>
      )}
      {canEdit ? (
        <UploadDialog open={uploading} onOpenChange={setUploading} projectSlug={project.slug} />
      ) : null}
      <QuickLook
        project={project}
        files={shown}
        file={looked}
        onShow={openQuickLook}
        onClose={closeQuickLook}
        actions={(file) => (
          <>
            <Button size="sm" onClick={() => share.copyLinks([file])}>
              <Link2 aria-hidden />
              {t('library.actions.copyLink')}
              <Kbd className="ml-auto">C</Kbd>
            </Button>
            <Button size="sm" onClick={() => share.download(file)}>
              <Download aria-hidden />
              {t('library.actions.download')}
              <Kbd className="ml-auto">D</Kbd>
            </Button>
          </>
        )}
        copyActions={copyActions}
        onKey={(event, file) => {
          if (event.metaKey || event.ctrlKey || event.altKey) return false
          if (event.key === 'c') share.copyLinks([file])
          else if (event.key === 'd') share.download(file)
          else return false
          return true
        }}
      />
      <ShortcutsDialog open={showKeys} onOpenChange={setShowKeys} groups={shortcutGroups} />
      <TopBarSlot slot="actions">
        <Tooltip content={t('library.keys.title')} shortcut="?">
          <IconButton
            tooltip={false}
            label={t('library.keys.title')}
            icon={<Keyboard aria-hidden />}
            onClick={() => setShowKeys(true)}
            className="max-[820px]:hidden"
          />
        </Tooltip>
      </TopBarSlot>
    </div>
  )
}

function TrashLine() {
  const { t } = useTranslation('files')
  return (
    <div className="max-w-270 px-4 pt-5 pb-4 sm:px-8">
      <p className="font-display text-2xl leading-[1.1] font-semibold tracking-heading">
        {t('library.trash.title')}
      </p>
      <p className="mt-1.5 max-w-[62ch] text-sm text-fg-muted">{t('library.trash.lead')}</p>
    </div>
  )
}

function NoMatch({ q, onReset }: { q: string; onReset: () => void }) {
  const { t } = useTranslation('files')
  return (
    <div className="pt-8 pl-29 max-[820px]:pl-0">
      <EmptyState
        title={q ? t('library.empty.noMatchQuery', { q }) : t('library.empty.noMatch')}
        description={t('library.empty.noMatchBody')}
        actions={
          <Button variant="ghost" size="sm" onClick={onReset}>
            {t('library.empty.reset')}
          </Button>
        }
      />
    </div>
  )
}

/** A project without files: what this tab is for and the three ways files arrive. */
function FirstRun({
  project,
  canEdit,
  onUpload,
}: {
  project: Project
  canEdit: boolean
  onUpload: () => void
}) {
  const { t } = useTranslation('files')
  return (
    <div className="pt-9">
      <EmptyState
        title={t('library.empty.title', { project: project.name })}
        description={t('library.empty.body')}
        actions={
          canEdit ? (
            <Button variant="primary" size="sm" onClick={onUpload}>
              <Upload aria-hidden />
              {t('library.empty.upload')}
            </Button>
          ) : null
        }
      />
      <div className="mt-9 grid max-w-176 grid-cols-3 gap-7 border-t border-border pt-5 max-[820px]:grid-cols-1 max-[820px]:gap-4">
        {(['here', 'page', 'agent'] as const).map((way) => (
          <div key={way}>
            <h4 className="mb-1 text-sm font-semibold">{t(`library.empty.${way}Title`)}</h4>
            <p className="text-xs leading-normal text-fg-muted">
              {t(`library.empty.${way}Body`)
                .split('`')
                .map((part, index) =>
                  index % 2 ? (
                    <code key={index} className="rounded-xs bg-muted px-1 font-mono text-[0.72rem]">
                      {part}
                    </code>
                  ) : (
                    part
                  ),
                )}
            </p>
          </div>
        ))}
      </div>
    </div>
  )
}

import { Download, Link2, Upload } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { CSSProperties, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import type { Project } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Kbd } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { UploadDialog } from '@/features/files/UploadDialog'
import { canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useDebouncedValue } from '@/features/search/api'
import { useShell } from '@/features/shell/ShellContext'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import { useFileBatches, useFileList, useFilesSummary } from './api'
import type { ProjectFile } from './api'
import { useShareActions } from './details'
import { FilterBar } from './FilterBar'
import { FileTable, FileTableSkeleton } from './FileTable'
import { hasFilters, readFilters, summaryOrigins, toQuery, writeFilters } from './filters'
import type { FilesFilters, Lens } from './filters'
import { initiallyOpen } from './grouping'
import { HealthStrip, LensLine } from './HealthStrip'
import { fileNav, Ledger, LedgerSkeleton } from './Ledger'
import { useBytes } from './marks'
import { PreviewPanel, ShowOriginal } from './PreviewPanel'
import { Thumbnail } from './Thumbnail'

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
  const share = useShareActions(project)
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

  const focusedFile = table
    ? (rows.find((file) => fileNav(file.id) === focus) ?? rows[0])
    : undefined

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
        focus={focus ?? (rows[0] ? fileNav(rows[0].id) : null)}
        onFocus={setFocus}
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
          forceOpen={Boolean(filters.lens || filters.type || filters.by || filters.origin)}
          open={open}
          onToggle={toggle}
          focus={focus}
          onFocus={setFocus}
          peek={peek}
          onPeek={setPeek}
          peekActions={peekActions}
          rowActions={rowActions}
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

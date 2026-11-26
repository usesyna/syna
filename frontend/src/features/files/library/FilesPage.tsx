import { Download, Link2, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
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
import { cn } from '@/lib/cn'
import { useFileBatches, useFilesSummary } from './api'
import type { ProjectFile } from './api'
import { useShareActions } from './details'
import { FilterBar } from './FilterBar'
import { hasFilters, readFilters, summaryOrigins, toQuery, writeFilters } from './filters'
import type { FilesFilters, Lens } from './filters'
import { initiallyOpen } from './grouping'
import { HealthStrip, LensLine } from './HealthStrip'
import { Ledger, LedgerSkeleton } from './Ledger'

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
  const { t } = useTranslation('files')
  const [params, setParams] = useSearchParams()
  const filters = readFilters(params)
  const q = useDebouncedValue(filters.q, TYPING_MS)
  const query = toQuery(filters, q)
  const canEdit = canEditIn(project)
  const searchRef = useRef<HTMLInputElement>(null)
  const sentinel = useRef<HTMLDivElement>(null)
  const [uploading, setUploading] = useState(false)
  const [opened, setOpened] = useState<Set<string> | null>(null)
  const [focus, setFocus] = useState<string | null>(null)
  const [peek, setPeek] = useState<string | null>(null)
  const share = useShareActions(project)

  const summary = useFilesSummary(project.id, summaryOrigins(filters), query.state)
  const batches = useFileBatches(project.id, query)
  const loaded = batches.data?.pages.flatMap((page) => page.batches) ?? []
  const open = opened ?? new Set(initiallyOpen(loaded))
  const filtered = hasFilters(filters)
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = batches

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

  const empty = summary.data?.total.count === 0 && !filters.trash && !filtered

  return (
    <div className="relative min-w-0 pb-36">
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
        />
      )}
      <div className="max-w-270 px-4 pt-1.5 sm:px-8">
        {filters.lens && !filters.trash ? (
          <LensLine lens={filters.lens} summary={summary.data} onClear={() => setLens(undefined)} />
        ) : null}
        {empty ? (
          <FirstRun project={project} canEdit={canEdit} onUpload={() => setUploading(true)} />
        ) : batches.isPending ? (
          <LedgerSkeleton />
        ) : batches.isError ? (
          <LoadError error={batches.error} onRetry={() => void batches.refetch()} />
        ) : loaded.length ? (
          <div
            aria-busy={batches.isPlaceholderData || undefined}
            className={cn(
              'transition-opacity duration-(--duration-fast)',
              batches.isPlaceholderData && 'opacity-60',
            )}
          >
            <Ledger
              project={project}
              batches={loaded}
              query={query}
              forceOpen={Boolean(filters.lens || filters.type || filters.by || filters.origin || q)}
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
          </div>
        ) : filters.trash && !filtered ? (
          <div className="pt-9 pl-29 max-[820px]:pl-0">
            <EmptyState
              title={t('library.empty.trashTitle')}
              description={t('library.empty.trashBody')}
            />
          </div>
        ) : (
          <NoMatch
            q={filters.q.trim()}
            onReset={() =>
              setFilters({
                ...filters,
                q: '',
                lens: undefined,
                type: undefined,
                by: undefined,
                origin: undefined,
              })
            }
          />
        )}
      </div>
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

import { useQueryClient } from '@tanstack/react-query'
import {
  ArrowUpRight,
  Check,
  CheckCheck,
  Flag,
  Keyboard,
  Pencil,
  ShieldOff,
  Trash2,
  TriangleAlert,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { ApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm, iconXs } from '@/components/ui/icon'
import { Input, Textarea } from '@/components/ui/Input'
import { Kbd } from '@/components/ui/Kbd'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { memoryKeys, usePeopleNames, useWritableProjects } from '@/features/memories/api'
import type { RelatedItem } from '@/features/memories/api'
import { itemLabel, plainText, sourceVars } from '@/features/memories/describe'
import { useShortcuts } from '@/features/memories/keys'
import { Markdown } from '@/features/memories/Markdown'
import {
  ItemIcon,
  ItemLevel,
  TrustMark,
  useSourceName,
  useTypeName,
} from '@/features/memories/marks'
import { ScanMark } from '@/features/memories/summary'
import { ShortcutsDialog } from '@/features/memories/ShortcutsDialog'
import { UndoToast } from '@/features/memories/UndoToast'
import type { UndoMessage } from '@/features/memories/UndoToast'
import { canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import {
  approveAll,
  currentSafeSelection,
  isPendingFact,
  isSafeToBulkApprove,
  reviewKeys,
  sendDecision,
  useReviewQueue,
} from './api'
import type { Decision, ReviewEdit, ReviewEntry } from './api'
import { highlight, keywords } from './highlight'
import { ReviewNav } from './ReviewNav'

// How long a decision can be taken back before it is sent.
const UNDO_WINDOW = 6000

interface Pending {
  entry: ReviewEntry
  decision: Decision
  edit?: ReviewEdit
  timer: number
}

export function ReviewPage() {
  const { t } = useTranslation('review')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const scope = useProjectScope()
  const writable = useWritableProjects(workspace)
  const projectsLoaded = useProjects(workspace.id).isSuccess
  // In a project only its editors review; across the workspace, the editors of any project.
  const reviews = scope ? canEditIn(scope) : writable.length > 0
  const queue = useReviewQueue(workspace, scope?.id)
  const queryClient = useQueryClient()
  const notify = useToast()
  useScopedTitle(t('title'))

  const [decided, setDecided] = useState<Set<string>>(new Set())
  const [currentId, setCurrentId] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [conflictDrafts, setConflictDrafts] = useState<Record<string, ReviewEdit>>({})
  const [undo, setUndo] = useState<UndoMessage | null>(null)
  const [showKeys, setShowKeys] = useState(false)
  const [bulkEntries, setBulkEntries] = useState<ReviewEntry[] | null>(null)
  const [bulkPending, setBulkPending] = useState(false)
  const pending = useRef<Pending | null>(null)

  const all = useMemo(() => queue.data?.pages.flatMap((page) => page.items) ?? [], [queue.data])
  const open = all.filter((entry) => !decided.has(entry.item.id))
  const current = open.find((entry) => entry.item.id === (editingId ?? currentId)) ?? open[0]
  const draft = current && isPendingFact(current) ? conflictDrafts[current.item.id] : undefined
  const editing = Boolean(current && (editingId === current.item.id || draft))
  const position = current ? open.indexOf(current) : -1
  const safe = open.filter(isSafeToBulkApprove)
  const bulkSelection = bulkEntries ? currentSafeSelection(bulkEntries, open) : []

  const commit = useCallback(
    (item: Pending) => {
      window.clearTimeout(item.timer)
      sendDecision(item.entry, item.decision, item.edit)
        .then(() =>
          Promise.all([
            queryClient.invalidateQueries({ queryKey: ['memory', 'items'] }),
            queryClient.invalidateQueries({ queryKey: reviewKeys.counts }),
          ]),
        )
        .catch((error: unknown) => {
          // The decision did not stick: bring the entry back.
          const id = item.entry.item.id
          if (item.edit && error instanceof ApiError && error.code === 'fact.revision_conflict') {
            const edit = item.edit
            setConflictDrafts((drafts) => ({ ...drafts, [id]: edit }))
            setCurrentId(id)
          }
          setDecided((set) => {
            const next = new Set(set)
            next.delete(id)
            return next
          })
          notify({ tone: 'error', title: t('failed'), description: errorMessage(error) })
          void queryClient.invalidateQueries({ queryKey: memoryKeys.review(workspace.id) })
        })
    },
    [queryClient, notify, t, workspace.id],
  )

  // Leaving the page sends what is still waiting for its undo window.
  useEffect(
    () => () => {
      if (pending.current) commit(pending.current)
    },
    [commit],
  )

  function setEditing(edit: boolean) {
    if (!current) return
    setEditingId(edit ? current.item.id : null)
    if (!edit && draft) {
      const id = current.item.id
      setConflictDrafts((drafts) => {
        const next = { ...drafts }
        delete next[id]
        return next
      })
    }
  }

  function decide(decision: Decision, edit?: Pending['edit']) {
    if (!current) return
    if (pending.current) commit(pending.current)
    const entry = current
    const next = open[position + 1] ?? open[position - 1]
    const item: Pending = {
      entry,
      decision,
      edit,
      timer: window.setTimeout(() => {
        if (pending.current === item) {
          commit(item)
          pending.current = null
        }
      }, UNDO_WINDOW),
    }
    pending.current = item
    setDecided((set) => new Set(set).add(entry.item.id))
    setCurrentId(next?.item.id ?? null)
    setEditing(false)
    setUndo({
      id: item.timer,
      text: t(`done.${decision}`),
      undo: () => takeBack(item),
    })
  }

  function takeBack(item: Pending) {
    if (pending.current !== item) return
    window.clearTimeout(item.timer)
    pending.current = null
    setDecided((set) => {
      const next = new Set(set)
      next.delete(item.entry.item.id)
      return next
    })
    setCurrentId(item.entry.item.id)
  }

  function move(step: number) {
    const target = open[position + step]
    if (target) {
      setCurrentId(target.item.id)
      setEditingId(null)
    }
  }

  const fact = current ? isPendingFact(current) : false
  useShortcuts(
    {
      a: () => decide(fact ? 'approve' : 'resolve'),
      r: () => decide(fact ? 'reject' : 'dismiss'),
      e: () => fact && setEditing(true),
      j: () => move(1),
      k: () => move(-1),
      ArrowDown: () => move(1),
      ArrowUp: () => move(-1),
      o: () => {
        const url = current?.item.url ?? current?.evidence.find((item) => item.url)?.url
        if (url) window.open(url, '_blank', 'noopener,noreferrer')
      },
      z: () => {
        undo?.undo()
        setUndo(null)
      },
      '?': () => setShowKeys(true),
    },
    Boolean(current) && !editing,
  )

  async function bulkApprove() {
    if (!bulkEntries) return
    if (bulkSelection.length === 0) {
      setBulkEntries(null)
      return
    }
    setBulkPending(true)
    try {
      if (pending.current) {
        commit(pending.current)
        pending.current = null
      }
      const result = await approveAll(bulkSelection)
      const done = result.results.filter((outcome) => outcome.ok).map((outcome) => outcome.item_id)
      setDecided((set) => new Set([...set, ...done]))
      notify({ title: t('bulk.done', { count: done.length }) })
      setBulkEntries(null)
      void queryClient.invalidateQueries({ queryKey: memoryKeys.all })
    } catch (error) {
      notify({ tone: 'error', title: t('failed'), description: errorMessage(error) })
    } finally {
      setBulkPending(false)
    }
  }

  const left = open.length
  const more = Boolean(queue.hasNextPage)

  const shortcutGroups = [
    {
      title: t('keys.facts'),
      keys: [
        { keys: ['a'], label: t('keys.approve') },
        { keys: ['e'], label: t('keys.edit') },
        { keys: ['r'], label: t('keys.reject') },
      ],
    },
    {
      title: t('keys.reports'),
      keys: [
        { keys: ['a'], label: t('keys.resolve') },
        { keys: ['r'], label: t('keys.dismiss') },
      ],
    },
    {
      title: t('keys.flow'),
      keys: [
        { keys: ['j', 'k'], label: t('keys.move') },
        { keys: ['o'], label: t('keys.open') },
        { keys: ['z'], label: t('keys.undo') },
      ],
    },
  ]

  return (
    <div className="w-full max-w-280 px-4 pt-6 pb-24 sm:px-8">
      <ReviewNav />
      <header className="mt-4 flex flex-wrap items-end gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 basis-80">
          <h2 className="sr-only">{t('title')}</h2>
          {/* An empty queue says so below: no intro above it. */}
          {queue.isSuccess && left === 0 && !more ? null : (
            <p className="max-w-(--measure) text-sm text-fg-muted">
              {scope ? t('leadProject', { name: scope.name }) : t('leadShort')}
            </p>
          )}
        </div>
        {current ? (
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold text-fg tabular-nums" aria-live="polite">
              {more ? t('leftMore', { count: left }) : t('left', { count: left })}
            </span>
            {safe.length > 1 ? (
              <Button size="sm" onClick={() => setBulkEntries(safe)}>
                <CheckCheck aria-hidden />
                {t('bulk.action', { count: safe.length })}
              </Button>
            ) : null}
            <Tooltip content={t('keys.title')} shortcut="?">
              <IconButton
                tooltip={false}
                label={t('keys.title')}
                icon={<Keyboard aria-hidden />}
                onClick={() => setShowKeys(true)}
                className="hidden sm:inline-flex"
              />
            </Tooltip>
          </div>
        ) : null}
      </header>

      {current ? <Progress done={decided.size} left={left} /> : null}

      <div className="mt-6">
        {queue.isPending ? (
          <ReviewSkeleton />
        ) : queue.isError ? (
          <LoadError error={queue.error} onRetry={() => void queue.refetch()} />
        ) : current ? (
          <>
            <EntryView
              key={current.item.id}
              entry={current}
              editing={editing}
              draft={draft}
              onEdit={setEditing}
              onDecide={decide}
            />
            <UpNext
              entries={open.slice(position + 1, position + 6)}
              onPick={(id) => {
                setCurrentId(id)
                setEditingId(null)
              }}
            />
          </>
        ) : more ? (
          <div className="py-10 text-center">
            <Button loading={queue.isFetchingNextPage} onClick={() => void queue.fetchNextPage()}>
              {t('loadMore')}
            </Button>
          </div>
        ) : projectsLoaded && !reviews ? (
          <EmptyState
            icon={ShieldOff}
            titleAs="h3"
            title={t('noAccess.title')}
            description={scope ? t('noAccess.bodyProject') : t('noAccess.body')}
            actions={
              <Button asChild variant="primary">
                <Link
                  to={
                    scope
                      ? paths.projectTab(workspace.slug, scope.slug, 'memories')
                      : paths.memories(workspace.slug)
                  }
                >
                  {t('browse')}
                </Link>
              </Button>
            }
            className="py-6"
          />
        ) : (
          <CaughtUp reviewed={decided.size} />
        )}
      </div>

      <ShortcutsDialog open={showKeys} onOpenChange={setShowKeys} groups={shortcutGroups} />
      <ConfirmDialog
        open={bulkEntries !== null}
        onOpenChange={(open) => {
          if (!open) setBulkEntries(null)
        }}
        title={
          bulkSelection.length ? t('bulk.title', { count: bulkSelection.length }) : t('bulk.none')
        }
        confirmLabel={
          bulkSelection.length
            ? t('bulk.confirm', { count: bulkSelection.length })
            : tCommon('ui.close')
        }
        onConfirm={() => void bulkApprove()}
        pending={bulkPending}
      >
        {bulkSelection.length > 0 ? <p>{t('bulk.body')}</p> : null}
      </ConfirmDialog>
      <UndoToast message={undo} onDismiss={() => setUndo(null)} duration={UNDO_WINDOW} />
    </div>
  )
}

function Progress({ done, left }: { done: number; left: number }) {
  const total = done + left
  return (
    <div aria-hidden className="mt-5 h-0.5 overflow-hidden rounded-full bg-muted">
      <div
        className="h-full rounded-full bg-secondary transition-[width] duration-(--duration-base) ease-out motion-reduce:transition-none"
        style={{ width: `${total ? (done / total) * 100 : 0}%` }}
      />
    </div>
  )
}

/** The next few entries, so the queue reads as a flow rather than a stack of cards. */
function UpNext({ entries, onPick }: { entries: ReviewEntry[]; onPick: (id: string) => void }) {
  const { t } = useTranslation('review')
  if (!entries.length) return null
  return (
    <section aria-labelledby="up-next" className="mt-10">
      <h3 id="up-next" className="mb-1 text-xs font-semibold text-fg-subtle">
        {t('upNext')}
      </h3>
      <ul className="border-t border-border">
        {entries.map((entry) => (
          <li key={entry.item.id} className="border-b border-border">
            <button
              type="button"
              onClick={() => onPick(entry.item.id)}
              className="flex h-9 w-full cursor-pointer items-center gap-2.5 px-1 text-left text-sm text-fg-muted transition-colors duration-(--duration-fast) hover:bg-subtle hover:text-fg"
            >
              {isPendingFact(entry) ? (
                <ItemIcon item={entry.item} className={iconSm} />
              ) : (
                <Flag aria-hidden className={cn(iconSm, 'text-danger-text')} />
              )}
              <span className="min-w-0 flex-1 truncate">
                {itemLabel(entry.item) || t('untitled')}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function CaughtUp({ reviewed }: { reviewed: number }) {
  const { t } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const scope = useProjectScope()
  return (
    <EmptyState
      titleAs="h3"
      title={reviewed ? t('caughtUp.afterTitle', { count: reviewed }) : t('caughtUp.title')}
      description={scope ? t('caughtUp.bodyProject', { name: scope.name }) : t('caughtUp.body')}
      actions={
        <Button asChild variant="secondary">
          <Link
            to={
              scope
                ? paths.projectTab(workspace.slug, scope.slug, 'memories')
                : paths.memories(workspace.slug)
            }
          >
            {t('browse')}
          </Link>
        </Button>
      }
      className="py-10"
    />
  )
}

export function ReviewSkeleton() {
  const { t } = useTranslation()
  return (
    <div aria-busy className="grid gap-6 lg:grid-cols-2">
      <span className="sr-only">{t('ui.loading')}</span>
      {[0, 1].map((column) => (
        <div key={column} className="grid gap-3 rounded-lg border border-border p-5">
          <Skeleton className="h-3 w-32" />
          <Skeleton className="h-6 w-4/5" />
          <Skeleton className="h-3 w-full" />
          <Skeleton className="h-3 w-2/3" />
        </div>
      ))}
    </div>
  )
}

function EntryView({
  entry,
  editing,
  draft,
  onEdit,
  onDecide,
}: {
  entry: ReviewEntry
  editing: boolean
  draft?: ReviewEdit
  onEdit: (editing: boolean) => void
  onDecide: (decision: Decision, edit?: ReviewEdit) => void
}) {
  const { t } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const projects = useProjects(workspace.id).data ?? []
  const project = projects.find((item) => item.id === entry.item.project_id)
  const typeName = useTypeName()
  const sourceName = useSourceName()
  const fact = isPendingFact(entry)
  const item = entry.item
  const words = useMemo(
    () => keywords(`${item.title ?? ''} ${entry.body}`),
    [item.title, entry.body],
  )
  // A title that is the statement, or its start cut short, is said once: the statement leads.
  const label = itemLabel(item)
  const statement = plainText(entry.body).trim()
  const start = label.replace(/(…|\.\.\.)$/, '').trim()
  const statementLeads = Boolean(start) && statement.startsWith(start)

  return (
    <div className="grid items-start gap-6 transition-[opacity,translate] duration-(--duration-base) ease-out starting:translate-y-1 starting:opacity-0 motion-reduce:transition-none lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <section
        aria-labelledby="review-title"
        className="rounded-lg border border-border-strong bg-surface shadow-control"
      >
        <div className="px-5 pt-4 pb-5">
          <div
            className={cn(
              'flex items-center gap-1.5 text-xs text-fg-subtle',
              sourceVars(item.source_type),
            )}
          >
            {fact ? (
              <span className="font-semibold text-warning-text">{t('kind.fact')}</span>
            ) : (
              <span className="inline-flex items-center gap-1 font-semibold text-danger-text">
                <Flag aria-hidden className={iconXs} />
                {t('kind.reported')}
              </span>
            )}
            <span>·</span>
            <span className="truncate">
              {[typeName(item), project?.name].filter(Boolean).join(' · ')}
            </span>
          </div>
          {!editing || draft ? (
            <>
              {draft ? (
                <p className="mt-3 text-sm text-fg-muted" role="status">
                  {t(
                    draft.reviewRevision === item.review_revision
                      ? 'conflictLoading'
                      : 'conflictHelp',
                  )}
                </p>
              ) : null}
              <h2
                id="review-title"
                className={cn(
                  'mt-2 font-display leading-snug font-semibold tracking-heading text-balance',
                  statementLeads ? 'text-xl' : 'text-2xl',
                )}
              >
                {statementLeads ? statement : label || t('untitled')}
              </h2>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {isPersonal ? null : <ItemLevel rank={item.level_rank} />}
                <TrustMark item={item} />
              </div>
              {statementLeads ? null : (
                <div className="mt-4">
                  <Markdown>{entry.body}</Markdown>
                </div>
              )}
            </>
          ) : (
            <h2 id="review-title" className="sr-only">
              {t('editApprove')}
            </h2>
          )}
          {editing && (!draft || draft.reviewRevision !== item.review_revision) ? (
            <EditForm
              entry={entry}
              draft={draft}
              onCancel={() => onEdit(false)}
              onSave={(edit) => onDecide('approve', edit)}
            />
          ) : null}
        </div>

        {entry.reports.length ? <Reports entry={entry} /> : null}

        {editing ? null : (
          <div className="flex flex-wrap items-center gap-2 rounded-b-[calc(var(--radius-lg)-1px)] border-t border-border bg-subtle px-5 py-3">
            {fact ? (
              <>
                <ActionButton variant="primary" shortcut="A" onClick={() => onDecide('approve')}>
                  <Check aria-hidden />
                  {t('approve')}
                </ActionButton>
                <ActionButton shortcut="E" onClick={() => onEdit(true)}>
                  <Pencil aria-hidden />
                  {t('editApprove')}
                </ActionButton>
                <ActionButton variant="ghost" shortcut="R" onClick={() => onDecide('reject')}>
                  <X aria-hidden />
                  {t('reject')}
                </ActionButton>
              </>
            ) : (
              <>
                <ActionButton variant="primary" shortcut="A" onClick={() => onDecide('resolve')}>
                  <Check aria-hidden />
                  {t('resolve')}
                </ActionButton>
                <ActionButton variant="ghost" shortcut="R" onClick={() => onDecide('dismiss')}>
                  <X aria-hidden />
                  {t('dismiss')}
                </ActionButton>
                <Button asChild size="sm" variant="ghost" className="ml-auto">
                  <Link to={paths.memory(workspace.slug, item.id)}>
                    {t('openItem')}
                    <ArrowUpRight aria-hidden />
                  </Link>
                </Button>
              </>
            )}
          </div>
        )}
      </section>

      <section aria-labelledby="evidence-title" className="lg:pt-1">
        <h3 id="evidence-title" className="mb-2 text-xs font-semibold text-fg-subtle">
          {fact ? t('evidence') : t('original')}
        </h3>
        {fact ? (
          entry.evidence.length ? (
            <ul className="grid gap-2">
              {entry.evidence.map((evidence, index) => (
                <li key={evidence.id ?? `${evidence.state}-${index}`}>
                  <Evidence evidence={evidence} words={words} />
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-fg-subtle">{t('noEvidence')}</p>
          )
        ) : (
          <div className="rounded-md border border-border bg-subtle px-4 py-3 text-sm text-fg-muted">
            <p>
              {sourceName(item.source_type)}
              {item.url ? (
                <>
                  {' · '}
                  <a
                    href={item.url}
                    target="_blank"
                    rel="noopener noreferrer nofollow"
                    className="font-semibold text-secondary-text hover:underline"
                  >
                    {t('openOriginal')}
                  </a>
                </>
              ) : null}
            </p>
            <p className="mt-1">{t('reportedHelp')}</p>
          </div>
        )}
      </section>
    </div>
  )
}

function ActionButton({
  shortcut,
  variant = 'secondary',
  onClick,
  children,
}: {
  shortcut: string
  variant?: 'primary' | 'secondary' | 'ghost'
  onClick: () => void
  children: ReactNode
}) {
  return (
    <Button size="sm" variant={variant} onClick={onClick}>
      {children}
      <Kbd
        tone={variant === 'primary' ? 'inverse' : 'default'}
        className="ml-0.5 hidden sm:inline-flex"
      >
        {shortcut}
      </Kbd>
    </Button>
  )
}

/** One source of a fact, with the words it shares with the fact marked. */
export function Evidence({ evidence, words }: { evidence: RelatedItem; words: string[] }) {
  const { t } = useTranslation('review')
  const sourceName = useSourceName()
  if (evidence.state !== 'available') {
    return (
      <p className="flex items-center gap-2 rounded-md border border-dashed border-border px-4 py-3 text-sm text-fg-subtle">
        {evidence.state === 'restricted' ? (
          <ShieldOff aria-hidden className={iconSm} />
        ) : (
          <Trash2 aria-hidden className={iconSm} />
        )}
        {evidence.state === 'restricted' ? t('restricted') : t('removed')}
      </p>
    )
  }
  const text = plainText(evidence.excerpt ?? '')
  return (
    <article
      className={cn(
        'rounded-md border border-border bg-subtle px-4 py-3',
        sourceVars(evidence.source_type ?? ''),
      )}
    >
      <p className="flex items-center gap-1.5 text-xs text-fg-subtle">
        <ItemIcon item={evidence} className={iconSm} />
        {sourceName(evidence.source_type ?? '')}
        {evidence.url ? (
          <a
            href={evidence.url}
            target="_blank"
            rel="noopener noreferrer nofollow"
            className="ml-auto inline-flex items-center gap-0.5 font-semibold text-secondary-text hover:underline"
          >
            {t('openIn', { source: sourceName(evidence.source_type ?? '') })}
            <ArrowUpRight aria-hidden className={iconXs} />
          </a>
        ) : null}
      </p>
      <p className="mt-1 font-semibold text-fg">{itemLabel(evidence) || t('untitled')}</p>
      {text ? (
        <p className="mt-1 text-sm leading-relaxed text-fg-muted">
          {highlight(text, words).map((segment, index) =>
            segment.match ? (
              <mark
                key={index}
                className="rounded-xs bg-warning-soft px-0 text-fg [box-decoration-break:clone]"
              >
                {segment.text}
              </mark>
            ) : (
              <span key={index}>{segment.text}</span>
            ),
          )}
        </p>
      ) : null}
      {evidence.from_scan ? <ScanMark className="mt-2" /> : null}
      {evidence.changed ? (
        <p className="mt-2 flex items-center gap-1 text-xs font-medium text-warning-text">
          <TriangleAlert aria-hidden className={iconXs} />
          {t('changed')}
        </p>
      ) : null}
    </article>
  )
}

function Reports({ entry }: { entry: ReviewEntry }) {
  const { t, i18n } = useTranslation('review')
  const workspace = useCurrentWorkspace()
  const names = usePeopleNames(workspace)
  return (
    <ul className="grid gap-2 border-t border-border px-5 py-4">
      {entry.reports.map((report) => (
        <li key={report.id} className="text-sm">
          <p className="flex flex-wrap items-center gap-x-2 text-fg">
            <Flag aria-hidden className={cn(iconXs, 'text-danger-text')} />
            <span className="font-semibold">{t(`reason.${report.reason}`)}</span>
            <span className="text-xs text-fg-subtle">
              {[
                report.reporter_id ? names.get(report.reporter_id) : null,
                formatRelative(report.created_at, i18n.language),
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </p>
          {report.note ? <p className="mt-0.5 pl-5 text-fg-muted">“{report.note}”</p> : null}
        </li>
      ))}
    </ul>
  )
}

function EditForm({
  entry,
  draft,
  onCancel,
  onSave,
}: {
  entry: ReviewEntry
  draft?: ReviewEdit
  onCancel: () => void
  onSave: (edit: ReviewEdit) => void
}) {
  const { t } = useTranslation('review')
  const [title, setTitle] = useState((draft ? draft.title : entry.item.title) ?? '')
  const [body, setBody] = useState(draft?.body ?? entry.body)
  const [reviewRevision] = useState(entry.item.review_revision)

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (body.trim()) onSave({ title: title.trim() || null, body, reviewRevision })
  }

  return (
    <form
      onSubmit={submit}
      onKeyDown={(event) => {
        if (event.key === 'Escape') {
          event.preventDefault()
          onCancel()
        }
        if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
          event.preventDefault()
          submit()
        }
      }}
      className="mt-3 grid gap-3"
    >
      {draft ? <p className="text-sm font-semibold text-fg">{t('conflictDraft')}</p> : null}
      <Input
        aria-label={t('editTitle')}
        value={title}
        onChange={(event) => setTitle(event.target.value)}
        className="font-display text-lg font-semibold"
      />
      <Textarea
        aria-label={t('editBody')}
        autoFocus
        rows={5}
        value={body}
        onChange={(event) => setBody(event.target.value)}
      />
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" size="sm" variant="primary" disabled={!body.trim()}>
          <Check aria-hidden />
          {t('saveApprove')}
          <Kbd tone="inverse" className="ml-0.5 hidden sm:inline-flex">
            ⌘↵
          </Kbd>
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          {t('cancelEdit')}
          <Kbd className="ml-0.5 hidden sm:inline-flex">esc</Kbd>
        </Button>
      </div>
    </form>
  )
}

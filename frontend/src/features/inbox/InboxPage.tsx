import {
  AtSign,
  ChevronRight,
  FileCheck,
  FolderInput,
  GitCompareArrows,
  ListChecks,
  ShieldCheck,
} from 'lucide-react'
import { memo, useContext, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { useTranslation } from 'react-i18next'
import { useWorkspaces } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Count } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Kbd } from '@/components/ui/Kbd'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { FileDialog } from '@/features/capture/FileDialog'
import { WorkspaceMark } from '@/features/home/WorkspaceMark'
import { dueDay, localDay } from '@/features/home/feed'
import { useShortcuts } from '@/features/memories/keys'
import { useMemoryItem } from '@/features/memories/api'
import { projectActivityEdited } from '@/features/projects/activityEvents'
import { kindOf } from '@/features/notifications/kinds'
import { ContradictionPreview } from '@/features/review/ContradictionPreview'
import {
  statement,
  useContradictionCount,
  useContradictions,
  wording,
} from '@/features/review/contradictions'
import type { Contradiction } from '@/features/review/contradictions'
import {
  ShellPageContext,
  TopBarSlot,
  useCurrentWorkspace,
  usePageTitle,
} from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { useInboxRouting, useRoutingCounts } from '@/features/sources/api'
import { SortNotice } from '@/features/sources/SortNotice'
import { cn } from '@/lib/cn'
import { useKept } from '@/lib/useKept'
import { paths } from '@/lib/paths'
import { formatDate, formatRelative } from '@/lib/format'
import { usePhone } from '@/lib/layout'
import { actionsFor, keyFor, useInboxActions } from './actions'
import { InboxContext } from './api'
import { Detail } from './Detail'
import { kinds } from './feed'
import type { Entry } from './feed'
import { RoutingDetail, RoutingSection, routeEntries, routingTotals } from './Routing'

const icons = {
  people: AtSign,
  review: ShieldCheck,
  approval: FileCheck,
  task: ListChecks,
  file: FolderInput,
}
export function InboxPage() {
  const inbox = useContext(InboxContext)!
  const shell = useContext(ShellPageContext)!
  const { t } = useTranslation(['inbox', 'memories'])
  const [drafts, setDrafts] = useState<ReadonlyMap<string, string>>(() => new Map())
  function writeDraft(id: string, body: string) {
    setDrafts((previous) => {
      const next = new Map(previous)
      if (body) next.set(id, body)
      else next.delete(id)
      return next
    })
  }
  usePageTitle(t('title'))
  const scope = shell.allWorkspaces ? undefined : shell.workspace.id
  const items = useMemo(
    () => (scope ? inbox.items.filter((item) => item.workspace.id === scope) : inbox.items),
    [inbox.items, scope],
  )
  if (inbox.error) return <LoadError error={inbox.error} onRetry={inbox.retry} />
  return (
    <>
      <Queue
        key={scope ?? 'all'}
        items={items}
        hide={inbox.hide}
        drafts={drafts}
        writeDraft={writeDraft}
      />
      {inbox.loadMore && (
        <Button className="mx-6" onClick={inbox.loadMore}>
          {t('memories:list.loadMore')}
        </Button>
      )}
    </>
  )
}

function Queue({
  items,
  hide,
  drafts,
  writeDraft,
}: {
  items: Entry[]
  hide: (id: string, until?: string) => void
  drafts: ReadonlyMap<string, string>
  writeDraft: (id: string, body: string) => void
}) {
  const { t, i18n } = useTranslation(['inbox', 'tasks', 'memories', 'review'])
  const language = i18n.language
  const { t: noticeText } = useTranslation('notifications')
  const label = useWorkspaceLabel()
  const workspace = useCurrentWorkspace()
  const phone = usePhone()
  const [groupBy, setGroupBy] = useState<'type' | 'workspace'>('type')
  const { tab, setTab, counts, countsError, retryCounts, loading } = useContext(InboxContext)!
  const { t: common } = useTranslation()
  const shell = useContext(ShellPageContext)!
  const totals = { all: 0, review: 0, approval: 0, people: 0, task: 0, file: 0, sort: 0 }
  const workspaceCounts = new Map<string, number>()
  for (const row of counts ?? []) {
    if (!shell.allWorkspaces && row.workspace_id !== workspace.id) continue
    const fields = {
      all: row.count,
      review: row.review,
      approval: row.approvals,
      people: row.people,
      task: row.visible_tasks,
      file: row.captures,
      sort: 0,
    }
    workspaceCounts.set(row.workspace_id, fields[tab])
    for (const kind of ['all', ...kinds] as const) totals[kind] += fields[kind]
  }
  const [selection, setSelection] = useState<string | null>(null)
  const [pairId, setPairId] = useState<string | null>(null)
  const [routeId, setRouteId] = useState<string | null>(null)
  const workspaces = useWorkspaces()
  // Items to sort and rules to accept: counted in full in every tab, listed a page at a
  // time in "All" and "To sort".
  const showsRouting = tab === 'all' || tab === 'sort'
  const routeScope = shell.allWorkspaces ? undefined : workspace.id
  const routing = useInboxRouting(showsRouting, routeScope)
  const routingCounts = useRoutingCounts(true)
  const routeTotals = routingTotals(routingCounts.data, routeScope)
  const allRoutes = useMemo(
    () => routeEntries(routing.data, workspaces, routeScope),
    [routing.data, workspaces, routeScope],
  )
  const routes = showsRouting ? allRoutes : []
  const routingLoading = showsRouting && routing.isPending
  totals.sort = routeTotals.items + routeTotals.rules
  totals.all += totals.sort
  // Facts that disagree: one line with their number, below what waits for the person, and
  // out of every total. The list is read once it is opened.
  const [pairsOpen, setPairsOpen] = useState(false)
  const listsPairs = tab === 'all' || tab === 'review'
  const showsPairs = listsPairs && pairsOpen
  const pairScope = shell.allWorkspaces ? undefined : workspace.id
  const pairCountQuery = useContradictionCount(pairScope, undefined, listsPairs)
  const pairCount = pairCountQuery.data
  const pairQuery = useContradictions(pairScope, undefined, 'open', showsPairs)
  const pairs = useMemo(
    () => (showsPairs ? (pairQuery.data?.pages.flatMap((page) => page.items) ?? []) : []),
    [showsPairs, pairQuery.data],
  )
  const pairsLoading = showsPairs && pairQuery.isPending
  const pairsError = showsPairs && pairQuery.isError
  // "Caught up" only once everything listed here has been read: a list that failed says so
  // instead, with a retry.
  const settled = !loading && !pairsLoading && !pairsError && (!showsRouting || routing.isSuccess)
  // Totals only once every count they add up is in: a count that failed is not zero.
  const counted = (kind: keyof typeof totals) =>
    kind === 'sort'
      ? routingCounts.isSuccess
      : Boolean(counts) && (kind !== 'all' || routingCounts.isSuccess)
  const list = useRef<HTMLDivElement>(null)
  const actions = useInboxActions(hide)
  const { grouped, ordered } = useMemo(() => {
    const groups = new Map<string, Entry[]>()
    for (const item of items) {
      const key = groupBy === 'type' ? item.kind : item.workspace.id
      const group = groups.get(key)
      if (group) group.push(item)
      else groups.set(key, [item])
    }
    const grouped = [...groups.values()].sort(([a], [b]) =>
      groupBy === 'type'
        ? kinds.indexOf(a!.kind) - kinds.indexOf(b!.kind)
        : label(a!.workspace).localeCompare(label(b!.workspace), language),
    )
    return { grouped, ordered: grouped.flat() }
  }, [items, groupBy, label, language])
  const chosenRoute = routes.find((item) => item.id === routeId)
  const pair = chosenRoute
    ? undefined
    : (pairs.find((item) => item.id === pairId) ?? (ordered.length ? undefined : pairs[0]))
  const current =
    pair || chosenRoute ? undefined : (ordered.find((i) => i.id === selection) ?? ordered[0])
  const route = chosenRoute ?? (!pair && !current ? routes[0] : undefined)
  const review = current?.kind === 'review' ? current : undefined
  const factQuery = useMemoryItem(review?.id, review?.fact.updated_at)
  const fact = factQuery.data
  const reviewedVersion =
    !factQuery.isError &&
    fact?.review_status === 'pending' &&
    fact.evidence.every((source) => source.state === 'available')
      ? fact.updated_at
      : undefined
  const allowed = current ? actionsFor(current) : []
  const reviewAction = (action: (typeof allowed)[number]) =>
    current?.kind === 'review' && (action === 'approve' || action === 'reject')
  function move(by: number) {
    if (!current) return
    const next = ordered[ordered.indexOf(current) + by]
    if (next) {
      setSelection(next.id)
      list.current?.querySelector<HTMLButtonElement>(`[data-entry="${next.id}"]`)?.focus()
    }
  }
  function act(action: (typeof allowed)[number]) {
    if (!current) return
    const index = ordered.indexOf(current)
    const next = (ordered[index + 1] ?? ordered[index - 1])?.id ?? null
    if (reviewAction(action)) {
      if (reviewedVersion)
        actions.act(current, action, {
          version: reviewedVersion,
          onSuccess: () => {
            if (action === 'approve') projectActivityEdited(fact?.project_id)
            setSelection((previous) => (previous === selection ? next : previous))
          },
        })
    } else {
      if (action !== 'file') setSelection(next)
      actions.act(current, action)
    }
  }
  useShortcuts(
    {
      j: () => move(1),
      k: () => move(-1),
      ...(actions.undo && { z: actions.undo }),
      ...Object.fromEntries(
        allowed.map((action) => [
          keyFor[action],
          (event: KeyboardEvent) => {
            if (!event.repeat && !actions.busy) act(action)
          },
        ]),
      ),
    },
    !actions.filing,
  )
  function title(item: Entry) {
    if (item.kind === 'approval' && item.publication.title === null)
      return t('approval.redacted.title')
    if (item.kind !== 'people') return item.title || t('untitled')
    const notice = item.notice
    const sentence = noticeText(`kinds.${kindOf(notice.kind)}`, {
      context: notice.place ? 'place' : undefined,
      place: notice.place,
    })
    if (['message_reminder', 'access_review', 'access_review_ended'].includes(notice.kind))
      return sentence
    return [notice.actor ?? noticeText('someone'), sentence].join(' ')
  }
  const pairSlug = pair && workspaces.find((item) => item.id === pair.workspace_id)?.slug
  const pairDetail = pair && pairSlug && (
    <ContradictionPreview
      key={pair.id}
      pair={pair}
      workspaceSlug={pairSlug}
      personal={workspaces.find((item) => item.id === pair.workspace_id)?.kind === 'personal'}
    />
  )
  const routeDetail = route && (
    <RoutingDetail key={route.id} entry={route} onDone={() => setRouteId(null)} />
  )
  const { kept, place } = useKept(
    current && (
      <Detail
        key={current.id}
        entry={current}
        title={title(current)}
        replyBody={drafts.get(current.id) ?? ''}
        setReplyBody={(body) => writeDraft(current.id, body)}
        factQuery={factQuery}
      >
        {allowed.map((action) => (
          <Button
            key={action}
            size="sm"
            variant={['approve', 'file', 'done'].includes(action) ? 'secondary' : 'ghost'}
            disabled={actions.busy || (reviewAction(action) && !reviewedVersion)}
            onClick={() => act(action)}
          >
            {t(`actions.${action}`)}
            <Kbd>{keyFor[action].toUpperCase()}</Kbd>
          </Button>
        ))}
      </Detail>
    ),
  )
  const detail = current && <div ref={place} className="contents" />
  return (
    <>
      {kept}
      <TopBarSlot slot="actions">
        <Button asChild size="sm" variant="ghost">
          <Link to={paths.tasks(workspace.slug)}>{t('tasks:title')}</Link>
        </Button>
        <span className="hidden items-center gap-1 text-xs text-fg-muted sm:inline-flex [@media(hover:none)]:hidden">
          <Kbd>J</Kbd>
          <Kbd>K</Kbd>
          {t('move')}
        </span>
        {actions.undo && (
          <Button size="xs" variant="ghost" onClick={actions.undo} disabled={actions.busy}>
            {t('undo')}
            <Kbd>Z</Kbd>
          </Button>
        )}
      </TopBarSlot>
      <div
        className={cn(
          'min-h-full',
          !phone &&
            'grid h-full grid-cols-[minmax(0,24rem)_minmax(0,1fr)] narrow:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]',
        )}
      >
        <div ref={list} className="min-w-0 overflow-y-auto border-border p-3 sm:border-r">
          <header className="flex flex-wrap items-center justify-between gap-2 px-1">
            <h1 className="font-display text-2xl font-semibold">
              {t('title')}
              {counted(tab) && (
                <>
                  {' '}
                  <span className="text-sm font-normal text-fg-subtle">{totals[tab]}</span>
                </>
              )}
            </h1>
            <SegmentedControl
              label={t('group')}
              value={groupBy}
              onValueChange={setGroupBy}
              options={[
                { value: 'type', label: t('byType') },
                { value: 'workspace', label: t('byWorkspace') },
              ]}
            />
          </header>
          <div
            className="mt-3 flex flex-wrap gap-x-3 border-b border-border"
            role="group"
            aria-label={t('filter')}
          >
            {(
              [
                'all',
                ...kinds,
                ...(totals.sort || tab === 'sort' || allRoutes.length ? (['sort'] as const) : []),
              ] as const
            ).map((kind) => (
              <button
                key={kind}
                type="button"
                aria-pressed={kind === tab}
                onClick={() => {
                  setTab(kind)
                  setSelection(null)
                  setPairId(null)
                  setRouteId(null)
                }}
                className={cn(
                  'flex shrink-0 items-center gap-1 border-b-2 border-transparent px-1 py-2 text-xs text-fg-muted hover:text-fg focus-visible:shadow-focus',
                  kind === tab && 'border-secondary font-semibold text-fg',
                )}
              >
                {t(`tabs.${kind}`)} {counted(kind) && <Count value={totals[kind]} />}
              </button>
            ))}
          </div>
          {countsError && (
            <div role="alert" className="flex flex-wrap items-center gap-2 px-1 pt-3 text-sm">
              <span>{t('countsError')}</span>
              <Button size="xs" onClick={retryCounts}>
                {common('load.retry')}
              </Button>
            </div>
          )}
          {listsPairs && pairCountQuery.isError && (
            <div role="alert" className="flex flex-wrap items-center gap-2 px-1 pt-3 text-sm">
              <span>{t('review:contradictions.inbox.countError')}</span>
              <Button size="xs" onClick={() => void pairCountQuery.refetch()}>
                {common('load.retry')}
              </Button>
            </div>
          )}
          {routingCounts.isError && (
            <div role="alert" className="flex flex-wrap items-center gap-2 px-1 pt-3 text-sm">
              <span>{t('routing.countsError')}</span>
              <Button size="xs" onClick={() => void routingCounts.refetch()}>
                {common('load.retry')}
              </Button>
            </div>
          )}
          {showsRouting && routing.isError && (
            <div role="alert" className="flex flex-wrap items-center gap-2 px-1 pt-3 text-sm">
              <span>{t('routing.error')}</span>
              <Button size="xs" onClick={() => void routing.refetch()}>
                {common('load.retry')}
              </Button>
            </div>
          )}
          {(loading || routingLoading) && <ListLoading className="px-6" />}
          {routes.length > 0 && (
            <div className="px-1 pt-3">
              <SortNotice workspaceId={routeScope} />
            </div>
          )}
          {routes.length > 0 && (
            <RoutingSection
              entries={routes}
              totals={routingCounts.isSuccess ? routeTotals : undefined}
              selected={route?.id}
              onSelect={(id) => {
                setPairId(null)
                setRouteId(id)
              }}
              detail={phone ? routeDetail : undefined}
              more={
                routing.hasNextPage ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    loading={routing.isFetchingNextPage}
                    onClick={() => void routing.fetchNextPage()}
                  >
                    {t('memories:list.loadMore')}
                  </Button>
                ) : undefined
              }
            />
          )}
          {grouped.map((group) => {
            const first = group[0]!
            const Icon = icons[first.kind]
            return (
              <section key={groupBy === 'type' ? first.kind : first.workspace.id} className="mt-4">
                <h2 className="mb-1 flex items-center gap-2 px-2 text-xs font-semibold text-fg-muted">
                  {groupBy === 'type' ? (
                    <Icon aria-hidden className="size-4" />
                  ) : (
                    <WorkspaceMark workspace={first.workspace} />
                  )}
                  {groupBy === 'type' ? t(`groups.${first.kind}`) : label(first.workspace)}{' '}
                  {(groupBy === 'type' ? counted(first.kind) : counts) && (
                    <Count
                      value={
                        groupBy === 'type'
                          ? totals[first.kind]
                          : (workspaceCounts.get(first.workspace.id) ?? 0)
                      }
                    />
                  )}
                </h2>
                <ul>
                  {group.map((item) => (
                    <li key={item.id}>
                      <InboxRow
                        item={item}
                        title={title(item)}
                        selected={current?.id === item.id}
                        onSelect={(id) => {
                          setPairId(null)
                          setRouteId(null)
                          setSelection(id)
                        }}
                      />
                      {phone && current?.id === item.id && detail}
                    </li>
                  ))}
                </ul>
              </section>
            )
          })}
          {listsPairs && Boolean(pairCount) && (
            <PairSection
              pairs={pairs}
              total={pairCount}
              open={pairsOpen}
              onToggle={() => {
                setPairsOpen(!pairsOpen)
                setPairId(null)
              }}
              selected={pair?.id}
              onSelect={(id) => {
                setRouteId(null)
                setPairId(id)
              }}
              detail={phone ? pairDetail : undefined}
              more={
                pairsError ? (
                  <div role="alert" className="flex flex-wrap items-center gap-2 text-sm">
                    <span>{t('review:contradictions.inbox.error')}</span>
                    <Button size="xs" onClick={() => void pairQuery.refetch()}>
                      {common('load.retry')}
                    </Button>
                  </div>
                ) : pairsLoading ? (
                  <ListLoading />
                ) : pairQuery.hasNextPage ? (
                  <Button
                    size="sm"
                    variant="ghost"
                    loading={pairQuery.isFetchingNextPage}
                    onClick={() => void pairQuery.fetchNextPage()}
                  >
                    {t('memories:list.loadMore')}
                  </Button>
                ) : undefined
              }
            />
          )}
          {phone && settled && !current && !pair && !route && (
            <EmptyState title={t('caughtUp')} description={t('empty')} className="p-6" />
          )}
        </div>
        {!phone && (
          <div className="min-w-0 overflow-y-auto">
            {(pair ? pairDetail : (detail ?? routeDetail)) ??
              (settled && (
                <EmptyState title={t('caughtUp')} description={t('empty')} className="p-8" />
              ))}
          </div>
        )}
      </div>
      <FileDialog capture={actions.filing} onClose={actions.closeFile} />
    </>
  )
}

/** Facts that disagree: a line that opens to the list, where each opens a preview. */
function PairSection({
  pairs,
  total,
  open,
  onToggle,
  selected,
  onSelect,
  detail,
  more,
}: {
  pairs: Contradiction[]
  open: boolean
  onToggle: () => void
  /** Every open pair, when counted. */
  total: number | undefined
  selected: string | undefined
  onSelect: (id: string) => void
  detail?: ReactNode
  more?: ReactNode
}) {
  const { t, i18n } = useTranslation('review')
  return (
    <section className="mt-4">
      <h2 className="mb-1">
        <button
          type="button"
          aria-expanded={open}
          onClick={onToggle}
          className="flex w-full items-center gap-2 rounded-sm px-2 py-1.5 text-xs font-semibold text-fg-muted hover:bg-subtle hover:text-fg focus-visible:shadow-focus"
        >
          <GitCompareArrows aria-hidden className="size-4" />
          {t('contradictions.inbox.title')} {total !== undefined && <Count value={total} />}
          <ChevronRight
            aria-hidden
            className={cn('ml-auto size-4 transition-transform', open && 'rotate-90')}
          />
        </button>
      </h2>
      <ul>
        {pairs.map((pair) => (
          <li key={pair.id}>
            <button
              type="button"
              aria-current={selected === pair.id || undefined}
              onClick={() => onSelect(pair.id)}
              className={cn(
                'flex w-full items-start gap-2 rounded-sm p-2 text-left hover:bg-subtle focus-visible:shadow-focus',
                selected === pair.id && 'bg-secondary-soft',
              )}
            >
              <GitCompareArrows aria-hidden className="mt-0.5 size-4 shrink-0 text-warning-text" />
              <span className="min-w-0">
                <span className="line-clamp-2 text-sm font-medium">
                  {t('contradictions.inbox.row', {
                    first: statement(pair.facts[0]!),
                    second: statement(pair.facts[1]!),
                  })}
                </span>
                <span className="mt-1 block text-xs text-fg-subtle">
                  {t(`contradictions.relation.${pair.relation}`, { context: wording(pair) })} ·{' '}
                  {formatRelative(pair.created_at, i18n.language)}
                </span>
              </span>
            </button>
            {selected === pair.id && detail}
          </li>
        ))}
      </ul>
      {open && more ? <div className="px-2 pt-1">{more}</div> : null}
    </section>
  )
}

// Browser rendering containment keeps offscreen rows cheap while leaving them
// available for tabbing, keyboard selection and find-in-page.
const InboxRow = memo(function InboxRow({
  item,
  title,
  selected,
  onSelect,
}: {
  item: Entry
  title: string
  selected: boolean
  onSelect: (id: string) => void
}) {
  const { t, i18n } = useTranslation('inbox')
  const label = useWorkspaceLabel()
  const Icon = icons[item.kind]
  const day = item.kind === 'task' && dueDay(item.row)
  return (
    <button
      type="button"
      data-entry={item.id}
      aria-current={selected || undefined}
      onClick={() => onSelect(item.id)}
      className={cn(
        'flex w-full items-start gap-2 rounded-sm p-2 text-left hover:bg-subtle focus-visible:shadow-focus',
        '[content-visibility:auto] [contain-intrinsic-block-size:auto_var(--space-12)]',
        selected && 'bg-secondary-soft',
      )}
    >
      {item.kind === 'people' && item.notice.actor ? (
        <Avatar name={item.notice.actor} userId={item.notice.actor_id} size="sm" decorative />
      ) : (
        <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-secondary-text" />
      )}
      <span className="min-w-0">
        <span className="line-clamp-2 text-sm font-medium">{title}</span>
        <span className="mt-1 flex flex-wrap items-center gap-1 text-xs text-fg-subtle narrow:block narrow:[&>:first-child]:mr-1 narrow:[&>:first-child]:inline-grid">
          <WorkspaceMark workspace={item.workspace} />
          {[label(item.workspace), item.place].filter(Boolean).join(' / ')} ·{' '}
          {day ? (
            <span className={day < localDay(new Date()) ? 'text-danger' : undefined}>
              {t('dueDate', {
                date: formatDate(day + 'T12:00:00', i18n.language),
              })}
            </span>
          ) : item.kind === 'approval' ? (
            t('approval.expires', {
              when: formatRelative(item.publication.expires_at, i18n.language),
            })
          ) : (
            formatRelative(item.at, i18n.language)
          )}
        </span>
      </span>
    </button>
  )
})

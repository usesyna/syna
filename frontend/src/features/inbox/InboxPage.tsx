import { AtSign, FolderInput, ListChecks, ShieldCheck } from 'lucide-react'
import { memo, useContext, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import { useTranslation } from 'react-i18next'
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
import {
  ShellPageContext,
  TopBarSlot,
  useCurrentWorkspace,
  usePageTitle,
} from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { formatDate, formatRelative } from '@/lib/format'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { actionsFor, keyFor, useInboxActions } from './actions'
import { InboxContext } from './api'
import { Detail } from './Detail'
import { kinds } from './feed'
import type { Entry } from './feed'

const icons = { people: AtSign, review: ShieldCheck, task: ListChecks, file: FolderInput }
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
  const { t, i18n } = useTranslation(['inbox', 'tasks'])
  const language = i18n.language
  const { t: noticeText } = useTranslation('notifications')
  const label = useWorkspaceLabel()
  const workspace = useCurrentWorkspace()
  const phone = useMediaQuery(PHONE)
  const [groupBy, setGroupBy] = useState<'type' | 'workspace'>('type')
  const { tab, setTab, counts, countsError, retryCounts, loading } = useContext(InboxContext)!
  const { t: common } = useTranslation()
  const shell = useContext(ShellPageContext)!
  const totals = { all: 0, review: 0, people: 0, task: 0, file: 0 }
  const workspaceCounts = new Map<string, number>()
  for (const row of counts ?? []) {
    if (!shell.allWorkspaces && row.workspace_id !== workspace.id) continue
    const fields = {
      all: row.count,
      review: row.review,
      people: row.people,
      task: row.visible_tasks,
      file: row.captures,
    }
    workspaceCounts.set(row.workspace_id, fields[tab])
    for (const kind of ['all', ...kinds] as const) totals[kind] += fields[kind]
  }
  const [selection, setSelection] = useState<string | null>(null)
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
  const current = ordered.find((i) => i.id === selection) ?? ordered[0]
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
    action === 'approve' || action === 'reject'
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
    if (item.kind !== 'people') return item.title || t('untitled')
    const notice = item.notice
    const sentence = noticeText(`kinds.${kindOf(notice.kind)}`, {
      context: notice.place ? 'place' : undefined,
      place: notice.place,
    })
    if (notice.kind === 'message_reminder') return sentence
    return [notice.actor ?? noticeText('someone'), sentence].join(' ')
  }
  const detail = current && (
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
  )
  return (
    <>
      <TopBarSlot slot="actions">
        <Button asChild size="sm" variant="ghost">
          <Link to={paths.tasks(workspace.slug)}>{t('tasks:title')}</Link>
        </Button>
        <span className="hidden items-center gap-1 text-xs text-fg-muted sm:inline-flex">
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
          !phone && 'grid h-full grid-cols-[minmax(0,24rem)_minmax(0,1fr)]',
        )}
      >
        <div ref={list} className="min-w-0 overflow-y-auto border-border p-3 sm:border-r">
          <header className="flex flex-wrap items-center justify-between gap-2 px-1">
            <h1 className="font-display text-2xl font-semibold">
              {t('title')}
              {counts && (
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
            className="mt-3 flex gap-3 overflow-x-auto border-b border-border"
            role="group"
            aria-label={t('filter')}
          >
            {(['all', ...kinds] as const).map((kind) => (
              <button
                key={kind}
                type="button"
                aria-pressed={kind === tab}
                onClick={() => {
                  setTab(kind)
                  setSelection(null)
                }}
                className={cn(
                  'flex shrink-0 items-center gap-1 border-b-2 border-transparent px-1 py-2 text-xs text-fg-muted hover:text-fg focus-visible:shadow-focus',
                  kind === tab && 'border-secondary font-semibold text-fg',
                )}
              >
                {t(`tabs.${kind}`)} {counts && <Count value={totals[kind]} />}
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
          {loading && <ListLoading className="px-6" />}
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
                  {counts && (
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
                        onSelect={setSelection}
                      />
                      {phone && current?.id === item.id && detail}
                    </li>
                  ))}
                </ul>
              </section>
            )
          })}
          {phone && !loading && !current && (
            <EmptyState title={t('caughtUp')} description={t('empty')} className="p-6" />
          )}
        </div>
        {!phone && (
          <div className="min-w-0 overflow-y-auto">
            {detail ??
              (!loading && (
                <EmptyState title={t('caughtUp')} description={t('empty')} className="p-8" />
              ))}
          </div>
        )}
      </div>
      <FileDialog capture={actions.filing} onClose={actions.closeFile} />
    </>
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
        <span className="mt-1 flex flex-wrap items-center gap-1 text-xs text-fg-subtle">
          <WorkspaceMark workspace={item.workspace} />
          {[label(item.workspace), item.place].filter(Boolean).join(' / ')} ·{' '}
          {day ? (
            <span className={day < localDay(new Date()) ? 'text-danger' : undefined}>
              {t('dueDate', {
                date: formatDate(day + 'T12:00:00', i18n.language),
              })}
            </span>
          ) : (
            formatRelative(item.at, i18n.language)
          )}
        </span>
      </span>
    </button>
  )
})

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AtSign, Inbox, ListChecks, ShieldCheck } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { Button } from '@/components/ui/Button'
import { Kbd } from '@/components/ui/Kbd'
import { FileDialog } from '@/features/capture/FileDialog'
import type { Capture } from '@/features/capture/api'
import { databaseKeys } from '@/features/databases/api'
import { notificationKeys } from '@/features/notifications/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { dueDay, localDay, prioritise } from './feed'
import type { HomeItem } from './feed'
import { WorkspaceMark } from './WorkspaceMark'

type Undo = () => Promise<void> | void
type Action = 'done' | 'snooze' | 'approve' | 'file'
const shortcuts = { done: 'E', snooze: 'S', approve: 'A', file: 'F' }
const icons = {
  mention: AtSign,
  review: ShieldCheck,
  capture: Inbox,
  task: ListChecks,
  page: ListChecks,
}

function primary(item: HomeItem): Action | undefined {
  if (item.kind === 'capture') return 'file'
  if (item.kind === 'review' && item.pending) return 'approve'
  if (item.kind === 'mention' || (item.kind === 'task' && item.row.complete_status)) return 'done'
}

function snoozes(key: string): Record<string, string> {
  try {
    const saved = JSON.parse(localStorage.getItem(key) ?? '{}')
    return Object.fromEntries(
      Object.entries(saved).filter(
        (pair): pair is [string, string] =>
          typeof pair[1] === 'string' && pair[1] > localDay(new Date()),
      ),
    )
  } catch {
    return {}
  }
}

export function HomeQueue({
  items,
  userId,
  expanded,
  onExpand,
}: {
  items: HomeItem[]
  userId: string
  expanded: boolean
  onExpand: () => void
}) {
  const { t, i18n } = useTranslation('home')
  const label = useWorkspaceLabel()
  const notify = useToast()
  const client = useQueryClient()
  const key = 'syna.home.snooze.' + userId
  const [snoozed, setSnoozed] = useState(() => snoozes(key))
  const [today, setToday] = useState(() => localDay(new Date()))
  const [index, setIndex] = useState(0)
  const [filing, setFiling] = useState<Capture | null>(null)
  const [undo, setUndo] = useState<Undo | null>(null)
  const list = useRef<HTMLUListElement>(null)
  useEffect(() => {
    const tomorrow = new Date()
    tomorrow.setHours(24, 0, 0, 0)
    const timer = setTimeout(
      () => setToday(localDay(new Date())),
      tomorrow.getTime() - Date.now() + 1,
    )
    return () => clearTimeout(timer)
  }, [today])
  const groups = prioritise(items, today, snoozed, expanded)
  const selected = Math.min(index, groups.queue.length - 1)
  const refresh = () => client.invalidateQueries({ queryKey: ['home', userId] })
  const mutation = useMutation({
    mutationFn: async (operation: () => Promise<Undo | void>) => operation(),
    onSuccess: async (reverse) => {
      setUndo(() => reverse ?? null)
      await refresh()
    },
    onError: (error) => {
      notify({ tone: 'error', title: t('feed.failed'), description: errorMessage(error) })
      void refresh()
    },
  })

  function snooze(id: string, until?: string) {
    setSnoozed((current) => {
      const next = { ...current }
      if (until) next[id] = until
      else delete next[id]
      try {
        localStorage.setItem(key, JSON.stringify(next))
      } catch {
        /* Remains available in this tab. */
      }
      return next
    })
  }
  function act(item: HomeItem, action: Action) {
    if (mutation.isPending) return
    if (action === 'snooze') {
      const tomorrow = new Date()
      tomorrow.setDate(tomorrow.getDate() + 1)
      snooze(item.id, localDay(tomorrow))
      setUndo(() => () => snooze(item.id))
      return
    }
    if (item.kind === 'capture' && action === 'file') {
      setFiling(item.capture)
      return
    }
    if (item.kind === 'review' && item.pending && action === 'approve') {
      mutation.mutate(async () => {
        await unwrap(
          api.POST('/api/v1/memory/items/{item_id}/review', {
            params: { path: { item_id: item.id } },
            body: { decision: 'approve' },
          }),
        )
        await client.invalidateQueries({ queryKey: ['memory'] })
      })
    }
    if (item.kind === 'mention' && action === 'done') {
      const mark = async (read: boolean) => {
        await unwrap(
          api.PATCH('/api/v1/notifications/{notification_id}', {
            params: { path: { notification_id: item.id } },
            body: { read },
          }),
        )
        await client.invalidateQueries({ queryKey: notificationKeys.all })
      }
      mutation.mutate(async () => {
        await mark(true)
        return () => mark(false)
      })
    }
    if (
      item.kind === 'task' &&
      action === 'done' &&
      item.row.status_property &&
      item.row.complete_status
    ) {
      const property = item.row.status_property
      const complete = item.row.complete_status
      const write = async (version: number, value: string | null) => {
        const result = await unwrap(
          api.PATCH('/api/v1/database-rows/{row_id}', {
            params: { path: { row_id: item.id } },
            body: { base_version: version, values: { [property]: value } },
          }),
        )
        await client.invalidateQueries({ queryKey: databaseKeys.all })
        return result
      }
      mutation.mutate(async () => {
        const result = await write(item.row.version, complete)
        return async () => {
          await write(result.version, item.row.previous_status)
        }
      })
    }
  }
  function reverse() {
    if (undo && !mutation.isPending)
      mutation.mutate(async () => {
        await undo()
      })
  }
  useEffect(() => {
    function keydown(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.repeat ||
        event.ctrlKey ||
        event.altKey ||
        event.metaKey ||
        event.shiftKey ||
        filing ||
        document.querySelector('[role="dialog"],[role="menu"]') ||
        (event.target instanceof Element &&
          event.target.closest('input,textarea,select,[contenteditable=true]'))
      )
        return
      const item = groups.queue[selected]
      if (event.key === 'z' && undo) {
        event.preventDefault()
        reverse()
        return
      }
      if (!item) return
      if (event.key === 'j' || event.key === 'k') {
        const next = Math.max(
          0,
          Math.min(groups.queue.length - 1, selected + (event.key === 'j' ? 1 : -1)),
        )
        setIndex(next)
        list.current?.children[next]?.scrollIntoView({ block: 'nearest' })
      } else if (event.key === 's') act(item, 'snooze')
      else {
        const action = primary(item)
        if (!action || event.key !== shortcuts[action].toLowerCase()) return
        act(item, action)
      }
      event.preventDefault()
    }
    window.addEventListener('keydown', keydown)
    return () => window.removeEventListener('keydown', keydown)
  })

  function row(item: HomeItem, active: boolean, position?: number) {
    const Icon = icons[item.kind]
    const action = primary(item)
    const day = item.kind === 'task' ? dueDay(item.row) : null
    const date = day
      ? new Intl.DateTimeFormat(i18n.language, { month: 'short', day: 'numeric' }).format(
          new Date(day + 'T12:00:00'),
        )
      : null
    return (
      <li
        key={item.id}
        onFocus={() => position !== undefined && setIndex(position)}
        onClick={() => position !== undefined && setIndex(position)}
        className={cn(
          'grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-2.5 gap-y-2 rounded-sm px-2.5 py-2.5 sm:grid-cols-[auto_minmax(0,1fr)_auto]',
          active && 'bg-secondary-soft',
        )}
      >
        <Icon aria-hidden className="mt-0.5 size-4 text-secondary-text" />
        <div className="min-w-0">
          <Link
            className="line-clamp-2 rounded-xs text-sm font-semibold hover:underline focus-visible:shadow-focus"
            to={item.href}
          >
            {item.title || t('recent.untitled')}
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-x-1.5 text-xs text-fg-subtle">
            <WorkspaceMark workspace={item.workspace} />
            <span className="min-w-0 max-w-full truncate">
              {[label(item.workspace), item.place].filter(Boolean).join(' / ')}
            </span>
            <span>{t(`kind.${item.kind}`)}</span>
            {day && date && (
              <time className={cn(day < today && 'text-danger')} dateTime={day}>
                {day < today ? t('feed.overdue', { date }) : day === today ? t('feed.today') : date}
              </time>
            )}
          </div>
        </div>
        {(active || position === undefined) && (
          <div className="col-start-2 flex gap-1 sm:col-start-3">
            {action && (
              <Button size="xs" disabled={mutation.isPending} onClick={() => act(item, action)}>
                {t(`action.${action}`)}
                {active && <Kbd>{shortcuts[action]}</Kbd>}
              </Button>
            )}
            {active && (
              <Button
                variant="ghost"
                size="xs"
                disabled={mutation.isPending}
                title={t('feed.untilTomorrow')}
                onClick={() => act(item, 'snooze')}
              >
                {t('action.snooze')}
                <Kbd>S</Kbd>
              </Button>
            )}
          </div>
        )}
      </li>
    )
  }
  return (
    <>
      <section aria-labelledby="home-queue">
        <header className="mb-2 flex flex-wrap items-center gap-2">
          <h2 id="home-queue" className="flex-1 font-display text-lg font-semibold">
            {t('feed.queue')}
          </h2>
          <span className="text-xs text-fg-subtle">
            {t('feed.count', { shown: groups.queue.length, total: groups.total })}
          </span>
          {groups.total > 7 && (
            <Button size="xs" variant="ghost" aria-expanded={expanded} onClick={onExpand}>
              {t(expanded ? 'feed.less' : 'feed.allQueue')}
            </Button>
          )}
        </header>
        {groups.queue.length ? (
          <ul ref={list} className="divide-y divide-border border-y border-border">
            {groups.queue.map((item, i) => row(item, i === selected, i))}
          </ul>
        ) : (
          <div className="border-y border-border py-5">
            <h3 className="font-semibold">{t('feed.caughtUp')}</h3>
            <p className="mt-1 text-sm text-fg-muted">{t('feed.emptyQueue')}</p>
          </div>
        )}
        <div className="mt-2 flex items-center gap-2 text-xs text-fg-subtle">
          {groups.queue.length > 1 && (
            <span>
              <Kbd>J</Kbd> <Kbd>K</Kbd> {t('feed.move')}
            </span>
          )}
          {undo && (
            <Button size="xs" variant="ghost" disabled={mutation.isPending} onClick={reverse}>
              {t('action.undo')}
              <Kbd>Z</Kbd>
            </Button>
          )}
        </div>
      </section>
      {groups.due.length > 0 && (
        <section>
          <h2 className="font-display text-lg font-semibold">{t('feed.otherDue')}</h2>
          <ul className="divide-y divide-border">{groups.due.map((item) => row(item, false))}</ul>
        </section>
      )}
      {groups.later.length > 0 && (
        <details>
          <summary className="cursor-pointer text-sm font-semibold">
            {t('feed.assigned', { count: groups.later.length })}
          </summary>
          <ul className="mt-2 divide-y divide-border">
            {groups.later.map((item) => row(item, false))}
          </ul>
        </details>
      )}
      <FileDialog capture={filing} onClose={() => setFiling(null)} />
    </>
  )
}

import {
  ArrowUpRight,
  CalendarClock,
  Check,
  EyeOff,
  FileText,
  FolderOpen,
  MessageCircle,
  RefreshCw,
  Settings,
  ShieldCheck,
} from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button, IconButton, buttonVariants } from '@/components/ui/Button'
import { Skeleton } from '@/components/ui/Skeleton'
import { Tooltip } from '@/components/ui/Tooltip'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useBriefingSummary, useSummaryLanguage } from './api'
import { BriefingSummary, summaryNote } from './BriefingSummary'
import { ExcerptText } from './ExcerptText'
import { BRIEF_ROWS, dueDay, eventKey, localDay } from './feed'
import type { BriefGroup, HomeItem } from './feed'
import { primary } from './HomeQueue'
import type { HomeActions } from './HomeQueue'
import { WorkspaceMark } from './WorkspaceMark'

const icons = {
  due: CalendarClock,
  change: FileText,
  review: ShieldCheck,
  message: MessageCircle,
}

const WEEK = 6 * 24 * 60 * 60 * 1000

/** A clock time today, a weekday this week, a date before. */
function when(iso: string, language: string, today: string, withTime = true) {
  const date = new Date(iso)
  const time = withTime ? ({ hour: 'numeric', minute: '2-digit' } as const) : {}
  const options: Intl.DateTimeFormatOptions =
    withTime && localDay(date) === today
      ? time
      : Date.now() - date.getTime() < WEEK
        ? { weekday: withTime ? 'short' : 'long', ...time }
        : { month: 'short', day: 'numeric' }
  return new Intl.DateTimeFormat(language, options).format(date)
}

/** Arrow keys and J/K move between the links of the briefing, never the queue. */
function navigate(event: KeyboardEvent<HTMLElement>) {
  const forward = event.key === 'ArrowDown' || event.key === 'j'
  const backward = event.key === 'ArrowUp' || event.key === 'k'
  if ((!forward && !backward) || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey)
    return
  event.preventDefault()
  const links = [...event.currentTarget.querySelectorAll<HTMLAnchorElement>('a[href]')]
  const current = (event.target as Element).closest('li')?.querySelector('a[href]')
  const index = links.findIndex((link) => link === current)
  const next = index < 0 ? 0 : Math.max(0, Math.min(index + (forward ? 1 : -1), links.length - 1))
  links[next]?.focus()
}

/** Items of the queue keep its actions when the briefing lists them instead. */
const QUEUED = new Set<HomeItem['kind']>(['task', 'review', 'mention', 'capture'])

function Row({ item, today, actions }: { item: HomeItem; today: string; actions: HomeActions }) {
  const { t, i18n } = useTranslation('home')
  const label = useWorkspaceLabel()
  const day = item.kind === 'task' ? dueDay(item.row) : null
  const overdue = !!day && day < today
  const trail = day
    ? overdue
      ? t('feed.overdue', {
          date: new Intl.DateTimeFormat(i18n.language, { month: 'short', day: 'numeric' }).format(
            new Date(day + 'T12:00:00'),
          ),
        })
      : t('feed.today')
    : item.kind === 'source'
      ? item.since && t('briefing.since', { when: when(item.since, i18n.language, today, false) })
      : when(item.at, i18n.language, today)
  const title =
    item.kind === 'source'
      ? t('briefing.notSyncing', { name: item.title })
      : item.title || t('recent.untitled')
  const place = item.place ?? (item.kind === 'reply' ? t('briefing.direct') : undefined)
  const action = primary(item)
  return (
    <li className="group relative flex flex-wrap items-center gap-x-1 border-border not-first:border-t">
      <Link
        data-navigation-intent
        to={item.href}
        className="grid min-h-11 min-w-0 flex-1 basis-64 max-md:basis-full grid-cols-[minmax(0,1fr)_auto_auto] items-center gap-x-3 rounded-xs py-1.5 hover:bg-subtle focus-visible:bg-subtle focus-visible:shadow-focus sm:px-2"
      >
        <span className="min-w-0">
          <span className="block text-sm font-semibold wrap-anywhere">
            {item.kind === 'mention' || item.kind === 'reply' ? (
              <ExcerptText text={title} />
            ) : (
              title
            )}
          </span>
          <span className="flex min-w-0 items-center gap-1.5 text-xs text-fg-subtle">
            <WorkspaceMark workspace={item.workspace} />
            <span className="truncate">
              {[label(item.workspace), place].filter(Boolean).join(' / ')}
            </span>
          </span>
        </span>
        <span
          className={cn(
            'text-right text-xs text-fg-subtle tabular-nums',
            overdue && 'font-bold text-fg',
          )}
        >
          {trail}
        </span>
        <ArrowUpRight aria-hidden className="size-3.5 text-fg-subtle" />
      </Link>
      {QUEUED.has(item.kind) && (
        // As the mockup: a row at rest is its link alone. With a mouse its actions come over
        // its end on hover or focus; on touch they stay in view.
        <span
          className={cn(
            'flex gap-1 pb-1.5 md:pb-0',
            'pointer-fine:absolute pointer-fine:inset-y-0 pointer-fine:right-0 pointer-fine:items-center pointer-fine:bg-subtle pointer-fine:pr-1 pointer-fine:pl-2 pointer-fine:opacity-0',
            'pointer-fine:group-hover:opacity-100 pointer-fine:focus-within:opacity-100',
          )}
        >
          {action && (
            <Button
              size="xs"
              variant="ghost"
              disabled={actions.pending}
              onClick={() => actions.act(item, action)}
            >
              {t(`action.${action}`)}
            </Button>
          )}
          <Button
            size="xs"
            variant="ghost"
            disabled={actions.pending}
            title={t('feed.untilTomorrow')}
            onClick={() => actions.act(item, 'snooze')}
          >
            {t('action.snooze')}
          </Button>
        </span>
      )}
    </li>
  )
}

/**
 * The morning briefing of Home: at most five rows by topic, each one a link to its
 * source, from what the person can read now in every workspace. It can be hidden until
 * tomorrow.
 */
export function Briefing({
  userId,
  status,
  groups,
  listed,
  snoozed,
  total,
  noProjects,
  today,
  workspaces,
  updatedAt,
  expanded,
  onExpand,
  hidden,
  onHide,
  onRestore,
  refresh,
  busy,
  actions,
}: {
  userId: string
  status: 'loading' | 'error' | 'ready'
  groups: (readonly [BriefGroup, HomeItem[]])[]
  listed: ReadonlyMap<string, HomeItem>
  snoozed: readonly string[]
  total: number
  /** The person left every project out of the briefing. */
  noProjects: boolean
  today: string
  workspaces: number
  updatedAt: number
  expanded: boolean
  onExpand: () => void
  hidden: boolean
  onHide: () => void
  onRestore: () => void
  refresh: () => void
  busy: boolean
  actions: HomeActions
}) {
  const { t, i18n } = useTranslation('home')
  const heading = useRef<HTMLHeadingElement>(null)
  const restore = useRef<HTMLButtonElement>(null)
  const moved = useRef<boolean | null>(null)
  const request = { userId, day: today, language: useSummaryLanguage(), snoozed }
  const summary = useBriefingSummary(request, status === 'ready' && !hidden && total > 0)
  const note = summaryNote(summary.data)
  useEffect(() => {
    // Keep the keyboard on the briefing when it is hidden or brought back.
    if (moved.current === hidden) (hidden ? restore : heading).current?.focus()
    moved.current = null
  }, [hidden])
  const title = (
    <h2
      id="home-brief"
      ref={heading}
      tabIndex={-1}
      className="font-display text-lg font-semibold focus-visible:outline-none"
    >
      {t('feed.brief')}
    </h2>
  )
  if (hidden || (status === 'ready' && total === 0)) {
    const Icon = hidden ? EyeOff : noProjects ? FolderOpen : Check
    return (
      <section
        aria-labelledby="home-brief"
        className="flex items-center gap-2 border-y border-border-strong py-2.5"
      >
        <Icon aria-hidden className="size-4 shrink-0 text-fg-subtle" />
        <div className="min-w-0 flex-1">
          {title}
          <p className="text-xs text-fg-subtle">
            {t(hidden ? 'briefing.hidden' : noProjects ? 'briefing.noProjects' : 'briefing.empty')}
          </p>
        </div>
        {hidden ? (
          <Button
            ref={restore}
            size="sm"
            variant="ghost"
            onClick={() => {
              moved.current = false
              onRestore()
            }}
          >
            {t('briefing.restore')}
          </Button>
        ) : noProjects ? (
          <Link
            to={paths.notificationSettings}
            className={buttonVariants({ variant: 'ghost', size: 'sm' })}
          >
            {t('briefing.chooseProjects')}
          </Link>
        ) : (
          <Button size="sm" variant="ghost" disabled={busy} onClick={refresh}>
            <RefreshCw aria-hidden />
            {t('feed.refresh')}
          </Button>
        )}
      </section>
    )
  }
  const time = new Intl.DateTimeFormat(i18n.language, {
    hour: 'numeric',
    minute: '2-digit',
  }).format(updatedAt)
  return (
    <section aria-labelledby="home-brief" className="border-y border-border-strong">
      <header className="flex items-start gap-2 py-3">
        <div className="min-w-0 flex-1 py-1">
          {title}
          {status === 'ready' && (
            <p className="mt-1 text-xs text-fg-subtle">
              <time dateTime={new Date(updatedAt).toISOString()}>
                {t('briefing.updated', { time, scope: t('briefing.allSpaces') })}
              </time>
            </p>
          )}
        </div>
        <IconButton
          label={t('briefing.refresh')}
          icon={<RefreshCw aria-hidden />}
          disabled={busy || status === 'loading'}
          onClick={refresh}
        />
        <Tooltip content={t('briefing.settings')}>
          <Link
            to={paths.notificationSettings}
            aria-label={t('briefing.settings')}
            className={buttonVariants({ variant: 'ghost', size: 'sm', iconOnly: true })}
          >
            <Settings aria-hidden />
          </Link>
        </Tooltip>
        <IconButton
          label={t('briefing.hide')}
          icon={<EyeOff aria-hidden />}
          onClick={() => {
            moved.current = true
            onHide()
          }}
        />
      </header>
      {status === 'loading' ? (
        <div aria-busy className="grid gap-3 border-t border-border py-3">
          <p role="status" className="text-xs text-fg-subtle">
            {t('briefing.loading')}
          </p>
          <Skeleton className="w-2/3" />
          <Skeleton className="w-1/2" />
        </div>
      ) : status === 'error' ? (
        <div className="flex items-center gap-2 border-t border-border py-2">
          <p role="status" className="min-w-0 flex-1 text-xs text-fg-subtle">
            {t('briefing.failed')}
          </p>
          <Button size="sm" onClick={refresh}>
            {t('briefing.retry')}
          </Button>
        </div>
      ) : (
        <>
          <BriefingSummary request={request} summary={summary.data} listed={listed} />
          <div id="home-brief-list" onKeyDown={navigate}>
            {groups.map(([group, items]) => {
              const Icon = icons[group]
              return (
                <section
                  key={group}
                  aria-labelledby={`home-brief-${group}`}
                  className="border-t border-border sm:grid sm:grid-cols-[110px_minmax(0,1fr)] sm:items-start"
                >
                  <h3
                    id={`home-brief-${group}`}
                    className="flex items-center gap-2 pt-2 pb-0.5 text-sm font-semibold text-fg-muted sm:py-2.5"
                  >
                    <Icon aria-hidden className="size-3.5 text-fg-subtle" />
                    {t(`briefing.groups.${group}`)}
                  </h3>
                  <ul className="min-w-0">
                    {items.map((item) => (
                      <Row key={eventKey(item)} item={item} today={today} actions={actions} />
                    ))}
                  </ul>
                </section>
              )
            })}
          </div>
          <footer className="flex items-center justify-between gap-2 border-t border-border py-1.5 text-xs text-fg-subtle">
            <span className="flex items-center gap-1.5">
              <ShieldCheck aria-hidden className="size-3.5 shrink-0" />
              {note ? t(note) : t('feed.sources', { count: workspaces })}
            </span>
            {total > BRIEF_ROWS && (
              <Button
                size="sm"
                variant="ghost"
                aria-expanded={expanded}
                aria-controls="home-brief-list"
                onClick={onExpand}
              >
                {t(expanded ? 'feed.less' : 'briefing.more')}
              </Button>
            )}
          </footer>
        </>
      )}
    </section>
  )
}

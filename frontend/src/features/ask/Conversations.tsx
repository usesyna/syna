import { useQueryClient } from '@tanstack/react-query'
import {
  ChevronDown,
  Ellipsis,
  Building2,
  HeartPulse,
  Lock,
  Layers,
  Pencil,
  Search,
  Trash2,
  X,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useWorkspaces } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Input } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm, iconXs } from '@/components/ui/icon'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useDebouncedValue } from '@/features/search/api'
import { askKeys, deleteConversation, useConversations, useRenameConversation } from './api'
import type { Conversation } from './api'
import { groupHistory, historyDateLabel, shortWhen } from './days'
import type { HistoryGroup } from './days'
import { askPaths } from './paths'

const UNDO_MS = 6000
// The workspace filter's value for conversations of every workspace.
const ALL = 'all'

interface ConversationsProps {
  currentId: string | undefined
  /** The current conversation was deleted. */
  onDeletedCurrent: () => void
  onNavigate?: () => void
  onPrivacy: () => void
  seesHealth: boolean
  /** Hides the column; omitted where it cannot be hidden. */
  onClose?: () => void
}

/** The person's saved conversations: private to them, searchable by title. */
export function Conversations({
  currentId,
  onDeletedCurrent,
  onNavigate,
  onPrivacy,
  seesHealth,
  onClose,
}: ConversationsProps) {
  const { t, i18n } = useTranslation('ask')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [search, setSearch] = useState('')
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  // A conversation opens in its own workspace; one asked of every workspace, here.
  const home = (item: Conversation) =>
    workspaces.find((entry) => entry.id === item.workspace_id) ?? workspace
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const [renaming, setRenaming] = useState<string | null>(null)
  // Conversations of one workspace, or of all; a filter on a workspace left behind shows all.
  const [chosen, setFilter] = useState(ALL)
  const filter = workspaces.some((item) => item.id === chosen) ? chosen : ALL
  const list = useConversations(useDebouncedValue(search, 250), filter === ALL ? undefined : filter)
  const timers = useRef(new Map<string, number>())

  // Deletions still waiting for their undo window happen when the column goes away.
  useEffect(() => {
    const pending = timers.current
    return () => {
      for (const [id, timer] of pending) {
        window.clearTimeout(timer)
        void deleteConversation(id).then(() =>
          queryClient.invalidateQueries({ queryKey: askKeys.conversations }),
        )
      }
    }
  }, [queryClient])

  const remove = (conversation: Conversation) => {
    setHidden((current) => new Set(current).add(conversation.id))
    if (conversation.id === currentId) onDeletedCurrent()
    const restore = () => {
      window.clearTimeout(timers.current.get(conversation.id))
      timers.current.delete(conversation.id)
      setHidden((current) => {
        const next = new Set(current)
        next.delete(conversation.id)
        return next
      })
    }
    timers.current.set(
      conversation.id,
      window.setTimeout(() => {
        timers.current.delete(conversation.id)
        deleteConversation(conversation.id)
          .then(() => {
            queryClient.removeQueries({ queryKey: askKeys.conversation(conversation.id) })
            return queryClient.invalidateQueries({ queryKey: askKeys.conversations })
          })
          .catch((error: unknown) => {
            restore()
            notify({
              tone: 'error',
              title: t('list.deleteFailed'),
              description: errorMessage(error),
            })
          })
      }, UNDO_MS),
    )
    notify({
      title: t('list.deleted', { title: conversation.title }),
      action: { label: t('list.undo'), onClick: restore },
    })
  }

  const needle = search.trim().toLocaleLowerCase()
  // The server filters by workspace; while the previous list is still shown, so does this.
  const items = (list.data?.items ?? []).filter(
    (item) => !hidden.has(item.id) && (filter === ALL || item.workspace_id === filter),
  )

  const groups = groupHistory(items, (item) => item.updated_at)

  const row = (item: (typeof items)[number], group: HistoryGroup<Conversation>) => {
    const place = workspaces.find((entry) => entry.id === item.workspace_id)
    const placeName = place ? label(place) : item.workspace_id ? null : t('scope.all')
    return renaming === item.id ? (
      <li key={item.id} className="px-0.5 py-0.5">
        <ConversationTitleInput conversation={item} onDone={() => setRenaming(null)} />
      </li>
    ) : (
      <li key={item.id} className="group relative min-w-0">
        <Link
          to={askPaths.conversation(home(item).slug, item.id)}
          onClick={onNavigate}
          aria-current={item.id === currentId ? 'page' : undefined}
          className={cn(
            'grid h-(--row-height) grid-cols-[minmax(0,1fr)_auto] items-center gap-2 rounded-sm px-2 text-sm text-fg-muted outline-none pointer-coarse:pr-8',
            'transition-[background-color,box-shadow,color] duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg',
            'aria-[current=page]:bg-glass-selected aria-[current=page]:font-semibold aria-[current=page]:text-fg aria-[current=page]:shadow-lifted',
            'focus-visible:shadow-focus',
          )}
        >
          <span className="flex min-w-0 items-center gap-1.5">
            {place?.icon ? (
              <Avatar
                name={placeName ?? ''}
                icon={place.icon}
                shape="square"
                size="xs"
                decorative
              />
            ) : item.workspace_id ? (
              <Building2 aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
            ) : (
              <Layers aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
            )}
            {placeName ? <span className="sr-only">{placeName}</span> : null}
            <span className="truncate" title={item.title}>
              {item.title}
            </span>
            {item.has_pending_proposal ? (
              <span
                role="img"
                aria-label={t('list.pending')}
                title={t('list.pending')}
                className="size-1.5 shrink-0 rounded-full bg-secondary"
              />
            ) : null}
          </span>
          {/* Under the pointer, the actions take the place of the time. */}
          <span className="truncate text-2xs font-regular text-fg-subtle tabular-nums pointer-fine:group-focus-within:invisible pointer-fine:group-hover:invisible">
            <time dateTime={item.updated_at} title={formatRelative(item.updated_at, i18n.language)}>
              {shortWhen(group, new Date(item.updated_at), i18n.language)}
            </time>
          </span>
        </Link>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <IconButton
              size="xs"
              tooltip={false}
              label={t('list.actions', { title: item.title })}
              icon={<Ellipsis aria-hidden className={iconSm} />}
              className="absolute top-1/2 right-0.5 -translate-y-1/2 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100"
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem icon={<Pencil aria-hidden />} onSelect={() => setRenaming(item.id)}>
              {t('list.rename')}
            </DropdownMenuItem>
            <DropdownMenuSeparator />
            <DropdownMenuItem danger icon={<Trash2 aria-hidden />} onSelect={() => remove(item)}>
              {t('list.delete')}
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </li>
    )
  }

  const filterName =
    filter === ALL ? t('list.filterAll') : label(workspaces.find((item) => item.id === filter)!)

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex h-(--topbar-height) shrink-0 items-center gap-1 pr-2 pl-4">
        <h2 className="mr-auto font-display text-lg font-semibold tracking-heading">
          {t('list.title')}
        </h2>
        {onClose ? (
          <IconButton label={t('list.hide')} icon={<X aria-hidden />} onClick={onClose} />
        ) : null}
      </div>
      {/* One field: the search, with the workspace filter at its end. */}
      <div className="px-3 pb-1">
        <div className="flex h-(--control-sm) items-center gap-1.5 rounded-sm bg-glass-control pr-0.5 pl-2 text-fg-subtle shadow-[inset_0_0_0_1px_var(--glass-border)] transition-shadow duration-(--duration-fast) ease-out focus-within:shadow-focus">
          <Search aria-hidden className={iconSm} />
          <input
            type="search"
            value={search}
            aria-label={t('list.search')}
            placeholder={t('list.search')}
            onChange={(event) => setSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Escape' && search) {
                event.preventDefault()
                setSearch('')
              }
            }}
            className="h-full min-w-0 flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-subtle [&::-webkit-search-cancel-button]:appearance-none"
          />
          {search ? (
            <IconButton
              label={tCommon('ui.clearSearch')}
              tooltip={false}
              size="xs"
              icon={<X aria-hidden className={iconSm} />}
              onClick={() => setSearch('')}
            />
          ) : null}
          {workspaces.length > 1 ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  aria-label={t('list.filter', { name: filterName })}
                  className="inline-flex h-(--control-xs) max-w-28 shrink-0 cursor-pointer items-center gap-0.5 rounded-xs bg-glass-hover pr-1 pl-1.5 text-xs font-semibold text-fg-muted transition-colors duration-(--duration-fast) ease-out outline-none hover:bg-glass-active hover:text-fg focus-visible:shadow-focus data-[state=open]:bg-glass-active"
                >
                  <span className="truncate">{filterName}</span>
                  <ChevronDown aria-hidden className={iconXs} />
                </button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="max-h-80 overflow-y-auto">
                <DropdownMenuLabel>{t('list.filterLabel')}</DropdownMenuLabel>
                <DropdownMenuRadioGroup value={filter} onValueChange={setFilter}>
                  <DropdownMenuRadioItem value={ALL}>{t('list.filterAll')}</DropdownMenuRadioItem>
                  <DropdownMenuSeparator />
                  {workspaces.map((item) => (
                    <DropdownMenuRadioItem key={item.id} value={item.id}>
                      {label(item)}
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : null}
        </div>
      </div>
      <nav aria-label={t('list.title')} className="min-h-0 flex-1 overflow-y-auto px-2 pt-1 pb-3">
        {list.isPending ? (
          <div aria-hidden className="grid gap-3 px-2 py-4">
            <Skeleton className="w-4/5" />
            <Skeleton className="w-3/5" />
            <Skeleton className="w-2/3" />
          </div>
        ) : list.isError ? (
          <LoadError error={list.error} onRetry={() => void list.refetch()} />
        ) : items.length ? (
          groups.map((group) => {
            const id = `ask-${group.monthly ? 'month' : 'day'}-${group.day.getTime()}`
            return (
              <section key={id} aria-labelledby={id}>
                <h3
                  id={id}
                  className="sticky top-0 z-1 bg-subtle px-2 pt-2 pb-1 text-xs font-semibold text-fg-muted"
                >
                  {historyDateLabel(group, i18n.language, t('list.today'))}
                </h3>
                <ul className="grid">{group.items.map((item) => row(item, group))}</ul>
              </section>
            )
          })
        ) : (
          <p className="px-2 py-3 text-sm text-fg-subtle">
            {needle || filter !== ALL ? t('list.noMatch') : t('list.empty')}
          </p>
        )}
      </nav>
      <div className="grid gap-0.5 border-t border-glass-divider p-2">
        <div className="flex flex-wrap items-center gap-x-1.5 px-2 text-xs text-fg-muted">
          <Lock aria-hidden className={iconXs} />
          {t('list.private')}
          <Button variant="ghost" size="xs" onClick={onPrivacy}>
            {t('list.privacyHelp')}
          </Button>
        </div>
        {seesHealth ? (
          <Button asChild variant="ghost" size="sm" className="justify-start">
            <Link to={askPaths.unanswered(workspace.slug)} onClick={onNavigate}>
              <HeartPulse aria-hidden />
              {t('list.health')}
            </Link>
          </Button>
        ) : null}
      </div>
    </div>
  )
}

export function ConversationTitleInput({
  conversation,
  onDone,
}: {
  conversation: Conversation
  onDone: () => void
}) {
  const { t } = useTranslation('ask')
  const rename = useRenameConversation()
  const [title, setTitle] = useState(conversation.title)
  const finished = useRef(false)
  const save = () => {
    if (finished.current) return
    finished.current = true
    const next = title.trim()
    if (next && next !== conversation.title) {
      rename.mutate({ id: conversation.id, title: next })
    }
    onDone()
  }
  return (
    <Input
      autoFocus
      aria-label={t('list.renameLabel')}
      value={title}
      maxLength={200}
      onFocus={(event) => event.currentTarget.select()}
      onChange={(event) => setTitle(event.target.value)}
      onBlur={save}
      onKeyDown={(event) => {
        if (event.key === 'Enter') {
          event.preventDefault()
          save()
        } else if (event.key === 'Escape') {
          event.preventDefault()
          finished.current = true
          onDone()
        }
      }}
    />
  )
}

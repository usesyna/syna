import { useQueryClient } from '@tanstack/react-query'
import { Ellipsis, Globe, HeartPulse, Lock, Pencil, Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useWorkspaces } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { Input, SearchField } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { iconSm } from '@/components/ui/icon'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { useDebouncedValue } from '@/features/search/api'
import { askKeys, deleteConversation, useConversations, useRenameConversation } from './api'
import type { Conversation } from './api'
import { dayLabel, groupByDay } from './days'
import { askPaths } from './paths'

const UNDO_MS = 6000

interface ConversationsProps {
  currentId: string | undefined
  /** The current conversation was deleted. */
  onDeletedCurrent: () => void
  onPrivacy: () => void
  seesHealth: boolean
  /** Hides the column; omitted where it cannot be hidden. */
  onClose?: () => void
}

/** The person's saved conversations: private to them, searchable by title. */
export function Conversations({
  currentId,
  onDeletedCurrent,
  onPrivacy,
  seesHealth,
  onClose,
}: ConversationsProps) {
  const { t, i18n } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const [search, setSearch] = useState('')
  const list = useConversations(useDebouncedValue(search, 250))
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  // A conversation opens in its own workspace; one asked of every workspace, here.
  const home = (item: Conversation) =>
    workspaces.find((entry) => entry.id === item.workspace_id) ?? workspace
  const [hidden, setHidden] = useState<Set<string>>(new Set())
  const [renaming, setRenaming] = useState<string | null>(null)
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
  const items = (list.data?.items ?? []).filter((item) => !hidden.has(item.id))

  const groups = groupByDay(items, (item) => item.updated_at)
  const time = new Intl.DateTimeFormat(i18n.language, { timeStyle: 'short' })

  const row = (item: Conversation) =>
    renaming === item.id ? (
      <RenameRow key={item.id} conversation={item} onDone={() => setRenaming(null)} />
    ) : (
      <li key={item.id} className="group relative min-w-0">
        <Link
          to={askPaths.conversation(home(item).slug, item.id)}
          aria-current={item.id === currentId ? 'page' : undefined}
          className={cn(
            'flex min-h-(--row-height) flex-col justify-center rounded-md py-1.5 pr-9 pl-2.5 text-sm outline-none',
            'transition-[background-color,box-shadow] duration-(--duration-fast) ease-out hover:bg-glass-hover',
            'aria-[current=page]:bg-glass-selected aria-[current=page]:font-semibold aria-[current=page]:shadow-lifted',
            'focus-visible:shadow-focus',
          )}
        >
          <span className="truncate text-fg">{item.title}</span>
          <span className="flex items-center gap-1 text-xs font-regular text-fg-subtle">
            {item.workspace_id ? null : <Globe aria-hidden className="size-3" />}
            {item.workspace_id && item.workspace_id !== workspace.id
              ? `${label(home(item))} · `
              : null}
            <time dateTime={item.updated_at} title={formatRelative(item.updated_at, i18n.language)}>
              {time.format(new Date(item.updated_at))}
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
              className="absolute top-1/2 right-1.5 -translate-y-1/2 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 data-[state=open]:opacity-100 pointer-coarse:opacity-100"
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

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-(--topbar-height) shrink-0 items-center gap-1 pr-2 pl-4">
        <h2 className="mr-auto font-display text-lg font-semibold tracking-heading">
          {t('list.title')}
        </h2>
        {onClose ? (
          <IconButton label={t('list.hide')} icon={<X aria-hidden />} onClick={onClose} />
        ) : null}
      </div>
      <div className="px-3 pb-1">
        <SearchField
          value={search}
          onValueChange={setSearch}
          label={t('list.search')}
          placeholder={t('list.search')}
        />
      </div>
      <nav aria-label={t('list.title')} className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {list.isPending ? (
          <div aria-hidden className="grid gap-3 px-2.5 py-4">
            <Skeleton className="w-4/5" />
            <Skeleton className="w-3/5" />
            <Skeleton className="w-2/3" />
          </div>
        ) : items.length ? (
          groups.map((group) => {
            const id = `ask-day-${group.day.getTime()}`
            return (
              <section key={id} aria-labelledby={id}>
                <h3 id={id} className="px-2.5 pt-3 pb-1 text-xs font-semibold text-fg-subtle">
                  {dayLabel(group, i18n.language, {
                    today: t('list.today'),
                    yesterday: t('list.yesterday'),
                  })}
                </h3>
                <ul className="grid gap-px">{group.items.map(row)}</ul>
              </section>
            )
          })
        ) : (
          <p className="px-2.5 py-3 text-sm text-fg-subtle">
            {needle ? t('list.noMatch') : t('list.empty')}
          </p>
        )}
      </nav>
      <div className="grid gap-0.5 border-t border-glass-divider p-2">
        {seesHealth ? (
          <Button asChild variant="ghost" size="sm" className="justify-start">
            <Link to={askPaths.unanswered(workspace.slug)}>
              <HeartPulse aria-hidden />
              {t('list.health')}
            </Link>
          </Button>
        ) : null}
        <Button variant="ghost" size="sm" className="justify-start" onClick={onPrivacy}>
          <Lock aria-hidden />
          {t('list.private')}
        </Button>
      </div>
    </div>
  )
}

function RenameRow({ conversation, onDone }: { conversation: Conversation; onDone: () => void }) {
  const { t } = useTranslation('ask')
  const rename = useRenameConversation()
  const [title, setTitle] = useState(conversation.title)
  const save = () => {
    const next = title.trim()
    if (next && next !== conversation.title) rename.mutate({ id: conversation.id, title: next })
    onDone()
  }
  return (
    <li className="px-0.5 py-0.5">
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
            onDone()
          }
        }}
      />
    </li>
  )
}

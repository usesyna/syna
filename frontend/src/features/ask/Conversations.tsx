import { useQueryClient } from '@tanstack/react-query'
import { Ellipsis, Globe, HeartPulse, Lock, Pencil, SquarePen, Trash2 } from 'lucide-react'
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
import { modKeyLabel } from '@/components/ui/Kbd'
import { iconSm } from '@/components/ui/icon'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { formatRelative } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { askKeys, deleteConversation, useConversations, useRenameConversation } from './api'
import type { Conversation } from './api'
import { askPaths } from './paths'

const UNDO_MS = 6000

interface ConversationsProps {
  currentId: string | undefined
  onNew: () => void
  /** The current conversation was deleted. */
  onDeletedCurrent: () => void
  onPrivacy: () => void
  seesHealth: boolean
}

/** The person's saved conversations: private to them, searchable by title. */
export function Conversations({
  currentId,
  onNew,
  onDeletedCurrent,
  onPrivacy,
  seesHealth,
}: ConversationsProps) {
  const { t, i18n } = useTranslation('ask')
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const notify = useToast()
  const list = useConversations()
  const workspaces = useWorkspaces()
  const label = useWorkspaceLabel()
  // A conversation opens in its own workspace; one asked of every workspace, here.
  const home = (item: Conversation) =>
    workspaces.find((entry) => entry.id === item.workspace_id) ?? workspace
  const [search, setSearch] = useState('')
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
  const items = (list.data?.items ?? []).filter(
    (item) => !hidden.has(item.id) && (!needle || item.title.toLocaleLowerCase().includes(needle)),
  )

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 px-4 pt-4 pb-2">
        <h2 className="mr-auto font-display text-md font-semibold tracking-heading">
          {t('list.title')}
        </h2>
        <IconButton
          label={t('list.new')}
          shortcut={`${modKeyLabel()}J`}
          icon={<SquarePen aria-hidden />}
          onClick={onNew}
        />
      </div>
      <div className="px-3 pb-2">
        <SearchField
          value={search}
          onValueChange={setSearch}
          label={t('list.search')}
          placeholder={t('list.search')}
        />
      </div>
      <nav aria-label={t('list.title')} className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {list.isPending ? (
          <div aria-hidden className="grid gap-3 px-2 py-2">
            <Skeleton className="w-4/5" />
            <Skeleton className="w-3/5" />
            <Skeleton className="w-2/3" />
          </div>
        ) : items.length ? (
          <ul className="grid gap-px">
            {items.map((item) =>
              renaming === item.id ? (
                <RenameRow key={item.id} conversation={item} onDone={() => setRenaming(null)} />
              ) : (
                <li key={item.id} className="group relative min-w-0">
                  <Link
                    to={askPaths.conversation(home(item).slug, item.id)}
                    aria-current={item.id === currentId ? 'page' : undefined}
                    className={cn(
                      'flex min-h-(--row-height) flex-col justify-center rounded-sm py-1.5 pr-9 pl-2 text-sm',
                      'transition-colors duration-(--duration-fast) ease-out hover:bg-muted',
                      'aria-[current=page]:bg-muted aria-[current=page]:font-semibold',
                      'focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus',
                    )}
                  >
                    <span className="truncate text-fg">{item.title}</span>
                    <span className="flex items-center gap-1 text-xs font-regular text-fg-subtle">
                      {item.workspace_id ? null : <Globe aria-hidden className="size-3" />}
                      {item.workspace_id && item.workspace_id !== workspace.id
                        ? `${label(home(item))} · `
                        : null}
                      {formatRelative(item.updated_at, i18n.language)}
                    </span>
                  </Link>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <IconButton
                        size="xs"
                        tooltip={false}
                        label={t('list.actions', { title: item.title })}
                        icon={<Ellipsis aria-hidden className={iconSm} />}
                        className="absolute top-1/2 right-1.5 -translate-y-1/2 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 data-[state=open]:opacity-100 max-lg:opacity-100"
                      />
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem
                        icon={<Pencil aria-hidden />}
                        onSelect={() => setRenaming(item.id)}
                      >
                        {t('list.rename')}
                      </DropdownMenuItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem
                        danger
                        icon={<Trash2 aria-hidden />}
                        onSelect={() => remove(item)}
                      >
                        {t('list.delete')}
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </li>
              ),
            )}
          </ul>
        ) : (
          <p className="px-2 py-2 text-sm text-fg-subtle">
            {needle ? t('list.noMatch') : t('list.empty')}
          </p>
        )}
      </nav>
      <div className="grid gap-1 border-t border-border px-3 py-3">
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

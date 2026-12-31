import {
  Check,
  Ellipsis,
  Flag,
  Link2,
  Pencil,
  RotateCcw,
  SmilePlus,
  Trash2,
  Unlink,
} from 'lucide-react'
import { useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useMe } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { useIsBlocked } from '@/features/blocks/api'
import { Folded } from '@/features/blocks/Blocking'
import { useBots } from '@/features/bots/api'
import { AuthorAvatar, AuthorTag } from '@/features/conversations/message/author'
import { IconButton } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconXs } from '@/components/ui/icon'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { fullDate, timeAgo } from '@/features/pages/time'
import { ReportDialog } from '@/features/reports/ReportDialog'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { pageAddress } from '@/lib/server'
import type { Comment, CommentThread } from './api'
import { CommentBody } from './CommentBody'
import { useComments } from './CommentsContext'
import { Composer } from './Composer'
import { SuggestionCard } from './Suggestion'

export const REACTIONS = ['👍', '❤️', '🎉', '😄', '👀', '🙏', '✅', '🤔']
// In the margin, a thread that is not active shows its first comment and a count.
const RAIL_PREVIEW = 1

interface ThreadViewProps {
  thread: CommentThread
  /** In the margin beside the text, or in the list of the panel. */
  variant: 'rail' | 'panel'
  active: boolean
}

/** One conversation: its comments, a reply box, resolve and reopen. */
export function ThreadView({ thread, variant, active }: ThreadViewProps) {
  const { t, i18n } = useTranslation('comments')
  const comments = useComments()!
  const notify = useToast()
  const orphaned = comments.isOrphaned(thread)
  const resolved = thread.status === 'resolved'
  const collapsed = variant === 'rail' && !active
  const shown = collapsed ? thread.comments.slice(0, RAIL_PREVIEW) : thread.comments
  const hiddenReplies = thread.comments.length - shown.length
  const focusReply = comments.replyRequest?.id === thread.id ? comments.replyRequest.at : undefined

  function copyLink() {
    const url = pageAddress()
    url.searchParams.set('thread', thread.id)
    void navigator.clipboard
      .writeText(url.toString())
      .then(() => notify({ title: t('thread.linkCopied') }))
      .catch(() => notify({ tone: 'error', title: t('thread.linkFailed') }))
  }

  return (
    <div className="grid gap-3">
      {variant === 'panel' && thread.anchored ? (
        <div className="flex items-start gap-2">
          {orphaned ? (
            <p className="min-w-0 flex-1 border-l-2 border-border-strong pl-2 text-sm text-fg-subtle">
              <span className="mb-0.5 flex items-center gap-1 text-xs font-semibold">
                <Unlink aria-hidden className={iconXs} />
                {t(thread.block_id ? 'thread.blockRemoved' : 'thread.orphaned')}
              </span>
              <span className="line-clamp-2 line-through decoration-fg-disabled">
                {thread.quote ?? t('thread.wholeBlock')}
              </span>
            </p>
          ) : (
            <button
              type="button"
              onClick={() => comments.backToText(thread.id)}
              className="min-w-0 flex-1 cursor-pointer rounded-xs border-l-2 border-warning pl-2 text-left text-sm text-fg-muted hover:text-fg"
              title={t(thread.block_id ? 'thread.showBlock' : 'thread.showInText')}
            >
              <span className="line-clamp-2">{thread.quote ?? t('thread.wholeBlock')}</span>
            </button>
          )}
        </div>
      ) : null}

      {thread.suggestion ? <SuggestionCard thread={thread} /> : null}

      {shown.map((comment, index) => (
        <CommentItem
          key={comment.id}
          comment={comment}
          first={index === 0}
          thread={thread}
          actions={!collapsed}
          onCopyLink={index === 0 ? copyLink : undefined}
          resolveControl={
            index === 0 &&
            !collapsed &&
            thread.can_resolve &&
            // Accepting or rejecting it is what closes a suggestion.
            thread.suggestion?.status !== 'open' ? (
              resolved ? (
                <IconButton
                  size="xs"
                  label={t('thread.reopen')}
                  icon={<RotateCcw aria-hidden />}
                  onClick={() => comments.resolve(thread, false)}
                />
              ) : (
                <IconButton
                  size="xs"
                  label={t('thread.resolve')}
                  icon={<Check aria-hidden />}
                  onClick={() => comments.resolve(thread, true)}
                  className="hover:not-disabled:bg-success-soft hover:not-disabled:text-success-text"
                />
              )
            ) : undefined
          }
        />
      ))}

      {collapsed && hiddenReplies > 0 ? (
        <p className="-mt-1 pl-8 text-xs font-medium text-fg-subtle">
          {t('thread.replies', { count: hiddenReplies })}
        </p>
      ) : null}
      {!collapsed && thread.more_comments ? (
        <p className="pl-8 text-xs text-fg-subtle">{t('thread.more')}</p>
      ) : null}

      {resolved && !collapsed ? (
        <p className="flex items-center gap-1.5 pl-8 text-xs text-fg-subtle">
          <Check aria-hidden className={iconXs} />
          {thread.resolved_by
            ? t('thread.resolvedBy', {
                name: thread.resolved_by.name,
                time: thread.resolved_at ? timeAgo(thread.resolved_at, i18n.language) : '',
              })
            : t('thread.resolved')}
        </p>
      ) : null}

      {!collapsed ? (
        <div className="flex flex-wrap items-start gap-2 pl-8">
          <Composer
            compact
            className="min-w-0 flex-1 basis-48"
            label={t('reply.label')}
            placeholder={resolved ? t('reply.reopen') : t('reply.placeholder')}
            submitLabel={t('reply.send')}
            focusRequest={focusReply}
            draftKey={`reply:${thread.id}`}
            onSubmit={(body) => comments.reply(thread.id, body)}
            onCancel={
              thread.anchored && !orphaned && comments.editor
                ? () => comments.backToText(thread.id)
                : undefined
            }
          />
        </div>
      ) : null}
    </div>
  )
}

function CommentItem({
  comment,
  first,
  thread,
  actions,
  onCopyLink,
  resolveControl,
}: {
  comment: Comment
  first: boolean
  thread: CommentThread
  actions: boolean
  onCopyLink?: () => void
  /** Resolve or reopen, on the first comment: always in view. */
  resolveControl?: ReactNode
}) {
  const { t, i18n } = useTranslation('comments')
  const comments = useComments()!
  const editKey = `edit:${comment.id}`
  const [editing, setEditing] = useState(() => comments.drafts.has(editKey))
  const { t: tReports } = useTranslation('reports')
  const me = useMe().data?.user.id
  const isBlocked = useIsBlocked()
  const [unfolded, setUnfolded] = useState(false)
  const [reporting, setReporting] = useState(false)
  const menu = useRef<HTMLButtonElement>(null)
  // Of a comment brought in from another product, a name of there: text, never a member.
  const source = comment.author ? null : comment.origin?.author
  const name = comment.author?.name ?? source ?? t('body.formerMember')
  const bots = useBots(comments.workspace.id).data
  // An agent of the workspace signs what it writes.
  const agent = bots?.find((bot) => bot.is_agent && bot.user_id === comment.author?.id)

  if (comment.deleted) {
    return (
      <p className="flex items-center gap-2 text-sm text-fg-subtle italic">
        <span aria-hidden className="inline-block size-6 shrink-0 rounded-full bg-muted" />
        {t('comment.deleted')}
      </p>
    )
  }

  if (!unfolded && isBlocked(comment.author?.id))
    return (
      <div className="relative min-h-6 pr-8 pl-8">
        <Folded what="comment" onShow={() => setUnfolded(true)} />
        {resolveControl ? <div className="absolute -top-1 right-0">{resolveControl}</div> : null}
      </div>
    )

  return (
    <article
      aria-label={t('comment.by', { name })}
      className="group/comment relative grid grid-cols-[1.5rem_minmax(0,1fr)] gap-x-2"
    >
      {agent ? (
        <AuthorAvatar
          author={{ kind: 'bot', name, icon: agent.avatar, userId: agent.user_id }}
          size="md"
        />
      ) : source ? (
        <span aria-hidden className="mt-px inline-block size-6 shrink-0 rounded-full bg-muted" />
      ) : (
        <Avatar name={name} userId={comment.author?.id} size="md" decorative className="mt-px" />
      )}
      <div className="min-w-0">
        <header
          className={cn(
            'flex min-h-6 items-baseline gap-1.5 text-sm leading-snug',
            resolveControl ? 'pr-20' : 'pr-14',
          )}
        >
          <span className="truncate font-semibold text-fg">{name}</span>
          {source ? (
            <span className="shrink-0 text-xs text-fg-subtle">{t('comment.fromImport')}</span>
          ) : null}
          {agent ? (
            <AuthorTag author={{ kind: 'bot', agent: true }} />
          ) : comment.agent ? (
            <span
              className="shrink-0 text-xs text-fg-subtle"
              title={
                comment.agent === 'assistant'
                  ? t('comment.assistantTitle')
                  : comment.agent === 'token'
                    ? comment.agent_client
                      ? t('comment.tokenTitle', { client: comment.agent_client })
                      : t('comment.tokenTitleNameless')
                    : comment.agent_client
                      ? t('comment.agentTitle', { client: comment.agent_client })
                      : t('comment.agentTitleNameless')
              }
            >
              {t(comment.agent === 'assistant' ? 'comment.viaAssistant' : 'comment.viaAgent')}
            </span>
          ) : null}
          <time
            dateTime={comment.created_at}
            title={fullDate(comment.created_at, i18n.language)}
            className="shrink-0 text-xs text-fg-subtle"
          >
            {timeAgo(comment.created_at, i18n.language)}
          </time>
          {comment.edited_at ? (
            <span
              className="shrink-0 text-xs text-fg-subtle"
              title={fullDate(comment.edited_at, i18n.language)}
            >
              {t('comment.edited')}
            </span>
          ) : null}
        </header>
        {editing ? (
          <Composer
            autoFocus
            className="mt-1"
            label={t('comment.editLabel')}
            placeholder={t('reply.placeholder')}
            submitLabel={t('comment.save')}
            initial={comment.body ?? []}
            draftKey={editKey}
            onSubmit={async (body) => {
              await comments.edit(comment.id, body)
              setEditing(false)
            }}
            onCancel={() => {
              comments.drafts.delete(editKey)
              setEditing(false)
            }}
          />
        ) : !comment.body?.length ? null : (
          <CommentBody
            body={comment.body ?? []}
            references={comments.references}
            workspace={comments.workspace}
            className="text-md leading-normal text-fg"
          />
        )}
        {comment.reactions.length ? (
          <div className="mt-1.5 flex flex-wrap gap-1">
            {comment.reactions.map((reaction) => (
              <button
                key={reaction.emoji}
                type="button"
                aria-pressed={reaction.mine}
                aria-label={t('reaction.label', { emoji: reaction.emoji, count: reaction.count })}
                onClick={() => comments.react(comment, reaction.emoji)}
                className={cn(
                  'inline-flex h-6 cursor-pointer items-center gap-1 rounded-full border px-1.5 text-xs tabular-nums pointer-coarse:h-8 pointer-coarse:px-2.5',
                  'transition-colors duration-(--duration-fast) ease-out',
                  reaction.mine
                    ? 'border-secondary/40 bg-secondary-soft font-semibold text-secondary-text'
                    : 'border-border bg-surface text-fg-muted hover:bg-subtle',
                )}
              >
                <span aria-hidden>{reaction.emoji}</span>
                {reaction.count}
              </button>
            ))}
          </div>
        ) : null}
      </div>
      {actions && !editing ? (
        <div className="absolute -top-1 right-0 flex items-center gap-0.5">
          <div
            className={cn(
              'flex items-center gap-0.5 rounded-sm',
              'opacity-0 transition-opacity duration-(--duration-fast) group-focus-within/comment:opacity-100 group-hover/comment:opacity-100 pointer-coarse:opacity-100',
              'has-[[data-state=open]]:opacity-100',
            )}
          >
            <ReactionPicker onPick={(emoji) => comments.react(comment, emoji)} />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <IconButton
                  ref={menu}
                  size="xs"
                  label={t('comment.more')}
                  icon={<Ellipsis aria-hidden />}
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent
                align="end"
                onCloseAutoFocus={(event) => reporting && event.preventDefault()}
              >
                {onCopyLink ? (
                  <DropdownMenuItem icon={<Link2 aria-hidden />} onSelect={onCopyLink}>
                    {t('thread.copyLink')}
                  </DropdownMenuItem>
                ) : null}
                {comment.can_edit && comment.body?.length ? (
                  <DropdownMenuItem icon={<Pencil aria-hidden />} onSelect={() => setEditing(true)}>
                    {t('comment.edit')}
                  </DropdownMenuItem>
                ) : null}
                {comment.author?.id !== me ? (
                  <DropdownMenuItem icon={<Flag aria-hidden />} onSelect={() => setReporting(true)}>
                    {tReports('report')}
                  </DropdownMenuItem>
                ) : null}
                {comment.can_delete ? (
                  <>
                    {onCopyLink || comment.can_edit || comment.author?.id !== me ? (
                      <DropdownMenuSeparator />
                    ) : null}
                    <DropdownMenuItem
                      icon={<Trash2 aria-hidden />}
                      onSelect={() => comments.remove(comment)}
                    >
                      {first && thread.comments.length === 1
                        ? t('comment.deleteThread')
                        : t('comment.delete')}
                    </DropdownMenuItem>
                  </>
                ) : null}
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          {resolveControl}
        </div>
      ) : null}
      {reporting ? (
        <ReportDialog
          target={{ kind: 'comment', id: comment.id }}
          onClose={() => setReporting(false)}
          restoreFocus={() => menu.current?.focus()}
        />
      ) : null}
    </article>
  )
}

function ReactionPicker({ onPick }: { onPick: (emoji: string) => void }) {
  const { t } = useTranslation('comments')
  const [open, setOpen] = useState(false)
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <IconButton size="xs" label={t('reaction.add')} icon={<SmilePlus aria-hidden />} />
      </PopoverTrigger>
      <PopoverContent align="end" className="w-auto p-1">
        <div role="group" aria-label={t('reaction.add')} className="grid grid-cols-4 gap-0.5">
          {REACTIONS.map((emoji) => (
            <button
              key={emoji}
              type="button"
              aria-label={emoji}
              onClick={() => {
                onPick(emoji)
                setOpen(false)
              }}
              className="grid size-8 cursor-pointer place-items-center rounded-sm text-lg hover:bg-muted"
            >
              {emoji}
            </button>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  )
}

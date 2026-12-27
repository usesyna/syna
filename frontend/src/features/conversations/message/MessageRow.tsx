import {
  BellPlus,
  Bookmark,
  BookmarkCheck,
  Copy,
  Flag,
  Forward,
  Languages,
  Link2,
  ListPlus,
  MailOpen,
  MessageSquareText,
  MoreHorizontal,
  Pencil,
  Pin,
  PinOff,
  RotateCw,
  SmilePlus,
  Trash2,
} from 'lucide-react'
import { Fragment, memo, Suspense, useCallback, useRef, useState } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import type { ReactNode } from 'react'
import type { Workspace } from '@/api/hooks'
import { WorkspaceScope } from '@/features/shell/WorkspaceScope'
import { useTranslation } from 'react-i18next'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { AvatarStack } from '@/components/ui/Avatar'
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
import { Skeleton } from '@/components/ui/Skeleton'
import { errorMessage } from '@/api/errors'
import { cn } from '@/lib/cn'
import { useLongPress } from '@/lib/useLongPress'
import { TOUCH, useMediaQuery } from '@/lib/useMediaQuery'
import type { MessageActions } from '../actions'
import { useRevisions } from '../api'
import type { Conversation, Message } from '../api'
import type { Readable } from '../audience'
import { EmojiPicker } from '../emoji/EmojiPicker'
import { quickReactions } from '../emoji/data'
import { Glyph } from '../emoji/Glyph'
import { useMentionGroups } from '../groups'
import type { PeopleDirectory } from '../people'
import { PresenceDot } from '../presence/PresenceDot'
import { PersonName } from '@/features/account/status/PersonStatus'
import { formatClock, formatMoment, formatTime, fullMoment } from '../time'
import type { TimelineMessage } from '../timeline'
import { GuestTag } from '@/features/guests/GuestTag'
import { isGuest } from '@/features/guests/access'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { AssistantBody } from '../assistant/AssistantBody'
import { QuestionLine } from '../assistant/AnsweringRow'
import { CallCard } from '@/features/calls/CallCard'
import { useIsBlocked } from '@/features/blocks/api'
import { Folded } from '@/features/blocks/Blocking'
import { ReportDialog } from '@/features/reports/ReportDialog'
import { serverOrigin } from '@/lib/server'
import { Attachments } from './Attachments'
import type { MessageAction } from './actions'
import { AuthorAvatar, AuthorTag, authorOf } from './author'
import { ForwardDialog } from './ForwardDialog'
import { ForwardedQuote } from './ForwardedQuote'
import { LinkPreviews } from './LinkPreviews'
import { MakeRowDialog } from './MakeRowDialog'
import { MessageBody } from './MessageBody'
import { MessageSheet } from './MessageSheet'
import { MessageRows } from './MessageRows'
import { MessageButtons } from './MessageButtons'
import { Poll } from './Poll'
import { Reactions } from './Reactions'
import { ReminderDialog } from './ReminderDialog'
import { SystemLine } from './SystemLine'
import { Translation, useLanguageTools, useTranslationShown } from './Translation'
import { UndoSend } from './UndoSend'

const Composer = lazyWithRecovery(() =>
  import('../composer/Composer').then(({ Composer }) => ({ default: Composer })),
)

export interface RowContext {
  conversation: Conversation
  people: PeopleDirectory
  actions: MessageActions
  channels: Conversation[]
  readable?: Readable
  savedIds: Set<string>
  /** Opens the thread of a message. */
  openThread?: (rootId: string) => void
  /** The address of a message, for "Copy link". */
  linkTo: (message: Pick<Message, 'id' | 'conversation_id' | 'thread_root_id'>) => string
  /** Notifies with a short sentence. */
  say: (text: string) => void
  origin?: (message: Message) => string | undefined
  workspaceFor?: (message: Message) => Workspace | undefined
  personName?: (id: string, name: string) => ReactNode
  readOnly?: boolean
  /** Writes the text of a message that was taken back in the composer again. */
  putBack?: (markdown: string) => void
}

interface MessageRowProps {
  message: TimelineMessage
  grouped: boolean
  context: RowContext
  editing: boolean
  onEditingChange: (editing: boolean) => void
  highlighted?: boolean
  /** In a thread panel: smaller, and no thread link. */
  compact?: boolean
  /** Reachable with Tab: the newest message of the list. */
  tabStop?: boolean
}

/**
 * One message: who and when, the text with its chips, files, reactions and
 * thread, and the actions on hover or with the keyboard once focused.
 */
export const MessageRow = memo(function MessageRow(props: MessageRowProps) {
  const source = props.context.workspaceFor?.(props.message)
  return source && source.id !== props.context.conversation.workspace_id ? (
    <WorkspaceScope workspace={source}>
      <MessageRowContent {...props} />
    </WorkspaceScope>
  ) : (
    <MessageRowContent {...props} />
  )
})

function MessageRowContent({
  message,
  grouped,
  context,
  editing,
  onEditingChange,
  highlighted = false,
  compact = false,
  tabStop = false,
}: MessageRowProps) {
  const { t, i18n } = useTranslation('conversations')
  const { people, actions, conversation } = context
  const workspace = useCurrentWorkspace()
  const groups = useMentionGroups().data
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [picking, setPicking] = useState(false)
  const [menuOpen, setMenuOpen] = useState(false)
  const [reminding, setReminding] = useState(false)
  const [reporting, setReporting] = useState(false)
  const [unfolded, setUnfolded] = useState(false)
  const isBlocked = useIsBlocked()
  const { t: tReports } = useTranslation('reports')
  const [takingOut, setTakingOut] = useState<'forward' | 'row' | null>(null)
  const [translated, setTranslated] = useTranslationShown(message.id)
  // Asked once per conversation, when somebody opens the menu of a message.
  const translates = useLanguageTools(message.conversation_id, menuOpen)
  const menuTrigger = useRef<HTMLButtonElement>(null)
  const touch = useMediaQuery(TOUCH)
  const openSheet = useCallback(() => setMenuOpen(true), [])
  const usable =
    !message.outgoing && !message.deleted_at && !conversation.archived_at && !context.readOnly
  const longPress = useLongPress(touch && usable ? openSheet : undefined)
  if (message.author_kind === 'system' && message.system) {
    const source = context.origin?.(message)
    return (
      <>
        <SystemLine message={message} event={message.system} people={people} compact={compact} />
        {source && (
          <span className="px-4 text-xs text-fg-subtle">
            {t('global.origin', { space: source })}
          </span>
        )}
      </>
    )
  }
  const writer = authorOf(message, people, t('people.formerMember'), t('author.unnamedBot'))
  const author = writer.name
  const mine = message.author_id === people.me
  const deleted = Boolean(message.deleted_at)
  const outgoing = message.outgoing
  const archived = Boolean(conversation.archived_at) || context.readOnly
  const origin = context.origin?.(message)
  const saved = context.savedIds.has(message.id)
  const mentionsMe = message.mentions.some(
    (mention) =>
      (mention.type === 'user' && mention.id === people.me) ||
      mention.type === 'everyone' ||
      mention.type === 'here' ||
      (mention.type === 'group' &&
        groups?.some((item) => item.id === mention.id && item.member_ids.includes(people.me))),
  )
  const time = formatTime(message.created_at, i18n.language)
  const canAct = !outgoing && !deleted && !context.readOnly
  const canUse = usable
  // A call message has no text of its own to edit or copy.
  const editable = mine && !message.call && !message.poll
  // Neither a call nor an answer written from sources each reader is checked for.
  // A guest takes nothing out of the conversations they were added to.
  const takeable =
    !message.call && !message.withheld && writer.kind !== 'assistant' && !isGuest(workspace)

  function pick() {
    setPicking(true)
    if (touch && canUse) setMenuOpen(true)
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.target !== event.currentTarget || !canAct || event.metaKey || event.ctrlKey) return
    const keys: Record<string, (() => void) | undefined> = {
      r: !compact && context.openThread ? () => context.openThread!(message.id) : undefined,
      e: editable && !archived ? () => onEditingChange(true) : undefined,
      Delete: mine ? () => setConfirmDelete(true) : undefined,
      Backspace: mine ? () => setConfirmDelete(true) : undefined,
      p: () => actions.pin(message),
      s: () => actions.save(message, !saved),
      l: () => copyLink(),
      u: !compact ? () => actions.unreadFrom(message) : undefined,
      '+': pick,
      '=': pick,
    }
    const run = keys[event.key]
    if (run) {
      event.preventDefault()
      run()
    }
  }

  function copyLink() {
    void navigator.clipboard
      ?.writeText(new URL(context.linkTo(message), serverOrigin).toString())
      .then(() => context.say(t('actions.linkCopied')))
  }

  // Between two people nothing is folded: who opens it wants to read it.
  if (
    writer.kind === 'person' &&
    !deleted &&
    !unfolded &&
    conversation.kind !== 'direct' &&
    isBlocked(message.author_id)
  )
    return (
      <article
        data-message-id={message.id}
        tabIndex={tabStop ? 0 : -1}
        className={cn(
          'px-4 py-1.5 pl-16 sm:px-5 sm:pl-17',
          compact && 'px-0 pl-8.5 sm:px-0 sm:pl-8.5',
        )}
      >
        <Folded what="message" onShow={() => setUnfolded(true)} />
        {!compact && message.reply_count > 0 && context.openThread ? (
          <ThreadLink message={message} context={context} />
        ) : null}
      </article>
    )

  if (editing) {
    return (
      <div className={cn('px-4 py-1.5 sm:px-5', compact && 'px-0 sm:px-0')}>
        <Suspense fallback={<Skeleton className="h-12" />}>
          <Composer
            conversation={conversation}
            people={people}
            channels={context.channels}
            placeholder={t('composer.editPlaceholder')}
            editing={{ markdown: message.body ?? '', onCancel: () => onEditingChange(false) }}
            readable={context.readable}
            autoFocus
            onSend={({ body }) => {
              if (body !== message.body) actions.edit(message, body)
              onEditingChange(false)
            }}
          />
        </Suspense>
      </div>
    )
  }

  const menuItems: MessageAction[] = [
    editable && {
      label: t('actions.edit'),
      icon: <Pencil aria-hidden />,
      shortcut: 'E',
      run: () => onEditingChange(true),
    },
    {
      label: t('actions.copyLink'),
      icon: <Link2 aria-hidden />,
      shortcut: 'L',
      run: copyLink,
    },
    message.body &&
      !message.call && {
        label: t('actions.copyText'),
        icon: <Copy aria-hidden />,
        run: () =>
          void navigator.clipboard
            ?.writeText(message.body ?? '')
            .then(() => context.say(t('actions.textCopied'))),
      },
    translates &&
      message.body &&
      takeable && {
        label: t(translated ? 'translation.hide' : 'translation.show'),
        icon: <Languages aria-hidden />,
        run: () => setTranslated(!translated),
      },
    takeable && {
      label: t('rows.make'),
      icon: <ListPlus aria-hidden />,
      run: () => setTakingOut('row'),
    },
    takeable && {
      label: t('forward.title'),
      icon: <Forward aria-hidden />,
      run: () => setTakingOut('forward'),
    },
    {
      label: saved ? t('actions.unsave') : t('actions.save'),
      icon: saved ? <BookmarkCheck aria-hidden /> : <Bookmark aria-hidden />,
      shortcut: 'S',
      run: () => actions.save(message, !saved),
    },
    !message.withheld && {
      label: t('reminder.title'),
      icon: <BellPlus aria-hidden />,
      run: () => setReminding(true),
    },
    {
      label: message.pinned_at ? t('actions.unpin') : t('actions.pin'),
      icon: message.pinned_at ? <PinOff aria-hidden /> : <Pin aria-hidden />,
      shortcut: 'P',
      run: () => actions.pin(message),
    },
    !compact &&
      conversation.membership && {
        label: t('actions.markUnread'),
        icon: <MailOpen aria-hidden />,
        shortcut: 'U',
        run: () => actions.unreadFrom(message),
      },
    !mine &&
      !message.call && {
        label: tReports('report'),
        icon: <Flag aria-hidden />,
        run: () => setReporting(true),
      },
    mine && {
      label: t('actions.delete'),
      icon: <Trash2 aria-hidden />,
      shortcut: '⌫',
      danger: true,
      run: () => setConfirmDelete(true),
    },
  ].filter((item) => Boolean(item)) as MessageAction[]

  const tools =
    canUse && touch ? (
      <>
        {/* Out of sight until the message is tapped; a screen reader finds it all along. */}
        <IconButton
          ref={menuTrigger}
          label={t('actions.more')}
          tooltip={false}
          aria-haspopup="dialog"
          icon={<MoreHorizontal aria-hidden />}
          onClick={() => setMenuOpen(true)}
          className={cn(
            'sr-only bg-raised shadow-pop ring-1 ring-border-strong',
            'group-focus-within/message:not-sr-only group-focus-within/message:absolute group-focus-within/message:-top-3 group-focus-within/message:right-3 group-focus-within/message:z-2 group-focus-within/message:size-(--control-sm)',
          )}
        />
        <MessageSheet
          open={menuOpen}
          onOpenChange={setMenuOpen}
          picking={picking}
          onPickingChange={setPicking}
          author={author}
          moment={fullMoment(message.created_at, i18n.language)}
          actions={menuItems}
          onReact={(emoji) => actions.react(message, emoji)}
          onReply={
            !compact && context.openThread ? () => context.openThread!(message.id) : undefined
          }
        />
      </>
    ) : canUse ? (
      <div
        className={cn(
          'absolute -top-3.5 right-4 z-2 hidden items-center gap-px rounded-md bg-raised p-0.5 shadow-pop ring-1 ring-border-strong sm:right-5',
          'group-hover/message:flex group-focus-within/message:flex',
          (picking || menuOpen || reminding || reporting || takingOut) && 'flex',
          compact && 'right-0 sm:right-0',
        )}
      >
        {(compact ? [] : quickReactions()).map((emoji) => (
          <button
            key={emoji}
            type="button"
            aria-label={t('reactions.reactWith', { emoji })}
            onClick={() => actions.react(message, emoji)}
            className="press grid size-7 cursor-pointer place-items-center rounded-sm text-base leading-none hover:bg-muted"
          >
            <Glyph value={emoji} />
          </button>
        ))}
        <EmojiPicker
          open={picking}
          onOpenChange={setPicking}
          onPick={(emoji) => actions.react(message, emoji)}
        >
          <IconButton label={t('reactions.add')} shortcut="+" icon={<SmilePlus aria-hidden />} />
        </EmojiPicker>
        {!compact && context.openThread ? (
          <IconButton
            label={t('actions.replyInThread')}
            shortcut="R"
            icon={<MessageSquareText aria-hidden />}
            onClick={() => context.openThread!(message.id)}
          />
        ) : null}
        {takeable && !compact ? (
          <IconButton
            label={t('forward.title')}
            icon={<Forward aria-hidden />}
            onClick={() => setTakingOut('forward')}
          />
        ) : null}
        <IconButton
          label={saved ? t('actions.unsave') : t('actions.save')}
          shortcut="S"
          aria-pressed={saved}
          icon={
            saved ? (
              <BookmarkCheck aria-hidden className="text-secondary-text" />
            ) : (
              <Bookmark aria-hidden />
            )
          }
          onClick={() => actions.save(message, !saved)}
        />
        <DropdownMenu open={menuOpen} onOpenChange={setMenuOpen}>
          <DropdownMenuTrigger asChild>
            <IconButton
              ref={menuTrigger}
              label={t('actions.more')}
              icon={<MoreHorizontal aria-hidden />}
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent
            align="end"
            className="w-56"
            onCloseAutoFocus={(event) => {
              if (reminding || reporting || takingOut) event.preventDefault()
            }}
          >
            {menuItems.map((item) => (
              <Fragment key={item.label}>
                {item.danger ? <DropdownMenuSeparator /> : null}
                <DropdownMenuItem
                  danger={item.danger}
                  icon={item.icon}
                  shortcut={item.shortcut}
                  onSelect={item.run}
                >
                  {item.label}
                </DropdownMenuItem>
              </Fragment>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
    ) : null

  const dialogs = canUse ? (
    <>
      {reminding && (
        <ReminderDialog
          messageId={message.id}
          onClose={() => setReminding(false)}
          onSaved={context.say}
          restoreFocus={() => menuTrigger.current?.focus()}
        />
      )}
      {reporting && (
        <ReportDialog
          target={{ kind: 'message', id: message.id }}
          onClose={() => setReporting(false)}
          restoreFocus={() => menuTrigger.current?.focus()}
        />
      )}
      {takingOut === 'forward' ? (
        <ForwardDialog
          message={message}
          conversation={conversation}
          people={people}
          onClose={() => setTakingOut(null)}
          onDone={context.say}
          restoreFocus={() => menuTrigger.current?.focus()}
        />
      ) : null}
      {takingOut === 'row' ? (
        <MakeRowDialog
          message={message}
          workspaceId={context.workspaceFor?.(message)?.id ?? conversation.workspace_id}
          onClose={() => setTakingOut(null)}
          onDone={context.say}
          restoreFocus={() => menuTrigger.current?.focus()}
        />
      ) : null}
    </>
  ) : null

  return (
    <article
      data-message-id={message.id}
      tabIndex={tabStop ? 0 : -1}
      onKeyDown={onKeyDown}
      aria-label={t('message.label', { name: author, time })}
      {...longPress}
      className={cn(
        'group/message relative grid grid-cols-[2.25rem_minmax(0,1fr)] gap-x-3 px-4 outline-none sm:px-5',
        'transition-colors duration-(--duration-fast) ease-out hover:bg-subtle focus-visible:bg-subtle',
        'focus-visible:shadow-[inset_2px_0_0_var(--color-focus)]',
        // A long press opens the actions of the message, among them copying its text.
        canUse && '[@media(hover:none)]:select-none',
        grouped ? 'py-0.5' : 'pt-2 pb-1',
        compact &&
          'grid-cols-[1.5rem_minmax(0,1fr)] gap-x-2.5 px-0 hover:bg-transparent focus-visible:bg-transparent sm:px-0',
        mentionsMe && !mine && 'bg-accent-soft/40 shadow-[inset_2px_0_0_var(--color-accent)]',
        highlighted && 'bg-secondary-soft',
        outgoing && 'text-fg-muted',
      )}
    >
      {grouped ? (
        <time
          dateTime={message.created_at}
          title={fullMoment(message.created_at, i18n.language)}
          className="mt-[0.2rem] text-right text-2xs leading-6 whitespace-nowrap text-fg-subtle tabular-nums opacity-0 group-hover/message:opacity-100 group-focus-visible/message:opacity-100 pointer-coarse:group-focus-within/message:opacity-100"
        >
          {formatClock(message.created_at, i18n.language)}
        </time>
      ) : (
        <span className="relative mt-0.5 self-start">
          <AuthorAvatar author={writer} size={compact ? 'md' : 'xl'} />
          {writer.kind === 'person' && message.author_id && !compact ? (
            <PresenceDot
              presence={people.presence(message.author_id)}
              paused={Boolean(people.paused(message.author_id))}
              className="absolute -right-0.5 -bottom-0.5 [--dot-ring:var(--color-surface)]"
            />
          ) : null}
        </span>
      )}
      <div className="min-w-0">
        {message.pinned_at ? (
          <p className="flex items-center gap-1 text-xs font-medium text-secondary-text">
            <Pin aria-hidden className={iconXs} />
            {t('message.pinned')}
          </p>
        ) : null}
        {grouped ? null : (
          <div className="flex items-baseline gap-2 leading-snug">
            <PersonName
              name={
                (writer.kind === 'person' &&
                  message.author_id &&
                  context.personName?.(message.author_id, author)) ||
                author
              }
              status={
                writer.kind === 'person' && message.author_id
                  ? people.status(message.author_id)
                  : null
              }
              className="self-center"
              nameClassName="font-semibold text-fg"
            />
            <AuthorTag author={writer} className="self-center" />
            {writer.guest ? <GuestTag className="self-center" /> : null}
            <time
              dateTime={message.created_at}
              title={fullMoment(message.created_at, i18n.language)}
              className="shrink-0 text-xs text-fg-subtle tabular-nums"
            >
              {outgoing?.state === 'sending' ? t('message.sending') : time}
            </time>
            {origin && (
              <span className="truncate text-xs text-fg-subtle" title={origin}>
                {t('global.origin', { space: origin })}
              </span>
            )}
            {message.broadcast ? (
              <span className="text-xs text-fg-subtle">{t('message.fromThread')}</span>
            ) : null}
          </div>
        )}
        {grouped && origin && (
          <p className="text-xs text-fg-subtle">{t('global.origin', { space: origin })}</p>
        )}
        {deleted ? (
          <p className="mt-0.5 text-sm text-fg-subtle italic">{t('message.deleted')}</p>
        ) : (
          <>
            {message.call ? (
              <CallCard
                call={message.call}
                name={author}
                createdAt={message.created_at}
                showTime={grouped}
                compact={compact}
              />
            ) : message.body ? (
              <div className="flex flex-wrap items-baseline gap-x-1.5">
                {writer.kind === 'assistant' ? (
                  <AssistantBody
                    body={message.body}
                    withheld={message.withheld}
                    me={people.me}
                    className={cn('max-w-[80ch] min-w-0', compact && 'text-md')}
                  />
                ) : (
                  <MessageBody
                    body={message.body}
                    withheld={message.withheld}
                    me={people.me}
                    className={cn('max-w-[80ch] min-w-0', compact && 'text-md')}
                  />
                )}
                {message.edited_at ? <EditedMark message={message} /> : null}
              </div>
            ) : null}
            {translated && message.body && takeable ? (
              <Translation message={message} me={people.me} onClose={() => setTranslated(false)} />
            ) : null}
            {message.poll ? (
              <Poll
                message={message}
                people={people}
                canVote={canAct && !archived}
                canClose={canAct && !archived && (mine || Boolean(conversation.can_manage))}
              />
            ) : null}
            {message.buttons ? (
              <MessageButtons
                message={message}
                people={people}
                canPress={canAct && !archived && !isGuest(workspace)}
              />
            ) : null}
            {message.forwarded ? <ForwardedQuote quote={message.forwarded} me={people.me} /> : null}
            <LinkPreviews
              previews={message.link_previews}
              compact={compact}
              onRemove={
                mine && !outgoing ? (url) => actions.removePreview(message, url) : undefined
              }
            />
            {message.attachments.length ? (
              <Attachments
                conversationId={message.conversation_id}
                attachments={message.attachments}
              />
            ) : null}
            <MessageRows rowIds={message.row_ids ?? []} />
            <Reactions
              reactions={message.reactions}
              people={people}
              onToggle={(emoji) => actions.react(message, emoji)}
            />
          </>
        )}
        {outgoing?.state === 'failed' ? (
          <OutgoingState message={message} context={context} />
        ) : outgoing ? (
          // Said in the time slot above: a line here would shift the list when it settles.
          <span className="sr-only">{t('message.sending')}</span>
        ) : null}
        {canAct &&
        !archived &&
        editable &&
        message.body &&
        context.putBack &&
        !message.attachments.length &&
        !message.edited_at &&
        !message.forwarded &&
        !message.reply_count ? (
          <UndoSend
            message={message}
            onUndo={() => {
              const text = message.body!
              void actions.remove(message).then((removed) => {
                if (removed) context.putBack!(text)
              })
            }}
          />
        ) : null}
        {!compact && message.reply_count > 0 && context.openThread ? (
          <ThreadLink message={message} context={context} />
        ) : null}
        {!compact && !message.thread_root_id && context.openThread ? (
          <QuestionLine
            messageId={message.id}
            openThread={context.openThread}
            onAskAgain={(body) =>
              actions.send({ body, attachments: [], broadcast: false, previews: {} }, message.id)
            }
          />
        ) : null}
      </div>
      {tools}
      {dialogs}
      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={t('actions.deleteTitle')}
        confirmLabel={t('actions.delete')}
        destructive
        onConfirm={() => {
          setConfirmDelete(false)
          void actions.remove(message)
        }}
      >
        <p>{message.reply_count > 0 ? t('actions.deleteWithThread') : t('actions.deleteBody')}</p>
      </ConfirmDialog>
    </article>
  )
}

function EditedMark({ message }: { message: Message }) {
  const { t, i18n } = useTranslation('conversations')
  const [open, setOpen] = useState(false)
  const revisions = useRevisions(message.id, open)
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="cursor-pointer text-xs text-fg-subtle hover:text-fg-muted hover:underline"
          title={message.edited_at ? fullMoment(message.edited_at, i18n.language) : undefined}
        >
          {t('message.edited')}
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-96 p-0">
        <h3 className="border-b border-border px-3 py-2 text-xs font-semibold text-fg-subtle">
          {t('message.history')}
        </h3>
        <div className="max-h-72 overflow-y-auto">
          {revisions.isPending ? (
            <div className="grid gap-2 p-3">
              <Skeleton className="w-3/4" />
              <Skeleton className="w-1/2" />
            </div>
          ) : revisions.isError ? (
            <p className="p-3 text-sm text-danger-text">{errorMessage(revisions.error)}</p>
          ) : (
            <ol className="divide-y divide-border">
              {[...revisions.data].reverse().map((revision) => (
                <li key={revision.written_at} className="px-3 py-2">
                  <time className="text-xs text-fg-subtle">
                    {fullMoment(revision.written_at, i18n.language)}
                  </time>
                  <MessageBody
                    body={revision.body}
                    me=""
                    className="mt-0.5 text-sm text-fg-muted"
                  />
                </li>
              ))}
            </ol>
          )}
        </div>
      </PopoverContent>
    </Popover>
  )
}

function OutgoingState({ message, context }: { message: TimelineMessage; context: RowContext }) {
  const { t } = useTranslation('conversations')
  const outgoing = message.outgoing!
  return (
    <p role="alert" className="mt-1 flex flex-wrap items-center gap-x-2 text-xs text-danger-text">
      <span>
        {t('message.notSent')} {errorMessage(outgoing.error)}
      </span>
      <button
        type="button"
        onClick={() => context.actions.retry(outgoing.clientId, message.thread_root_id)}
        className="inline-flex cursor-pointer items-center gap-1 font-semibold text-secondary-text hover:underline"
      >
        <RotateCw aria-hidden className={iconXs} />
        {t('message.retry')}
      </button>
      <button
        type="button"
        onClick={() => context.actions.discard(outgoing.clientId, message.thread_root_id)}
        className="cursor-pointer font-semibold text-fg-muted hover:underline"
      >
        {t('message.discard')}
      </button>
    </p>
  )
}

function ThreadLink({ message, context }: { message: Message; context: RowContext }) {
  const { t, i18n } = useTranslation('conversations')
  const people = message.reply_user_ids.slice(0, 3).map((id) => ({
    name: context.people.name(id) ?? t('people.someone'),
    userId: id,
  }))
  return (
    <button
      type="button"
      onClick={() => context.openThread!(message.id)}
      className="-ml-1 mt-1 inline-flex h-7 cursor-pointer items-center gap-2 rounded-sm pr-2 pl-1 text-sm font-semibold text-secondary-text transition-colors duration-(--duration-fast) hover:bg-secondary-soft"
    >
      <AvatarStack people={people} size="xs" max={3} className="[--stack-ring:transparent]" />
      {t('thread.replies', { count: message.reply_count })}
      {message.last_reply_at ? (
        <span className="font-normal text-fg-subtle">
          {t('thread.lastReply', { time: formatMoment(message.last_reply_at, i18n.language, t) })}
        </span>
      ) : null}
    </button>
  )
}

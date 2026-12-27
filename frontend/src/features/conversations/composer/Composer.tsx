import { en, it } from '@blocknote/core/locales'
import { SuggestionMenu } from '@blocknote/core/extensions'
import { BlockNoteView } from '@blocknote/mantine'
import '@blocknote/mantine/style.css'
import {
  BasicTextStyleButton,
  CreateLinkButton,
  FormattingToolbar,
  FormattingToolbarController,
  useCreateBlockNote,
} from '@blocknote/react'
import {
  ArrowUp,
  AtSign,
  CaseSensitive,
  ChartBar,
  ImagePlay,
  Paperclip,
  Plus,
  Smile,
  TriangleAlert,
  Video,
} from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useRealtimeSend } from '@/api/RealtimeProvider'
import { errorMessage } from '@/api/errors'
import { Button, IconButton } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Kbd } from '@/components/ui/Kbd'
import '@/features/pages/editor/editor.css'
import { isGuest } from '@/features/guests/access'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useUploadLimit } from '@/features/files/useUploadLimit'
import { editorTheme } from '@/features/pages/editor/theme'
import { EditorColorScheme } from '@/features/pages/editor/EditorColorScheme'
import { useToast } from '@/lib/toast'
import { cn } from '@/lib/cn'
import { usePhone } from '@/lib/layout'
import type { Attachment, Conversation } from '../api'
import type { Readable } from '../audience'
import { EmojiPicker } from '../emoji/EmojiPicker'
import type { PeopleDirectory } from '../people'
import { ClipDialog } from './ClipDialog'
import { FormatBar, useFormatBar } from './FormatBar'
import { GifDialog } from './GifDialog'
import { PollDialog } from './PollDialog'
import { PendingFiles } from './PendingFiles'
import {
  draftKey,
  findDraft,
  findLegacyDraft,
  findMergedDraft,
  legacyDraftKey,
  onDraftArrived,
  removeRestoredDraft,
  writeDraft,
} from './drafts'
import type { Draft, MergedDraft } from './drafts'
import { blocksToMarkdown, markdownToBlocks, mentionedUsers } from './markdown'
import type { Block } from './markdown'
import { ComposerMenus } from './menus'
import { addLine, dismissLine } from '../commands/ephemeral'
import { useSlashCommands } from '../commands/useSlashCommands'
import { ScheduleMenu } from '../scheduled/ScheduleMenu'
import { useScheduleSender } from '../scheduled/useScheduleSender'
import { messageSchema } from './schema'
import { mayAskSyna, withTypedSyna } from './syna'
import type { MessageEditor } from './schema'
import { useAttachments } from './useAttachments'
import { VoiceButton } from './VoiceButton'
import { WritingButton } from './WritingButton'
import { useLanguageTools } from '../message/Translation'
import type { Refused } from './useAttachments'

// A typing signal lasts a few seconds on the other side: repeat it while typing.
const TYPING_EVERY_MS = 3_000
const DRAFT_SAVE_MS = 300

export interface Outgoing {
  body: string
  attachments: Attachment[]
  broadcast: boolean
  /** Local pictures of the images, by attachment id. */
  previews: Record<string, string>
}

export interface ComposerHandle {
  focus: () => void
  addFiles: (files: File[]) => void
  /** Writes a message that was taken back in the composer again. */
  putBack: (markdown: string) => void
}

interface ComposerProps {
  conversation: Conversation
  /** Set in a thread: replies go there and can also go to the conversation. */
  rootId?: string | null
  people: PeopleDirectory
  channels: Conversation[]
  placeholder: string
  /** Editing a message: its text, and no attachments or drafts. */
  editing?: { markdown: string; onCancel: () => void }
  onSend: (message: Outgoing) => void
  mergedDraft?: MergedDraft
  globalAnchor?: string
  resolveAttachmentDestination?: () => Promise<string>
  onSendWithAttachments?: (
    message: Outgoing,
    prepare: ReturnType<typeof useAttachments>['prepare'],
    isCurrent: () => boolean,
  ) => Promise<void>
  /** ↑ in an empty composer: edit the person's last message. */
  onEditLast?: () => void
  readable?: Readable
  autoFocus?: boolean
  handleRef?: (handle: ComposerHandle | null) => void
  /**
   * What the composer sits on. `bar`: a glass bar floating over the messages.
   * `inset`: a field inside a glass panel. `paper`: a field on the reading surface.
   */
  surface?: 'bar' | 'inset' | 'paper'
  className?: string
}

const SURFACES = {
  bar: 'glass rounded-xl focus-within:border-focus',
  inset:
    'rounded-lg bg-glass-control shadow-[inset_0_0_0_1px_var(--glass-border)] focus-within:shadow-[inset_0_0_0_1.5px_var(--color-focus)]',
  paper:
    'rounded-lg border border-border-strong bg-surface shadow-pop focus-within:border-border-control',
} as const

/**
 * Writes a message: rich text with the formatting, mentions and references of
 * pages, files with previews, a draft kept per conversation and thread.
 * Enter sends, Shift+Enter starts a new line.
 */
export function Composer(props: ComposerProps) {
  const me = props.people.me
  const mergedDraft = props.mergedDraft?.me === me ? props.mergedDraft : undefined
  const draft = props.editing
    ? null
    : (mergedDraft?.key ?? draftKey(me, props.conversation.id, props.rootId ?? null))
  return (
    <ComposerEditor
      key={draft ?? `edit:${me}`}
      {...props}
      draft={draft}
      mergedDraft={mergedDraft}
    />
  )
}

function startBlocks(editing: ComposerProps['editing'], saved: Draft | null): Block[] {
  if (editing) return markdownToBlocks(editing.markdown)
  return (saved?.blocks as Block[] | undefined) ?? []
}

function ComposerEditor({
  conversation,
  rootId = null,
  people,
  channels,
  placeholder,
  editing,
  onSend,
  mergedDraft,
  globalAnchor,
  resolveAttachmentDestination,
  onSendWithAttachments,
  onEditLast,
  readable,
  autoFocus = false,
  handleRef,
  surface = 'paper',
  className,
  draft,
}: ComposerProps & { draft: string | null }) {
  const { t, i18n } = useTranslation('conversations')
  const notify = useToast()
  const sendRealtime = useRealtimeSend()
  const language = i18n.resolvedLanguage === 'it' ? 'it' : 'en'
  const workspace = useCurrentWorkspace()
  const askable = mayAskSyna(workspace, Boolean(editing))
  // Said once, where a conversation starts: a reply in a thread has its own placeholder.
  const hint = askable && !rootId ? t('composer.placeholderSyna', { placeholder }) : placeholder
  const [restored] = useState(() => {
    if (!draft) return null
    return mergedDraft
      ? findMergedDraft(mergedDraft)
      : (findDraft(draft, []) ??
          findLegacyDraft(people.me, [legacyDraftKey(conversation.id, rootId)]))
  })
  const saved = restored?.draft ?? null
  const attachmentOwner =
    mergedDraft?.sources.find(
      (source) => source === restored?.source || draftKey(people.me, source) === restored?.source,
    ) ?? conversation.id
  const pendingMigration = useRef(restored?.source === draft ? null : restored)
  const attachments = useAttachments(
    conversation.id,
    saved?.attachments,
    saved?.attachmentOwners ??
      Object.fromEntries(saved?.attachments.map(({ id }) => [id, attachmentOwner]) ?? []),
    resolveAttachmentDestination,
    saved?.attachmentCopies,
  )
  // What a restored draft or the edited message holds, before any typing.
  const [empty, setEmpty] = useState(() => !blocksToMarkdown(startBlocks(editing, saved)))
  const [mentioned, setMentioned] = useState(() => mentionedUsers(startBlocks(editing, saved)))
  const [broadcast, setBroadcast] = useState(false)
  const [emojiOpen, setEmojiOpen] = useState(false)
  const phone = usePhone()
  const [formatting, toggleFormatting] = useFormatBar(!phone)
  const [asking, setAsking] = useState(false)
  const [clipping, setClipping] = useState(false)
  const [choosingGif, setChoosingGif] = useState(false)
  const maxBytes = useUploadLimit()
  const [pendingSend, setPendingSend] = useState<'send' | 'schedule' | null>(null)
  const pendingSendRef = useRef<typeof pendingSend>(null)
  const locked = pendingSend === 'send'
  const [draftSaveFailed, setDraftSaveFailed] = useState(false)
  const mounted = useRef(false)
  const revision = useRef(0)
  const commandPrompt = useRef<string | undefined>(undefined)
  const dismissCommandPrompt = useCallback(() => {
    if (commandPrompt.current) dismissLine(commandPrompt.current)
    commandPrompt.current = undefined
  }, [])
  const markEdited = useCallback(() => {
    revision.current += 1
    dismissCommandPrompt()
  }, [dismissCommandPrompt])
  useLayoutEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      revision.current += 1
      dismissCommandPrompt()
    }
  }, [dismissCommandPrompt])
  // Asked for once there is something to change.
  const writes = useLanguageTools(conversation.id, !empty)
  const scheduler = useScheduleSender(conversation, rootId, globalAnchor)
  const slash = useSlashCommands(conversation, rootId)
  const menuCount = useRef(0)
  const lastTyping = useRef(0)
  const saveTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const fileInput = useRef<HTMLInputElement>(null)
  const field = useRef<HTMLDivElement>(null)

  const [initialContent] = useState(() => {
    const blocks = startBlocks(editing, saved)
    return blocks.length ? blocks : undefined
  })

  const dictionary = useMemo(() => {
    const base = language === 'it' ? it : en
    return {
      ...base,
      placeholders: { ...base.placeholders, default: hint, emptyDocument: hint },
    }
  }, [language, hint])

  const reportRefused = useCallback(
    (refused: Refused[]) => {
      for (const file of refused) {
        notify({
          tone: 'error',
          title: t(`composer.refused.${file.reason}`, { name: file.name }),
        })
      }
    },
    [notify, t],
  )
  const addFiles = useCallback(
    (files: File[]) => {
      if (pendingSendRef.current === 'send') return
      const refused = attachments.add(files)
      if (refused.length < files.length) markEdited()
      reportRefused(refused)
    },
    [attachments, markEdited, reportRefused],
  )
  const addFilesRef = useRef(addFiles)
  useEffect(() => {
    addFilesRef.current = addFiles
  })

  const editor = useCreateBlockNote(
    {
      schema: messageSchema,
      dictionary,
      trailingBlock: false,
      animations: false,
      // The placeholder is drawn by CSS: the text box is named for assistive technology.
      domAttributes: { editor: { 'aria-label': hint, 'aria-multiline': 'true' } },
      initialContent: initialContent as never,
      pasteHandler: ({ event, defaultPasteHandler }) => {
        const files = Array.from(event.clipboardData?.files ?? [])
        if (files.length && !editing) {
          addFilesRef.current(files)
          return true
        }
        return defaultPasteHandler()
      },
    },
    [mergedDraft ? language : dictionary],
  ) as unknown as MessageEditor

  const document = () => editor.document as unknown as Block[]

  const focus = useCallback(() => {
    const last = editor.document.at(-1)
    if (last) editor.setTextCursorPosition(last, 'end')
    editor.focus()
  }, [editor])

  // A message taken back is written again before whatever was typed since.
  const putBack = useCallback(
    (markdown: string) => {
      const now = editor.document as unknown as Block[]
      const typed = blocksToMarkdown(now) ? now : []
      editor.replaceBlocks(editor.document, [...markdownToBlocks(markdown), ...typed] as never)
      focus()
    },
    [editor, focus],
  )

  useEffect(() => {
    handleRef?.({ focus, addFiles, putBack })
    return () => handleRef?.(null)
  }, [handleRef, focus, addFiles, putBack])

  useEffect(() => {
    if (autoFocus) requestAnimationFrame(focus)
  }, [autoFocus, focus])

  const persistDraft = useCallback(
    (content: Omit<Draft, 'savedAt'> | null) => {
      if (!draft) return
      const saved = writeDraft(draft, content)
      if (saved && pendingMigration.current && removeRestoredDraft(pendingMigration.current))
        pendingMigration.current = null
      if (mounted.current) setDraftSaveFailed(!saved)
    },
    [draft],
  )

  const saveDraft = useCallback(() => {
    if (!draft) return
    const blocks = editor.document as unknown as Block[]
    const hasText = blocksToMarkdown(blocks) !== ''
    persistDraft(
      hasText || attachments.ready.length
        ? {
            blocks: hasText ? blocks : [],
            place: { conversationId: conversation.id, rootId: rootId ?? null },
            attachments: attachments.ready,
            attachmentOwners: Object.fromEntries(
              attachments.files.flatMap((file) =>
                file.attachment ? [[file.attachment.id, file.conversationId]] : [],
              ),
            ),
            attachmentCopies: Object.fromEntries(
              attachments.files.flatMap((file) =>
                file.attachment && file.copies.length ? [[file.attachment.id, file.copies]] : [],
              ),
            ),
          }
        : null,
    )
  }, [draft, editor, attachments.ready, attachments.files, persistDraft, conversation.id, rootId])

  // A draft continued on another device takes the place of the one here, unless something was
  // typed or attached since.
  useEffect(() => {
    if (!draft) return
    return onDraftArrived((key, before, arrived) => {
      if (key !== draft || saveTimer.current !== undefined || pendingSendRef.current) return
      if (attachments.files.length || arrived?.attachments.length) return
      const here = blocksToMarkdown(document())
      if (here !== blocksToMarkdown((before?.blocks ?? []) as Block[])) return
      const next = (arrived?.blocks ?? []) as Block[]
      // Nobody is typing here.
      lastTyping.current = Date.now()
      editor.replaceBlocks(editor.document, (next.length ? next : [{ type: 'paragraph' }]) as never)
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft, editor, attachments.files])

  // The files belong to the draft as soon as they are uploaded.
  useEffect(() => {
    if (draft) saveDraft()
  }, [draft, saveDraft])

  const latestSave = useRef(saveDraft)
  useLayoutEffect(() => {
    latestSave.current = saveDraft
  }, [saveDraft])

  const onChange = useCallback(() => {
    markEdited()
    const blocks = document()
    const markdown = blocksToMarkdown(blocks)
    setEmpty(markdown === '')
    setMentioned(mentionedUsers(blocks))
    clearTimeout(saveTimer.current)
    saveTimer.current = setTimeout(() => {
      saveTimer.current = undefined
      latestSave.current()
    }, DRAFT_SAVE_MS)
    if (!editing && markdown && Date.now() - lastTyping.current > TYPING_EVERY_MS) {
      lastTyping.current = Date.now()
      sendRealtime({ type: 'typing', conversation_id: conversation.id, thread_root_id: rootId })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editing, sendRealtime, conversation.id, rootId, markEdited])

  useEffect(
    () => () => {
      if (saveTimer.current === undefined) return
      clearTimeout(saveTimer.current)
      latestSave.current()
    },
    [],
  )

  const canSend = !pendingSend && !attachments.uploading && (!empty || attachments.ready.length > 0)

  /** What the composer holds, or null when there is nothing to send yet. */
  function collect(): Outgoing | null {
    if (attachments.uploading) {
      notify({ tone: 'error', title: t('composer.stillUploading') })
      return null
    }
    // "@Syna" typed in full asks Syna, as if it had been chosen from the menu.
    const body = blocksToMarkdown(askable ? withTypedSyna(document()) : document())
    if (!body && !attachments.ready.length) return null
    const previews: Record<string, string> = {}
    for (const file of attachments.files) {
      if (file.attachment && file.preview) previews[file.attachment.id] = file.preview
    }
    return { body, attachments: attachments.ready, broadcast, previews }
  }

  function clear() {
    editor.replaceBlocks(editor.document, [{ type: 'paragraph' }])
    clearTimeout(saveTimer.current)
    saveTimer.current = undefined
    attachments.clear()
    setBroadcast(false)
    persistDraft(null)
    lastTyping.current = 0
    focus()
  }

  function send() {
    if (pendingSendRef.current) return
    const message = collect()
    if (!message) return
    if (onSendWithAttachments && message.attachments.length) {
      void sendAsync('send', message.attachments, (isMounted) =>
        onSendWithAttachments(message, attachments.prepare, isMounted),
      )
      return
    }
    if (!editing && !message.attachments.length && message.body.startsWith('/')) {
      // A command is run, not posted; what it turns out not to be is sent as it is.
      const isCurrent = currentDraft()
      const sendPlain = (body = message.body) => {
        if (!isCurrent()) return
        onSend({ ...message, body })
        clear()
      }
      dismissCommandPrompt()
      void slash.run(message.body).then((result) => {
        if (!isCurrent()) return
        if (result.kind === 'done') clear()
        else if (result.kind === 'send') sendPlain(result.body)
        else if (result.kind === 'unknown') {
          dismissCommandPrompt()
          commandPrompt.current = addLine({
            conversationId: conversation.id,
            threadRootId: rootId,
            from: '',
            body: result.feedback,
            tone: 'problem',
            action: { label: t('commands.sendAsMessage'), run: sendPlain },
          })
        }
      })
      return
    }
    onSend(message)
    if (editing) return
    clear()
  }

  function sendLater(at: Date) {
    if (pendingSendRef.current) return
    const message = collect()
    if (!message) return
    void sendAsync('schedule', message.attachments, (isMounted) =>
      scheduler.send(message, at, attachments.prepare, isMounted),
    )
  }

  function currentDraft() {
    const sentRevision = revision.current
    return () => mounted.current && revision.current === sentRevision
  }

  async function sendAsync(
    mode: NonNullable<typeof pendingSend>,
    submitted: Attachment[],
    deliver: (isMounted: () => boolean) => Promise<void | boolean>,
  ) {
    const isCurrent = currentDraft()
    const submittedText = blocksToMarkdown(document())
    pendingSendRef.current = mode
    setPendingSend(mode)
    const restoreFocus = mode === 'send' && editor.isFocused()
    try {
      if ((await deliver(() => mounted.current)) !== false && mounted.current) {
        if (isCurrent()) clear()
        else {
          if (submittedText && submittedText === blocksToMarkdown(document()))
            editor.replaceBlocks(editor.document, [{ type: 'paragraph' }])
          attachments.discardSent(submitted)
        }
      }
    } catch (error) {
      if (mounted.current)
        notify({ tone: 'error', title: t('actions.sendFailed'), description: errorMessage(error) })
    } finally {
      pendingSendRef.current = null
      if (mounted.current) {
        setPendingSend(null)
        if (restoreFocus) requestAnimationFrame(() => mounted.current && focus())
      }
    }
  }

  function onKeyDownCapture(event: KeyboardEvent) {
    if (event.nativeEvent.isComposing || event.key === 'Process') return
    // The windows the composer opens are drawn elsewhere, and their keys still pass here.
    const target = event.target as Node
    if (!event.currentTarget.contains(target)) return
    // A button beside the text keeps its keys, but Escape.
    if (event.key !== 'Escape' && !field.current?.contains(target)) return
    const menuOpen = editor.getExtension(SuggestionMenu)?.shown() ?? false
    if (event.key === 'Enter' && !event.shiftKey && !event.altKey) {
      if (menuOpen && menuCount.current > 0) return
      event.preventDefault()
      event.stopPropagation()
      if (menuOpen) editor.getExtension(SuggestionMenu)?.closeMenu()
      send()
      return
    }
    if (event.key === 'Enter' && event.shiftKey && !menuOpen) {
      // A new line, a new list item or the end of a list: what Enter does in a page.
      event.preventDefault()
      event.stopPropagation()
      editor._tiptapEditor.commands.keyboardShortcut('Enter')
      return
    }
    if (event.key === 'Escape' && editing && !menuOpen) {
      event.preventDefault()
      event.stopPropagation()
      editing.onCancel()
      return
    }
    if (
      event.key === 'ArrowUp' &&
      // ⌥↑ opens the conversation above.
      !event.altKey &&
      empty &&
      !menuOpen &&
      onEditLast &&
      !attachments.files.length
    ) {
      event.preventDefault()
      event.stopPropagation()
      onEditLast()
    }
  }

  const unreadable = readable
    ? mentioned.filter((userId) => readable(userId) === false && userId !== people.me)
    : []

  const openMention = () => {
    if (pendingSendRef.current === 'send') return
    editor.getExtension(SuggestionMenu)?.openSuggestionMenu('@', { deleteTriggerCharacter: true })
  }

  return (
    <div
      className={cn(
        'syna-composer @container transition-[border-color,box-shadow] duration-(--duration-fast)',
        SURFACES[surface],
        className,
      )}
      onKeyDownCapture={onKeyDownCapture}
    >
      {unreadable.length ? (
        <p
          role="status"
          className="flex items-start gap-2 border-b border-glass-divider px-3 py-2 text-xs text-warning-text"
        >
          <TriangleAlert aria-hidden className={cn(iconSm, 'mt-px shrink-0')} />
          {t(conversation.is_private ? 'composer.notMemberWarning' : 'composer.cannotReadWarning', {
            names: unreadable.map((id) => people.name(id) ?? t('people.someone')).join(', '),
            count: unreadable.length,
          })}
        </p>
      ) : null}
      {draftSaveFailed ? (
        <div className="flex items-center justify-between gap-2 border-b border-glass-divider px-3 py-2 text-xs text-warning-text">
          <p role="status" className="flex items-start gap-2">
            <TriangleAlert aria-hidden className={cn(iconSm, 'mt-px shrink-0')} />
            {t('composer.draftSaveFailed')}
          </p>
          <Button size="sm" onClick={saveDraft}>
            {t('composer.retryDraftSave')}
          </Button>
        </div>
      ) : null}
      {attachments.files.length ? (
        <PendingFiles
          files={attachments.files}
          onRemove={(id) => {
            markEdited()
            attachments.remove(id)
          }}
          onRetry={(id) => {
            markEdited()
            attachments.retry(id)
          }}
          disabled={locked}
        />
      ) : null}
      {formatting ? <FormatBar editor={editor} disabled={locked} /> : null}
      <div ref={field} className="max-h-[40dvh] overflow-y-auto px-3 pt-3">
        <EditorColorScheme>
          <BlockNoteView
            editor={editor}
            editable={!locked}
            theme={editorTheme}
            className="syna-editor syna-composer-editor"
            slashMenu={false}
            sideMenu={false}
            formattingToolbar={false}
            filePanel={false}
            tableHandles={false}
            emojiPicker={false}
            onChange={onChange}
          >
            {/* On a phone it would cover the line being written: there the bar above has the styles. */}
            {formatting || phone ? null : (
              <FormattingToolbarController
                formattingToolbar={() => (
                  <FormattingToolbar>
                    <BasicTextStyleButton basicTextStyle="bold" key="bold" />
                    <BasicTextStyleButton basicTextStyle="italic" key="italic" />
                    <BasicTextStyleButton basicTextStyle="strike" key="strike" />
                    <BasicTextStyleButton basicTextStyle="code" key="code" />
                    <CreateLinkButton key="link" />
                  </FormattingToolbar>
                )}
              />
            )}
            <ComposerMenus
              editor={editor}
              people={people}
              conversation={conversation}
              channels={channels}
              commands={editing ? [] : slash.commands}
              assistant={askable}
              onCount={(count) => {
                menuCount.current = count
              }}
            />
          </BlockNoteView>
        </EditorColorScheme>
      </div>
      {/* On its own line: in the panel of a thread it does not fit beside the buttons. */}
      {rootId && !editing && !(conversation.managers_post && !conversation.can_manage) ? (
        <Checkbox
          checked={broadcast}
          onCheckedChange={(value) => {
            markEdited()
            setBroadcast(value === true)
          }}
          label={
            conversation.kind === 'channel' ? t('composer.alsoSend') : t('composer.alsoSendDirect')
          }
          className="px-3 pb-1.5 text-xs text-fg-muted"
        />
      ) : null}
      <div className="flex items-center gap-0.5 px-1.5 pb-1.5">
        {editing ? null : (
          <>
            <IconButton
              label={t('composer.attach')}
              icon={<Paperclip aria-hidden />}
              onClick={() => fileInput.current?.click()}
            />
            <input
              ref={fileInput}
              type="file"
              multiple
              hidden
              onChange={(event) => {
                addFiles(Array.from(event.target.files ?? []))
                event.target.value = ''
              }}
            />
            <VoiceButton onRecorded={(file) => addFiles([file])} />
          </>
        )}
        {/* On a phone a recording takes the place of some of these. */}
        <IconButton
          label={formatting ? t('format.hide') : t('format.show')}
          icon={<CaseSensitive aria-hidden className="size-4.5" />}
          aria-pressed={formatting}
          onClick={toggleFormatting}
          className="max-md:peer-data-recording:hidden"
        />
        <IconButton
          label={t('composer.mentionSomeone')}
          icon={<AtSign aria-hidden />}
          onClick={openMention}
          className="max-md:peer-data-recording:hidden"
        />
        <EmojiPicker
          open={emojiOpen}
          onOpenChange={setEmojiOpen}
          side="top"
          align="start"
          onPick={(value) => {
            if (pendingSendRef.current === 'send') return
            editor.focus()
            editor.insertInlineContent(value)
          }}
        >
          <IconButton label={t('composer.emojiButton')} icon={<Smile aria-hidden />} />
        </EmojiPicker>
        {editing ? null : (
          <IconButton
            label={t('poll.new')}
            icon={<ChartBar aria-hidden />}
            onClick={() => setAsking(true)}
            className="max-md:peer-data-recording:hidden"
          />
        )}
        {editing ? null : (
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <IconButton label={t('composer.more')} icon={<Plus aria-hidden />} />
            </DropdownMenuTrigger>
            <DropdownMenuContent side="top" align="start">
              <DropdownMenuItem icon={<Video aria-hidden />} onSelect={() => setClipping(true)}>
                {t('clip.title')}
              </DropdownMenuItem>
              {isGuest(workspace) ? null : (
                <DropdownMenuItem
                  icon={<ImagePlay aria-hidden />}
                  onSelect={() => setChoosingGif(true)}
                >
                  {t('gif.title')}
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
        {choosingGif ? (
          <GifDialog onPick={(file) => addFiles([file])} onClose={() => setChoosingGif(false)} />
        ) : null}
        {clipping ? (
          <ClipDialog
            maxBytes={maxBytes}
            onClip={(file) => addFiles([file])}
            onClose={() => setClipping(false)}
          />
        ) : null}
        {writes && !empty ? (
          <WritingButton
            conversationId={conversation.id}
            me={people.me}
            disabled={locked}
            read={() => blocksToMarkdown(document())}
            replace={(markdown) => {
              if (pendingSendRef.current === 'send') return
              editor.replaceBlocks(editor.document, markdownToBlocks(markdown) as never)
              focus()
            }}
          />
        ) : null}
        {asking ? (
          <PollDialog
            conversation={conversation}
            rootId={rootId}
            onClose={() => setAsking(false)}
          />
        ) : null}
        <span className="ml-auto hidden items-center gap-1 pr-2 text-xs whitespace-nowrap text-fg-subtle @xl:inline-flex [@media(hover:none)]:invisible">
          {editing ? (
            <>
              <Kbd>esc</Kbd> {t('composer.cancelHint')} <Kbd>↵</Kbd> {t('composer.saveHint')}
            </>
          ) : (
            <>
              <Kbd>↵</Kbd> {t('composer.sendHint')} <Kbd>⇧↵</Kbd> {t('composer.newLineHint')}
            </>
          )}
        </span>
        {editing ? (
          <span className="ml-auto flex gap-1.5 @xl:ml-0">
            <Button size="sm" onClick={editing.onCancel}>
              {t('composer.cancel')}
            </Button>
            <Button size="sm" variant="primary" onClick={send} disabled={!canSend}>
              {t('composer.save')}
            </Button>
          </span>
        ) : (
          <span className="ml-auto inline-flex items-center gap-px @xl:ml-0">
            <IconButton
              variant="primary"
              label={rootId ? t('composer.sendReply') : t('composer.send')}
              icon={<ArrowUp aria-hidden className="stroke-2" />}
              onClick={send}
              disabled={!canSend}
              className="rounded-r-none"
            />
            <ScheduleMenu zone={scheduler.zone} disabled={!canSend} onPick={sendLater} />
          </span>
        )}
      </div>
    </div>
  )
}

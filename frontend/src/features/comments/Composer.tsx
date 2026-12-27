import { ArrowUp, FileText, TriangleAlert } from 'lucide-react'
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { ItemIcon } from '@/features/memories/marks'
import { suggest } from '@/features/search/api'
import { InvitedMark, InvitedState } from '@/features/people/invited'
import type { InvitedPerson } from '@/features/people/invited'
import { cn } from '@/lib/cn'
import type { CommentNode } from './api'
import { hasContent, mentionedUsers, readComposer, referenceChip, writeComposer } from './body'
import type { ReferenceKind } from './body'
import { useComments } from './CommentsContext'
import { referenceLabel } from './references'

interface PickerItem {
  key: string
  kind: ReferenceKind
  id: string
  label: string
  detail?: string
  /** People only: false when they cannot open the page. */
  canRead?: boolean
  /** Someone who has not joined yet. */
  invited?: InvitedPerson
  memoryKind?: string
  sourceType?: string
}

interface Trigger {
  node: Text
  start: number
  end: number
  query: string
}

const PEOPLE_SHOWN = 5
const TYPING_MS = 120
const TRIGGER = /(?:^|\s)@([^\s@]{0,40})$/

interface ComposerProps {
  /** Names the text box. */
  label: string
  placeholder: string
  submitLabel: string
  initial?: CommentNode[]
  /** Keeps what is written under this name until it is sent, also while the box is not shown. */
  draftKey?: string
  autoFocus?: boolean
  /** Changes whenever the box should take the focus again. */
  focusRequest?: number
  onSubmit: (body: CommentNode[]) => Promise<void>
  /** Shows a cancel button; Escape cancels too. */
  onCancel?: () => void
  /** A reply box: stays one line until it is used. */
  compact?: boolean
  className?: string
}

/**
 * Where a comment is written: text with line breaks and links, and "@" to
 * mention a person, link a page or cite a memory. Enter sends, Shift+Enter
 * starts a new line.
 */
export function Composer({
  label,
  placeholder,
  submitLabel,
  initial,
  draftKey,
  autoFocus = false,
  focusRequest,
  onSubmit,
  onCancel,
  compact = false,
  className,
}: ComposerProps) {
  const { t } = useTranslation('comments')
  const comments = useComments()
  const inputRef = useRef<HTMLDivElement>(null)
  const listId = useId()
  const drafts = comments?.drafts
  const [waiting] = useState(() => (draftKey ? drafts?.get(draftKey) : undefined))
  const [empty, setEmpty] = useState(!waiting && !initial?.length)
  const [focused, setFocused] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [flagged, setFlagged] = useState<string[]>([])
  const [trigger, setTrigger] = useState<Trigger | null>(null)
  const [selected, setSelected] = useState(0)

  const mentionable = comments?.mentionable
  const references = comments?.references
  const workspaceId = comments?.workspace.id

  // The body to edit, written once into the box.
  useEffect(() => {
    const root = inputRef.current
    if (!root || waiting || !initial?.length) return
    writeComposer(root, initial, (kind, id) =>
      references ? referenceLabel(references, kind, id, t) : id,
    )
    setEmpty(!hasContent(initial))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useLayoutEffect(() => {
    if (waiting) inputRef.current?.replaceChildren(...waiting.cloneNode(true).childNodes)
  }, [waiting])

  useLayoutEffect(() => {
    if (!autoFocus && focusRequest === undefined) return
    const root = inputRef.current
    if (!root) return
    root.focus()
    // The caret goes after what is already written.
    const range = document.createRange()
    range.selectNodeContents(root)
    range.collapse(false)
    const selection = window.getSelection()
    selection?.removeAllRanges()
    selection?.addRange(range)
  }, [autoFocus, focusRequest])

  const readState = useCallback(() => {
    const root = inputRef.current
    if (!root) return
    const body = readComposer(root)
    if (draftKey) {
      if (hasContent(body)) drafts?.set(draftKey, root.cloneNode(true) as HTMLElement)
      else drafts?.delete(draftKey)
    }
    setEmpty(!hasContent(body))
    const ids = new Set(mentionedUsers(body))
    setFlagged(
      (mentionable ?? [])
        .filter((person) => ids.has(person.id) && !person.canRead)
        .map((person) => person.name),
    )
  }, [mentionable, drafts, draftKey])

  // What follows an "@" right before the caret, if anything.
  const findTrigger = useCallback(() => {
    const selection = window.getSelection()
    const node = selection?.anchorNode
    if (!selection?.isCollapsed || !node || node.nodeType !== Node.TEXT_NODE) {
      setTrigger(null)
      return
    }
    if (!inputRef.current?.contains(node)) return
    const text = (node as Text).data.slice(0, selection.anchorOffset)
    const match = TRIGGER.exec(text)
    if (!match) {
      setTrigger(null)
      return
    }
    const query = match[1] ?? ''
    setTrigger({
      node: node as Text,
      start: selection.anchorOffset - query.length - 1,
      end: selection.anchorOffset,
      query,
    })
  }, [])

  // People at once; pages and memories once the typing pauses.
  const query = trigger?.query ?? null
  const needle = query?.trim().toLocaleLowerCase() ?? ''
  const people = useMemo<PickerItem[]>(() => {
    if (query === null) return []
    return (mentionable ?? [])
      .filter(
        (person) =>
          !needle ||
          person.name.toLocaleLowerCase().includes(needle) ||
          (person.email || person.id).toLocaleLowerCase().includes(needle),
      )
      .slice(0, PEOPLE_SHOWN)
      .map((person) => ({
        key: `user-${person.id}`,
        kind: 'userMention',
        id: person.id,
        label: person.name,
        detail: person.invited ? undefined : person.email || person.id,
        canRead: person.canRead,
        invited: person.invited,
      }))
  }, [query, needle, mentionable])
  const [found, setFound] = useState<{ needle: string; items: PickerItem[] }>({
    needle: '',
    items: [],
  })
  const pageId = comments?.page.id
  useEffect(() => {
    if (!needle || !workspaceId) return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      suggest({ q: needle, workspaceId, limit: 6 }, controller.signal)
        .then((results) =>
          setFound({
            needle,
            items: results
              .filter((item) => item.page_id !== pageId)
              .map((item) =>
                item.page_id
                  ? {
                      key: `page-${item.page_id}`,
                      kind: 'pageMention' as const,
                      id: item.page_id,
                      label: item.title,
                    }
                  : {
                      key: `memory-${item.item_id}`,
                      kind: 'memoryCitation' as const,
                      id: item.item_id,
                      label: item.title,
                      memoryKind: item.kind,
                      sourceType: item.source_type ?? undefined,
                    },
              ),
          }),
        )
        .catch(() => setFound({ needle, items: [] }))
    }, TYPING_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [needle, workspaceId, pageId])
  const searching = Boolean(needle) && found.needle !== needle
  const items = found.needle === needle && needle ? [...people, ...found.items] : people
  const [lastQuery, setLastQuery] = useState(query)
  if (lastQuery !== query) {
    setLastQuery(query)
    setSelected(0)
  }

  function insert(item: PickerItem) {
    const root = inputRef.current
    if (!root || !trigger) return
    const range = document.createRange()
    range.setStart(trigger.node, trigger.start)
    range.setEnd(trigger.node, Math.min(trigger.end, trigger.node.length))
    range.deleteContents()
    const chip = referenceChip(item.kind, item.id, item.label)
    if (item.canRead === false) chip.classList.add('is-flagged')
    const space = document.createTextNode(String.fromCharCode(160))
    range.insertNode(space)
    range.insertNode(chip)
    const selection = window.getSelection()
    const after = document.createRange()
    after.setStartAfter(space)
    after.collapse(true)
    selection?.removeAllRanges()
    selection?.addRange(after)
    setTrigger(null)
    readState()
  }

  async function send() {
    const root = inputRef.current
    if (!root || sending) return
    const body = readComposer(root)
    if (!hasContent(body)) return
    setSending(true)
    setError(null)
    try {
      await onSubmit(body)
      if (draftKey) drafts?.delete(draftKey)
      if (inputRef.current) inputRef.current.replaceChildren()
      setEmpty(true)
      setFlagged([])
    } catch (failure) {
      setError(failure)
    } finally {
      setSending(false)
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const picking = trigger !== null && items.length > 0
    if (picking && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setSelected((current) => (current + step + items.length) % items.length)
      return
    }
    if (picking && (event.key === 'Enter' || event.key === 'Tab')) {
      event.preventDefault()
      insert(items[Math.min(selected, items.length - 1)]!)
      return
    }
    if (event.key === 'Escape') {
      if (trigger) {
        event.preventDefault()
        event.stopPropagation()
        setTrigger(null)
      } else if (onCancel) {
        event.preventDefault()
        event.stopPropagation()
        onCancel()
      }
      return
    }
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      void send()
      return
    }
    if (event.key === 'Enter' && event.shiftKey) {
      event.preventDefault()
      document.execCommand('insertLineBreak')
    }
  }

  const expanded = !compact || focused || !empty
  const pickerOpen = trigger !== null && (items.length > 0 || searching || trigger.query !== '')

  return (
    <div className={cn('relative', className)}>
      <div
        className={cn(
          'flex items-end gap-1.5 rounded-md border border-border-control bg-surface py-1 pr-1 pl-2.5',
          'transition-[border-color,box-shadow] duration-(--duration-fast) ease-out',
          'focus-within:border-focus focus-within:shadow-[0_0_0_3px_var(--color-focus-soft)]',
        )}
      >
        <div
          ref={inputRef}
          role="textbox"
          aria-multiline="true"
          aria-label={label}
          aria-autocomplete="list"
          aria-controls={pickerOpen ? listId : undefined}
          aria-activedescendant={
            pickerOpen && items[selected] ? `${listId}-${selected}` : undefined
          }
          contentEditable={!sending}
          suppressContentEditableWarning
          data-placeholder={placeholder}
          spellCheck
          onInput={() => {
            readState()
            findTrigger()
          }}
          onKeyDown={onKeyDown}
          onKeyUp={(event) => {
            if (event.key.startsWith('Arrow') && !trigger) findTrigger()
          }}
          onFocus={() => {
            setFocused(true)
            comments?.startWriting()
          }}
          onBlur={() => {
            setFocused(false)
            // Leaves time for a click in the list.
            setTimeout(() => setTrigger(null), 150)
          }}
          onPaste={(event) => {
            event.preventDefault()
            document.execCommand('insertText', false, event.clipboardData.getData('text/plain'))
          }}
          className={cn(
            'syna-comment-input min-w-0 flex-1 py-1 text-md leading-normal break-words whitespace-pre-wrap text-fg outline-none',
            // Under 16px, Safari on a phone zooms the page in.
            'phone:pointer-coarse:text-lg',
            expanded ? 'max-h-60 min-h-12 overflow-y-auto' : 'max-h-7 overflow-hidden',
          )}
        />
        <IconButton
          label={submitLabel}
          icon={<ArrowUp aria-hidden />}
          variant="primary"
          size="sm"
          disabled={empty || sending}
          onMouseDown={(event) => event.preventDefault()}
          onClick={() => void send()}
          className="rounded-full"
        />
      </div>
      {flagged.length ? (
        <p className="mt-1.5 flex items-start gap-1.5 text-xs text-warning-text">
          <TriangleAlert aria-hidden className={cn(iconSm, 'mt-px shrink-0')} />
          {t('mention.flagged', { count: flagged.length, names: flagged.join(', ') })}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className="mt-1.5 text-xs text-danger-text">
          {errorMessage(error)}
        </p>
      ) : null}
      {onCancel && expanded ? (
        <div className="mt-1.5 flex justify-end">
          <Button size="xs" variant="ghost" onClick={onCancel}>
            {t('cancel')}
          </Button>
        </div>
      ) : null}
      {pickerOpen ? (
        <div
          id={listId}
          role="listbox"
          aria-label={t('mention.label')}
          className="absolute inset-x-0 top-full z-50 mt-1 max-h-64 min-w-60 overflow-y-auto rounded-md border border-border-strong bg-raised p-1 text-sm shadow-pop"
        >
          {items.map((item, index) => (
            <div
              key={item.key}
              id={`${listId}-${index}`}
              role="option"
              aria-selected={index === selected}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => insert(item)}
              onMouseEnter={() => setSelected(index)}
              className={cn(
                'flex min-h-8 cursor-pointer items-center gap-2 rounded-sm px-2 py-1',
                index === selected ? 'bg-muted' : undefined,
              )}
            >
              {item.invited ? (
                <InvitedMark />
              ) : item.kind === 'userMention' ? (
                <Avatar name={item.label} userId={item.id} size="xs" decorative />
              ) : item.kind === 'pageMention' ? (
                <FileText aria-hidden className={cn(iconSm, 'text-fg-subtle')} />
              ) : (
                <ItemIcon
                  item={{ kind: item.memoryKind, source_type: item.sourceType }}
                  className={iconSm}
                />
              )}
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium">{item.label}</span>
                {item.detail ? (
                  <span className="block truncate text-xs text-fg-subtle">{item.detail}</span>
                ) : null}
              </span>
              {item.invited ? <InvitedState person={item.invited} /> : null}
              {item.canRead === false ? (
                <span className="shrink-0 text-xs text-warning-text">
                  {t('mention.cannotRead')}
                </span>
              ) : null}
            </div>
          ))}
          {items.length === 0 ? (
            <p className="px-2 py-1.5 text-fg-subtle">
              {searching ? t('mention.searching') : t('mention.empty')}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

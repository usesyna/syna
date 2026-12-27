import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { PencilLine } from 'lucide-react'
import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Input, Textarea } from '@/components/ui/Input'
import { FormField } from '@/components/ui/FormField'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { getSession, whenApplied } from '@/features/pages/editor/realtimeSession'
import { useToast } from '@/lib/toast'
import { topLevelBlockAt } from './anchor'
import { putThread, toWrite } from './api'
import type { CommentThread } from './api'
import { commentKeys } from './api'
import { useComments } from './CommentsContext'
import type { AnyEditor } from './CommentsContext'
import { InlineChange } from './InlineChange'

type Action = Schemas['SuggestionAction']

/** Writes a suggested edit of one block: new text for it, text after it, or its removal. */
export function SuggestionDialog({ blockId, onClose }: { blockId: string; onClose: () => void }) {
  const { t } = useTranslation('comments')
  const comments = useComments()!
  const queryClient = useQueryClient()
  const pageId = comments.page.id
  const source = useQuery({
    queryKey: ['comments', 'suggestion-source', pageId, blockId],
    queryFn: async () => {
      // The server gives the text it holds: first, what was just typed here reaches it.
      if (comments.canAnchor) await whenApplied(getSession(pageId).provider)
      return unwrap(
        api.GET('/api/v1/pages/{page_id}/suggestion-source', {
          params: { path: { page_id: pageId }, query: { block_id: blockId } },
        }),
      )
    },
    // The text as it is now, never one read before.
    gcTime: 0,
    staleTime: Infinity,
  })
  const before = source.data?.markdown ?? null
  const [chosen, setChosen] = useState<Action | null>(null)
  const action = chosen ?? (source.data && before === null ? 'insert_after' : 'replace')
  const [rewritten, setRewritten] = useState<string | null>(null)
  const [added, setAdded] = useState('')
  const [note, setNote] = useState('')
  const text = action === 'replace' ? (rewritten ?? before ?? '') : added
  const ready =
    source.isSuccess &&
    (action === 'delete' || (Boolean(text.trim()) && (action !== 'replace' || text !== before)))
  const send = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/pages/{page_id}/suggestions', {
          params: { path: { page_id: pageId } },
          body: {
            block_id: blockId,
            action,
            markdown: action === 'delete' ? null : text,
            before: before,
            note: note.trim() ? toWrite([{ type: 'text', text: note.trim(), marks: [] }]) : null,
          },
        }),
      ),
    onSuccess: (created) => {
      putThread(queryClient, pageId, created.thread, created.references)
      void queryClient.invalidateQueries({ queryKey: commentKeys.all })
      onClose()
      comments.activate(created.thread.id, { reveal: true })
    },
  })
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-140 flex-col">
        <DialogHeader title={t('suggestion.title')} />
        <form
          className="contents"
          onSubmit={(event) => {
            event.preventDefault()
            if (ready) send.mutate()
          }}
        >
          <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
            {source.isPending ? (
              <Skeleton className="h-32" />
            ) : source.isError ? (
              <FormAlert>{errorMessage(source.error)}</FormAlert>
            ) : (
              <>
                <SegmentedControl
                  label={t('suggestion.kind')}
                  value={action}
                  onValueChange={setChosen}
                  options={[
                    ...(before === null
                      ? []
                      : [{ value: 'replace' as const, label: t('suggestion.replace') }]),
                    { value: 'insert_after', label: t('suggestion.insert') },
                    { value: 'delete', label: t('suggestion.delete') },
                  ]}
                />
                {before === null ? (
                  <p className="text-sm text-fg-muted">{t('suggestion.notText')}</p>
                ) : null}
                {action === 'delete' ? (
                  <p className="text-sm text-fg-muted">{t('suggestion.deleteHelp')}</p>
                ) : (
                  <FormField
                    label={t(action === 'replace' ? 'suggestion.text' : 'suggestion.newText')}
                  >
                    <Textarea
                      key={action}
                      autoFocus
                      rows={6}
                      maxLength={20_000}
                      value={text}
                      onChange={(event) =>
                        action === 'replace'
                          ? setRewritten(event.target.value)
                          : setAdded(event.target.value)
                      }
                    />
                  </FormField>
                )}
                <FormField label={t('suggestion.note')}>
                  <Input
                    value={note}
                    maxLength={1000}
                    placeholder={t('suggestion.notePlaceholder')}
                    onChange={(event) => setNote(event.target.value)}
                  />
                </FormField>
                {send.isError ? <FormAlert>{errorMessage(send.error)}</FormAlert> : null}
              </>
            )}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{t('cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" disabled={!ready} loading={send.isPending}>
              {t('suggestion.send')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** The change a thread proposes, with its decision. */
export function SuggestionCard({ thread }: { thread: CommentThread }) {
  const { t } = useTranslation('comments')
  const comments = useComments()!
  const queryClient = useQueryClient()
  const notify = useToast()
  const suggestion = thread.suggestion!
  const decide = useMutation({
    mutationFn: (accept: boolean) => {
      const params = { path: { thread_id: thread.id } }
      return unwrap(
        accept
          ? api.POST('/api/v1/comment-threads/{thread_id}/suggestion/accept', { params })
          : api.POST('/api/v1/comment-threads/{thread_id}/suggestion/reject', { params }),
      )
    },
    onSuccess: (detail) => {
      putThread(queryClient, comments.page.id, detail.thread, detail.references)
      notify({
        title: t(
          detail.thread.suggestion?.status === 'accepted'
            ? 'suggestion.acceptedToast'
            : 'suggestion.rejectedToast',
        ),
      })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: commentKeys.all }),
  })
  const open = suggestion.status === 'open'
  return (
    <div className="grid gap-2 rounded-sm border border-border bg-subtle p-2.5">
      <p className="flex items-center gap-1.5 text-xs font-semibold text-fg-muted">
        <PencilLine aria-hidden className="size-3.5" />
        {t(
          open
            ? `suggestion.${suggestion.action === 'insert_after' ? 'adds' : suggestion.action === 'delete' ? 'removes' : 'rewrites'}`
            : `suggestion.${suggestion.status as 'accepted' | 'rejected'}`,
        )}
      </p>
      <div className="max-h-60 overflow-y-auto text-sm whitespace-pre-wrap wrap-anywhere">
        <InlineChange
          before={suggestion.action === 'insert_after' ? '' : suggestion.before}
          after={suggestion.after ?? ''}
        />
      </div>
      {open && (suggestion.can_accept || thread.can_resolve) ? (
        <div className="flex flex-wrap gap-1.5">
          {suggestion.can_accept ? (
            <Button
              size="sm"
              variant="primary"
              loading={decide.isPending && decide.variables}
              disabled={decide.isPending}
              onClick={() => decide.mutate(true)}
            >
              {t('suggestion.accept')}
            </Button>
          ) : null}
          <Button
            size="sm"
            loading={decide.isPending && !decide.variables}
            disabled={decide.isPending}
            onClick={() => decide.mutate(false)}
          >
            {t(suggestion.can_accept ? 'suggestion.reject' : 'suggestion.withdraw')}
          </Button>
        </div>
      ) : null}
    </div>
  )
}

/** For who only reads the page: selecting text offers to suggest an edit of its block. */
export function ReaderSuggestButton({ editor }: { editor: AnyEditor }) {
  const { t } = useTranslation('comments')
  const comments = useComments()
  const [place, setPlace] = useState<{ blockId: string; top: number; left: number } | null>(null)
  const enabled = Boolean(comments) && !comments?.canAnchor
  useEffect(() => {
    if (!enabled) return
    const follow = () => {
      const root = editor.domElement
      const selection = window.getSelection()
      if (!root || !selection || selection.isCollapsed || !selection.rangeCount) {
        setPlace(null)
        return
      }
      const range = selection.getRangeAt(0)
      const blockId = root.contains(range.startContainer)
        ? topLevelBlockAt(root, range.startContainer)
        : undefined
      const box = range.getBoundingClientRect()
      setPlace(
        blockId
          ? {
              blockId,
              top: Math.min(box.bottom + 8, window.innerHeight - 48),
              left: Math.max(8, Math.min(box.left, window.innerWidth - 220)),
            }
          : null,
      )
    }
    const hide = () => setPlace(null)
    document.addEventListener('selectionchange', follow)
    window.addEventListener('scroll', hide, true)
    return () => {
      document.removeEventListener('selectionchange', follow)
      window.removeEventListener('scroll', hide, true)
    }
  }, [enabled, editor])
  if (!enabled || !place) return null
  return createPortal(
    <Button
      size="sm"
      className="fixed z-(--z-menu) shadow-pop"
      style={{ top: place.top, left: place.left }}
      // The selection stays while the button is pressed.
      onPointerDown={(event) => event.preventDefault()}
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => {
        comments!.suggest(place.blockId)
        window.getSelection()?.removeAllRanges()
      }}
    >
      <PencilLine aria-hidden className="size-3.5" />
      {t('suggestion.action')}
    </Button>,
    document.body,
  )
}

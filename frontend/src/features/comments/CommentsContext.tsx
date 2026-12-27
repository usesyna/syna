import type { BlockNoteEditor } from '@blocknote/core'
import { useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { flushSync } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useMembers } from '@/features/people/api'
import { useInvitedPeople } from '@/features/people/invited'
import type { InvitedPerson } from '@/features/people/invited'
import { useCallableAgents } from '@/features/workspaceAgents/api'
import { useToast } from '@/lib/toast'
import { COMMENT_RAIL } from '@/lib/layout'
import { useMediaQuery } from '@/lib/useMediaQuery'
import {
  addAnchor,
  anchorElement,
  anchorsInOrder,
  commentBlockPositions,
  focusAnchor,
  removeAnchor,
  selectedCommentBlock,
  selectedPassage,
} from './anchor'
import {
  commentKeys,
  useCreateThread,
  useDeleteComment,
  useEditComment,
  useReact,
  usePageThreads,
  useReply,
  useResolveThread,
  withoutComments,
} from './api'
import type { Comment, CommentNode, CommentReferences, CommentThread, CommentUser } from './api'
import { highlightRules } from './layout'
import { SuggestionDialog } from './Suggestion'
import './comments.css'

// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type AnyEditor = BlockNoteEditor<any, any, any>

/** The page column while threads sit beside the text: room on the right for them. */
export const RAIL_ARTICLE_CLASS =
  'min-[84rem]:max-w-[calc(var(--measure)+var(--space-16)*2+var(--space-6)+18rem)] min-[84rem]:pr-[calc(var(--space-16)+var(--space-6)+18rem)]'
/** The same for a full-width page: it already spans the window, only the room on the right is kept. */
export const RAIL_WIDE_ARTICLE_CLASS = 'min-[84rem]:pr-[calc(var(--space-16)+var(--space-6)+18rem)]'
// Long enough to change one's mind, short enough not to linger.
const UNDO_MS = 6_000
// A thread nobody here knows yet appeared in the text: ask the server, at most this often.
const UNKNOWN_REFETCH_MS = 3_000

export interface PageInfo {
  id: string
  level_rank: number
  role: string
}

export interface Mentionable {
  id: string
  name: string
  email: string
  /** False when the person cannot open the page, as far as the workspace tells. */
  canRead: boolean
  /** Someone who has not joined yet. */
  invited?: InvitedPerson
}

type Draft = { id: string } & ({ quote: string } | { blockId: string })

interface CommentsValue {
  page: PageInfo
  workspace: Workspace
  me: CommentUser
  /** Whether this person may write in the text, and so anchor a thread to a passage. */
  canAnchor: boolean
  loading: boolean
  error: unknown
  retry: () => void
  /** Every thread of the page, without the comments waiting out their undo. */
  threads: CommentThread[]
  references: CommentReferences
  openCount: number
  /** The threads anchored in the text, in reading order. */
  order: Map<string, number>
  blockAnchors: Map<string, string>
  isOrphaned: (thread: CommentThread) => boolean
  editor: AnyEditor | null
  registerEditor: (editor: AnyEditor | null) => void
  /** Called by the editor whenever the text changes. */
  textChanged: () => void
  textVersion: number
  railMode: boolean
  activeId: string | null
  activate: (id: string | null, options?: { reveal?: boolean; reply?: boolean }) => void
  /** Asks the reply box of a thread to take the focus; the number changes on every request. */
  replyRequest: { id: string; at: number } | null
  draft: Draft | null
  startDraft: () => boolean
  cancelDraft: () => void
  submitDraft: (body: CommentNode[]) => Promise<void>
  /** What is half written in the reply and edit boxes: a thread moves between margin and panel. */
  drafts: Map<string, HTMLElement>
  createPageThread: (body: CommentNode[]) => Promise<void>
  reply: (threadId: string, body: CommentNode[]) => Promise<void>
  edit: (commentId: string, body: CommentNode[]) => Promise<void>
  remove: (comment: Comment) => void
  react: (comment: Comment, emoji: string) => void
  resolve: (thread: CommentThread, resolved: boolean) => void
  panelOpen: boolean
  setPanelOpen: (open: boolean) => void
  /** Opens the dialog that suggests an edit of a block. */
  suggest: (blockId: string) => void
  /** Leaves the thread for the text: the cursor goes back to its passage. */
  backToText: (threadId: string) => void
  mentionable: Mentionable[]
  /** Somebody is about to write: the agents they may mention are read only then. */
  startWriting: () => void
}

const CommentsContext = createContext<CommentsValue | null>(null)

function without(set: ReadonlySet<string>, id: string): ReadonlySet<string> {
  const next = new Set(set)
  next.delete(id)
  return next
}

export function useComments(): CommentsValue | null {
  return useContext(CommentsContext)
}

interface CommentsProviderProps {
  workspace: Workspace
  page: PageInfo
  canAnchor: boolean
  /** The document has loaded: a passage missing from it now is really gone. */
  textReady: boolean
  /** A thread to open first, from a link. */
  initialThreadId?: string | null
  children: ReactNode
}

/** The comments of a page: its threads, the active one, the editor they hang on. */
export function CommentsProvider({
  workspace,
  page,
  canAnchor,
  textReady,
  initialThreadId = null,
  children,
}: CommentsProviderProps) {
  const { t } = useTranslation('comments')
  const notify = useToast()
  const queryClient = useQueryClient()
  const me = useMe().data!.user
  const query = usePageThreads(page.id)
  const members = useMembers(workspace.id, workspace.kind !== 'personal')
  const wideScreen = useMediaQuery(COMMENT_RAIL)

  const createThread = useCreateThread(page.id)
  const replyMutation = useReply(page.id)
  const editMutation = useEditComment(page.id)
  const deleteMutation = useDeleteComment(page.id)
  const reactMutation = useReact(page.id)
  const resolveMutation = useResolveThread(page.id)

  const [editor, setEditor] = useState<AnyEditor | null>(null)
  const [textAnchors, setTextAnchors] = useState<Map<string, number>>(() => new Map())
  const [blockPositions, setBlockPositions] = useState<Map<string, number>>(() => new Map())
  const [textVersion, setTextVersion] = useState(0)
  const [activeId, setActiveId] = useState<string | null>(initialThreadId)
  const [replyRequest, setReplyRequest] = useState<CommentsValue['replyRequest']>(null)
  const [draft, setDraft] = useState<Draft | null>(null)
  const [panelOpen, setPanelOpen] = useState(false)
  const [drafts] = useState(() => new Map<string, HTMLElement>())
  const [suggesting, setSuggesting] = useState<string | null>(null)
  // With the panel open the threads are in it: the text takes its usual measure again.
  const railMode = wideScreen && !panelOpen
  const [hidden, setHidden] = useState<ReadonlySet<string>>(() => new Set())
  const deleting = useRef(new Map<string, ReturnType<typeof setTimeout>>())
  const lastUnknownFetch = useRef(0)

  const data = query.data
  const threads = useMemo(
    () =>
      (data?.threads ?? []).flatMap((thread) => {
        const shown = withoutComments(thread, hidden)
        return shown ? [shown] : []
      }),
    [data, hidden],
  )
  const known = useMemo(() => new Set(data?.threads.map((thread) => thread.id)), [data])

  const textChanged = useCallback(() => {
    if (!editor) return
    setTextAnchors(anchorsInOrder(editor))
    setBlockPositions(commentBlockPositions(editor))
    setTextVersion((version) => version + 1)
  }, [editor])

  const blockAnchors = useMemo(() => {
    const ids = new Map<string, string>()
    for (const thread of threads) if (thread.block_id) ids.set(thread.id, thread.block_id)
    if (draft && 'blockId' in draft) ids.set(draft.id, draft.blockId)
    return ids
  }, [threads, draft])

  const order = useMemo(() => {
    const positions = new Map(textAnchors)
    for (const [threadId, blockId] of blockAnchors) {
      const position = blockPositions.get(blockId)
      if (position !== undefined) positions.set(threadId, position)
    }
    return positions
  }, [textAnchors, blockPositions, blockAnchors])

  // Someone else opened a thread on a passage: fetch it now rather than at the next refresh.
  // Their passage can arrive before the thread exists: a change of the text within the
  // interval asks again once the interval has passed, instead of being dropped.
  const { refetch } = query
  useEffect(() => {
    if (!data) return
    const unknown = [...order.keys()].some((id) => !known.has(id) && id !== draft?.id)
    if (!unknown) return
    const fetchNow = () => {
      lastUnknownFetch.current = Date.now()
      void refetch()
    }
    const wait = lastUnknownFetch.current + UNKNOWN_REFETCH_MS - Date.now()
    if (wait <= 0) return fetchNow()
    const timer = setTimeout(fetchNow, wait)
    return () => clearTimeout(timer)
  }, [order, known, data, draft, refetch])

  const isOrphaned = useCallback(
    (thread: CommentThread) =>
      thread.anchored &&
      (thread.detached || (textReady && editor !== null && !order.has(thread.id))),
    [textReady, editor, order],
  )

  const openIds = useMemo(() => {
    const ids = threads
      .filter((thread) => thread.status === 'open' && thread.anchored)
      .map((thread) => thread.id)
    return draft ? [...ids, draft.id] : ids
  }, [threads, draft])

  const activate = useCallback<CommentsValue['activate']>(
    (id, options = {}) => {
      setActiveId(id)
      if (!id) return
      if (options.reply) setReplyRequest({ id, at: Date.now() })
      if (!options.reveal) return
      if (railMode && order.has(id)) {
        const root = editor?.domElement
        if (root)
          anchorElement(root, id, blockAnchors.get(id))?.scrollIntoView({
            block: 'center',
            behavior: 'smooth',
          })
      } else {
        setPanelOpen(true)
      }
    },
    [railMode, order, editor, blockAnchors],
  )

  // A thread asked for by a link: shown once the threads and the text are there.
  const [initialShown, setInitialShown] = useState(initialThreadId === null)
  if (!initialShown && initialThreadId && data && (textReady || !railMode)) {
    setInitialShown(true)
    if (known.has(initialThreadId)) {
      const thread = data.threads.find((item) => item.id === initialThreadId)
      if (!(railMode && thread?.status === 'open' && order.has(initialThreadId))) setPanelOpen(true)
    }
  }
  const initialBlockId = initialThreadId ? blockAnchors.get(initialThreadId) : undefined
  useEffect(() => {
    if (!initialShown || !initialThreadId || !railMode) return
    const root = editor?.domElement
    if (root)
      anchorElement(root, initialThreadId, initialBlockId)?.scrollIntoView({ block: 'center' })
  }, [initialShown, initialThreadId, initialBlockId, railMode, editor])

  const startDraft = useCallback(() => {
    if (!editor || !canAnchor) return false
    const blockId = selectedCommentBlock(editor)
    const passage = blockId ? null : selectedPassage(editor)
    const id = crypto.randomUUID()
    const next = blockId ? { id, blockId } : passage && { id, quote: passage.quote.slice(0, 1000) }
    if (!next) return false
    if (draft && 'quote' in draft) removeAnchor(editor, draft.id)
    if (passage) {
      addAnchor(editor, passage, id)
      // Collapse the selection before the composer takes focus.
      editor._tiptapEditor.commands.setTextSelection(passage.to)
    }
    flushSync(() => {
      setDraft(next)
      setActiveId(id)
    })
    return true
  }, [editor, canAnchor, draft])

  const cancelDraft = useCallback(() => {
    if (draft && 'quote' in draft && editor) removeAnchor(editor, draft.id)
    setDraft(null)
    setActiveId(null)
    editor?.focus()
  }, [draft, editor])

  const tellHidden = useCallback(
    (people: CommentUser[]) => {
      if (!people.length) return
      notify({
        tone: 'error',
        title: t('mention.notNotified', {
          count: people.length,
          names: people.map((person) => person.name).join(', '),
        }),
        description: t('mention.notNotifiedBody'),
      })
    },
    [notify, t],
  )

  const submitDraft = useCallback(
    async (body: CommentNode[]) => {
      if (!draft) return
      const created = await createThread.mutateAsync({ ...draft, body })
      setDraft(null)
      setActiveId(created.thread.id)
      tellHidden(created.mentioned_without_access)
    },
    [draft, createThread, tellHidden],
  )

  const createPageThread = useCallback(
    async (body: CommentNode[]) => {
      const created = await createThread.mutateAsync({ id: crypto.randomUUID(), body })
      setActiveId(created.thread.id)
      tellHidden(created.mentioned_without_access)
    },
    [createThread, tellHidden],
  )

  const reply = useCallback(
    async (threadId: string, body: CommentNode[]) => {
      const posted = await replyMutation.mutateAsync({ threadId, body })
      tellHidden(posted.mentioned_without_access)
    },
    [replyMutation, tellHidden],
  )

  const edit = useCallback(
    async (commentId: string, body: CommentNode[]) => {
      const posted = await editMutation.mutateAsync({ commentId, body })
      tellHidden(posted.mentioned_without_access)
    },
    [editMutation, tellHidden],
  )

  // Deleting waits out the undo window; leaving the page sends what is waiting.
  const deleteNow = deleteMutation.mutate
  const finishDelete = useCallback(
    (comment: Comment) => {
      deleteNow(comment.id, {
        onSuccess: () => {
          const thread = queryClient
            .getQueryData<{ threads: CommentThread[] }>(commentKeys.page(page.id))
            ?.threads.find((item) => item.id === comment.thread_id)
          // The last comment took its thread along: its passage is plain text again.
          if (
            thread?.quote &&
            !withoutComments(thread, new Set([comment.id])) &&
            editor &&
            canAnchor
          ) {
            removeAnchor(editor, thread.id)
          }
        },
        onError: (error) =>
          notify({ tone: 'error', title: t('delete.failed'), description: errorMessage(error) }),
        onSettled: () => setHidden((current) => without(current, comment.id)),
      })
    },
    [deleteNow, queryClient, page.id, editor, canAnchor, notify, t],
  )
  const finishRef = useRef(finishDelete)
  useEffect(() => {
    finishRef.current = finishDelete
  }, [finishDelete])
  useEffect(() => {
    const waiting = deleting.current
    return () => {
      for (const [id, timer] of waiting) {
        clearTimeout(timer)
        void unwrap(
          api.DELETE('/api/v1/comments/{comment_id}', { params: { path: { comment_id: id } } }),
        ).catch(() => {})
      }
      waiting.clear()
    }
  }, [])

  const remove = useCallback(
    (comment: Comment) => {
      setHidden((current) => new Set(current).add(comment.id))
      const timer = setTimeout(() => {
        deleting.current.delete(comment.id)
        finishRef.current(comment)
      }, UNDO_MS)
      deleting.current.set(comment.id, timer)
      notify({
        title: t('delete.done'),
        action: {
          label: t('undo'),
          onClick: () => {
            clearTimeout(deleting.current.get(comment.id))
            deleting.current.delete(comment.id)
            setHidden((current) => without(current, comment.id))
          },
        },
      })
    },
    [notify, t],
  )

  const reactMutate = reactMutation.mutate
  const react = useCallback(
    (comment: Comment, emoji: string) => {
      const mine = comment.reactions.some((reaction) => reaction.emoji === emoji && reaction.mine)
      reactMutate({ commentId: comment.id, emoji, add: !mine })
    },
    [reactMutate],
  )

  const resolveMutate = resolveMutation.mutate
  const resolve = useCallback(
    (thread: CommentThread, resolved: boolean) => {
      resolveMutate(
        { threadId: thread.id, resolved },
        {
          onSuccess: () => {
            if (!resolved) return
            notify({
              title: t('thread.resolvedToast'),
              action: {
                label: t('undo'),
                onClick: () => resolveMutate({ threadId: thread.id, resolved: false }),
              },
            })
          },
          onError: (error) =>
            notify({
              tone: 'error',
              title: resolved ? t('thread.resolveFailed') : t('thread.reopenFailed'),
              description: errorMessage(error),
            }),
        },
      )
      if (resolved) setActiveId((current) => (current === thread.id ? null : current))
    },
    [resolveMutate, notify, t],
  )

  const backToText = useCallback(
    (threadId: string) => {
      if (!editor) return
      setPanelOpen(false)
      requestAnimationFrame(() => {
        const blockId = blockAnchors.get(threadId)
        if (!blockId) {
          focusAnchor(editor, threadId)
          return
        }
        if (!editor.getBlock(blockId)) return
        editor.setTextCursorPosition(blockId)
        editor.focus()
        const root = editor.domElement
        if (root) anchorElement(root, threadId, blockId)?.scrollIntoView({ block: 'center' })
      })
    },
    [editor, blockAnchors],
  )

  const [writing, setWriting] = useState(false)
  const startWriting = useCallback(() => setWriting(true), [])
  const { choices } = useInvitedPeople(writing ? workspace : undefined)
  const agents = useCallableAgents(writing ? workspace.id : undefined)
  const mentionable = useMemo<Mentionable[]>(
    () => [
      ...(members.data ?? [])
        .filter((member) => member.user_id !== me.id)
        .map((member) => ({
          id: member.user_id,
          name: member.name,
          email: member.email,
          canRead:
            member.status === 'active' &&
            member.account_active &&
            member.clearance_rank >= page.level_rank,
        })),
      // What an invitation opens is known when they join: they hear of it then, if they can.
      ...choices.map((person) => ({
        id: person.id,
        name: person.email!,
        email: '',
        canRead: true,
        invited: person,
      })),
      // Whether an agent reads the page is found when it starts: it answers that it cannot.
      ...agents.map((agent) => ({
        id: agent.user_id,
        name: agent.name,
        email: t('comment.agentOf'),
        canRead: true,
      })),
    ],
    [members.data, choices, agents, me.id, page.level_rank, t],
  )

  const openCount = threads.filter((thread) => thread.status === 'open').length

  const value = useMemo<CommentsValue>(
    () => ({
      page,
      workspace,
      me: { id: me.id, name: me.name, invited: null },
      canAnchor,
      loading: query.isPending,
      error: query.error,
      retry: () => void refetch(),
      threads,
      references: data?.references ?? { users: [], pages: [], items: [] },
      openCount,
      order,
      blockAnchors,
      isOrphaned,
      editor,
      registerEditor: setEditor,
      textChanged,
      textVersion,
      railMode,
      activeId,
      activate,
      replyRequest,
      draft,
      startDraft,
      cancelDraft,
      submitDraft,
      drafts,
      createPageThread,
      reply,
      edit,
      remove,
      react,
      resolve,
      panelOpen,
      setPanelOpen,
      suggest: setSuggesting,
      backToText,
      mentionable,
      startWriting,
    }),
    [
      page,
      workspace,
      me.id,
      me.name,
      canAnchor,
      query.isPending,
      query.error,
      refetch,
      threads,
      data,
      openCount,
      order,
      blockAnchors,
      isOrphaned,
      editor,
      textChanged,
      textVersion,
      railMode,
      activeId,
      activate,
      replyRequest,
      draft,
      startDraft,
      cancelDraft,
      submitDraft,
      drafts,
      createPageThread,
      reply,
      edit,
      remove,
      react,
      resolve,
      panelOpen,
      backToText,
      mentionable,
      startWriting,
    ],
  )

  return (
    <CommentsContext.Provider value={value}>
      <style>{highlightRules(openIds, activeId, blockAnchors)}</style>
      {children}
      {suggesting ? (
        <SuggestionDialog blockId={suggesting} onClose={() => setSuggesting(null)} />
      ) : null}
    </CommentsContext.Provider>
  )
}

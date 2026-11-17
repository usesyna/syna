import { useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useToast } from '@/lib/toast'
import {
  conversationKeys,
  deleteMessage,
  editMessage,
  markRead,
  markUnread,
  patchConversation,
  postMessage,
  setFollowing,
  setPinned,
  removeLinkPreview,
  setReaction,
  setSaved,
} from './api'
import type { Attachment, Conversation, Message, SavedMessage } from './api'
import { applyMessage, changeMessage } from './events'
import {
  addOutgoing,
  dropOutgoing,
  failOutgoing,
  inThread,
  inTimeline,
  retryOutgoing,
  settleOutgoing,
  withReaction,
} from './timeline'
import type { ThreadState, Timeline, TimelineMessage } from './timeline'
import { expectAnswer } from './assistant/answering'

const REFERENCE =
  /\[\[(?:(user|channel|page|whiteboard|memory):([0-9a-fA-F-]{36})|(everyone|here))\]\]/g

/** The references of a body, as the server will list them. */
export function mentionsOf(body: string): Message['mentions'] {
  const seen = new Map<string, Message['mentions'][number]>()
  for (const match of body.matchAll(REFERENCE)) {
    const [, kind, id, broadcast] = match
    const mention = (
      broadcast ? { type: broadcast } : { type: kind, id: id!.toLowerCase() }
    ) as Message['mentions'][number]
    seen.set(`${mention.type}:${mention.id ?? ''}`, mention)
  }
  return [...seen.values()]
}

/** Local pictures of images just sent, shown until the server's copy has loaded. */
export const localPreviews = new Map<string, string>()

let nextClientId = 1

interface SendInput {
  body: string
  attachments: Attachment[]
  broadcast: boolean
  previews: Record<string, string>
}

function changeTimeline(
  queryClient: QueryClient,
  conversationId: string,
  change: (timeline: Timeline) => Timeline,
) {
  queryClient.setQueryData<Timeline>(conversationKeys.timeline(conversationId), (current) =>
    current ? change(current) : current,
  )
}

function changeThread(
  queryClient: QueryClient,
  rootId: string,
  change: (timeline: Timeline) => Timeline,
) {
  queryClient.setQueryData<ThreadState>(conversationKeys.thread(rootId), (current) =>
    current ? inThread(current, change) : current,
  )
}

/** Everything a person does to messages, with the screen updated before the server answers. */
export function useMessageActions(conversation: Conversation, me: string) {
  const queryClient = useQueryClient()
  const notify = useToast()
  const { t } = useTranslation('conversations')
  const conversationId = conversation.id
  const workspaceId = conversation.workspace_id

  const fail = useCallback(
    (title: string) => (error: unknown) =>
      notify({ tone: 'error', title, description: errorMessage(error) }),
    [notify],
  )

  const readUpTo = useCallback(
    (messageId?: string) => {
      if (!conversation.membership) return
      patchConversation(queryClient, workspaceId, conversationId, (current) =>
        current.membership
          ? {
              ...current,
              membership: { ...current.membership, unread_count: 0, mention_count: 0 },
            }
          : current,
      )
      markRead(conversationId, messageId).catch(() => {
        // The next visit tries again; nothing to tell the person.
      })
    },
    [queryClient, workspaceId, conversationId, conversation.membership],
  )

  const post = useCallback(
    (stand: TimelineMessage) => {
      const outgoing = stand.outgoing!
      const rootId = stand.thread_root_id
      postMessage(conversationId, {
        body: stand.body ?? '',
        thread_root_id: rootId,
        broadcast: outgoing.broadcast,
        attachment_ids: outgoing.attachmentIds,
      })
        .then((message) => {
          if (inTimeline(message)) {
            changeTimeline(queryClient, conversationId, (timeline) =>
              settleOutgoing(timeline, outgoing.clientId, message),
            )
          }
          if (rootId) {
            changeThread(queryClient, rootId, (timeline) =>
              settleOutgoing(timeline, outgoing.clientId, message),
            )
          }
          applyMessage(queryClient, message)
          expectAnswer(message)
          if (!conversation.membership) {
            // Posting in a public channel joins it.
            void queryClient.invalidateQueries({ queryKey: conversationKeys.list(workspaceId) })
            void queryClient.invalidateQueries({ queryKey: conversationKeys.one(conversationId) })
          } else if (!rootId || outgoing.broadcast) {
            readUpTo(message.id)
          }
        })
        .catch((error: unknown) => {
          if (!rootId || outgoing.broadcast) {
            changeTimeline(queryClient, conversationId, (timeline) =>
              failOutgoing(timeline, outgoing.clientId, error),
            )
          }
          if (rootId) {
            changeThread(queryClient, rootId, (timeline) =>
              failOutgoing(timeline, outgoing.clientId, error),
            )
          }
        })
    },
    [queryClient, conversationId, workspaceId, conversation.membership, readUpTo],
  )

  const send = useCallback(
    ({ body, attachments, broadcast, previews }: SendInput, rootId: string | null = null) => {
      const clientId = `local-${nextClientId++}`
      for (const [id, url] of Object.entries(previews)) localPreviews.set(id, url)
      const now = new Date().toISOString()
      const stand: TimelineMessage = {
        id: clientId,
        conversation_id: conversationId,
        seq: Number.MAX_SAFE_INTEGER,
        author_id: me,
        author_kind: 'person',
        integration: null,
        call: null,
        link_previews: [],
        body,
        mentions: mentionsOf(body),
        thread_root_id: rootId,
        broadcast: Boolean(rootId) && broadcast,
        reply_count: 0,
        reply_user_ids: [],
        last_reply_at: null,
        reactions: [],
        attachments,
        created_at: now,
        edited_at: null,
        deleted_at: null,
        pinned_at: null,
        pinned_by_id: null,
        system: null,
        withheld: false,
        withheld_reason: null,
        outgoing: {
          clientId,
          state: 'sending',
          attachmentIds: attachments.map((item) => item.id),
          broadcast: Boolean(rootId) && broadcast,
        },
      }
      if (!rootId || stand.broadcast) {
        changeTimeline(queryClient, conversationId, (timeline) => addOutgoing(timeline, stand))
      }
      if (rootId) changeThread(queryClient, rootId, (timeline) => addOutgoing(timeline, stand))
      post(stand)
    },
    [queryClient, conversationId, me, post],
  )

  const findOutgoing = useCallback(
    (clientId: string, rootId: string | null) => {
      const source = rootId
        ? queryClient.getQueryData<ThreadState>(conversationKeys.thread(rootId))
        : queryClient.getQueryData<Timeline>(conversationKeys.timeline(conversationId))
      return source?.items.find((item) => item.outgoing?.clientId === clientId)
    },
    [queryClient, conversationId],
  )

  const retry = useCallback(
    (clientId: string, rootId: string | null) => {
      const stand = findOutgoing(clientId, rootId)
      if (!stand) return
      changeTimeline(queryClient, conversationId, (timeline) => retryOutgoing(timeline, clientId))
      if (rootId) changeThread(queryClient, rootId, (timeline) => retryOutgoing(timeline, clientId))
      post(stand)
    },
    [queryClient, conversationId, findOutgoing, post],
  )

  const discard = useCallback(
    (clientId: string, rootId: string | null) => {
      changeTimeline(queryClient, conversationId, (timeline) => dropOutgoing(timeline, clientId))
      if (rootId) changeThread(queryClient, rootId, (timeline) => dropOutgoing(timeline, clientId))
    },
    [queryClient, conversationId],
  )

  const edit = useCallback(
    (message: Message, body: string) => {
      const previous = message
      const now = new Date().toISOString()
      changeMessage(queryClient, conversationId, message.id, message.thread_root_id, (item) => ({
        ...item,
        body,
        mentions: mentionsOf(body),
        edited_at: now,
      }))
      editMessage(message.id, body)
        .then((updated) => applyMessage(queryClient, updated))
        .catch((error: unknown) => {
          applyMessage(queryClient, previous)
          fail(t('actions.editFailed'))(error)
        })
    },
    [queryClient, conversationId, fail, t],
  )

  const remove = useCallback(
    (message: Message) =>
      deleteMessage(message.id).then(
        () => {
          // The event confirms it; the person sees it go at once.
          queryClient.setQueryData<Timeline>(
            conversationKeys.timeline(conversationId),
            (current) =>
              current && {
                ...current,
                items:
                  message.reply_count > 0
                    ? current.items.map((item) =>
                        item.id === message.id
                          ? { ...item, body: null, deleted_at: new Date().toISOString() }
                          : item,
                      )
                    : current.items.filter((item) => item.id !== message.id),
              },
          )
          if (message.thread_root_id) {
            changeThread(queryClient, message.thread_root_id, (timeline) => ({
              ...timeline,
              items: timeline.items.filter((item) => item.id !== message.id),
            }))
          }
        },
        (error: unknown) => fail(t('actions.deleteFailed'))(error),
      ),
    [queryClient, conversationId, fail, t],
  )

  const react = useCallback(
    (message: Message, emoji: string) => {
      const present = !message.reactions.some(
        (reaction) => reaction.emoji === emoji && reaction.user_ids.includes(me),
      )
      const change = (on: boolean) =>
        changeMessage(queryClient, conversationId, message.id, message.thread_root_id, (item) =>
          withReaction(item, emoji, me, on),
        )
      change(present)
      setReaction(message.id, emoji, present).catch((error: unknown) => {
        change(!present)
        fail(t('actions.reactFailed'))(error)
      })
    },
    [queryClient, conversationId, me, fail, t],
  )

  const removePreview = useCallback(
    (message: Message, url: string) => {
      const change = (keep: (preview: Message['link_previews'][number]) => boolean) =>
        changeMessage(queryClient, conversationId, message.id, message.thread_root_id, (item) => ({
          ...item,
          link_previews: item.link_previews.filter(keep),
        }))
      change((preview) => preview.url !== url)
      removeLinkPreview(message.id, url).catch((error: unknown) => {
        // Put back what was taken away, then say why.
        changeMessage(queryClient, conversationId, message.id, message.thread_root_id, (item) => ({
          ...item,
          link_previews: message.link_previews,
        }))
        fail(t('actions.previewFailed'))(error)
      })
    },
    [queryClient, conversationId, fail, t],
  )

  const pin = useCallback(
    (message: Message) => {
      const pinned = !message.pinned_at
      setPinned(message.id, pinned)
        .then((updated) => {
          applyMessage(queryClient, updated)
          void queryClient.invalidateQueries({ queryKey: conversationKeys.pins(conversationId) })
          notify({ title: pinned ? t('actions.pinned') : t('actions.unpinned') })
        })
        .catch(fail(t('actions.pinFailed')))
    },
    [queryClient, conversationId, notify, fail, t],
  )

  const save = useCallback(
    (message: Message, saved: boolean) => {
      const key = conversationKeys.saved(workspaceId)
      const before = queryClient.getQueryData<SavedMessage[]>(key)
      queryClient.setQueryData<SavedMessage[]>(key, (list) =>
        saved
          ? [{ message, saved_at: new Date().toISOString() }, ...(list ?? [])]
          : list?.filter((item) => item.message.id !== message.id),
      )
      setSaved(message.id, saved)
        .then(() => notify({ title: saved ? t('actions.saved') : t('actions.unsaved') }))
        .catch((error: unknown) => {
          queryClient.setQueryData(key, before)
          fail(t('actions.saveFailed'))(error)
        })
    },
    [queryClient, workspaceId, notify, fail, t],
  )

  const follow = useCallback(
    (rootId: string, following: boolean) => {
      queryClient.setQueryData<ThreadState>(conversationKeys.thread(rootId), (current) =>
        current ? { ...current, following } : current,
      )
      setFollowing(rootId, following).catch((error: unknown) => {
        queryClient.setQueryData<ThreadState>(conversationKeys.thread(rootId), (current) =>
          current ? { ...current, following: !following } : current,
        )
        fail(t('actions.followFailed'))(error)
      })
    },
    [queryClient, fail, t],
  )

  const unreadFrom = useCallback(
    (message: Message) => {
      markUnread(conversationId, message.id)
        .then((state) =>
          patchConversation(queryClient, workspaceId, conversationId, (current) =>
            current.membership
              ? {
                  ...current,
                  membership: {
                    ...current.membership,
                    last_read_seq: state.last_read_seq,
                    unread_count: state.unread_count,
                    mention_count: state.mention_count,
                  },
                }
              : current,
          ),
        )
        .catch(fail(t('actions.unreadFailed')))
    },
    [queryClient, workspaceId, conversationId, fail, t],
  )

  return useMemo(
    () => ({
      send,
      retry,
      discard,
      edit,
      remove,
      react,
      removePreview,
      pin,
      save,
      follow,
      readUpTo,
      unreadFrom,
    }),
    [
      send,
      retry,
      discard,
      edit,
      remove,
      react,
      removePreview,
      pin,
      save,
      follow,
      readUpTo,
      unreadFrom,
    ],
  )
}

export type MessageActions = ReturnType<typeof useMessageActions>

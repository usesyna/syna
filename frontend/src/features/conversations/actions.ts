import { useQueryClient } from '@tanstack/react-query'
import type { QueryClient, QueryKey } from '@tanstack/react-query'
import { useCallback, useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import type { Schemas } from '@/api/client'
import { sendMessage } from '@/features/app/waiting'
import { newAttempt } from '@/lib/attempt'
import { mayKeep } from '@/lib/offline'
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
import { applyMessage, applyReadState, changeMessage, changeTimelines } from './events'
import { globalKeys, postGlobalMessage } from './global/api'
import {
  addOutgoing,
  dropOutgoing,
  failOutgoing,
  inThread,
  inTimeline,
  markDeleted,
  retryOutgoing,
  settleOutgoing,
  withReaction,
} from './timeline'
import type { ThreadState, Timeline, TimelineMessage } from './timeline'
import { expectAnswer } from './assistant/answering'

const REFERENCE =
  /\[\[(?:(user|group|channel|page|whiteboard|memory):([0-9a-fA-F-]{36})|(everyone|here))\]\]/g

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
  key: QueryKey,
  change: (timeline: Timeline) => Timeline,
) {
  queryClient.setQueryData<Timeline>(key, (current) => (current ? change(current) : current))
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
export function useMessageActions(
  conversation: Conversation,
  me: string,
  globalAnchor?: string,
  sourceKey = '',
  onUnread?: (state: Schemas['ReadStateOut']) => void,
) {
  const queryClient = useQueryClient()
  const notify = useToast()
  const { t } = useTranslation('conversations')
  const conversationId = conversation.id
  const workspaceId = conversation.workspace_id
  const timelineKey = useMemo(
    () =>
      globalAnchor
        ? globalKeys.timeline(globalAnchor, sourceKey)
        : conversationKeys.timeline(conversationId),
    [globalAnchor, sourceKey, conversationId],
  )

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
      const global = Boolean(globalAnchor && !rootId)
      const to = global ? globalAnchor! : conversationId
      const body = stand.body ?? ''
      const more = {
        thread_root_id: rootId,
        broadcast: outgoing.broadcast,
        attachment_ids: outgoing.attachmentIds,
      }
      const sent = mayKeep()
        ? sendMessage(outgoing.attemptId, body, {
            kind: 'message',
            conversation: to,
            global,
            ...more,
          })
        : (global ? postGlobalMessage : postMessage)(to, {
            body,
            attempt_id: outgoing.attemptId,
            ...more,
          })
      sent
        .then((message) => {
          if (!message) {
            // It waits on the phone, and shows above the composer.
            const drop = (timeline: Timeline) => dropOutgoing(timeline, outgoing.clientId)
            changeTimeline(queryClient, timelineKey, drop)
            if (rootId) changeThread(queryClient, rootId, drop)
            return
          }
          if (inTimeline(message)) {
            changeTimeline(queryClient, timelineKey, (timeline) =>
              settleOutgoing(timeline, outgoing.clientId, message),
            )
          }
          if (rootId) {
            changeThread(queryClient, rootId, (timeline) =>
              timeline.hasNewer
                ? dropOutgoing(timeline, outgoing.clientId)
                : settleOutgoing(timeline, outgoing.clientId, message),
            )
          }
          applyMessage(queryClient, message)
          expectAnswer(message)
          if (!conversation.membership) {
            // Posting in a public channel joins it.
            void queryClient.invalidateQueries({ queryKey: conversationKeys.list(workspaceId) })
            void queryClient.invalidateQueries({ queryKey: conversationKeys.one(conversationId) })
          } else if (!globalAnchor && (!rootId || outgoing.broadcast)) {
            readUpTo(message.id)
          }
        })
        .catch((error: unknown) => {
          if (!rootId || outgoing.broadcast) {
            changeTimeline(queryClient, timelineKey, (timeline) =>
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
    [
      queryClient,
      timelineKey,
      globalAnchor,
      conversationId,
      workspaceId,
      conversation.membership,
      readUpTo,
    ],
  )

  const send = useCallback(
    ({ body, attachments, broadcast, previews }: SendInput, rootId: string | null = null) => {
      const clientId = `local-${nextClientId++}`
      for (const [id, url] of Object.entries(previews)) localPreviews.set(id, url)
      const now = new Date().toISOString()
      const stand: TimelineMessage = {
        id: clientId,
        from_global: Boolean(globalAnchor && !rootId),
        conversation_id: conversationId,
        seq: Number.MAX_SAFE_INTEGER,
        author_id: me,
        author_kind: 'person',
        integration: null,
        imported_from: null,
        call: null,
        poll: null,
        buttons: null,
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
          attemptId: newAttempt(),
          state: 'sending',
          attachmentIds: attachments.map((item) => item.id),
          broadcast: Boolean(rootId) && broadcast,
        },
      }
      if (!rootId || stand.broadcast) {
        changeTimeline(queryClient, timelineKey, (timeline) => addOutgoing(timeline, stand))
      }
      if (rootId) changeThread(queryClient, rootId, (timeline) => addOutgoing(timeline, stand))
      post(stand)
    },
    [queryClient, conversationId, globalAnchor, me, post, timelineKey],
  )

  const findOutgoing = useCallback(
    (clientId: string, rootId: string | null) => {
      const source = rootId
        ? queryClient.getQueryData<ThreadState>(conversationKeys.thread(rootId))
        : queryClient.getQueryData<Timeline>(timelineKey)
      return source?.items.find((item) => item.outgoing?.clientId === clientId)
    },
    [queryClient, timelineKey],
  )

  const retry = useCallback(
    (clientId: string, rootId: string | null) => {
      const stand = findOutgoing(clientId, rootId)
      if (!stand) return
      changeTimeline(queryClient, timelineKey, (timeline) => retryOutgoing(timeline, clientId))
      if (rootId) changeThread(queryClient, rootId, (timeline) => retryOutgoing(timeline, clientId))
      post(stand)
    },
    [queryClient, timelineKey, findOutgoing, post],
  )

  const discard = useCallback(
    (clientId: string, rootId: string | null) => {
      changeTimeline(queryClient, timelineKey, (timeline) => dropOutgoing(timeline, clientId))
      if (rootId) changeThread(queryClient, rootId, (timeline) => dropOutgoing(timeline, clientId))
    },
    [queryClient, timelineKey],
  )

  const edit = useCallback(
    (message: Message, body: string) => {
      const previous = message
      const now = new Date().toISOString()
      changeMessage(
        queryClient,
        message.conversation_id,
        message.id,
        message.thread_root_id,
        (item) => ({
          ...item,
          body,
          mentions: mentionsOf(body),
          edited_at: now,
        }),
      )
      editMessage(message.id, body)
        .then((updated) => applyMessage(queryClient, updated))
        .catch((error: unknown) => {
          applyMessage(queryClient, previous)
          fail(t('actions.editFailed'))(error)
        })
    },
    [queryClient, fail, t],
  )

  const remove = useCallback(
    (message: Message) =>
      deleteMessage(message.id).then(
        () => {
          // The event confirms it; the person sees it go at once.
          changeTimelines(queryClient, message.conversation_id, (timeline) =>
            markDeleted(timeline, message.id, new Date().toISOString()),
          )
          if (message.thread_root_id) {
            changeThread(queryClient, message.thread_root_id, (timeline) => ({
              ...timeline,
              items: timeline.items.filter((item) => item.id !== message.id),
            }))
          }
          return true
        },
        (error: unknown) => {
          fail(t('actions.deleteFailed'))(error)
          return false
        },
      ),
    [queryClient, fail, t],
  )

  const react = useCallback(
    (message: Message, emoji: string) => {
      const present = !message.reactions.some(
        (reaction) => reaction.emoji === emoji && reaction.user_ids.includes(me),
      )
      const change = (on: boolean) =>
        changeMessage(
          queryClient,
          message.conversation_id,
          message.id,
          message.thread_root_id,
          (item) => withReaction(item, emoji, me, on),
        )
      change(present)
      setReaction(message.id, emoji, present).catch((error: unknown) => {
        change(!present)
        fail(t('actions.reactFailed'))(error)
      })
    },
    [queryClient, me, fail, t],
  )

  const removePreview = useCallback(
    (message: Message, url: string) => {
      const change = (keep: (preview: Message['link_previews'][number]) => boolean) =>
        changeMessage(
          queryClient,
          message.conversation_id,
          message.id,
          message.thread_root_id,
          (item) => ({
            ...item,
            link_previews: item.link_previews.filter(keep),
          }),
        )
      change((preview) => preview.url !== url)
      removeLinkPreview(message.id, url).catch((error: unknown) => {
        // Put back what was taken away, then say why.
        changeMessage(
          queryClient,
          message.conversation_id,
          message.id,
          message.thread_root_id,
          (item) => ({
            ...item,
            link_previews: message.link_previews,
          }),
        )
        fail(t('actions.previewFailed'))(error)
      })
    },
    [queryClient, fail, t],
  )

  const pin = useCallback(
    (message: Message) => {
      const pinned = !message.pinned_at
      setPinned(message.id, pinned)
        .then((updated) => {
          applyMessage(queryClient, updated)
          void queryClient.invalidateQueries({
            queryKey: conversationKeys.pins(message.conversation_id),
          })
          if (globalAnchor)
            void queryClient.invalidateQueries({ queryKey: globalKeys.pins(globalAnchor) })
          notify({ title: pinned ? t('actions.pinned') : t('actions.unpinned') })
        })
        .catch(fail(t('actions.pinFailed')))
    },
    [queryClient, globalAnchor, notify, fail, t],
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
      markUnread(message.conversation_id, message.id)
        .then((state) => {
          onUnread?.(state)
          applyReadState(queryClient, state)
          void queryClient.invalidateQueries({ queryKey: globalKeys.lists })
        })
        .catch(fail(t('actions.unreadFailed')))
    },
    [queryClient, fail, onUnread, t],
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

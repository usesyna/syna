import { useQueryClient } from '@tanstack/react-query'
import { useRealtime } from '@/api/RealtimeProvider'
import type { Feed } from './feed'

/**
 * Keeps every cached Home feed true to the live stream, whether Home is open or not,
 * so that coming back to Home never shows a deleted or outdated message.
 */
export function useHomeSync(userId: string) {
  const client = useQueryClient()
  const key = ['home', userId]
  // A request still on its way began before the event: its answer must not settle the feed.
  async function refresh() {
    await client.cancelQueries({ queryKey: key })
    await client.invalidateQueries({ queryKey: key })
  }
  // A deleted message or comment leaves the cached feeds at once, before they reload.
  async function forget(gone: (n: Feed['mentions'][number]) => boolean) {
    await client.cancelQueries({ queryKey: key })
    client.setQueriesData<Feed>({ queryKey: key }, (feed) =>
      feed
        ? {
            ...feed,
            mentions: feed.mentions.filter((n) => !gone(n)),
            replies: feed.replies.filter((n) => !gone(n)),
          }
        : feed,
    )
    await client.invalidateQueries({ queryKey: key })
  }
  useRealtime('notification.created', () => void refresh())
  useRealtime('notification.read', () => void refresh())
  useRealtime('message.updated', () => void refresh())
  useRealtime('comment.updated', () => void refresh())
  useRealtime<{ message_id: string }>(
    'message.deleted',
    ({ message_id }) =>
      void forget((n) => n.target.type === 'message' && n.target.id === message_id),
  )
  useRealtime<{ comment_id: string | null }>(
    'comment.deleted',
    ({ comment_id }) =>
      void forget((n) => n.target.type === 'comment' && n.target.id === comment_id),
  )
  useRealtime<{ thread_id: string }>(
    'comment_thread.deleted',
    ({ thread_id }) => void forget((n) => n.target.type === 'comment' && n.thread_id === thread_id),
  )
}

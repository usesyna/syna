import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'

export type CommentThread = Schemas['CommentThreadOut']
export type Comment = Schemas['CommentOut']
export type CommentNode = NonNullable<Comment['body']>[number]
// The generated input type names its text node after the schema; the shape is the same.
type WriteBody = Schemas['CommentWrite']['body']
export const toWrite = (body: CommentNode[]) => body as unknown as WriteBody
export type CommentReferences = Schemas['CommentReferences']
export type CommentUser = Schemas['CommentUser']
export type MyCommentThread = Schemas['MyCommentThread']

/** Every thread of a page, open and resolved, with what their comments mention. */
export interface PageThreads {
  threads: CommentThread[]
  references: CommentReferences
}

export const commentKeys = {
  all: ['comments'] as const,
  page: (pageId: string) => ['comments', 'page', pageId] as const,
  mine: (workspaceId: string) => ['comments', 'mine', workspaceId] as const,
}

// Comments have no live channel: a page asks again while it is open.
const REFRESH_MS = 10_000
// A page rarely has more; past this the oldest threads are left out.
const MAX_PAGES = 5

const emptyReferences: CommentReferences = { users: [], pages: [], items: [] }

function mergeReferences(a: CommentReferences, b: CommentReferences): CommentReferences {
  const users = new Map([...a.users, ...b.users].map((user) => [user.id, user]))
  const pages = new Map([...a.pages, ...b.pages].map((page) => [page.page_id, page]))
  const items = new Map([...a.items, ...b.items].map((item) => [item.item_id, item]))
  return { users: [...users.values()], pages: [...pages.values()], items: [...items.values()] }
}

async function fetchPageThreads(pageId: string): Promise<PageThreads> {
  let cursor: string | undefined
  let threads: CommentThread[] = []
  let references = emptyReferences
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const result = await unwrap(
      api.GET('/api/v1/comment-threads', {
        params: {
          query: {
            target_type: 'page',
            target_id: pageId,
            status: 'all',
            limit: 100,
            comments_limit: 100,
            cursor,
          },
        },
      }),
    )
    threads = threads.concat(result.items)
    references = mergeReferences(references, result.references)
    if (!result.next_cursor) break
    cursor = result.next_cursor
  }
  return { threads, references }
}

export function usePageThreads(pageId: string) {
  return useQuery({
    queryKey: commentKeys.page(pageId),
    queryFn: () => fetchPageThreads(pageId),
    refetchInterval: REFRESH_MS,
    refetchOnWindowFocus: true,
    staleTime: 2_000,
  })
}

/** Open threads the person started, replied to or was mentioned in. */
export function useMyThreads(workspaceId: string) {
  return useQuery({
    queryKey: commentKeys.mine(workspaceId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/comment-threads/mine', {
          params: { query: { workspace_id: workspaceId, limit: 100 } },
        }),
      ),
  })
}

/** Writes a thread into the cached list of its page, replacing the one with the same id. */
export function putThread(
  queryClient: QueryClient,
  pageId: string,
  thread: CommentThread,
  references?: CommentReferences,
) {
  queryClient.setQueryData<PageThreads>(commentKeys.page(pageId), (current) => {
    const base = current ?? { threads: [], references: emptyReferences }
    const exists = base.threads.some((item) => item.id === thread.id)
    return {
      threads: exists
        ? base.threads.map((item) => (item.id === thread.id ? thread : item))
        : [thread, ...base.threads],
      references: references ? mergeReferences(base.references, references) : base.references,
    }
  })
}

function updateThread(
  queryClient: QueryClient,
  pageId: string,
  threadId: string,
  change: (thread: CommentThread) => CommentThread | null,
) {
  queryClient.setQueryData<PageThreads>(commentKeys.page(pageId), (current) => {
    if (!current) return current
    return {
      ...current,
      threads: current.threads.flatMap((thread) => {
        if (thread.id !== threadId) return [thread]
        const next = change(thread)
        return next ? [next] : []
      }),
    }
  })
}

export interface NewThread {
  id: string
  /** The passage, for a thread on a selection; absent for one on the whole page. */
  quote?: string
  blockId?: string
  body: CommentNode[]
}

export function useCreateThread(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, quote, blockId, body }: NewThread) =>
      unwrap(
        api.POST('/api/v1/comment-threads', {
          body: {
            id,
            target_type: 'page',
            target_id: pageId,
            anchor: blockId ? { block_id: blockId } : quote ? { quote } : null,
            body: toWrite(body),
          },
        }),
      ),
    onSuccess: (created) => putThread(queryClient, pageId, created.thread, created.references),
    onSettled: () => queryClient.invalidateQueries({ queryKey: commentKeys.all }),
  })
}

export function useReply(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ threadId, body }: { threadId: string; body: CommentNode[] }) =>
      unwrap(
        api.POST('/api/v1/comment-threads/{thread_id}/comments', {
          params: { path: { thread_id: threadId } },
          body: { body: toWrite(body) },
        }),
      ),
    onSuccess: (posted, { threadId }) => {
      updateThread(queryClient, pageId, threadId, (thread) => ({
        ...thread,
        // Replying to a resolved thread opens it again.
        status: 'open',
        resolved_at: null,
        resolved_by: null,
        comments: [...thread.comments, posted.comment],
        comment_count: thread.comment_count + 1,
        last_activity_at: posted.comment.created_at,
      }))
      putReferences(queryClient, pageId, posted.references)
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: commentKeys.all }),
  })
}

function putReferences(queryClient: QueryClient, pageId: string, references: CommentReferences) {
  queryClient.setQueryData<PageThreads>(commentKeys.page(pageId), (current) =>
    current ? { ...current, references: mergeReferences(current.references, references) } : current,
  )
}

export function useEditComment(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ commentId, body }: { commentId: string; body: CommentNode[] }) =>
      unwrap(
        api.PATCH('/api/v1/comments/{comment_id}', {
          params: { path: { comment_id: commentId } },
          body: { body: toWrite(body) },
        }),
      ),
    onSuccess: (posted) => {
      updateThread(queryClient, pageId, posted.comment.thread_id, (thread) => ({
        ...thread,
        comments: thread.comments.map((comment) =>
          comment.id === posted.comment.id ? posted.comment : comment,
        ),
      }))
      putReferences(queryClient, pageId, posted.references)
    },
  })
}

export function useDeleteComment(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (commentId: string) =>
      unwrap(
        api.DELETE('/api/v1/comments/{comment_id}', {
          params: { path: { comment_id: commentId } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: commentKeys.page(pageId) }),
  })
}

export function useResolveThread(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ threadId, resolved }: { threadId: string; resolved: boolean }) =>
      unwrap(
        resolved
          ? api.POST('/api/v1/comment-threads/{thread_id}/resolve', {
              params: { path: { thread_id: threadId } },
            })
          : api.POST('/api/v1/comment-threads/{thread_id}/reopen', {
              params: { path: { thread_id: threadId } },
            }),
      ),
    onMutate: ({ threadId, resolved }) =>
      updateThread(queryClient, pageId, threadId, (thread) => ({
        ...thread,
        status: resolved ? 'resolved' : 'open',
      })),
    onSuccess: (detail) => putThread(queryClient, pageId, detail.thread, detail.references),
    onError: () => queryClient.invalidateQueries({ queryKey: commentKeys.page(pageId) }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: commentKeys.all }),
  })
}

export function useReact(pageId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ commentId, emoji, add }: { commentId: string; emoji: string; add: boolean }) =>
      unwrap(
        add
          ? api.PUT('/api/v1/comments/{comment_id}/reactions/{emoji}', {
              params: { path: { comment_id: commentId, emoji } },
            })
          : api.DELETE('/api/v1/comments/{comment_id}/reactions/{emoji}', {
              params: { path: { comment_id: commentId, emoji } },
            }),
      ),
    onMutate: ({ commentId, emoji, add }) => {
      const data = queryClient.getQueryData<PageThreads>(commentKeys.page(pageId))
      const thread = data?.threads.find((item) =>
        item.comments.some((comment) => comment.id === commentId),
      )
      if (!thread) return
      updateThread(queryClient, pageId, thread.id, (current) => ({
        ...current,
        comments: current.comments.map((comment) =>
          comment.id === commentId ? withReaction(comment, emoji, add) : comment,
        ),
      }))
    },
    onError: () => queryClient.invalidateQueries({ queryKey: commentKeys.page(pageId) }),
  })
}

/** A comment with the caller's reaction added or taken away. */
export function withReaction(comment: Comment, emoji: string, add: boolean): Comment {
  const existing = comment.reactions.find((reaction) => reaction.emoji === emoji)
  if (add && existing?.mine) return comment
  if (!add && !existing?.mine) return comment
  const reactions = existing
    ? comment.reactions
        .map((reaction) =>
          reaction.emoji === emoji
            ? { ...reaction, count: reaction.count + (add ? 1 : -1), mine: add }
            : reaction,
        )
        .filter((reaction) => reaction.count > 0)
    : [...comment.reactions, { emoji, count: 1, mine: true }]
  return { ...comment, reactions }
}

/**
 * A thread as shown while some of its comments wait out their undo window:
 * the first comment of a thread with replies becomes a tombstone, any other
 * goes, and a thread left without comments goes too (as the server does).
 */
export function withoutComments(
  thread: CommentThread,
  hidden: ReadonlySet<string>,
): CommentThread | null {
  if (!thread.comments.some((comment) => hidden.has(comment.id))) return thread
  const live = thread.comments.filter((comment) => !comment.deleted && !hidden.has(comment.id))
  if (live.length === 0) return null
  const first = thread.comments[0]
  return {
    ...thread,
    comment_count: live.length,
    comments: thread.comments
      .filter((comment) => comment === first || !hidden.has(comment.id))
      .map((comment) =>
        hidden.has(comment.id) ? { ...comment, deleted: true, body: null, reactions: [] } : comment,
      ),
  }
}

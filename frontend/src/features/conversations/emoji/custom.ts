import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { postForm } from '@/api/upload'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import type { EmojiEntry } from './data'

export type CustomEmoji = Schemas['CustomEmojiOut']

/** What the API accepts of an emoji image (backend limits.py). */
export const EMOJI_LIMITS = { bytes: 128 * 1024, pixels: 128 } as const
export const EMOJI_TYPES = ['image/png', 'image/gif', 'image/webp'] as const
/** Names: lowercase letters, digits, `-`, `_` and `+`, up to 48. */
export const EMOJI_NAME = /^[a-z0-9][a-z0-9_+-]{0,47}$/

export const emojiKeys = {
  list: (workspaceId: string) => ['messaging', 'emoji', workspaceId] as const,
}

/** The custom emoji of a workspace, by name. */
export function useCustomEmojiList(workspaceId: string | undefined) {
  return useQuery({
    queryKey: emojiKeys.list(workspaceId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/emoji', {
          params: { path: { workspace_id: workspaceId! } },
        }),
      ),
    enabled: Boolean(workspaceId),
    staleTime: 5 * 60_000,
    // Guests and other cases that cannot list them still read messages.
    retry: false,
  })
}

/** The custom emoji of the current workspace, looked up by `:name:`. */
export function useCustomEmoji() {
  const workspace = useCurrentWorkspace()
  const list = useCustomEmojiList(workspace.id)
  return useMemo(() => {
    const byValue = new Map((list.data ?? []).map((emoji) => [`:${emoji.name}:`, emoji]))
    const byId = new Map((list.data ?? []).map((emoji) => [emoji.id, emoji]))
    return { list: list.data ?? [], byValue, byId, loading: list.isPending }
  }, [list.data, list.isPending])
}

/** The entries of the custom emoji in the picker's own shape. */
export function customEntries(list: CustomEmoji[]): EmojiEntry[] {
  return list.map((emoji) => ({
    value: `:${emoji.name}:`,
    label: emoji.name,
    shortcodes: [emoji.name],
    keywords: [],
    image: emoji.url,
  }))
}

/**
 * Replaces `:name:` with a link to the custom emoji of that name, outside code,
 * for the Markdown renderer to draw as a picture. Names that are not custom
 * emoji stay as text.
 */
export function withCustomEmoji(body: string, byValue: Map<string, CustomEmoji>): string {
  if (!byValue.size || !body.includes(':')) return body
  return body
    .split(/(```[\s\S]*?```|`[^`\n]*`)/)
    .map((part, index) =>
      index % 2 === 1
        ? part
        : part.replace(/:([a-z0-9][a-z0-9_+-]{0,47}):/g, (whole) => {
            const found = byValue.get(whole)
            return found ? `[${whole}](syna:emoji/${found.id})` : whole
          }),
    )
    .join('')
}

export function useAddEmoji(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ name, image }: { name: string; image: File }) => {
      const form = new FormData()
      form.set('name', name)
      form.set('image', image)
      return postForm<CustomEmoji>(`/api/v1/workspaces/${workspaceId}/emoji`, form)
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: emojiKeys.list(workspaceId) }),
  })
}

export function useRemoveEmoji(workspaceId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/emoji/{emoji_id}', {
          params: { path: { workspace_id: workspaceId, emoji_id: id } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: emojiKeys.list(workspaceId) }),
  })
}

/** What is wrong with a chosen file, before it is sent; null when it can go. */
export function fileProblem(file: { type: string; size: number }): 'type' | 'size' | null {
  if (!(EMOJI_TYPES as readonly string[]).includes(file.type)) return 'type'
  if (file.size > EMOJI_LIMITS.bytes) return 'size'
  return null
}

/** A name suggested by a file: `Party Parrot.png` becomes `party-parrot`. */
export function nameFromFile(fileName: string): string {
  const base = fileName.replace(/\.[^.]+$/, '').toLowerCase()
  const cleaned = base
    .replace(/[^a-z0-9_+-]+/g, '-')
    .replace(/^[^a-z0-9]+/, '')
    .replace(/-+$/, '')
  return cleaned.slice(0, 48)
}

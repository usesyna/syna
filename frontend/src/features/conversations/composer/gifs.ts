import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { postForm } from '@/api/upload'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'

export type Gif = Schemas['GifOut']

/** What the API accepts (backend limits.py). */
export const GIF_MAX_MB = 8

const gifsKey = (workspaceId: string) => ['messaging', 'gifs', workspaceId] as const

/** The GIFs the people of the workspace added, the newest first. */
export function useGifs() {
  const workspace = useCurrentWorkspace()
  return useQuery({
    queryKey: gifsKey(workspace.id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/workspaces/{workspace_id}/gifs', {
          params: { path: { workspace_id: workspace.id } },
        }),
      ),
  })
}

export function useAddGif() {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ name, image }: { name: string; image: File }) => {
      const form = new FormData()
      form.set('name', name)
      form.set('image', image)
      return postForm<Gif>(`/api/v1/workspaces/${workspace.id}/gifs`, form)
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: gifsKey(workspace.id) }),
  })
}

export function useRemoveGif() {
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/workspaces/{workspace_id}/gifs/{gif_id}', {
          params: { path: { workspace_id: workspace.id, gif_id: id } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: gifsKey(workspace.id) }),
  })
}

/** The GIF as a file of the message: the conversation gets a copy of its own. */
export async function gifFile(gif: Gif): Promise<File> {
  const response = await fetch(gif.url)
  if (!response.ok) throw new ApiError(response.status)
  const name = gif.name.replace(/[\\/:*?"<>|]+/g, ' ').trim() || 'image'
  return new File([await response.blob()], `${name}.gif`, { type: 'image/gif' })
}

/** The name a file suggests: `well-done_2.gif` becomes `well done 2`. */
export function gifName(fileName: string): string {
  return fileName
    .replace(/\.[^.]+$/, '')
    .replace(/[-_]+/g, ' ')
    .trim()
    .slice(0, 80)
}

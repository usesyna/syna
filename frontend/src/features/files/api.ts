import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { memoryKeys } from '@/features/memories/api'
import { isPending, pollDelay } from './extraction'
import type { MemoryFile } from './extraction'

export const fileKeys = {
  file: (itemId: string) => ['files', 'file', itemId] as const,
}

/**
 * The file behind a memory item and how reading its text is going. While the
 * text is being read it asks again, a little less often each time, and
 * refreshes the memory when the reading ends so that the item shows its text.
 */
export function fileQuery(queryClient: QueryClient, itemId: string) {
  return queryOptions({
    queryKey: fileKeys.file(itemId),
    queryFn: async () => {
      const before = queryClient.getQueryData<MemoryFile>(fileKeys.file(itemId))
      const file = await unwrap(
        api.GET('/api/v1/memory/items/{item_id}/file', { params: { path: { item_id: itemId } } }),
      )
      if (isPending(before?.extraction.state) && !isPending(file.extraction.state)) {
        void queryClient.invalidateQueries({ queryKey: memoryKeys.all })
      }
      return file
    },
    refetchInterval: (query) =>
      isPending(query.state.data?.extraction.state)
        ? pollDelay(query.state.dataUpdateCount)
        : false,
  })
}

export function useMemoryFile(itemId: string | undefined, enabled = true) {
  const queryClient = useQueryClient()
  return useQuery({
    ...fileQuery(queryClient, itemId ?? ''),
    enabled: Boolean(itemId) && enabled,
  })
}

/** Reads the text of a file again, for a failure or a file that was too large. */
export function useRetryExtraction() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (itemId: string) =>
      unwrap(
        api.POST('/api/v1/memory/items/{item_id}/file/extraction', {
          params: { path: { item_id: itemId } },
        }),
      ),
    onSuccess: (file: MemoryFile) => {
      queryClient.setQueryData(fileKeys.file(file.item.id), file)
    },
  })
}

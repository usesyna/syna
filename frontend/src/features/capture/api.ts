import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useMemberSomewhere } from '@/api/hooks'
import { useConfirmed } from '@/features/account/confirmation'

export type Capture = Schemas['CaptureOut']
export type CaptureDraft = Schemas['CaptureCreate']
export type CaptureFiled = Schemas['CaptureFiled']
export type CaptureFileRequest = Schemas['CaptureFileRequest']
export type CaptureToken = Schemas['CaptureTokenOut']

export const captureKeys = {
  inbox: ['capture', 'inbox'] as const,
  tokens: ['capture', 'tokens'] as const,
  bookmarklet: ['capture', 'bookmarklet'] as const,
}

/** Whether the server is still reading the link of a capture. */
export function isReading(capture: Pick<Capture, 'fetch'>): boolean {
  return capture.fetch.state === 'pending'
}

/** Your captures, newest first. Pages being read are asked about again every few seconds. */
export function useCaptureInbox(options: { poll?: boolean } = {}) {
  return useQuery({
    queryKey: captureKeys.inbox,
    queryFn: () => unwrap(api.GET('/api/v1/capture/inbox')),
    enabled: useMemberSomewhere(),
    refetchInterval: (query) =>
      query.state.data?.some(isReading) ? 2500 : options.poll ? 60_000 : false,
  })
}

/** The number of captures waiting, for the sidebar. Null until it is known. */
export function useCaptureCount(): number | null {
  const inbox = useCaptureInbox({ poll: true })
  return inbox.data ? inbox.data.length : null
}

export function useCreateCapture() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: CaptureDraft) => unwrap(api.POST('/api/v1/capture', { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: captureKeys.inbox }),
  })
}

export function useUpdateCapture() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      id,
      ...body
    }: { id: string } & Pick<Schemas['CaptureUpdate'], 'title' | 'text' | 'note'>) =>
      unwrap(
        api.PATCH('/api/v1/capture/{capture_id}', {
          params: { path: { capture_id: id } },
          body,
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: captureKeys.inbox }),
  })
}

/** What to send to bring a deleted capture back: the server keeps no copy. */
export function restoreDraft(capture: Capture): CaptureDraft {
  return {
    url: capture.url,
    title: capture.title,
    text: capture.text,
    note: capture.note,
    client: capture.client,
  }
}

export function useDiscardCapture() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (capture: Capture) =>
      unwrap(
        api.DELETE('/api/v1/capture/{capture_id}', {
          params: { path: { capture_id: capture.id } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: captureKeys.inbox }),
  })
}

export function useRetryFetch() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.POST('/api/v1/capture/{capture_id}/fetch', { params: { path: { capture_id: id } } }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: captureKeys.inbox }),
  })
}

export function useFileCapture() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ id, ...body }: { id: string } & CaptureFileRequest) =>
      unwrap(
        api.POST('/api/v1/capture/{capture_id}/file', {
          params: { path: { capture_id: id } },
          body,
        }),
      ),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: captureKeys.inbox })
      // A new page or note appears in the trees and lists of the project.
      void queryClient.invalidateQueries({ queryKey: ['pages'] })
      void queryClient.invalidateQueries({ queryKey: ['memory'] })
    },
  })
}

export function useCaptureTokens() {
  return useQuery({
    queryKey: captureKeys.tokens,
    queryFn: () => unwrap(api.GET('/api/v1/capture/tokens')),
  })
}

export function useCreateCaptureToken() {
  const queryClient = useQueryClient()
  const confirmed = useConfirmed()
  return useMutation({
    // A recent second step is needed: the app's confirmation dialog collects a code and the
    // same request is sent again.
    mutationFn: (name: string) =>
      confirmed(() => unwrap(api.POST('/api/v1/capture/tokens', { body: { name } }))),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: captureKeys.tokens }),
  })
}

export function useRevokeCaptureToken() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/capture/tokens/{token_id}', { params: { path: { token_id: id } } }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: captureKeys.tokens }),
  })
}

export function useBookmarklet() {
  return useQuery({
    queryKey: captureKeys.bookmarklet,
    queryFn: () => unwrap(api.GET('/api/v1/capture/bookmarklet')),
    staleTime: Infinity,
  })
}

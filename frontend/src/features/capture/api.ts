import type { QueryClient } from '@tanstack/react-query'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, isApiError, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useMemberSomewhere } from '@/api/hooks'
import { postForm } from '@/api/upload'
import { useConfirmed } from '@/features/account/confirmation'

export type Capture = Schemas['CaptureOut']
export type CaptureDraft = Schemas['CaptureCreate']
export type CaptureFiled = Schemas['CaptureFiled']
export type CaptureFileRequest = Schemas['CaptureFileRequest']
export type CaptureToken = Schemas['CaptureTokenOut']
export type CaptureAddress = Schemas['CaptureAddressOut']

export const captureKeys = {
  inbox: ['capture', 'inbox'] as const,
  tokens: ['capture', 'tokens'] as const,
  bookmarklet: ['capture', 'bookmarklet'] as const,
  address: ['capture', 'address'] as const,
  connectionAddress: (id: string) => ['capture', 'address', 'connection', id] as const,
}

/** Where a file of a capture is: only its owner reaches it. */
export function captureFileUrl(captureId: string, fileId: string): string {
  return `/api/v1/capture/${captureId}/files/${fileId}`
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

export function refreshInboxes(client: QueryClient) {
  return Promise.all([
    client.invalidateQueries({ queryKey: captureKeys.inbox }),
    client.invalidateQueries({ queryKey: ['inbox'] }),
  ])
}

/**
 * Adds to the inbox. Null when an earlier try of the same attempt already did, and what it
 * made was filed or deleted since: there is nothing left to do.
 */
export async function createCapture(
  body: CaptureDraft,
  files: File[] = [],
): Promise<Capture | null> {
  try {
    // Whole, as for anybody signed in: only a capture token hears back just the id.
    if (!files.length) return (await unwrap(api.POST('/api/v1/capture', { body }))) as Capture
    const form = new FormData()
    for (const [name, value] of Object.entries(body)) if (value) form.append(name, value)
    for (const file of files) form.append('files', file)
    return await postForm<Capture>('/api/v1/capture/files', form)
  } catch (error) {
    if (isApiError(error, 409) && error.code === 'capture.already_taken') return null
    throw error
  }
}

export function useCreateCapture() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({ files, ...body }: CaptureDraft & { files?: File[] }) =>
      createCapture(body, files),
    onSuccess: () => refreshInboxes(queryClient),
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
    onSuccess: () => refreshInboxes(queryClient),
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
    onSuccess: () => refreshInboxes(queryClient),
  })
}

export function useRetryFetch() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(
        api.POST('/api/v1/capture/{capture_id}/fetch', { params: { path: { capture_id: id } } }),
      ),
    onSuccess: () => refreshInboxes(queryClient),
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
      void refreshInboxes(queryClient)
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

/** Your private capture address; `enabled` is false when the instance has no mail domain. */
export function useCaptureAddress() {
  return useQuery({
    queryKey: captureKeys.address,
    queryFn: () => unwrap(api.GET('/api/v1/capture/address')),
  })
}

/** Make your capture address, or replace it: the old one stops at once. */
export function useRenewCaptureAddress() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.POST('/api/v1/capture/address')),
    onSuccess: (address) => queryClient.setQueryData(captureKeys.address, address),
  })
}

/** The capture address of an e-mail connection, for who manages it. */
export function useConnectionCaptureAddress(connectionId: string, enabled = true) {
  return useQuery({
    queryKey: captureKeys.connectionAddress(connectionId),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/capture-address', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    enabled,
  })
}

export function useRenewConnectionCaptureAddress(connectionId: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/connections/{connection_id}/capture-address', {
          params: { path: { connection_id: connectionId } },
        }),
      ),
    onSuccess: (address) =>
      queryClient.setQueryData(captureKeys.connectionAddress(connectionId), address),
  })
}

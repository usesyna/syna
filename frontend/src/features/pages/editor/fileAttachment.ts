import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { kindOfName } from '@/features/files/limits'

/** File blocks can hold an attachment or a link entered in the file panel. */
export function fileAddress(value: string) {
  if (!value.trim()) return null
  try {
    const url = new URL(value, window.location.origin)
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
    const id =
      url.origin === window.location.origin
        ? /^\/api\/v1\/attachments\/([\da-f-]{36})\/content$/i.exec(url.pathname)?.[1]
        : undefined
    return { id, href: url.href }
  } catch {
    return null
  }
}

export function useFileAttachment(id: string | undefined) {
  return useQuery({
    queryKey: ['page-file-attachment', id],
    enabled: !!id,
    gcTime: 0,
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/attachments/{attachment_id}', {
          params: { path: { attachment_id: id! } },
          signal,
        }),
      ),
  })
}

export function attachmentKind({
  content_type,
  file_name,
}: {
  content_type: string
  file_name: string
}) {
  return content_type === 'application/pdf' ? 'pdf' : kindOfName(file_name)
}

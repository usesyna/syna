import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { kindOfName } from '@/features/files/limits'
import { inApp, serverOrigin } from '@/lib/server'
import type { PageEditor } from './schema'
import { isolateUndo } from './undo'

/** File blocks can hold an attachment or a link entered in the file panel. */
export function fileAddress(value: string) {
  if (!value.trim()) return null
  try {
    const url = new URL(value, serverOrigin)
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
    const id =
      url.origin === serverOrigin
        ? /^\/api\/v1\/attachments\/([\da-f-]{36})\/content$/i.exec(url.pathname)?.[1]
        : undefined
    // In the app the files of the server open from the page's own address.
    return { id, href: id && inApp ? url.pathname : url.href }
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

type PdfRaster = { canvas: HTMLCanvasElement; ratio: number }

/** A cache belongs to a mounted, permission-checked attachment card. */
export class PdfPageCache {
  private pages = new Map<string, PdfRaster>()
  private pixels = 0

  get(key: string) {
    const page = this.pages.get(key)
    if (page) {
      this.pages.delete(key)
      this.pages.set(key, page)
    }
    return page
  }

  set(key: string, page: PdfRaster) {
    const previous = this.pages.get(key)
    if (previous) this.pixels -= previous.canvas.width * previous.canvas.height
    this.pages.delete(key)
    this.pages.set(key, page)
    this.pixels += page.canvas.width * page.canvas.height
    for (const [oldKey, oldPage] of this.pages) {
      if (this.pixels <= 24_000_000) break
      this.pages.delete(oldKey)
      this.pixels -= oldPage.canvas.width * oldPage.canvas.height
    }
  }
}

export function isFileControl(target: EventTarget | null) {
  return target instanceof Element && !!target.closest('[data-page-file-card] :is(button, a)')
}

export function toggleFilePreview(editor: PageEditor, blockId: string) {
  const block = editor.getBlock(blockId)
  if (!editor.isEditable || block?.type !== 'file') return
  isolateUndo(editor, () =>
    editor.transact((tr) => {
      const selected =
        tr.selection.toJSON().type === 'node' && editor.getTextCursorPosition().block.id === blockId
      editor.updateBlock(block, { props: { showFilePreview: !block.props.showFilePreview } })
      if (selected) editor.setTextCursorPosition(blockId)
    }),
  )
}

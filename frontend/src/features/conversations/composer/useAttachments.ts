import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError } from '@/api/client'
import { isAbort } from '@/api/upload'
import { MAX_FILE_BYTES } from '@/features/files/limits'
import { attachmentUrl, uploadAttachment } from '../api'
import type { Attachment } from '../api'

/** A message holds at most this many files (backend MessageCreate). */
export const MAX_ATTACHMENTS = 10

export interface PendingFile {
  localId: string
  name: string
  type: string
  size: number
  /** A local picture of an image, until the message is sent. */
  preview: string | null
  state: 'uploading' | 'done' | 'failed'
  progress: number
  attachment: Attachment | null
  conversationId: string
  error: unknown
}

export type Refused = { name: string; reason: 'tooLarge' | 'tooMany' }

let nextId = 1

/**
 * Files added to the message being written. Each one is uploaded to the
 * conversation at once, so that sending is instant; what is not sent stays
 * with the draft.
 */
export function useAttachments(
  conversationId: string,
  initial: Attachment[] = [],
  owners: Record<string, string> = {},
  resolveDestination?: () => Promise<string>,
) {
  const [files, setFiles] = useState<PendingFile[]>(() =>
    initial.map((attachment) => ({
      localId: `restored-${attachment.id}`,
      name: attachment.file_name,
      type: attachment.content_type,
      size: attachment.size_bytes,
      preview: null,
      state: 'done',
      progress: 1,
      attachment,
      conversationId: owners[attachment.id] ?? conversationId,
      error: null,
    })),
  )
  const controllers = useRef(new Map<string, AbortController>())
  const sources = useRef(new Map<string, File>())
  const prepared = useRef(new Map<string, { attachment: Attachment; conversationId: string }>())

  const update = useCallback((localId: string, change: Partial<PendingFile>) => {
    setFiles((current) =>
      current.map((file) => (file.localId === localId ? { ...file, ...change } : file)),
    )
  }, [])

  const start = useCallback(
    (localId: string, file: File) => {
      const controller = new AbortController()
      controllers.current.set(localId, controller)
      update(localId, { state: 'uploading', progress: 0, error: null })
      void (async () => {
        const destination = resolveDestination ? await resolveDestination() : conversationId
        const attachment = await uploadAttachment(destination, file, {
          signal: controller.signal,
          onProgress: (progress) => update(localId, { progress }),
        })
        update(localId, { state: 'done', progress: 1, attachment, conversationId: destination })
      })()
        .catch((error: unknown) => {
          if (isAbort(error)) return
          update(localId, { state: 'failed', error })
        })
        .finally(() => controllers.current.delete(localId))
    },
    [conversationId, resolveDestination, update],
  )

  /** Adds files; returns the ones refused and why. */
  const add = useCallback(
    (incoming: File[]): Refused[] => {
      const refused: Refused[] = []
      const room = MAX_ATTACHMENTS - files.length
      const added: PendingFile[] = []
      incoming.forEach((file, index) => {
        if (index >= room) return refused.push({ name: file.name, reason: 'tooMany' })
        if (file.size > MAX_FILE_BYTES) return refused.push({ name: file.name, reason: 'tooLarge' })
        const localId = `file-${nextId++}`
        sources.current.set(localId, file)
        added.push({
          localId,
          name: file.name || 'image.png',
          type: file.type,
          size: file.size,
          preview: file.type.startsWith('image/') ? URL.createObjectURL(file) : null,
          state: 'uploading',
          progress: 0,
          attachment: null,
          conversationId,
          error: null,
        })
      })
      if (added.length) {
        setFiles((current) => [...current, ...added])
        for (const entry of added) start(entry.localId, sources.current.get(entry.localId)!)
      }
      return refused
    },
    [conversationId, files.length, start],
  )

  const retry = useCallback(
    (localId: string) => {
      const file = sources.current.get(localId)
      if (file) start(localId, file)
    },
    [start],
  )

  const remove = useCallback((localId: string) => {
    controllers.current.get(localId)?.abort()
    sources.current.delete(localId)
    prepared.current.delete(localId)
    setFiles((current) => {
      const gone = current.find((file) => file.localId === localId)
      if (gone?.preview) URL.revokeObjectURL(gone.preview)
      return current.filter((file) => file.localId !== localId)
    })
  }, [])

  /** Empties the tray once the message has left; previews stay with the sent message. */
  const clear = useCallback(() => {
    sources.current.clear()
    prepared.current.clear()
    setFiles([])
  }, [])

  async function prepare(destination: string) {
    const ready = files.filter((file) => file.attachment)
    const attachments: Attachment[] = []
    const previews: Record<string, string> = {}
    for (const entry of ready) {
      const current = prepared.current.get(entry.localId) ?? {
        attachment: entry.attachment!,
        conversationId: entry.conversationId,
      }
      let { attachment } = current
      if (current.conversationId !== destination) {
        let file = sources.current.get(entry.localId)
        if (!file) {
          const response = await fetch(attachmentUrl(current.conversationId, attachment.id))
          if (!response.ok) throw new ApiError(response.status)
          file = new File([await response.blob()], entry.name, { type: entry.type })
          sources.current.set(entry.localId, file)
        }
        attachment = await uploadAttachment(destination, file, {})
        prepared.current.set(entry.localId, { attachment, conversationId: destination })
        update(entry.localId, { attachment, conversationId: destination })
      }
      attachments.push(attachment)
      if (entry.preview) previews[attachment.id] = entry.preview
    }
    return { attachments, previews }
  }

  useEffect(() => {
    const running = controllers.current
    return () => {
      for (const controller of running.values()) controller.abort()
    }
  }, [])

  const ready = useMemo(
    () => files.flatMap((file) => (file.attachment ? [file.attachment] : [])),
    [files],
  )

  return {
    files,
    add,
    retry,
    remove,
    clear,
    prepare,
    uploading: files.some((file) => file.state === 'uploading'),
    failed: files.some((file) => file.state === 'failed'),
    ready,
  }
}

/** Local pictures of images being sent, so the message shows them before the server does. */
export const sentPreviews = new Map<string, string>()

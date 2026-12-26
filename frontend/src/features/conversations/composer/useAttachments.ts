import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError } from '@/api/client'
import { isAbort } from '@/api/upload'
import { useUploadLimit } from '@/features/files/useUploadLimit'
import { attachmentUrl, uploadAttachment } from '../api'
import type { Attachment } from '../api'

/** A message holds at most this many files (backend MessageCreate). */
export const MAX_ATTACHMENTS = 10

export type AttachmentCopy = { conversationId: string; attachment: Attachment }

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
  copies: AttachmentCopy[]
  error: unknown
}

export type Refused = { name: string; reason: 'tooLarge' | 'tooMany' }

async function downloadFile(entry: PendingFile, copies: AttachmentCopy[]): Promise<File> {
  let error: unknown
  for (const copy of copies) {
    try {
      const response = await fetch(attachmentUrl(copy.conversationId, copy.attachment.id))
      if (!response.ok) throw new ApiError(response.status)
      return new File([await response.blob()], entry.name, { type: entry.type })
    } catch (cause) {
      error = cause
    }
  }
  throw error
}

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
  initialCopies: Record<string, AttachmentCopy[]> = {},
) {
  const maxBytes = useUploadLimit()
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
      copies: initialCopies[attachment.id] ?? [],
      error: null,
    })),
  )
  const controllers = useRef(new Map<string, AbortController>())
  const sources = useRef(new Map<string, File>())
  const prepared = useRef(new Map<string, AttachmentCopy[]>())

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
        if (file.size > maxBytes) return refused.push({ name: file.name, reason: 'tooLarge' })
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
          copies: [],
          error: null,
        })
      })
      if (added.length) {
        setFiles((current) => [...current, ...added])
        for (const entry of added) start(entry.localId, sources.current.get(entry.localId)!)
      }
      return refused
    },
    [conversationId, files.length, start, maxBytes],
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

  function discardSent(submitted: Attachment[]) {
    if (!submitted.length) return
    const sent = new Set(submitted.map(({ id }) => id))
    const sentFiles = new Set<string>()
    for (const file of files) {
      if (!file.attachment || !sent.has(file.attachment.id)) continue
      sentFiles.add(file.localId)
      sources.current.delete(file.localId)
      prepared.current.delete(file.localId)
    }
    setFiles((current) => current.filter((file) => !sentFiles.has(file.localId)))
  }

  async function prepare(destination: string) {
    const ready = files.filter((file) => file.attachment)
    const attachments: Attachment[] = []
    const previews: Record<string, string> = {}
    for (const entry of ready) {
      const original = { conversationId: entry.conversationId, attachment: entry.attachment! }
      const copies = prepared.current.get(entry.localId) ?? entry.copies
      let attachment = [original, ...copies].find(
        (copy) => copy.conversationId === destination,
      )?.attachment
      if (!attachment) {
        let file = sources.current.get(entry.localId)
        if (!file) {
          file = await downloadFile(entry, [original, ...copies])
          sources.current.set(entry.localId, file)
        }
        attachment = await uploadAttachment(destination, file, {})
        const next = [...copies, { conversationId: destination, attachment }]
        prepared.current.set(entry.localId, next)
        update(entry.localId, { copies: next })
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
    discardSent,
    prepare,
    uploading: files.some((file) => file.state === 'uploading'),
    failed: files.some((file) => file.state === 'failed'),
    ready,
  }
}

/** Local pictures of images being sent, so the message shows them before the server does. */
export const sentPreviews = new Map<string, string>()

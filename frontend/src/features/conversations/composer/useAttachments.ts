import { useCallback, useEffect, useRef, useState } from 'react'
import { isAbort } from '@/api/upload'
import { MAX_FILE_BYTES } from '@/features/files/limits'
import { uploadAttachment } from '../api'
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
  error: unknown
}

export type Refused = { name: string; reason: 'tooLarge' | 'tooMany' }

let nextId = 1

/**
 * Files added to the message being written. Each one is uploaded to the
 * conversation at once, so that sending is instant; what is not sent stays
 * with the draft.
 */
export function useAttachments(conversationId: string, initial: Attachment[] = []) {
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
      error: null,
    })),
  )
  const controllers = useRef(new Map<string, AbortController>())
  const sources = useRef(new Map<string, File>())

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
      uploadAttachment(conversationId, file, {
        signal: controller.signal,
        onProgress: (progress) => update(localId, { progress }),
      })
        .then((attachment) => update(localId, { state: 'done', progress: 1, attachment }))
        .catch((error: unknown) => {
          if (isAbort(error)) return
          update(localId, { state: 'failed', error })
        })
        .finally(() => controllers.current.delete(localId))
    },
    [conversationId, update],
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
          error: null,
        })
      })
      if (added.length) {
        setFiles((current) => [...current, ...added])
        for (const entry of added) start(entry.localId, sources.current.get(entry.localId)!)
      }
      return refused
    },
    [files.length, start],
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
    setFiles((current) => {
      const gone = current.find((file) => file.localId === localId)
      if (gone?.preview) URL.revokeObjectURL(gone.preview)
      return current.filter((file) => file.localId !== localId)
    })
  }, [])

  /** Empties the tray once the message has left; previews stay with the sent message. */
  const clear = useCallback(() => {
    sources.current.clear()
    setFiles([])
  }, [])

  const reset = useCallback((attachments: Attachment[]) => {
    setFiles(
      attachments.map((attachment) => ({
        localId: `restored-${attachment.id}`,
        name: attachment.file_name,
        type: attachment.content_type,
        size: attachment.size_bytes,
        preview: null,
        state: 'done' as const,
        progress: 1,
        attachment,
        error: null,
      })),
    )
  }, [])

  useEffect(() => {
    const running = controllers.current
    return () => {
      for (const controller of running.values()) controller.abort()
    }
  }, [])

  return {
    files,
    add,
    retry,
    remove,
    clear,
    reset,
    uploading: files.some((file) => file.state === 'uploading'),
    failed: files.some((file) => file.state === 'failed'),
    ready: files.filter((file) => file.attachment).map((file) => file.attachment!),
  }
}

/** Local pictures of images being sent, so the message shows them before the server does. */
export const sentPreviews = new Map<string, string>()

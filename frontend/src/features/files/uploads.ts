import type { QueryClient } from '@tanstack/react-query'
import { isAbort, postForm } from '@/api/upload'
import { memoryKeys } from '@/features/memories/api'
import { fileKeys } from './api'
import { fileLibraryKeys } from './library/api'
import type { MemoryFile } from './extraction'
import { kindOfName } from './limits'
import type { FileKind } from './limits'

/** Where a file is on its way into memory. Reading its text is tracked apart, by the item. */
export type UploadPhase =
  | 'waiting'
  | 'sending'
  // Every byte has gone out; the server is storing it.
  | 'saving'
  | 'stored'
  | 'failed'
  | 'cancelled'

export interface UploadTarget {
  workspaceId: string
  workspaceSlug: string
  projectId: string
  projectName: string
  /** Null in a personal workspace, where there are no levels. */
  levelRank: number | null
}

export interface UploadEntry {
  id: string
  batchId: string
  /**
   * Sent with every file of the batch, so that the server groups what was chosen
   * together into one upload of the Files tab, however many requests it takes.
   */
  uploadBatchId: string
  file: File
  kind: FileKind
  target: UploadTarget
  phase: UploadPhase
  /** Fraction of the file sent, from 0 to 1. */
  progress: number
  error?: unknown
  /** The memory item, once stored. */
  itemId?: string
}

type Send = <T>(
  url: string,
  body: FormData,
  options: { onProgress: (fraction: number) => void; signal: AbortSignal },
) => Promise<T>

/** Files going out at once: enough to fill the line, few enough to leave it to the others. */
const CONCURRENCY = 3

let counter = 0
const nextId = () => `upload-${Date.now().toString(36)}-${counter++}`

const ACTIVE: UploadPhase[] = ['waiting', 'sending', 'saving']

export function isActive(entry: Pick<UploadEntry, 'phase'>): boolean {
  return ACTIVE.includes(entry.phase)
}

/**
 * Sends files one request each, so that every file has its own progress, its
 * own refusal and its own cancel button. It lives above the routes: leaving
 * the page does not stop an upload.
 */
export class UploadManager {
  private entries: UploadEntry[] = []
  private readonly controllers = new Map<string, AbortController>()
  private readonly listeners = new Set<() => void>()

  constructor(
    private readonly queryClient: QueryClient,
    private readonly send: Send = postForm,
  ) {}

  subscribe = (listener: () => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  getSnapshot = () => this.entries

  private update(id: string, change: Partial<UploadEntry>) {
    this.entries = this.entries.map((entry) => (entry.id === id ? { ...entry, ...change } : entry))
    this.emit()
  }

  private emit() {
    for (const listener of this.listeners) listener()
  }

  /** Queues files for a project. Returns the id of the batch they belong to. */
  add(target: UploadTarget, files: readonly File[]): string {
    const batchId = nextId()
    const uploadBatchId = crypto.randomUUID()
    const added = files.map<UploadEntry>((file) => ({
      id: nextId(),
      batchId,
      uploadBatchId,
      file,
      kind: kindOfName(file.name),
      target,
      phase: 'waiting',
      progress: 0,
    }))
    this.entries = [...this.entries, ...added]
    this.emit()
    this.pump()
    return batchId
  }

  /** Stops a file that is waiting or on its way. Once it is all sent the server has it. */
  cancel(id: string) {
    const entry = this.entries.find((item) => item.id === id)
    if (!entry || (entry.phase !== 'waiting' && entry.phase !== 'sending')) return
    this.controllers.get(id)?.abort()
    // A file that was not sent yet has no request to abort.
    if (entry.phase === 'waiting') this.update(id, { phase: 'cancelled' })
  }

  /** Sends a file that failed or was cancelled once more. */
  retry(id: string) {
    const entry = this.entries.find((item) => item.id === id)
    if (!entry || (entry.phase !== 'failed' && entry.phase !== 'cancelled')) return
    this.update(id, { phase: 'waiting', progress: 0, error: undefined })
    this.pump()
  }

  /** Takes a finished file off the list. The item stays in memory. */
  dismiss(id: string) {
    const entry = this.entries.find((item) => item.id === id)
    if (!entry || isActive(entry)) return
    this.entries = this.entries.filter((item) => item.id !== id)
    this.emit()
  }

  /** Takes every finished file off the list. */
  clearFinished() {
    this.entries = this.entries.filter(isActive)
    this.emit()
  }

  /** Stops everything and forgets it, when the person signs out. */
  reset() {
    for (const controller of this.controllers.values()) controller.abort()
    this.controllers.clear()
    this.entries = []
    this.emit()
  }

  private pump() {
    let running = this.entries.filter(
      (entry) => entry.phase === 'sending' || entry.phase === 'saving',
    ).length
    for (const entry of this.entries) {
      if (running >= CONCURRENCY) return
      if (entry.phase !== 'waiting') continue
      running += 1
      void this.run(entry)
    }
  }

  private async run(entry: UploadEntry) {
    const controller = new AbortController()
    this.controllers.set(entry.id, controller)
    this.update(entry.id, { phase: 'sending', progress: 0 })

    const body = new FormData()
    body.append('files', entry.file, entry.file.name)
    if (entry.target.levelRank !== null) body.append('level_rank', String(entry.target.levelRank))
    body.append('upload_batch_id', entry.uploadBatchId)

    try {
      const stored = await this.send<MemoryFile[]>(
        `/api/v1/projects/${entry.target.projectId}/files`,
        body,
        {
          signal: controller.signal,
          onProgress: (fraction) =>
            this.update(entry.id, {
              progress: fraction,
              phase: fraction >= 1 ? 'saving' : 'sending',
            }),
        },
      )
      const file = stored[0]
      if (file) {
        // Seeds the reading of the text, so the first answer is already here.
        this.queryClient.setQueryData(fileKeys.file(file.item.id), file)
      }
      this.update(entry.id, { phase: 'stored', progress: 1, itemId: file?.item.id })
      // The file is in the memory list and the Files tab at once, before its text is read.
      void this.queryClient.invalidateQueries({ queryKey: memoryKeys.all })
      void this.queryClient.invalidateQueries({
        queryKey: fileLibraryKeys.project(entry.target.projectId),
      })
    } catch (error) {
      this.update(entry.id, isAbort(error) ? { phase: 'cancelled' } : { phase: 'failed', error })
    } finally {
      this.controllers.delete(entry.id)
      this.pump()
    }
  }
}

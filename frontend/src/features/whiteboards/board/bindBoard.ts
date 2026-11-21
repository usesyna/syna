import { CaptureUpdateAction } from '@excalidraw/excalidraw'
import type { OrderedExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import type {
  AppState,
  BinaryFileData,
  Collaborator,
  ExcalidrawImperativeAPI,
  SocketId,
} from '@excalidraw/excalidraw/types'
import type { Awareness } from 'y-protocols/awareness'
import type * as Y from 'yjs'
import {
  attachmentUrl,
  changedIds,
  collaboratorsFrom,
  ELEMENTS,
  FILES,
  filesToLoad,
  filesToUpload,
  isFileReference,
  localChanges,
  mergeRemote,
  peopleFrom,
  readElements,
  selectionKey,
  writeChanges,
} from './binding'
import type { BoardElement, BoardPerson, FileReference, PresenceState } from './binding'
import { throttle } from './throttle'

// Changes go out at most this often while someone drags or draws: smooth for
// the others, and far below the message limit of the server.
const SYNC_MS = 50
// Pointers and selections, about 30 times a second.
const PRESENCE_MS = 33

export interface BoardBindingOptions {
  doc: Y.Doc
  awareness: Awareness
  excalidraw: ExcalidrawImperativeAPI
  userId: string
  /** Whether this person's changes are written (editors, while the session lasts). */
  canWrite: () => boolean
  /** Stores an image added here; resolves to the reference to share. */
  upload: (file: BoardImageFile) => Promise<FileReference>
  onPeople: (people: BoardPerson[]) => void
  /** Local edits have been written or the canvas has verified a shared image for previews. */
  onLocalChange: () => void
  /** The scene of the document is on the canvas. */
  onReady: () => void
}

/** Excalidraw keeps file metadata when it serializes a clipboard selection. */
export type BoardImageFile = BinaryFileData & { sourceAttachmentId?: string }

export interface BoardBinding {
  onChange: (elements: readonly OrderedExcalidrawElement[], appState: AppState) => void
  onPointer: (payload: {
    pointer: { x: number; y: number; tool: 'pointer' | 'laser' }
    button: 'up' | 'down'
  }) => void
  /** Writes what is waiting, at once. */
  flush: () => void
  toSharedElement: <E extends BoardElement>(element: E) => E
  referenceOf: (file: BinaryFileData) => FileReference | undefined
  destroy: () => void
}

/** Origin of the transactions written here, so that they are not applied again. */
const LOCAL = Symbol('whiteboard-local')

// Keep the reference tied to the bytes the canvas holds, even if it is rebound.
const imageReferences = new WeakMap<
  ExcalidrawImperativeAPI,
  {
    loaded: Map<string, { file: BinaryFileData; reference: FileReference }>
    sharedIds: Map<string, string>
  }
>()

function sameReference(value: unknown, reference: FileReference): boolean {
  return (
    isFileReference(value) &&
    value.attachmentId === reference.attachmentId &&
    value.mimeType === reference.mimeType &&
    value.created === reference.created
  )
}

/** An image read as a data URL, the way Excalidraw keeps its files in memory. */
export async function dataUrlOf(url: string): Promise<BinaryFileData['dataURL']> {
  const response = await fetch(url, { credentials: 'include' })
  if (!response.ok) throw new Error(`Image request failed with status ${response.status}`)
  const blob = await response.blob()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(reader.result as BinaryFileData['dataURL'])
    reader.onerror = () => reject(reader.error ?? new Error('Image could not be read'))
    reader.readAsDataURL(blob)
  })
}

/**
 * Binds an Excalidraw instance to the shared document of a whiteboard and to
 * the presence of the others. Nothing here renders React: remote changes and
 * pointers go to Excalidraw through `updateScene`, once per frame at most.
 */
export function bindBoard(options: BoardBindingOptions): BoardBinding {
  const { doc, awareness, excalidraw, userId } = options
  const elementsMap = doc.getMap<unknown>(ELEMENTS)
  const filesMap = doc.getMap<unknown>(FILES)
  const synced = new Map<string, string>()
  const self = { clientId: doc.clientID, userId }
  const scene = () =>
    excalidraw.getSceneElementsIncludingDeleted() as unknown as readonly BoardElement[]
  const { loaded, sharedIds } = imageReferences.get(excalidraw) ?? {
    loaded: new Map(),
    sharedIds: new Map(),
  }
  imageReferences.set(excalidraw, { loaded, sharedIds })
  const toSharedElement = <E extends BoardElement>(element: E): E => {
    const sharedId = element.fileId && sharedIds.get(element.fileId)
    return sharedId ? { ...element, fileId: sharedId } : element
  }
  const toCanvasElement = (element: BoardElement): BoardElement => {
    const sharedId = element.fileId && (sharedIds.get(element.fileId) ?? element.fileId)
    const localId = sharedId && loaded.get(sharedId)?.file.id
    return localId && localId !== element.fileId ? { ...element, fileId: localId } : element
  }
  const showScene = (elements: readonly BoardElement[], changed = false) => {
    const visible = elements.map(toCanvasElement)
    if (changed || visible.some((element, index) => element !== elements[index])) {
      // Never captured: the undo of this person only undoes what they did.
      excalidraw.updateScene({
        elements: visible as unknown as OrderedExcalidrawElement[],
        captureUpdate: CaptureUpdateAction.NEVER,
      })
    }
  }
  let destroyed = false

  // --- Remote changes -> Excalidraw ------------------------------------------

  const pendingIds = new Set<string>()
  let applyFrame = 0
  const apply = (ids?: Iterable<string>) => {
    const merged = mergeRemote(scene(), readElements(doc, ids), synced, options.canWrite())
    if (merged) showScene(merged, true)
  }
  // Excalidraw sets its scene up after it hands out its API: what is applied
  // before that is lost. Nothing goes in until it reports a loaded scene.
  let ready = false
  const applyPending = () => {
    applyFrame = 0
    if (destroyed || !ready || pendingIds.size === 0) return
    const ids = [...pendingIds]
    pendingIds.clear()
    apply(ids)
  }
  const onElements = (events: Y.YEvent<Y.AbstractType<unknown>>[], transaction: Y.Transaction) => {
    if (transaction.origin === LOCAL) return
    for (const id of changedIds(events)) pendingIds.add(id)
    if (!applyFrame) applyFrame = requestAnimationFrame(applyPending)
  }

  // --- Local changes -> the document -----------------------------------------

  const uploading = new Set<string>()
  const failed = new Set<string>()
  const uploadNew = (elements: readonly BoardElement[]) => {
    const files = excalidraw.getFiles()
    const busy = new Set([...uploading, ...failed, ...sharedIds.keys()])
    for (const fileId of filesToUpload(elements, files, filesMap, busy)) {
      const file: BoardImageFile | undefined = files[fileId]
      if (!file) continue
      uploading.add(fileId)
      options
        .upload(file)
        .then((reference) => {
          if (destroyed) return
          if (filesMap.has(fileId)) {
            loadImages()
          } else {
            const copying = Boolean(file.sourceAttachmentId)
            if (!copying) {
              file.sourceAttachmentId = reference.attachmentId
              loaded.set(fileId, { file, reference })
            }
            doc.transact(() => filesMap.set(fileId, reference), LOCAL)
            if (copying) {
              loadImages()
              flush()
            }
            options.onLocalChange()
          }
        })
        .catch(() => failed.add(fileId))
        .finally(() => uploading.delete(fileId))
    }
  }

  const flush = throttle(() => {
    if (destroyed || !options.canWrite()) return
    const elements = scene()
    const files = excalidraw.getFiles() as Record<string, BoardImageFile>
    const shared = elements.map(toSharedElement).filter(({ type, fileId }) => {
      // A clipboard image becomes part of the shared scene once the copy is authorized.
      return (
        type !== 'image' || !fileId || filesMap.has(fileId) || !files[fileId]?.sourceAttachmentId
      )
    })
    const changes = localChanges(shared, synced)
    if (changes.length > 0) {
      writeChanges(doc, changes, synced, LOCAL)
      options.onLocalChange()
    }
    uploadNew(elements)
  }, SYNC_MS)

  // --- Images of the others --------------------------------------------------

  const loading = new Set<string>()
  const loadImages = () => {
    if (destroyed || !ready) return
    const verified = (id: string, reference: FileReference) => {
      const cached = loaded.get(id)
      return (
        cached !== undefined &&
        sameReference(cached.reference, reference) &&
        cached.file.dataURL === excalidraw.getFiles()[cached.file.id]?.dataURL
      )
    }
    for (const [fileId, reference] of filesToLoad(filesMap, verified, loading)) {
      loading.add(fileId)
      dataUrlOf(attachmentUrl(reference))
        .then((dataURL) => {
          if (destroyed || !sameReference(filesMap.get(fileId), reference)) return
          const files = excalidraw.getFiles()
          const currentId = loaded.get(fileId)?.file.id ?? fileId
          const existing = files[currentId]
          // Excalidraw's addFiles keeps the bytes for an existing ID.
          const id = (
            existing && existing.dataURL !== dataURL
              ? `${fileId}:${crypto.getRandomValues(new Uint32Array(4)).join('-')}`
              : currentId
          ) as BinaryFileData['id']
          const file: BoardImageFile = files[id] ?? {
            id,
            dataURL,
            mimeType: reference.mimeType as BinaryFileData['mimeType'],
            created: reference.created,
          }
          if (!files[id]) excalidraw.addFiles([file])
          // Excalidraw may normalize imported SVGs while adding them.
          if (excalidraw.getFiles()[id]?.dataURL !== file.dataURL) return
          file.sourceAttachmentId = reference.attachmentId
          if (id !== fileId) sharedIds.set(id, fileId)
          loaded.set(fileId, { file, reference })
          showScene(scene())
          if (options.canWrite()) options.onLocalChange()
        })
        .catch(() => undefined)
        .finally(() => {
          loading.delete(fileId)
          if (!sameReference(filesMap.get(fileId), reference)) loadImages()
        })
    }
  }
  const onFiles = (_event: Y.YMapEvent<unknown>, transaction: Y.Transaction) => {
    if (transaction.origin !== LOCAL) loadImages()
  }

  // --- Presence --------------------------------------------------------------

  const presence: PresenceState = { user: { canEdit: options.canWrite() } }
  let selection = ''
  const publish = throttle(() => {
    if (destroyed) return
    awareness.setLocalState({ ...(awareness.getLocalState() ?? {}), ...presence })
  }, PRESENCE_MS)

  let peopleKey = ''
  let presenceFrame = 0
  const showPresence = () => {
    presenceFrame = 0
    if (destroyed) return
    const states = awareness.getStates()
    excalidraw.updateScene({
      collaborators: collaboratorsFrom(states, self) as unknown as Map<SocketId, Collaborator>,
    })
    const people = peopleFrom(states, self)
    const key = people.map((person) => `${person.id}:${person.canEdit}`).join('|')
    // React hears about people coming and going, never about pointers moving.
    if (key !== peopleKey) {
      peopleKey = key
      options.onPeople(people)
    }
  }
  const onAwareness = (_changes: unknown, origin: unknown) => {
    if (origin === 'local') return
    if (!presenceFrame) presenceFrame = requestAnimationFrame(showPresence)
  }

  elementsMap.observeDeep(onElements)
  filesMap.observe(onFiles)
  awareness.on('change', onAwareness)
  publish()

  const becomeReady = () => {
    ready = true
    pendingIds.clear()
    apply()
    loadImages()
    showPresence()
    options.onReady()
  }
  if (!excalidraw.getAppState().isLoading) becomeReady()

  return {
    onChange(_elements, appState) {
      if (!ready) {
        if (!appState.isLoading) becomeReady()
        return
      }
      if (options.canWrite()) flush()
      const key = selectionKey(appState.selectedElementIds)
      if (key !== selection) {
        selection = key
        presence.selectedElementIds = { ...appState.selectedElementIds } as Record<string, true>
        publish()
      }
    },
    onPointer({ pointer, button }) {
      presence.pointer = pointer
      presence.button = button
      publish()
    },
    flush: () => flush.flush(),
    toSharedElement,
    referenceOf(file) {
      const sharedId = sharedIds.get(file.id) ?? file.id
      const cached = loaded.get(sharedId)
      if (
        cached?.file.id === file.id &&
        cached.file.dataURL === file.dataURL &&
        sameReference(filesMap.get(sharedId), cached.reference)
      ) {
        return cached.reference
      }
    },
    destroy() {
      flush.flush()
      publish.cancel()
      destroyed = true
      if (applyFrame) cancelAnimationFrame(applyFrame)
      if (presenceFrame) cancelAnimationFrame(presenceFrame)
      elementsMap.unobserveDeep(onElements)
      filesMap.unobserve(onFiles)
      awareness.off('change', onAwareness)
      const state = awareness.getLocalState()
      if (state) awareness.setLocalState({ ...state, pointer: null, selectedElementIds: {} })
    },
  }
}

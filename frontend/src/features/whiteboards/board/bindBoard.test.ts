import type { BinaryFileData, ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types'
import { afterEach, expect, it, vi } from 'vitest'
import { Awareness } from 'y-protocols/awareness'
import * as Y from 'yjs'
import { bindBoard } from './bindBoard'
import { FILES } from './binding'

vi.mock('@excalidraw/excalidraw', () => ({ CaptureUpdateAction: { NEVER: 'NEVER' } }))

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it.each([true, false])('verifies a merged attachment with matching bytes = %s', async (matches) => {
  const doc = new Y.Doc()
  const remote = new Y.Doc()
  doc.clientID = 1
  remote.clientID = 2
  const awareness = new Awareness(doc)
  const file = {
    id: 'file',
    dataURL: 'data:image/png;base64,AA==',
    mimeType: 'image/png',
    created: 0,
  } as BinaryFileData
  const image = { id: 'image', type: 'image', fileId: file.id, version: 1, versionNonce: 1 }
  const addFiles = vi.fn()
  const excalidraw = {
    getAppState: () => ({ isLoading: false }),
    getSceneElementsIncludingDeleted: () => [image],
    getFiles: () => ({ [file.id]: file }),
    updateScene: vi.fn(),
    addFiles,
  } as unknown as ExcalidrawImperativeAPI
  const localRef = { attachmentId: 'local', mimeType: file.mimeType, created: 0 }
  const winningRef = { ...localRef, attachmentId: 'remote', created: 1 }
  const onLocalChange = vi.fn()
  const board = bindBoard({
    doc,
    awareness,
    excalidraw,
    userId: 'editor',
    canWrite: () => true,
    upload: vi.fn().mockResolvedValue(localRef),
    onPeople: vi.fn(),
    onReady: vi.fn(),
    onLocalChange,
  })
  const fetchImage = vi.fn().mockResolvedValue({
    ok: true,
    blob: async () => new Blob([new Uint8Array([matches ? 0 : 1])], { type: file.mimeType }),
  })
  vi.stubGlobal('fetch', fetchImage)
  const readAsDataURL = FileReader.prototype.readAsDataURL
  const done = new Promise<void>((resolve) => {
    vi.spyOn(FileReader.prototype, 'readAsDataURL').mockImplementation(function (
      this: FileReader,
      blob,
    ) {
      this.addEventListener('loadend', () => setTimeout(resolve, 0), { once: true })
      readAsDataURL.call(this, blob)
    })
  })

  try {
    board.onChange([], { selectedElementIds: {} } as ReturnType<typeof excalidraw.getAppState>)
    board.flush()
    await vi.waitFor(() => expect(board.referenceOf(file)).toEqual(localRef))
    onLocalChange.mockClear()

    remote.getMap(FILES).set(file.id, winningRef)
    Y.applyUpdate(doc, Y.encodeStateAsUpdate(remote))
    expect(doc.getMap(FILES).get(file.id)).toEqual(winningRef)
    expect(board.referenceOf(file)).toBeUndefined()
    expect(fetchImage).toHaveBeenCalledExactlyOnceWith('/api/v1/attachments/remote/content', {
      credentials: 'include',
    })

    await done
    expect(board.referenceOf(file)).toEqual(matches ? winningRef : undefined)
    expect(onLocalChange).toHaveBeenCalledTimes(matches ? 1 : 0)
    expect(addFiles).not.toHaveBeenCalled()
  } finally {
    board.destroy()
    doc.destroy()
    remote.destroy()
  }
})

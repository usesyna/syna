import type { BinaryFileData, ExcalidrawImperativeAPI } from '@excalidraw/excalidraw/types'
import { afterEach, expect, it, vi } from 'vitest'
import { Awareness } from 'y-protocols/awareness'
import * as Y from 'yjs'
import { bindBoard } from './bindBoard'
import type { BoardImageFile } from './bindBoard'
import { ELEMENTS, FILES, readElements } from './binding'
import type { BoardElement } from './binding'

vi.mock('@excalidraw/excalidraw', () => ({ CaptureUpdateAction: { NEVER: 'NEVER' } }))

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it.each([
  { matches: true, mimeType: 'image/png', expectedBytes: 'AA==' },
  { matches: false, mimeType: 'image/png', expectedBytes: 'AQ==' },
  { matches: false, mimeType: 'image/svg+xml', expectedBytes: 'Ag==' },
])('shows a merged $mimeType attachment with matching bytes = $matches', async (scenario) => {
  const { matches, mimeType, expectedBytes } = scenario
  const doc = new Y.Doc()
  const remote = new Y.Doc()
  doc.clientID = 1
  remote.clientID = 2
  const awareness = new Awareness(doc)
  const file = {
    id: 'file',
    dataURL: `data:${mimeType};base64,AA==`,
    mimeType,
    created: 0,
  } as BinaryFileData
  const image = { id: 'image', type: 'image', fileId: file.id, version: 1, versionNonce: 1 }
  let elements: BoardElement[] = [image]
  const files: Record<string, BinaryFileData> = { [file.id]: file }
  const addFiles = vi.fn((added: BinaryFileData[]) => {
    for (const entry of added) {
      if (files[entry.id]) continue
      if (entry.mimeType === 'image/svg+xml') {
        entry.dataURL = 'data:image/svg+xml;base64,Ag==' as BinaryFileData['dataURL']
      }
      files[entry.id] = entry
    }
  })
  const excalidraw = {
    getAppState: () => ({ isLoading: false }),
    getSceneElementsIncludingDeleted: () => elements,
    getFiles: () => files,
    updateScene: vi.fn((scene: { elements?: BoardElement[] }) => {
      if (scene.elements) elements = scene.elements
    }),
    addFiles,
  } as unknown as ExcalidrawImperativeAPI
  const localRef = { attachmentId: 'local', mimeType: file.mimeType, created: 0 }
  const winningRef = { ...localRef, attachmentId: 'remote', created: 1 }
  const upload = vi.fn().mockResolvedValue(localRef)
  const onLocalChange = vi.fn()
  const board = bindBoard({
    doc,
    awareness,
    excalidraw,
    userId: 'editor',
    canWrite: () => true,
    upload,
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
    const [shown] = elements
    const displayedFile = files[shown!.fileId!]!
    expect(displayedFile.dataURL).toBe(`data:${mimeType};base64,${expectedBytes}`)
    expect(board.referenceOf(displayedFile)).toEqual(winningRef)
    expect((displayedFile as BoardImageFile).sourceAttachmentId).toBe(winningRef.attachmentId)
    expect(onLocalChange).toHaveBeenCalledTimes(1)
    expect(addFiles).toHaveBeenCalledTimes(matches ? 0 : 1)
    expect(files[file.id]).toBe(file)
    expect(board.toSharedElement(shown!)).toEqual(image)
    expect(doc.getMap(ELEMENTS).size).toBe(1)

    // A later local edit keeps using the shared ID in the document.
    elements = [{ ...shown!, version: 2 }]
    board.onChange([], { selectedElementIds: {} } as ReturnType<typeof excalidraw.getAppState>)
    board.flush()
    expect(readElements(doc)[0]?.el).toEqual({ ...image, version: 2 })
    expect(upload).toHaveBeenCalledTimes(1)
  } finally {
    board.destroy()
    doc.destroy()
    remote.destroy()
  }
})

it('holds a pasted image out of the shared scene when its source cannot be copied', async () => {
  const doc = new Y.Doc()
  const awareness = new Awareness(doc)
  const file = {
    id: 'pasted',
    dataURL: 'data:image/png;base64,AA==',
    mimeType: 'image/png',
    created: 0,
    sourceAttachmentId: 'source',
  } as BoardImageFile
  const excalidraw = {
    getAppState: () => ({ isLoading: false }),
    getSceneElementsIncludingDeleted: () => [
      { id: 'image', type: 'image', fileId: file.id, version: 1, versionNonce: 1 },
    ],
    getFiles: () => ({ [file.id]: file }),
    updateScene: vi.fn(),
  } as unknown as ExcalidrawImperativeAPI
  const upload = vi.fn().mockRejectedValue(new Error('The image is outside the board’s scope.'))
  const board = bindBoard({
    doc,
    awareness,
    excalidraw,
    userId: 'editor',
    canWrite: () => true,
    upload,
    onPeople: vi.fn(),
    onReady: vi.fn(),
    onLocalChange: vi.fn(),
  })
  try {
    board.onChange([], { selectedElementIds: {} } as ReturnType<typeof excalidraw.getAppState>)
    board.flush()
    await vi.waitFor(() => expect(upload).toHaveBeenCalledExactlyOnceWith(file))
    expect(readElements(doc)).toEqual([])
    expect(doc.getMap(FILES).size).toBe(0)
  } finally {
    board.destroy()
    doc.destroy()
  }
})

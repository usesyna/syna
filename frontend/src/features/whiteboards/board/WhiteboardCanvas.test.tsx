import type { ExcalidrawProps } from '@excalidraw/excalidraw/types'
import { act, cleanup, render, screen } from '@testing-library/react'
import { createRef, useLayoutEffect, useRef } from 'react'
import { afterEach, expect, it, vi } from 'vitest'
import { fetchScene, uploadPreview } from '../api'
import { bindBoard } from './bindBoard'
import { previewOf } from './images'
import type { BoardControls } from './types'
import WhiteboardCanvas from './WhiteboardCanvas'

const canvas = {
  getSceneElements: vi.fn(),
  getFiles: vi.fn(),
  updateScene: vi.fn(),
}
const provider = vi.hoisted(() => ({
  synced: true,
  on: vi.fn(),
  off: vi.fn(),
}))
const reference = { attachmentId: 'attachment', mimeType: 'image/png', created: 0 }

vi.mock('@excalidraw/excalidraw', () => {
  const empty = () => null
  return {
    CaptureUpdateAction: { NEVER: 'NEVER' },
    Excalidraw: ({
      excalidrawAPI,
      autoFocus,
    }: Pick<ExcalidrawProps, 'excalidrawAPI' | 'autoFocus'>) => {
      const element = useRef<HTMLDivElement>(null)
      useLayoutEffect(() => {
        if (autoFocus) element.current?.focus()
      }, [autoFocus])
      useLayoutEffect(() => {
        excalidrawAPI?.(canvas as unknown as Parameters<NonNullable<typeof excalidrawAPI>>[0])
        return () => {
          canvas.getSceneElements.mockReturnValue([])
          canvas.getFiles.mockReturnValue({})
        }
      }, [excalidrawAPI])
      return <div className="excalidraw" tabIndex={0} ref={element} data-testid="canvas" />
    },
    FONT_FAMILY: { Nunito: 1 },
    MainMenu: Object.assign(empty, {
      DefaultItems: { SearchMenu: empty, Help: empty, ClearCanvas: empty },
      Separator: empty,
      Item: empty,
    }),
  }
})
vi.mock('@/features/embeds/TargetPicker', () => ({ TargetPicker: () => null }))
vi.mock('@/features/pages/editor/realtimeSession', () => {
  const session = { doc: {}, provider }
  return { realtimeSessions: () => ({ getSession: () => session, holdSession: () => () => {} }) }
})
vi.mock('@/features/pages/page/watchSync', () => ({
  watchSync: () => ({ reconnect: vi.fn(), stop: vi.fn() }),
}))
vi.mock('@/features/shell/WorkspaceContext', () => ({ useCurrentWorkspace: () => ({}) }))
vi.mock('@/lib/theme', () => ({ useTheme: () => ({ resolvedTheme: 'light' }) }))
vi.mock('../api', () => ({ fetchScene: vi.fn(), uploadPreview: vi.fn() }))
vi.mock('../cards/CardView', async () => {
  const { createContext } = await import('react')
  return { CardsContext: createContext(null) }
})
vi.mock('../cards/useCardsHost', () => ({ useCardsHost: () => ({ value: null }) }))
vi.mock('./bindBoard', () => ({
  bindBoard: vi.fn(() => ({
    flush: vi.fn(),
    referenceOf: () => reference,
    toSharedElement: (element: { fileId?: string }) =>
      element.fileId === 'local-file' ? { ...element, fileId: 'file' } : element,
    destroy: vi.fn(),
  })),
}))
vi.mock('./images', () => ({ previewOf: vi.fn() }))

afterEach(() => {
  cleanup()
  provider.synced = true
  vi.useRealTimers()
  vi.clearAllMocks()
})

it('leaves focus on the board title when the canvas finishes syncing', () => {
  provider.synced = false
  render(
    <>
      <input aria-label="Board title" autoFocus />
      <WhiteboardCanvas
        whiteboardId="board"
        hasPreview
        user={{ id: 'editor', name: 'Editor' }}
        canEdit
        editable
        autoFocus
        onStatus={vi.fn()}
        onPeople={vi.fn()}
        onUploadProgress={vi.fn()}
        onUploadFailed={vi.fn()}
        onPreviewChanged={vi.fn()}
        onDownload={vi.fn()}
        controlsRef={createRef<BoardControls>()}
      />
    </>,
  )
  const title = screen.getByRole('textbox', { name: 'Board title' })
  expect(title).toHaveFocus()
  expect(screen.getByTestId('canvas')).not.toBeVisible()

  act(() => vi.mocked(bindBoard).mock.calls[0]![0].onReady())
  const [, sync] = provider.on.mock.calls.find(([name]) => name === 'sync')!
  act(() => {
    provider.synced = true
    sync(true)
  })
  expect(screen.getByTestId('canvas')).toBeVisible()
  expect(title).toHaveFocus()
})

const previewScenarios = [
  'matching',
  'delayed edit',
  'local file ID',
  'moved rectangle',
  'replaced attachment',
  'failed upload',
]

it.each(previewScenarios)(
  'flushes the client preview on close and reports changes for a %s scene',
  async (scenario) => {
    vi.useFakeTimers()
    const image = { id: 'image', type: 'image', fileId: 'file', version: 2, versionNonce: 11 }
    const displayed = scenario === 'local file ID' ? { ...image, fileId: 'local-file' } : image
    const rectangle = { id: 'shape', type: 'rectangle', version: 2, versionNonce: 11, x: 80 }
    const files = {
      [displayed.fileId]: { id: displayed.fileId, dataURL: 'data:image/png;base64,AA==' },
    }
    canvas.getSceneElements.mockReturnValue([rectangle, displayed])
    canvas.getFiles.mockReturnValue(files)
    const stored = {
      version: 12,
      scene_hash: 'current-hash',
      elements: [{ ...rectangle, index: 'a0' }, image],
      files: { file: reference },
    }
    vi.mocked(fetchScene).mockResolvedValue(stored)
    if (scenario === 'delayed edit') {
      vi.mocked(fetchScene).mockResolvedValueOnce({
        ...stored,
        version: 11,
        scene_hash: 'previous-hash',
        elements: [image],
      })
    }
    let releaseScene: (() => void) | undefined
    if (scenario === 'moved rectangle' || scenario === 'replaced attachment') {
      const changed = {
        ...stored,
        elements: [{ ...rectangle, x: scenario === 'moved rectangle' ? 300 : rectangle.x }, image],
        files: {
          file:
            scenario === 'replaced attachment'
              ? { ...reference, attachmentId: 'other' }
              : reference,
        },
      }
      vi.mocked(fetchScene)
        .mockResolvedValue(changed)
        .mockReturnValueOnce(
          new Promise((resolve) => {
            releaseScene = () => resolve(changed)
          }),
        )
    }
    const preview = new Blob(['preview'], { type: 'image/png' })
    vi.mocked(previewOf).mockResolvedValue(preview)
    if (scenario === 'failed upload') {
      vi.mocked(uploadPreview).mockRejectedValueOnce(new Error('upload failed'))
    }
    const onPreviewChanged = vi.fn()
    const { unmount } = render(
      <WhiteboardCanvas
        whiteboardId="board"
        hasPreview
        user={{ id: 'editor', name: 'Editor' }}
        canEdit
        editable
        autoFocus={false}
        onStatus={vi.fn()}
        onPeople={vi.fn()}
        onUploadProgress={vi.fn()}
        onUploadFailed={vi.fn()}
        onPreviewChanged={onPreviewChanged}
        onDownload={vi.fn()}
        controlsRef={createRef<BoardControls>()}
      />,
    )

    act(() => vi.mocked(bindBoard).mock.calls[0]![0].onLocalChange())
    expect(fetchScene).not.toHaveBeenCalled()
    unmount()
    expect(canvas.getSceneElements()).toEqual([])
    expect(canvas.getFiles()).toEqual({})
    expect(fetchScene).toHaveBeenCalledWith('board', expect.any(AbortSignal))
    releaseScene?.()

    await vi.advanceTimersByTimeAsync(4000)

    if (scenario !== 'moved rectangle' && scenario !== 'replaced attachment') {
      expect(fetchScene).toHaveBeenCalledTimes(scenario === 'delayed edit' ? 2 : 1)
      expect(previewOf).toHaveBeenCalledWith([rectangle, displayed], files, expect.any(Function))
      expect(uploadPreview).toHaveBeenCalledExactlyOnceWith(
        'board',
        preview,
        12,
        stored.scene_hash,
        expect.any(AbortSignal),
      )
      expect(onPreviewChanged).toHaveBeenCalledTimes(1)
    } else {
      expect(fetchScene).toHaveBeenCalledTimes(3)
      expect(previewOf).not.toHaveBeenCalled()
      expect(uploadPreview).not.toHaveBeenCalled()
      expect(onPreviewChanged).not.toHaveBeenCalled()
    }
  },
)

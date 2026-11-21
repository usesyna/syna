import type { ExcalidrawProps } from '@excalidraw/excalidraw/types'
import { act, cleanup, render } from '@testing-library/react'
import { createRef, useLayoutEffect } from 'react'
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

vi.mock('@excalidraw/excalidraw', () => {
  const empty = () => null
  return {
    CaptureUpdateAction: { NEVER: 'NEVER' },
    Excalidraw: ({ excalidrawAPI }: Pick<ExcalidrawProps, 'excalidrawAPI'>) => {
      useLayoutEffect(() => {
        excalidrawAPI?.(canvas as unknown as Parameters<NonNullable<typeof excalidrawAPI>>[0])
        return () => {
          canvas.getSceneElements.mockReturnValue([])
          canvas.getFiles.mockReturnValue({})
        }
      }, [excalidrawAPI])
      return null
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
  const session = { doc: {}, provider: { synced: true, off: vi.fn() } }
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
  bindBoard: vi.fn(() => ({ flush: vi.fn(), destroy: vi.fn() })),
}))
vi.mock('./images', () => ({ previewOf: vi.fn() }))

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.clearAllMocks()
})

it.each([true, false])(
  'flushes a pending preview on close and uploads only for the matching scene (match: %s)',
  async (matches) => {
    vi.useFakeTimers()
    const element = { id: 'image', type: 'image', fileId: 'file', version: 2, versionNonce: 11 }
    const files = { file: { dataURL: 'data:image/png;base64,AA==' } }
    canvas.getSceneElements.mockReturnValue([element])
    canvas.getFiles.mockReturnValue(files)
    vi.mocked(fetchScene).mockResolvedValue({
      version: 12,
      elements: [{ ...element, version: matches ? element.version : 1 }],
      files: { file: { attachmentId: 'attachment', mimeType: 'image/png', created: 0 } },
    })
    const preview = new Blob(['preview'], { type: 'image/png' })
    vi.mocked(previewOf).mockResolvedValue(preview)
    const onPreviewSaved = vi.fn()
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
        onPreviewSaved={onPreviewSaved}
        onDownload={vi.fn()}
        controlsRef={createRef<BoardControls>()}
      />,
    )

    act(() => vi.mocked(bindBoard).mock.calls[0]![0].onLocalChange())
    expect(fetchScene).not.toHaveBeenCalled()
    unmount()
    expect(canvas.getSceneElements()).toEqual([])
    expect(canvas.getFiles()).toEqual({})
    expect(fetchScene).toHaveBeenCalledWith('board')

    await vi.advanceTimersByTimeAsync(4000)

    expect(fetchScene).toHaveBeenCalledTimes(1)
    if (matches) {
      expect(previewOf).toHaveBeenCalledWith([element], files, expect.any(Function))
      expect(uploadPreview).toHaveBeenCalledExactlyOnceWith('board', preview, 12)
      expect(onPreviewSaved).toHaveBeenCalledTimes(1)
    } else {
      expect(previewOf).not.toHaveBeenCalled()
      expect(uploadPreview).not.toHaveBeenCalled()
      expect(onPreviewSaved).not.toHaveBeenCalled()
    }
  },
)

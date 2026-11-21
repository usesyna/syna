import { expect, it, vi } from 'vitest'
import { exportToBlob } from '@excalidraw/excalidraw'
import { previewOf } from './images'

vi.mock('@excalidraw/excalidraw', () => ({
  getNonDeletedElements: (elements: unknown[]) => elements,
  exportToBlob: vi.fn(async () => new Blob()),
}))

it('omits reference cards before computing the dimensions and pixels of a shared preview', async () => {
  const drawing = { id: 'drawing', type: 'rectangle' }
  const card = { id: 'card', type: 'embeddable', x: 9000, y: 8000 }
  await previewOf([drawing, card] as unknown as Parameters<typeof previewOf>[0], {}, () => '')
  expect(exportToBlob).toHaveBeenCalledWith(expect.objectContaining({ elements: [drawing] }))
})

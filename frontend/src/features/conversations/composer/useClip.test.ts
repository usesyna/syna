import { act, renderHook } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { clipSeconds, clipSources, useClip } from './useClip'

afterEach(() => vi.unstubAllGlobals())

const track = () => ({ stop: vi.fn(), addEventListener: vi.fn() })

function stub({ microphone = true, screen = true } = {}) {
  const picture = track()
  const sound = track()
  const tracks = [picture]
  const recorders: { state: string; ondataavailable: (event: { data: Blob }) => void }[] = []
  class Recorder {
    static isTypeSupported = (type: string) => type.startsWith('video/webm')
    state = 'inactive'
    mimeType = 'video/webm;codecs=vp9,opus'
    ondataavailable: (event: { data: Blob }) => void = () => {}
    onstop = () => {}
    constructor() {
      recorders.push(this)
    }
    start() {
      this.state = 'recording'
    }
    stop() {
      this.state = 'inactive'
      this.onstop()
    }
  }
  vi.stubGlobal('MediaRecorder', Recorder)
  const stream = {
    getTracks: () => tracks,
    getVideoTracks: () => [picture],
    getAudioTracks: () => [sound],
    addTrack: (added: typeof picture) => tracks.push(added),
  }
  vi.stubGlobal('navigator', {
    mediaDevices: {
      getUserMedia: microphone
        ? vi.fn().mockResolvedValue(stream)
        : vi.fn().mockRejectedValue(new Error('denied')),
      ...(screen ? { getDisplayMedia: vi.fn().mockResolvedValue(stream) } : {}),
    },
  })
  return { picture, sound, recorders }
}

it('knows what the browser records and how long a file may be', () => {
  vi.stubGlobal('MediaRecorder', undefined)
  expect(clipSources()).toEqual([])
  stub({ screen: false })
  expect(clipSources()).toEqual(['camera'])
  expect(clipSeconds(25 * 1024 * 1024)).toBe(141)
  expect(clipSeconds(1024 ** 3)).toBe(300)
})

it('gives a clip once finished and lets go of the camera', async () => {
  const { picture, recorders } = stub()
  const { result } = renderHook(() => useClip(1000))
  await act(() => result.current.start('camera'))
  expect(result.current.state).toBe('recording')
  act(() => recorders[0]!.ondataavailable({ data: new Blob(['a'.repeat(100)]) }))
  act(() => result.current.finish())
  expect(result.current.clip?.name).toMatch(/^clip-.*\.webm$/)
  expect(result.current.clip?.type).toBe('video/webm')
  expect(picture.stop).toHaveBeenCalled()
})

it('stops before the file outgrows an upload', async () => {
  const { recorders } = stub()
  const { result } = renderHook(() => useClip(1000))
  await act(() => result.current.start('camera'))
  act(() => recorders[0]!.ondataavailable({ data: new Blob(['a'.repeat(960)]) }))
  expect(result.current.state).toBe('done')
  expect(result.current.clip!.size).toBeLessThanOrEqual(1000)
})

it('records the screen without a microphone, and says when the camera is refused', async () => {
  stub({ microphone: false })
  const { result } = renderHook(() => useClip(1000))
  await act(() => result.current.start('screen'))
  expect([result.current.state, result.current.silent]).toEqual(['recording', true])
  act(() => result.current.reset())
  await act(() => result.current.start('camera'))
  expect([result.current.state, result.current.failed]).toEqual(['idle', 'camera'])
})

it('lets go of the screen at once when closed while the microphone is asked for', async () => {
  stub()
  const shared = track()
  const voice = track()
  let allow!: (stream: object) => void
  const asked = vi.fn(() => new Promise((resolve) => (allow = resolve)))
  vi.stubGlobal('navigator', {
    mediaDevices: {
      getDisplayMedia: async () => ({ getTracks: () => [shared], getVideoTracks: () => [shared] }),
      getUserMedia: asked,
    },
  })
  const { result, unmount } = renderHook(() => useClip(1000))
  act(() => void result.current.start('screen'))
  await vi.waitFor(() => expect(asked).toHaveBeenCalled())
  expect(shared.stop).not.toHaveBeenCalled()
  unmount()
  expect(shared.stop).toHaveBeenCalled()
  await act(async () => allow({ getTracks: () => [voice], getAudioTracks: () => [voice] }))
  expect(voice.stop).toHaveBeenCalled()
})

it('gives no clip that lost its end', async () => {
  const { recorders } = stub()
  const { result } = renderHook(() => useClip(1000))
  await act(() => result.current.start('camera'))
  act(() => recorders[0]!.ondataavailable({ data: new Blob(['a'.repeat(900)]) }))
  act(() => recorders[0]!.ondataavailable({ data: new Blob(['a'.repeat(200)]) }))
  expect([result.current.state, result.current.failed]).toEqual(['idle', 'size'])
  expect(result.current.clip).toBeNull()
})

it('gives no clip whose last piece, told while stopping, does not fit', async () => {
  const { recorders } = stub()
  const { result } = renderHook(() => useClip(1000))
  await act(() => result.current.start('camera'))
  const recorder = recorders[0]! as (typeof recorders)[number] & { stop: () => void }
  const stop = recorder.stop.bind(recorder)
  recorder.stop = () => {
    recorder.state = 'inactive'
    recorder.ondataavailable({ data: new Blob(['a'.repeat(60)]) })
    stop()
  }
  act(() => recorder.ondataavailable({ data: new Blob(['a'.repeat(960)]) }))
  expect([result.current.state, result.current.failed]).toEqual(['idle', 'size'])
})

it('is not stopped by the last piece of a clip put away', async () => {
  const { recorders } = stub()
  const { result } = renderHook(() => useClip(1000))
  await act(() => result.current.start('camera'))
  act(() => result.current.reset())
  await act(() => result.current.start('camera'))
  act(() => recorders[0]!.ondataavailable({ data: new Blob(['a'.repeat(2000)]) }))
  expect(result.current.state).toBe('recording')
})

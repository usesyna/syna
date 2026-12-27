import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useRecorder } from './useRecorder'

vi.mock('@/lib/server', () => ({ inApp: true }))

class Track {
  onmute: (() => void) | null = null
  onended: (() => void) | null = null
  stop = vi.fn()
}

class Recorder {
  static isTypeSupported = () => true
  state = 'inactive'
  mimeType = 'audio/mp4'
  ondataavailable: ((event: { data: Blob }) => void) | null = null
  onstop: (() => void) | null = null
  start() {
    this.state = 'recording'
  }
  stop() {
    this.state = 'inactive'
    this.ondataavailable?.({ data: new Blob(['said so far']) })
    this.onstop?.()
  }
}

let track: Track

beforeEach(() => {
  track = new Track()
  vi.stubGlobal('MediaRecorder', Recorder)
  vi.stubGlobal('navigator', {
    mediaDevices: { getUserMedia: () => Promise.resolve({ getTracks: () => [track] }) },
  })
})
afterEach(() => vi.unstubAllGlobals())

async function recording() {
  const onDone = vi.fn()
  const { result } = renderHook(() => useRecorder({ onDone, onError: vi.fn() }))
  await act(() => result.current.start())
  expect(result.current.state).toBe('recording')
  return { onDone, result }
}

it('keeps what was said when a call takes the microphone', async () => {
  const { onDone, result } = await recording()
  act(() => track.onmute?.())
  expect(onDone).toHaveBeenCalledExactlyOnceWith(expect.any(File), true)
  expect(result.current.state).toBe('idle')
  expect(track.stop).toHaveBeenCalled()
})

it('keeps what was said when the app goes to the background', async () => {
  const { onDone } = await recording()
  const hidden = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden')
  act(() => void document.dispatchEvent(new Event('visibilitychange')))
  hidden.mockRestore()
  expect(onDone).toHaveBeenCalledExactlyOnceWith(expect.any(File), true)
})

it('says nothing of an interruption when the person finishes', async () => {
  const { onDone, result } = await recording()
  act(() => result.current.finish())
  expect(onDone).toHaveBeenCalledExactlyOnceWith(expect.any(File), false)
})

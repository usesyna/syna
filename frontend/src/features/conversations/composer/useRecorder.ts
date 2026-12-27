import { useCallback, useEffect, useRef, useState } from 'react'
import { inApp } from '@/lib/server'

/** A recording stops by itself here: a voice message, not a meeting. */
export const MAX_SECONDS = 10 * 60

/** Enough for a voice: a phone would take four times as much. */
const BITS = 64_000

const TYPES = [
  { mime: 'audio/webm;codecs=opus', extension: 'webm' },
  { mime: 'audio/mp4', extension: 'm4a' },
  { mime: 'audio/ogg;codecs=opus', extension: 'ogg' },
]

export function canRecord(): boolean {
  return (
    typeof MediaRecorder !== 'undefined' &&
    typeof navigator !== 'undefined' &&
    Boolean(navigator.mediaDevices?.getUserMedia)
  )
}

type State = 'idle' | 'asking' | 'recording'

/**
 * Records the microphone. `finish` gives the recording to `onDone`; `cancel` drops it. When a
 * call or the lock of the screen takes the microphone, what was said until then is finished
 * and kept: `onDone` hears that it was `interrupted`.
 */
export function useRecorder({
  onDone,
  onError,
}: {
  onDone: (file: File, interrupted: boolean) => void
  onError: (error: unknown) => void
}) {
  const [state, setState] = useState<State>('idle')
  const [seconds, setSeconds] = useState(0)
  const recorder = useRef<MediaRecorder | null>(null)
  const interrupted = useRef(false)
  // Raised by every start and cancel: an answer to an earlier request is ignored.
  const attempt = useRef(0)
  const handlers = useRef({ onDone, onError })
  useEffect(() => {
    handlers.current = { onDone, onError }
  })

  const start = useCallback(async () => {
    const mine = ++attempt.current
    setState('asking')
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const release = () => stream.getTracks().forEach((track) => track.stop())
      if (mine !== attempt.current) return release()
      const type = TYPES.find((entry) => MediaRecorder.isTypeSupported(entry.mime))
      const next = new MediaRecorder(stream, { mimeType: type?.mime, audioBitsPerSecond: BITS })
      const parts: Blob[] = []
      next.ondataavailable = ({ data }) => void (data.size && parts.push(data))
      next.onstop = () => {
        release()
        if (mine !== attempt.current) return
        recorder.current = null
        setState('idle')
        if (!parts.length) return
        const mime = (next.mimeType || 'audio/webm').split(';')[0]!
        const at = new Date()
        const clock = [at.getHours(), at.getMinutes(), at.getSeconds()]
          .map((part) => String(part).padStart(2, '0'))
          .join('-')
        handlers.current.onDone(
          new File(parts, `voice-${clock}.${type?.extension ?? 'webm'}`, { type: mime }),
          interrupted.current,
        )
      }
      interrupted.current = false
      for (const track of stream.getTracks()) {
        track.onmute = track.onended = () => {
          interrupted.current = true
          if (next.state !== 'inactive') next.stop()
        }
      }
      next.start(1000)
      recorder.current = next
      setSeconds(0)
      setState('recording')
    } catch (error) {
      if (mine !== attempt.current) return
      setState('idle')
      handlers.current.onError(error)
    }
  }, [])

  const finish = useCallback(() => {
    if (recorder.current?.state === 'recording') recorder.current.stop()
  }, [])

  const cancel = useCallback(() => {
    attempt.current += 1
    if (recorder.current?.state === 'recording') recorder.current.stop()
    recorder.current = null
    setState('idle')
  }, [])

  useEffect(() => {
    if (state !== 'recording') return
    const began = Date.now()
    const timer = setInterval(() => {
      const passed = Math.floor((Date.now() - began) / 1000)
      setSeconds(passed)
      if (passed >= MAX_SECONDS) finish()
    }, 250)
    return () => clearInterval(timer)
  }, [state, finish])

  // The system stops the app in the background: a phone locked, a call answered. A tab of a
  // browser goes on recording while somebody reads another one.
  useEffect(() => {
    if (state !== 'recording' || !inApp) return
    const onHide = () => {
      if (document.visibilityState !== 'hidden') return
      interrupted.current = true
      finish()
    }
    document.addEventListener('visibilitychange', onHide)
    return () => document.removeEventListener('visibilitychange', onHide)
  }, [state, finish])

  // Leaving the conversation lets go of the microphone.
  useEffect(() => cancel, [cancel])

  return { state, seconds, start, finish, cancel }
}

export function clock(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`
}

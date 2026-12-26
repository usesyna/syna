import { useCallback, useEffect, useRef, useState } from 'react'

/** A clip shows something; it is not the recording of a meeting. */
const MOST_SECONDS = 5 * 60
const VIDEO_BITS = 1_200_000
const AUDIO_BITS = 64_000
/** The recorder writes a little more than it is asked to: the end must still fit. */
const ROOM = 0.85

// MP4 first: every browser plays it, while not all of them play WebM.
const TYPES = [
  'video/mp4;codecs=avc1.42E01F,mp4a.40.2',
  'video/webm;codecs=vp9,opus',
  'video/webm;codecs=vp8,opus',
  'video/webm',
]

export type ClipSource = 'camera' | 'screen'

/** What this browser can record. Neither works on a page that is not served over HTTPS. */
export function clipSources(): ClipSource[] {
  const devices = typeof navigator === 'undefined' ? undefined : navigator.mediaDevices
  if (typeof MediaRecorder === 'undefined' || !devices) return []
  return [
    ...(typeof devices.getUserMedia === 'function' ? (['camera'] as const) : []),
    ...(typeof devices.getDisplayMedia === 'function' ? (['screen'] as const) : []),
  ]
}

/** How long a clip may last for its file to fit in one upload. */
export function clipSeconds(maxBytes: number): number {
  return Math.max(
    5,
    Math.min(MOST_SECONDS, Math.floor((maxBytes * 8 * ROOM) / (VIDEO_BITS + AUDIO_BITS))),
  )
}

/** Opens what is recorded. Each stream is handed to `hold` as soon as the browser gives it. */
async function open(
  source: ClipSource,
  hold: (stream: MediaStream) => void,
): Promise<{ stream: MediaStream; silent: boolean }> {
  if (source === 'camera') {
    const video = { width: { ideal: 1280 }, height: { ideal: 720 } }
    const stream = await navigator.mediaDevices.getUserMedia({ video, audio: true })
    hold(stream)
    return { stream, silent: false }
  }
  const stream = await navigator.mediaDevices.getDisplayMedia({
    video: { frameRate: { ideal: 15 } },
    audio: false,
  })
  hold(stream)
  try {
    // The voice of who explains. Without a microphone the screen is recorded all the same.
    const voice = await navigator.mediaDevices.getUserMedia({ audio: true })
    hold(voice)
    voice.getAudioTracks().forEach((track) => stream.addTrack(track))
    return { stream, silent: false }
  } catch {
    return { stream, silent: true }
  }
}

type State = 'idle' | 'asking' | 'recording' | 'done'

/** Records the camera or the screen with the microphone, up to what one upload may hold. */
export function useClip(maxBytes: number) {
  const [state, setState] = useState<State>('idle')
  const [seconds, setSeconds] = useState(0)
  const [failed, setFailed] = useState<ClipSource | 'size' | null>(null)
  const [silent, setSilent] = useState(false)
  const [stream, setStream] = useState<MediaStream | null>(null)
  const [clip, setClip] = useState<File | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  // Raised by every start and reset: an answer to an earlier request is ignored.
  const attempt = useRef(0)
  // Stops the camera, the screen and the microphone of the current attempt.
  const letGo = useRef<() => void>(() => {})
  const most = clipSeconds(maxBytes)

  const finish = useCallback(() => {
    if (recorder.current?.state === 'recording') recorder.current.stop()
  }, [])

  const start = useCallback(
    async (source: ClipSource) => {
      const mine = ++attempt.current
      letGo.current()
      setFailed(null)
      setClip(null)
      setState('asking')
      const held: MediaStream[] = []
      const release = () =>
        held.forEach((stream) => stream.getTracks().forEach((track) => track.stop()))
      letGo.current = release
      try {
        const found = await open(source, (stream) => {
          held.push(stream)
          if (mine !== attempt.current) release()
        })
        const opened = found.stream
        if (mine !== attempt.current) return release()
        const mimeType = TYPES.find((type) => MediaRecorder.isTypeSupported(type))
        const next = new MediaRecorder(opened, {
          mimeType,
          videoBitsPerSecond: VIDEO_BITS,
          audioBitsPerSecond: AUDIO_BITS,
        })
        const parts: Blob[] = []
        let bytes = 0
        // Without one of its pieces a file may not play, or ends early without a word.
        let lost = false
        next.ondataavailable = ({ data }) => {
          // The last piece of a clip put away must not stop the one after it.
          if (!data.size || mine !== attempt.current) return
          if (lost || bytes + data.size > maxBytes) {
            lost = true
            return finish()
          }
          bytes += data.size
          parts.push(data)
          // Whatever the browser made of the quality asked for, the file has to fit.
          if (bytes > maxBytes * 0.95) finish()
        }
        next.onstop = () => {
          release()
          if (mine !== attempt.current) return
          recorder.current = null
          setStream(null)
          if (lost || !parts.length) {
            setState('idle')
            setFailed(lost ? 'size' : source)
            return
          }
          const type = (next.mimeType || mimeType || 'video/webm').split(';')[0]!
          const at = new Date()
          const time = [at.getHours(), at.getMinutes(), at.getSeconds()]
            .map((part) => String(part).padStart(2, '0'))
            .join('-')
          setClip(
            new File(parts, `clip-${time}.${type === 'video/mp4' ? 'mp4' : 'webm'}`, { type }),
          )
          setState('done')
        }
        // "Stop sharing" in the browser ends the clip.
        opened.getVideoTracks()[0]?.addEventListener('ended', () => {
          if (mine === attempt.current) finish()
        })
        next.start(1000)
        recorder.current = next
        setSilent(found.silent)
        setSeconds(0)
        setStream(opened)
        setState('recording')
      } catch {
        release()
        if (mine !== attempt.current) return
        setState('idle')
        setFailed(source)
      }
    },
    [finish, maxBytes],
  )

  const reset = useCallback(() => {
    attempt.current += 1
    finish()
    letGo.current()
    recorder.current = null
    setStream(null)
    setClip(null)
    setState('idle')
  }, [finish])

  useEffect(() => {
    if (state !== 'recording') return
    const began = Date.now()
    const timer = setInterval(() => {
      const passed = Math.floor((Date.now() - began) / 1000)
      setSeconds(passed)
      if (passed >= most) finish()
    }, 250)
    return () => clearInterval(timer)
  }, [state, most, finish])

  // Closing the window lets go of the camera and of the screen.
  useEffect(
    () => () => {
      attempt.current += 1
      finish()
      letGo.current()
    },
    [finish],
  )

  return { state, seconds, most, failed, silent, stream, clip, start, finish, reset }
}

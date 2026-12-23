import { CircleAlert, LoaderCircle, Pause, Play } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { attachmentUrl } from '../api'
import type { Attachment } from '../api'
import { BARS, clock, readWave } from './waveform'

// Fetched as soon as they are seen, for their wave; longer recordings wait for Play.
const FETCH_UP_TO = 3 * 1024 * 1024
const SPEEDS = [1, 1.5, 2] as const
const FLAT = Array.from({ length: BARS }, () => 0)

// One recording plays at a time, wherever it is in the page.
let playingNow: HTMLAudioElement | null = null

/** A voice message: play, its wave to move along, how long it is and how fast it plays. */
export function VoicePlayer({
  conversationId,
  file,
}: {
  conversationId: string
  file: Attachment
}) {
  const { t } = useTranslation('conversations')
  const box = useRef<HTMLDivElement>(null)
  const audio = useRef<HTMLAudioElement>(null)
  const loading = useRef<Promise<void> | null>(null)
  const source = useRef<string | null>(null)
  const [ready, setReady] = useState(false)
  const [peaks, setPeaks] = useState<number[]>(FLAT)
  const [duration, setDuration] = useState(0)
  const [at, setAt] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [waiting, setWaiting] = useState(false)
  const [failed, setFailed] = useState(false)
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>(1)

  useEffect(
    () => () => {
      if (source.current) URL.revokeObjectURL(source.current)
      source.current = null
      loading.current = null
    },
    [],
  )

  // The server sends files to be saved, never to be run by the page: the bytes are fetched
  // and played from memory.
  const load = useCallback(() => {
    loading.current ??= (async () => {
      const response = await fetch(attachmentUrl(conversationId, file.id))
      if (!response.ok) throw new Error(String(response.status))
      const bytes = await response.arrayBuffer()
      const wave = await readWave(bytes)
      if (wave) {
        if (wave.peaks.length) setPeaks(wave.peaks)
        setDuration(wave.duration)
      }
      // Gone from the page in the meantime.
      if (!audio.current) return
      source.current = URL.createObjectURL(new Blob([bytes], { type: file.content_type }))
      audio.current.src = source.current
      setReady(true)
    })().catch((error: unknown) => {
      loading.current = null
      throw error
    })
    return loading.current
  }, [conversationId, file.id, file.content_type])

  useEffect(() => {
    if (file.size_bytes > FETCH_UP_TO || typeof IntersectionObserver === 'undefined') return
    const seen = new IntersectionObserver((entries) => {
      if (!entries.some((entry) => entry.isIntersecting)) return
      seen.disconnect()
      // Play tries again, and says so if it fails.
      load().catch(() => undefined)
    })
    seen.observe(box.current!)
    return () => seen.disconnect()
  }, [file.size_bytes, load])

  useEffect(() => {
    if (!playing) return
    let frame = requestAnimationFrame(function follow() {
      if (audio.current) setAt(audio.current.currentTime)
      frame = requestAnimationFrame(follow)
    })
    return () => cancelAnimationFrame(frame)
  }, [playing])

  async function start() {
    const player = audio.current
    if (!player) return
    if (playingNow && playingNow !== player) playingNow.pause()
    playingNow = player
    player.playbackRate = speed
    try {
      await player.play()
    } catch (error) {
      // Paused again before it started.
      if (!(error instanceof DOMException && error.name === 'AbortError')) setFailed(true)
    }
  }

  function toggle() {
    setFailed(false)
    if (playing) return audio.current?.pause()
    // Pressed before the recording arrived: it plays as soon as it is there.
    setWaiting(true)
    load()
      .then(start, () => setFailed(true))
      .finally(() => setWaiting(false))
  }

  function move(to: number) {
    setAt(to)
    if (audio.current && ready) audio.current.currentTime = to
  }

  const share = duration ? Math.min(at / duration, 1) : 0
  const name = t('voice.title')
  return (
    <div ref={box} role="group" aria-label={name} className="grid gap-1">
      <div className="flex items-center gap-3">
        <button
          type="button"
          aria-label={t(playing ? 'voice.pause' : 'voice.listen')}
          aria-busy={waiting || undefined}
          onClick={toggle}
          className="grid size-10 shrink-0 cursor-pointer place-items-center rounded-full bg-secondary text-on-secondary transition-colors duration-(--duration-fast) hover:bg-secondary-hover focus-visible:shadow-focus focus-visible:outline-none"
        >
          {waiting ? (
            <LoaderCircle aria-hidden className="size-5 animate-spin" />
          ) : playing ? (
            <Pause aria-hidden className="size-5 fill-current" strokeWidth={0} />
          ) : (
            <Play aria-hidden className="ml-0.5 size-5 fill-current" strokeWidth={0} />
          )}
        </button>
        <div className="relative h-9 min-w-0 flex-1 rounded-sm has-focus-visible:shadow-focus">
          <div aria-hidden className="flex h-full items-center gap-[2px]">
            {peaks.map((peak, bar) => (
              <span
                key={bar}
                className={cn(
                  'min-w-0 flex-1 rounded-full transition-[height] duration-(--duration-base)',
                  (bar + 0.5) / peaks.length <= share ? 'bg-secondary' : 'bg-border-control',
                )}
                style={{ height: `${Math.max(peak * 100, 10)}%` }}
              />
            ))}
          </div>
          <span
            aria-hidden
            className="pointer-events-none absolute top-1/2 size-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-secondary"
            style={{ left: `${share * 100}%` }}
          />
          <input
            type="range"
            min={0}
            max={duration || 1}
            step={0.01}
            value={Math.min(at, duration || 1)}
            disabled={!ready || !duration}
            aria-label={t('voice.position')}
            aria-valuetext={t('voice.positionOf', { at: clock(at), length: clock(duration) })}
            onChange={(event) => move(event.target.valueAsNumber)}
            className="absolute inset-0 m-0 size-full cursor-pointer opacity-0 disabled:cursor-default"
          />
        </div>
        <button
          type="button"
          aria-label={t('voice.speed', { speed: speed.toLocaleString() })}
          onClick={() => {
            const next = SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length]!
            setSpeed(next)
            if (audio.current) audio.current.playbackRate = next
          }}
          className="h-6 w-11 shrink-0 cursor-pointer rounded-full bg-secondary-soft text-xs font-semibold text-secondary-text tabular-nums focus-visible:shadow-focus focus-visible:outline-none"
        >
          {speed.toLocaleString()}×
        </button>
      </div>
      <span className="pl-13 text-xs text-fg-subtle tabular-nums">
        {duration ? clock(playing || at > 0 ? at : duration) : ' '}
      </span>
      <audio
        ref={audio}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => {
          setPlaying(false)
          move(0)
        }}
        onDurationChange={(event) => {
          // The length of a recording made in a browser is often missing from its file.
          const length = event.currentTarget.duration
          if (Number.isFinite(length)) setDuration((known) => known || length)
        }}
      />
      {failed ? (
        <p role="alert" className="flex items-center gap-1.5 text-xs text-danger-text">
          <CircleAlert aria-hidden className="size-3.5" />
          {t('voice.playFailed')}
        </p>
      ) : null}
    </div>
  )
}

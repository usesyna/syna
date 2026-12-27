import { Check, Mic, X } from 'lucide-react'
import { useEffect } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { inApp } from '@/lib/server'
import { useToast } from '@/lib/toast'
import { canRecord, clock, useRecorder } from './useRecorder'

/**
 * Records a voice message, which joins the files of the message being written. `start` draws
 * the button in place of the usual one.
 */
export function VoiceButton({
  onRecorded,
  onRecording,
  start,
  begin,
}: {
  onRecorded: (file: File) => void
  /** Told when a recording begins and ends. */
  onRecording?: (recording: boolean) => void
  start?: (record: () => void, disabled: boolean) => ReactNode
  /** Records at once, each time it is another one. */
  begin?: object | null
}) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const recorder = useRecorder({
    onDone: (file, interrupted) => {
      onRecorded(file)
      // Said when they are back, or nobody would read it.
      if (interrupted)
        whenVisible(() =>
          notify({ title: t('voice.stopped'), description: t('voice.stoppedHelp') }),
        )
    },
    onError: () =>
      notify({
        tone: 'error',
        title: t('voice.refused'),
        description: t(inApp ? 'voice.refusedApp' : 'voice.refusedHelp'),
      }),
  })
  const recording = recorder.state === 'recording'
  // From the moment it asks for the microphone: what is said next has to find its place.
  const busy = recorder.state !== 'idle'
  useEffect(() => onRecording?.(busy), [busy, onRecording])
  const record = recorder.start
  useEffect(() => {
    if (begin && canRecord()) void record()
  }, [begin, record])
  if (!canRecord()) return null
  if (!recording) {
    if (start) return start(() => void recorder.start(), recorder.state === 'asking')
    return (
      <IconButton
        label={t('voice.record')}
        icon={<Mic aria-hidden />}
        disabled={recorder.state === 'asking'}
        onClick={() => void recorder.start()}
      />
    )
  }
  return (
    <span
      data-recording
      className="peer inline-flex items-center gap-1 rounded-full bg-danger-soft pl-2.5 text-xs text-danger-text"
    >
      <span aria-hidden className="size-2 rounded-full bg-danger motion-safe:animate-pulse" />
      <span role="timer" aria-label={t('voice.recording')} className="tabular-nums">
        {clock(recorder.seconds)}
      </span>
      <IconButton
        size="sm"
        label={t('voice.discard')}
        icon={<X aria-hidden />}
        onClick={recorder.cancel}
      />
      <IconButton
        size="sm"
        label={t('voice.finish')}
        icon={<Check aria-hidden />}
        onClick={recorder.finish}
      />
    </span>
  )
}

function whenVisible(then: () => void) {
  if (document.visibilityState !== 'hidden') return then()
  document.addEventListener('visibilitychange', () => whenVisible(then), { once: true })
}

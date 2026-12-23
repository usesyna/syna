import { Check, Mic, X } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { useToast } from '@/lib/toast'
import { canRecord, clock, useRecorder } from './useRecorder'

/** Records a voice message, which joins the files of the message being written. */
export function VoiceButton({ onRecorded }: { onRecorded: (file: File) => void }) {
  const { t } = useTranslation('conversations')
  const notify = useToast()
  const recorder = useRecorder({
    onDone: onRecorded,
    onError: () =>
      notify({ tone: 'error', title: t('voice.refused'), description: t('voice.refusedHelp') }),
  })
  if (!canRecord()) return null
  if (recorder.state !== 'recording') {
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
    <span className="inline-flex items-center gap-1 rounded-full bg-danger-soft pl-2.5 text-xs text-danger-text">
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

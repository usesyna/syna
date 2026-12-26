import { Camera, MonitorUp, Square } from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { clipSources, useClip } from './useClip'
import { clock } from './useRecorder'

const touch = 'max-[760px]:h-11'

/** Records the camera or the screen, shows the clip, and gives it to the message being written. */
export function ClipDialog({
  maxBytes,
  onClip,
  onClose,
}: {
  maxBytes: number
  onClip: (file: File) => void
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const { t: common } = useTranslation()
  const recorder = useClip(maxBytes)
  const { state, stream, clip, failed } = recorder
  const sources = clipSources()
  const live = useRef<HTMLVideoElement>(null)
  useEffect(() => {
    if (live.current) live.current.srcObject = stream
  }, [stream])
  const preview = useMemo(() => (clip ? URL.createObjectURL(clip) : null), [clip])
  useEffect(
    () => () => {
      if (preview) URL.revokeObjectURL(preview)
    },
    [preview],
  )
  const picture = 'aspect-video w-full rounded-md bg-black object-contain'
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent
        className="w-140"
        aria-describedby={undefined}
        // A click beside the window must not throw a recording away.
        onInteractOutside={(event) => state !== 'idle' && event.preventDefault()}
      >
        <DialogHeader title={t('clip.title')} />
        <DialogBody className="grid gap-3 space-y-0 text-fg">
          {state === 'recording' ? (
            <>
              <video ref={live} autoPlay muted playsInline className={picture} />
              <p className="flex flex-wrap items-center gap-2 text-sm">
                <span
                  aria-hidden
                  className="size-2 rounded-full bg-danger motion-safe:animate-pulse"
                />
                <span role="timer" aria-label={t('voice.recording')} className="tabular-nums">
                  {clock(recorder.seconds)} / {clock(recorder.most)}
                </span>
                {recorder.silent ? <span className="text-fg-muted">{t('clip.silent')}</span> : null}
              </p>
            </>
          ) : preview ? (
            <video
              controls
              playsInline
              src={preview}
              aria-label={t('clip.preview')}
              className={picture}
            />
          ) : sources.length ? (
            <>
              <div className="grid gap-2 sm:grid-cols-2">
                {sources.map((source) => {
                  const Icon = source === 'camera' ? Camera : MonitorUp
                  return (
                    <Button
                      key={source}
                      className="h-11 justify-start"
                      disabled={state === 'asking'}
                      onClick={() => void recorder.start(source)}
                    >
                      <Icon aria-hidden />
                      {t(`clip.${source}`)}
                    </Button>
                  )
                })}
              </div>
              {failed ? (
                <p role="alert" className="text-sm text-danger-text">
                  {t(`clip.refused.${failed}`)}
                </p>
              ) : null}
              <p className="text-sm text-fg-muted">
                {t('clip.help', { time: clock(recorder.most) })}
                {sources.includes('screen') ? null : ` ${t('clip.noScreen')}`}
              </p>
            </>
          ) : (
            <p role="alert" className="text-sm">
              {t('clip.unsupported')}
            </p>
          )}
        </DialogBody>
        <DialogFooter>
          {state === 'recording' ? (
            <Button variant="primary" className={touch} onClick={recorder.finish}>
              <Square aria-hidden />
              {t('clip.stop')}
            </Button>
          ) : clip ? (
            <>
              <Button variant="ghost" className={touch} onClick={recorder.reset}>
                {t('clip.again')}
              </Button>
              <Button
                variant="primary"
                className={touch}
                onClick={() => {
                  onClip(clip)
                  onClose()
                }}
              >
                {t('clip.use')}
              </Button>
            </>
          ) : (
            <DialogClose asChild>
              <Button variant="ghost" className={touch}>
                {common('ui.cancel')}
              </Button>
            </DialogClose>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

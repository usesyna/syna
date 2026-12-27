import { Camera, Image, Link2, Mic, Paperclip, X } from 'lucide-react'
import { useEffect, useId, useRef } from 'react'
import type { ReactNode, Ref } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { iconXs } from '@/components/ui/icon'
import { VoiceButton } from '@/features/conversations/composer/VoiceButton'
import { voiceName } from '@/features/conversations/voiceName'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { kindOfName } from '@/features/files/limits'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import { phone } from '@/lib/server'
import type { Begin } from './events'

/** The files a capture will have, each with a way to leave it out. */
export function CaptureFiles({
  files,
  onRemove,
}: {
  files: File[]
  onRemove: (file: File) => void
}) {
  const { t } = useTranslation('capture')
  if (!files.length) return null
  return (
    <ul aria-label={t('files')} className="grid grid-cols-2 gap-2">
      {files.map((file, index) => (
        <CaptureFile key={`${index}-${file.name}`} file={file} onRemove={() => onRemove(file)} />
      ))}
    </ul>
  )
}

function CaptureFile({ file, onRemove }: { file: File; onRemove: () => void }) {
  const { t, i18n } = useTranslation('capture')
  const recorded = voiceName(file.name, file.type)
  return (
    <li
      className={cn(
        'relative flex h-16 min-w-0 items-center gap-2.5 overflow-hidden rounded-md border border-border bg-subtle pr-10',
        recorded && 'col-span-2',
      )}
    >
      {file.type.startsWith('image/') ? (
        <Picture file={file} />
      ) : recorded ? (
        <Mic aria-hidden className="ml-3 size-4 shrink-0 text-secondary-text" />
      ) : (
        <FileKindIcon kind={kindOfName(file.name)} className="ml-3 shrink-0 text-fg-subtle" />
      )}
      <span className="min-w-0 text-xs leading-snug">
        <span className="block truncate font-medium text-fg">{recorded ?? file.name}</span>
        <span className="block truncate text-fg-subtle">
          {formatBytes(file.size, i18n.language)}
        </span>
      </span>
      <button
        type="button"
        aria-label={t('removeFile', { name: recorded ?? file.name })}
        onClick={onRemove}
        className="absolute inset-y-0 right-0 grid w-10 cursor-pointer place-items-center text-fg-subtle outline-none hover:text-fg focus-visible:shadow-focus"
      >
        <X aria-hidden className={iconXs} />
      </button>
    </li>
  )
}

/** A picture just chosen. Its address is given back once it is no longer shown. */
function Picture({ file }: { file: File }) {
  const image = useRef<HTMLImageElement>(null)
  useEffect(() => {
    const address = URL.createObjectURL(file)
    if (image.current) image.current.src = address
    return () => URL.revokeObjectURL(address)
  }, [file])
  return <img ref={image} alt="" className="h-full w-16 shrink-0 object-cover" />
}

interface FaceProps {
  icon: ReactNode
  label: string
  touch: boolean
  disabled?: boolean
  onClick: () => void
  ref?: Ref<HTMLButtonElement>
}

function Face({ icon, label, touch, disabled, onClick, ref }: FaceProps) {
  return (
    <Button
      ref={ref}
      variant={touch ? 'ghost' : 'secondary'}
      size={touch ? 'md' : 'sm'}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        touch &&
          'h-13 min-w-11 flex-1 flex-col gap-1.5 px-1 text-xs text-secondary-text [&>svg]:m-0! [&>svg]:size-5',
      )}
    >
      {icon}
      {label}
    </Button>
  )
}

/** What can be added: on a phone also from its camera and its photos, each under a finger. */
export function AddToCapture({
  touch,
  full,
  onFiles,
  onVoice,
  recording,
  onRecording,
  onLink,
  begin,
}: {
  touch: boolean
  begin?: Begin | null
  /** There is no room for another file. */
  full: boolean
  onFiles: (files: File[]) => void
  onVoice: (file: File) => void
  /** Nothing else is added meanwhile. */
  recording: boolean
  onRecording: (recording: boolean) => void
  /** Shows the field of the link, where it is not there already. */
  onLink?: () => void
}) {
  const { t } = useTranslation('capture')
  const choice = { touch, disabled: full, onFiles }
  return (
    <div
      role="group"
      aria-label={t('add.label')}
      className={cn('flex flex-wrap items-center gap-2', touch && 'min-h-13 justify-center')}
    >
      {touch && !recording ? (
        <>
          <Choose
            {...choice}
            accept="image/*"
            camera
            begin={begin?.what === 'photo' ? begin : null}
            icon={<Camera aria-hidden />}
            label={t('add.photo')}
          />
          <Choose
            {...choice}
            accept="image/*,video/*"
            icon={<Image aria-hidden />}
            label={t('add.library')}
          />
        </>
      ) : null}
      <VoiceButton
        onRecorded={onVoice}
        onRecording={onRecording}
        begin={begin?.what === 'voice' ? begin : null}
        start={(record, disabled) => (
          <Face
            touch={touch}
            icon={<Mic aria-hidden />}
            label={t('add.voice')}
            disabled={disabled || full}
            onClick={record}
          />
        )}
      />
      {recording ? null : (
        <Choose {...choice} icon={<Paperclip aria-hidden />} label={t('add.file')} />
      )}
      {onLink && !recording ? (
        <Face touch={touch} icon={<Link2 aria-hidden />} label={t('form.url')} onClick={onLink} />
      ) : null}
    </div>
  )
}

/** A button that opens the camera, the photos or the files. */
function Choose({
  accept,
  camera,
  begin,
  onFiles,
  ...face
}: Omit<FaceProps, 'onClick' | 'ref'> & {
  accept?: string
  camera?: boolean
  begin?: Begin | null
  onFiles: (files: File[]) => void
}) {
  const id = useId()
  const input = useRef<HTMLInputElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!begin) return
    button.current?.focus()
    void phone().press({ id })
  }, [begin, id])
  return (
    <>
      <input
        ref={input}
        id={id}
        type="file"
        hidden
        disabled={face.disabled}
        accept={accept}
        capture={camera ? 'environment' : undefined}
        multiple={!camera}
        onChange={(event) => {
          onFiles([...(event.target.files ?? [])])
          event.target.value = ''
        }}
      />
      <Face {...face} ref={button} onClick={() => input.current?.click()} />
    </>
  )
}

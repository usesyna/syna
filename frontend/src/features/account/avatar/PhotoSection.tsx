import { Camera } from 'lucide-react'
import { useRef, useState } from 'react'
import type { DragEvent } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import { isApiError } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { User } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { AccountSection } from '../Section'
import { PHOTO_LIMITS, SOURCE_MAX_BYTES, useRemovePhoto, useSetPhoto } from './api'
import { CropDialog } from './CropDialog'
import type { Crop } from './crop'
import { decodeImage, encodeCrop } from './encode'

/** What went wrong with a photo, in a sentence that says what to do. */
export function photoProblem(error: unknown, t: TFunction<'account'>): string {
  if (isApiError(error, 429)) {
    return t('photo.errors.throttled', { seconds: error.retryAfter ?? 30 })
  }
  if (isApiError(error, 413)) return t('photo.errors.tooLarge', { kb: PHOTO_LIMITS.bytes / 1024 })
  if (isApiError(error)) {
    switch (error.code) {
      case 'avatar.invalid_image':
        return t('photo.errors.invalidImage')
      case 'avatar.too_many_pixels':
        return t('photo.errors.tooManyPixels', { pixels: PHOTO_LIMITS.pixels })
    }
  }
  return errorMessage(error)
}

/** Account, Profile: the person's photo, set by choosing or dropping an image and framing it. */
export function PhotoSection({ user }: { user: User }) {
  const { t } = useTranslation('account')
  const notify = useToast()
  const input = useRef<HTMLInputElement>(null)
  const [chosen, setChosen] = useState<HTMLImageElement | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [dragging, setDragging] = useState(false)
  const save = useSetPhoto(user.id)
  const remove = useRemovePhoto(user.id)
  const restore = useSetPhoto(user.id)
  const photo = user.avatar_url ?? null

  async function open(file: File | undefined) {
    setProblem(null)
    save.reset()
    if (!file) return
    if (file.size > SOURCE_MAX_BYTES) {
      setProblem(t('photo.errors.sourceTooLarge', { mb: SOURCE_MAX_BYTES / 1024 / 1024 }))
      return
    }
    try {
      setChosen(await decodeImage(file))
    } catch {
      setProblem(t('photo.errors.invalidImage'))
    }
  }

  function close() {
    if (chosen) URL.revokeObjectURL(chosen.src)
    setChosen(null)
    save.reset()
  }

  async function keep(crop: Crop) {
    if (!chosen) return
    let blob: Blob
    try {
      blob = await encodeCrop(chosen, crop)
    } catch {
      close()
      setProblem(t('photo.errors.invalidImage'))
      return
    }
    save.mutate(blob, {
      onSuccess: () => {
        close()
        notify({ title: t('photo.saved') })
      },
    })
  }

  async function removePhoto() {
    setProblem(null)
    // Kept in the page, so that Undo puts the same photo back.
    const previous = photo
      ? await fetch(photo, { credentials: 'include' })
          .then((response) => (response.ok ? response.blob() : null))
          .catch(() => null)
      : null
    remove.mutate(undefined, {
      onSuccess: () =>
        notify({
          title: t('photo.removed'),
          action: previous
            ? { label: t('photo.undo'), onClick: () => restore.mutate(previous) }
            : undefined,
        }),
      onError: (error) => setProblem(photoProblem(error, t)),
    })
  }

  function onDrop(event: DragEvent) {
    event.preventDefault()
    setDragging(false)
    void open(event.dataTransfer.files[0])
  }

  const pick = () => input.current?.click()
  const action = photo ? t('photo.change') : t('photo.upload')

  return (
    <AccountSection title={t('photo.title')} lead={t('photo.lead')}>
      <div className="grid max-w-96 gap-4">
        <div
          onDragOver={(event) => {
            if (!event.dataTransfer.types.includes('Files')) return
            event.preventDefault()
            setDragging(true)
          }}
          onDragLeave={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null))
              setDragging(false)
          }}
          onDrop={onDrop}
          className={cn(
            '-m-3 flex items-center gap-5 rounded-lg p-3 outline-2 outline-transparent transition-colors outline-dashed',
            dragging && 'bg-glass-accent outline-secondary',
          )}
        >
          <button
            type="button"
            onClick={pick}
            aria-label={action}
            className="press relative shrink-0 rounded-full focus-visible:shadow-focus focus-visible:outline-none"
          >
            <Avatar
              name={user.name}
              photo={photo}
              size="lg"
              decorative
              className="[--avatar-size:6rem]"
            />
            <span
              aria-hidden
              className="absolute right-0 bottom-0 grid size-7 place-items-center rounded-full border border-border bg-raised text-fg-muted shadow-control"
            >
              <Camera className="size-3.5" />
            </span>
          </button>
          <div className="grid min-w-0 gap-2">
            <p className="text-xs text-fg-subtle" aria-live="polite">
              {dragging ? t('photo.drop') : t('photo.help')}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" onClick={pick}>
                {action}
              </Button>
              {photo ? (
                <Button
                  size="sm"
                  variant="ghost"
                  loading={remove.isPending}
                  onClick={() => void removePhoto()}
                >
                  {t('photo.remove')}
                </Button>
              ) : null}
            </div>
          </div>
        </div>
        {problem ? <FormAlert>{problem}</FormAlert> : null}
        <input
          ref={input}
          type="file"
          accept="image/png,image/jpeg,image/webp,image/*"
          tabIndex={-1}
          aria-hidden
          className="sr-only"
          onChange={(event) => {
            void open(event.target.files?.[0])
            event.target.value = ''
          }}
        />
      </div>
      {chosen ? (
        <CropDialog
          image={chosen}
          saving={save.isPending}
          problem={save.isError ? photoProblem(save.error, t) : null}
          onSave={(crop) => void keep(crop)}
          onCancel={close}
        />
      ) : null}
    </AccountSection>
  )
}

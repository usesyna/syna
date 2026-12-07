import { ImagePlus, Move, Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { KeyboardEvent, PointerEvent as ReactPointerEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { Button, IconButton } from '@/components/ui/Button'
import { useMenuReturnFocus } from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import { useUpdatePage, useUploadCover } from '../api'
import type { CoverToken, PageOut } from '../api'
import { COVER_TOKENS, coverBackground } from '../coverTokens'
import { attachmentUrl } from './upload'

// What the server takes as the image of a cover.
const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']
// One press of an arrow key moves the image this far, in points of the frame.
const STEP = 5
const clamp = (value: number) => Math.min(100, Math.max(0, Math.round(value)))

function useCoverActions(page: PageOut) {
  const { t } = useTranslation('pages')
  const notify = useToast()
  const update = useUpdatePage()
  const upload = useUploadCover(page.id)
  const failed = (error: unknown) =>
    notify({ tone: 'error', title: t('cover.failed'), description: errorMessage(error) })
  return {
    busy: update.isPending,
    uploading: upload.isPending,
    setToken: (token: CoverToken, done?: () => void) =>
      update.mutate(
        { pageId: page.id, cover: { token } },
        { onError: failed, onSuccess: () => done?.() },
      ),
    remove: (done?: () => void) =>
      update.mutate(
        { pageId: page.id, cover: null },
        { onError: failed, onSuccess: () => done?.() },
      ),
    move: (offset: number, done?: () => void) =>
      update.mutate(
        { pageId: page.id, cover: { offset } },
        { onError: failed, onSuccess: () => done?.() },
      ),
    upload: (file: File, done?: () => void) => {
      if (!IMAGE_TYPES.includes(file.type)) {
        notify({ tone: 'error', title: t('cover.notImage') })
        return
      }
      upload.mutate(file, { onError: failed, onSuccess: () => done?.() })
    },
  }
}

/**
 * Chooses the cover of a page: a built-in colour or an uploaded image, or takes it away.
 * Opened from the button that is its trigger, or from outside with `open`.
 */
export function CoverPicker({
  page,
  open,
  onOpenChange,
  children,
}: {
  page: PageOut
  open: boolean
  onOpenChange: (open: boolean) => void
  children: ReactNode
}) {
  const { t } = useTranslation('pages')
  const actions = useCoverActions(page)
  const input = useRef<HTMLInputElement>(null)
  // Opened from the page's menu, it gives the focus back to the menu's button.
  const returnFocus = useMenuReturnFocus()
  const close = () => onOpenChange(false)
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent
        className="grid w-64 gap-3"
        onCloseAutoFocus={(event) => returnFocus?.(event)}
      >
        <div role="group" aria-label={t('cover.colours')} className="grid grid-cols-6 gap-1.5">
          {COVER_TOKENS.map((token) => (
            <button
              key={token}
              type="button"
              aria-label={t(`cover.tokens.${token}`)}
              title={t(`cover.tokens.${token}`)}
              aria-pressed={page.cover?.token === token}
              onClick={() => actions.setToken(token, close)}
              style={{ background: coverBackground(token) }}
              className={cn(
                'h-8 cursor-pointer rounded-sm border border-border-strong transition-shadow duration-(--duration-fast)',
                'hover:border-border-control focus-visible:shadow-focus focus-visible:outline-none',
                'aria-pressed:border-fg aria-pressed:shadow-focus',
              )}
            />
          ))}
        </div>
        <div className="grid gap-1">
          <Button size="sm" loading={actions.uploading} onClick={() => input.current?.click()}>
            <ImagePlus aria-hidden className={iconSm} />
            {t('cover.upload')}
          </Button>
          <p className="text-xs text-fg-subtle">{t('cover.uploadHelp')}</p>
          <input
            ref={input}
            type="file"
            accept={IMAGE_TYPES.join(',')}
            tabIndex={-1}
            aria-hidden
            className="sr-only"
            onChange={(event) => {
              const file = event.target.files?.[0]
              event.target.value = ''
              if (file) actions.upload(file, close)
            }}
          />
        </div>
        {page.cover ? (
          <Button size="sm" variant="ghost" onClick={() => actions.remove(close)}>
            <Trash2 aria-hidden className={iconSm} />
            {t('cover.remove')}
          </Button>
        ) : null}
      </PopoverContent>
    </Popover>
  )
}

/**
 * The cover above the title of a page. Editors change it from the buttons on its corner,
 * which stay out of the way until the cover is pointed at or focused, and slide the image
 * in its frame with the pointer or the arrow keys.
 */
export function PageCover({
  page,
  canEdit,
  open,
  onOpenChange,
}: {
  page: PageOut
  canEdit: boolean
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('pages')
  const actions = useCoverActions(page)
  const [draft, setDraft] = useState<number | null>(null)
  // An image the browser could not load shows as the plain frame.
  const [broken, setBroken] = useState<string | null>(null)
  const frame = useRef<HTMLDivElement>(null)
  const slider = useRef<HTMLDivElement>(null)
  const drag = useRef<{ y: number; offset: number } | null>(null)
  const repositioning = draft !== null
  // Moving the image starts with the keys: the slider takes the focus.
  useEffect(() => {
    if (repositioning) slider.current?.focus()
  }, [repositioning])
  const cover = page.cover
  if (!cover) return null

  const imageId = cover.kind === 'image' ? cover.attachment_id : null
  const offset = draft ?? cover.offset

  const stop = () => {
    drag.current = null
    setDraft(null)
  }
  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    event.currentTarget.setPointerCapture(event.pointerId)
    drag.current = { y: event.clientY, offset }
  }
  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    const start = drag.current
    const height = frame.current?.clientHeight
    if (!start || !height) return
    // Dragging the image down shows more of what is above it.
    setDraft(clamp(start.offset - ((event.clientY - start.y) / height) * 100))
  }
  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const step = event.key === 'ArrowDown' ? STEP : event.key === 'ArrowUp' ? -STEP : 0
    if (step) {
      event.preventDefault()
      setDraft(clamp(offset + step))
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.stopPropagation()
      stop()
    }
  }

  return (
    <div className="group/cover relative mb-8">
      <div
        ref={frame}
        className={cn(
          'relative h-36 overflow-hidden rounded-lg border border-border sm:h-52',
          imageId && 'bg-muted',
        )}
        style={cover.token ? { background: coverBackground(cover.token) } : undefined}
      >
        {imageId && broken !== imageId ? (
          <img
            key={imageId}
            src={attachmentUrl(imageId)}
            alt=""
            draggable={false}
            onError={() => setBroken(imageId)}
            className="size-full object-cover"
            style={{ objectPosition: `50% ${offset}%` }}
          />
        ) : null}
        {repositioning ? (
          <div
            ref={slider}
            role="slider"
            tabIndex={0}
            aria-label={t('cover.position')}
            aria-orientation="vertical"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={offset}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={() => (drag.current = null)}
            onPointerCancel={() => (drag.current = null)}
            onKeyDown={onKeyDown}
            className="absolute inset-0 cursor-ns-resize touch-none focus-visible:shadow-focus focus-visible:outline-none"
          />
        ) : null}
      </div>
      {canEdit ? (
        <div
          className={cn(
            'absolute right-2 bottom-2 flex items-center gap-1 transition-opacity duration-(--duration-fast)',
            repositioning
              ? 'opacity-100'
              : 'opacity-0 group-focus-within/cover:opacity-100 group-hover/cover:opacity-100 pointer-coarse:opacity-100 has-data-[state=open]:opacity-100',
          )}
        >
          {repositioning ? (
            <>
              <Button size="xs" onClick={stop}>
                {t('cover.cancel')}
              </Button>
              <Button
                size="xs"
                variant="primary"
                loading={actions.busy}
                onClick={() => actions.move(offset, stop)}
              >
                {t('cover.savePosition')}
              </Button>
            </>
          ) : (
            <>
              <CoverPicker page={page} open={open} onOpenChange={onOpenChange}>
                <Button size="xs">
                  <ImagePlus aria-hidden className={iconSm} />
                  {t('cover.change')}
                </Button>
              </CoverPicker>
              {imageId ? (
                <Button size="xs" onClick={() => setDraft(cover.offset)}>
                  <Move aria-hidden className={iconSm} />
                  {t('cover.reposition')}
                </Button>
              ) : null}
              <IconButton
                size="xs"
                variant="secondary"
                label={t('cover.remove')}
                icon={<Trash2 aria-hidden className={iconSm} />}
                disabled={actions.busy}
                onClick={() => actions.remove()}
              />
            </>
          )}
        </div>
      ) : null}
    </div>
  )
}

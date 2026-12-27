import { Download, ImageOff, X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { iconSm } from '@/components/ui/icon'
import { FileKindIcon } from '@/features/files/FileKindIcon'
import { kindOfName } from '@/features/files/limits'
import { formatBytes } from '@/lib/format'
import { cn } from '@/lib/cn'
import { localPreviews } from '../actions'
import { attachmentUrl } from '../api'
import type { Attachment } from '../api'
import { MediaCard, mediaKind } from './MediaCard'

// Images the browser draws inline; the server serves these inline too.
const INLINE_IMAGES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']

export function isInlineImage(attachment: Attachment): boolean {
  return INLINE_IMAGES.includes(attachment.content_type)
}

/** The files of a message: images inline at a fixed height, other files as cards. */
export function Attachments({
  conversationId,
  attachments,
}: {
  conversationId: string
  attachments: Attachment[]
}) {
  const [open, setOpen] = useState<Attachment | null>(null)
  const images = attachments.filter(isInlineImage)
  const media = attachments.filter(mediaKind)
  const files = attachments.filter(
    (attachment) => !isInlineImage(attachment) && !mediaKind(attachment),
  )
  return (
    <div className="mt-1.5 grid grid-cols-[minmax(0,1fr)] gap-1.5">
      {images.length ? (
        <div className="flex flex-wrap gap-1.5">
          {images.map((image) => (
            <ImageTile
              key={image.id}
              conversationId={conversationId}
              image={image}
              onOpen={() => setOpen(image)}
            />
          ))}
        </div>
      ) : null}
      {media.map((file) => (
        <MediaCard key={file.id} conversationId={conversationId} file={file} />
      ))}
      {files.map((file) => (
        <FileCard key={file.id} conversationId={conversationId} file={file} />
      ))}
      <Lightbox conversationId={conversationId} image={open} onClose={() => setOpen(null)} />
    </div>
  )
}

function ImageTile({
  conversationId,
  image,
  onOpen,
}: {
  conversationId: string
  image: Attachment
  onOpen: () => void
}) {
  const { t } = useTranslation('conversations')
  const [state, setState] = useState<'loading' | 'loaded' | 'failed'>('loading')
  const preview = localPreviews.get(image.id)
  if (state === 'failed') {
    return (
      <span className="flex h-12 items-center gap-2 rounded-md border border-border bg-subtle px-3 text-xs text-fg-subtle">
        <ImageOff aria-hidden className={iconSm} />
        {t('attachments.imageFailed', { name: image.file_name })}
      </span>
    )
  }
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={t('attachments.openImage', { name: image.file_name })}
      // A fixed height: the list does not move when the picture arrives.
      className={cn(
        'relative h-52 max-w-full cursor-zoom-in overflow-hidden rounded-md border border-border bg-muted',
        state === 'loading' && !preview && 'w-64 motion-safe:animate-pulse',
      )}
    >
      <img
        src={attachmentUrl(conversationId, image.id)}
        alt={image.file_name}
        loading="lazy"
        decoding="async"
        onLoad={() => setState('loaded')}
        onError={() => setState('failed')}
        className={cn(
          'h-full w-auto max-w-full object-cover',
          state === 'loading' && preview && 'absolute inset-0 opacity-0',
        )}
      />
      {state === 'loading' && preview ? (
        <img src={preview} alt="" className="h-full w-auto max-w-full object-cover" />
      ) : null}
    </button>
  )
}

function FileCard({ conversationId, file }: { conversationId: string; file: Attachment }) {
  const { t, i18n } = useTranslation('conversations')
  const href = attachmentUrl(conversationId, file.id)
  return (
    <div className="flex w-80 max-w-full items-center gap-3 rounded-md border border-border bg-surface py-2 pr-1.5 pl-3">
      <span className="grid size-8 shrink-0 place-items-center rounded-sm bg-muted text-fg-muted">
        <FileKindIcon kind={kindOfName(file.file_name)} />
      </span>
      <span className="min-w-0 flex-1 leading-snug">
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="block truncate text-sm font-medium text-fg hover:underline"
        >
          {file.file_name}
        </a>
        <span className="block text-xs text-fg-subtle">
          {formatBytes(file.size_bytes, i18n.language)}
        </span>
      </span>
      <IconButton
        label={t('attachments.download', { name: file.file_name })}
        icon={<Download aria-hidden />}
        onClick={() => {
          const link = document.createElement('a')
          link.href = href
          link.download = file.file_name
          link.click()
        }}
      />
    </div>
  )
}

/** A picture on the whole screen. */
export function Lightbox({
  conversationId,
  image,
  onClose,
}: {
  conversationId: string
  image: Attachment | null
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const href = image ? attachmentUrl(conversationId, image.id) : ''
  return (
    <DialogPrimitive.Root open={image !== null} onOpenChange={(open) => (open ? null : onClose())}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-overlay" />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          className="fixed inset-0 z-50 flex flex-col outline-none"
          onClick={onClose}
        >
          <div
            className="flex h-14 shrink-0 items-center gap-3 px-4 text-fg-inverse"
            onClick={(event) => event.stopPropagation()}
          >
            <DialogPrimitive.Title className="min-w-0 flex-1 truncate text-sm font-semibold text-fg">
              <span className="rounded-sm bg-raised px-2 py-1 shadow-pop">{image?.file_name}</span>
            </DialogPrimitive.Title>
            <IconButton
              variant="secondary"
              label={t('attachments.download', { name: image?.file_name ?? '' })}
              icon={<Download aria-hidden />}
              onClick={() => {
                const link = document.createElement('a')
                link.href = href
                link.download = image?.file_name ?? ''
                link.click()
              }}
            />
            <DialogPrimitive.Close asChild>
              <IconButton
                variant="secondary"
                label={t('attachments.close')}
                icon={<X aria-hidden />}
              />
            </DialogPrimitive.Close>
          </div>
          <div className="grid min-h-0 flex-1 place-items-center p-4 pt-0">
            {image ? (
              <img
                src={href}
                alt={image.file_name}
                onClick={(event) => event.stopPropagation()}
                className="max-h-full max-w-full rounded-md object-contain shadow-dialog"
              />
            ) : null}
          </div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

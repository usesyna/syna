import { defaultBlockSpecs } from '@blocknote/core'
import { createReactBlockSpec, FileBlockWrapper, useUploadLoading } from '@blocknote/react'
import { Download, Ellipsis, Lock } from 'lucide-react'
import { useId, useState } from 'react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton, buttonVariants } from '@/components/ui/Button'
import { Dialog, DialogTrigger } from '@/components/ui/Dialog'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { kindOfName } from '@/features/files/limits'
import type { FileKind } from '@/features/files/limits'
import { attachmentUrl } from '@/features/pages/page/upload'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import { attachmentKind, fileAddress, useFileAttachment } from './fileAttachment'
import { FilePreviewDialog } from './FilePreviewDialog'
import { FileBadge, PdfThumbnail } from './PdfThumbnail'

const baseFile = defaultBlockSpecs.file
const reactFile = createReactBlockSpec(
  {
    ...baseFile.config,
    // Older uploads may carry showPreview=false, which had no meaning on a file block.
    propSchema: { ...baseFile.config.propSchema, showFilePreview: { default: true } },
  },
  {
    meta: baseFile.implementation.meta,
    render: function FileBlockRender({ block, editor }) {
      const uploading = useUploadLoading(block.id)
      if (uploading) return <FileCardSkeleton />
      if (!block.props.url && editor.isEditable) {
        return (
          <FileBlockWrapper
            block={block}
            editor={editor as unknown as ComponentProps<typeof FileBlockWrapper>['editor']}
          />
        )
      }
      return (
        <PageFileCard
          key={block.props.url}
          {...block.props}
          onSelect={
            editor.isEditable
              ? () => {
                  editor.focus()
                  editor.setTextCursorPosition(block.id)
                }
              : undefined
          }
        />
      )
    },
  },
)()

// Keep the standard file parser, upload behavior and HTML serialization.
const baseImplementation = baseFile.implementation as unknown as typeof reactFile.implementation
export const pageFileBlockSpec: typeof reactFile = {
  ...reactFile,
  extensions: baseFile.extensions,
  implementation: {
    ...baseImplementation,
    render(block, editor) {
      if (this.renderType === 'nodeView') {
        return reactFile.implementation.render!.call(this, block, editor)
      }
      return baseImplementation.render!.call(this, block, editor)
    },
  },
}

const cardClasses =
  'w-full min-w-0 max-w-lg rounded-lg border border-border bg-surface font-text text-fg'

function FileCardSkeleton() {
  return (
    <div className={cn(cardClasses, 'flex items-center gap-2 p-2')} aria-busy="true">
      <Skeleton className="size-9 shrink-0" />
      <Skeleton className="w-1/2" />
    </div>
  )
}

export function PageFileCard({
  url,
  name,
  caption,
  showFilePreview = true,
  onSelect,
}: {
  url: string
  name: string
  caption: string
  showFilePreview?: boolean
  onSelect?: () => void
}) {
  const { t } = useTranslation(['pages', 'files'])
  const address = fileAddress(url)
  const attachment = useFileAttachment(address?.id)

  if (!address || (address.id && attachment.isError)) {
    return (
      <div className={cn(cardClasses, 'flex items-center gap-2 px-3 py-2 text-sm text-fg-muted')}>
        <Lock aria-hidden className={iconSm} />
        {t('file.unavailable')}
      </div>
    )
  }
  if (address.id && !attachment.data) return <FileCardSkeleton />
  const file = attachment.data
  const filename = name || file?.file_name || t('files:detail.file')
  const kind = file ? attachmentKind(file) : kindOfName(name)
  const extension = /\.([a-z0-9]{1,12})$/i.exec(file?.file_name ?? name)?.[1]?.toUpperCase()
  return (
    <FileCard
      url={address.id ? attachmentUrl(address.id) : address.href}
      name={filename}
      caption={caption}
      kind={kind}
      type={
        kind === 'other' && extension ? t('file.extension', { extension }) : t(`files:kind.${kind}`)
      }
      size={file?.size_bytes}
      local={!!file}
      showPreview={showFilePreview}
      onSelect={onSelect}
    />
  )
}

function FileCard({
  url,
  name,
  caption,
  kind,
  type,
  size,
  local,
  showPreview,
  onSelect,
}: {
  url: string
  name: string
  caption: string
  kind: FileKind
  type: string
  size?: number
  local: boolean
  showPreview: boolean
  onSelect?: () => void
}) {
  const { t, i18n } = useTranslation(['pages', 'files'])
  const [open, setOpen] = useState(false)
  const [pageCount, setPageCount] = useState<number>()
  const factsId = useId()
  const facts = [
    type,
    size === undefined ? null : formatBytes(size, i18n.language),
    pageCount ? t('files:detail.pages', { count: pageCount }) : null,
  ].filter(Boolean)
  const primaryClasses = cn(
    'flex min-w-0 flex-1 cursor-pointer items-center gap-2 rounded-md p-1 text-left',
    'hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none',
  )
  const details = (
    <>
      {local && kind === 'pdf' && showPreview ? (
        <PdfThumbnail url={url} onPageCount={setPageCount} />
      ) : (
        <FileBadge kind={kind} />
      )}
      <span className="min-w-0">
        <span className="block truncate text-sm leading-tight font-semibold" title={name}>
          {name}
        </span>
        <span id={factsId} className="mt-0.5 block text-xs leading-tight text-fg-muted">
          {facts.join(' · ')}
        </span>
      </span>
    </>
  )
  const Wrapper = caption ? 'figure' : 'div'

  return (
    <Wrapper className="w-full min-w-0" contentEditable={false}>
      <div className={cn(cardClasses, '@container/file flex items-center gap-1 p-2')}>
        {local ? (
          <Dialog open={open} onOpenChange={setOpen}>
            <DialogTrigger asChild>
              <button
                type="button"
                aria-label={t('file.open', { name })}
                aria-describedby={factsId}
                className={primaryClasses}
              >
                {details}
              </button>
            </DialogTrigger>
            {open && <FilePreviewDialog url={url} name={name} kind={kind} />}
          </Dialog>
        ) : (
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className={primaryClasses}
            aria-label={t('file.open', { name })}
            aria-describedby={factsId}
          >
            {details}
          </a>
        )}
        <a
          href={url}
          download={name}
          aria-label={t('files:detail.downloadName', { name })}
          title={t('files:detail.download')}
          className={buttonVariants({ variant: 'ghost', size: 'md', iconOnly: true })}
        >
          <Download aria-hidden className={iconSm} />
        </a>
        {onSelect && (
          <IconButton
            label={t('file.options')}
            icon={<Ellipsis aria-hidden className={iconSm} />}
            size="md"
            onMouseDown={(event) => event.preventDefault()}
            onClick={onSelect}
          />
        )}
      </div>
      {caption && <figcaption className="bn-file-caption">{caption}</figcaption>}
    </Wrapper>
  )
}

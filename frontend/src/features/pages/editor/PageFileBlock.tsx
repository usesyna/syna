import { createExtension, defaultBlockSpecs } from '@blocknote/core'
import { createReactBlockSpec, FileBlockWrapper, useUploadLoading } from '@blocknote/react'
import {
  ChevronLeft,
  ChevronRight,
  Download,
  Ellipsis,
  ExternalLink,
  Eye,
  EyeOff,
  Lock,
} from 'lucide-react'
import { useCallback, useId, useRef, useState } from 'react'
import type { ComponentProps } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton, buttonVariants } from '@/components/ui/Button'
import { Dialog, DialogTrigger } from '@/components/ui/Dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { Skeleton } from '@/components/ui/Skeleton'
import { kindOfName } from '@/features/files/limits'
import type { FileKind } from '@/features/files/limits'
import { attachmentUrl } from '@/features/pages/page/upload'
import { cn } from '@/lib/cn'
import { formatBytes } from '@/lib/format'
import {
  attachmentKind,
  fileAddress,
  isFileControl,
  PdfPageCache,
  toggleFilePreview,
  useFileAttachment,
} from './fileAttachment'
import { FilePreviewDialog } from './FilePreviewDialog'
import { FileBadge, PdfThumbnail, useElementSize, usePdfDocument, useVisible } from './PdfThumbnail'
import type { PageEditor } from './schema'

export const filePreviewKeys = createExtension({
  key: 'filePreviewKeys',
  runsBefore: ['nodeSelectionKeyboard'],
  keyboardShortcuts: Object.fromEntries(
    ['Enter', 'Space'].map((key) => [
      key,
      ({ editor, event }) => {
        const selection = editor.prosemirrorState.selection
        if (selection.toJSON().type !== 'node' || isFileControl(event.target)) return false
        const node = editor.prosemirrorView?.nodeDOM(selection.from)
        const trigger =
          node instanceof Element
            ? node.querySelector<HTMLButtonElement>('[data-quick-look]')
            : null
        if (!trigger) return false
        if (!event.repeat) trigger.click()
        return true
      },
    ]),
  ),
})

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
      const selected = () =>
        editor.isEditable &&
        editor.prosemirrorState.selection.toJSON().type === 'node' &&
        editor.getTextCursorPosition().block.id === block.id
      return (
        <PageFileCard
          key={block.props.url}
          {...block.props}
          selected={selected}
          onSelect={
            editor.isEditable
              ? () => {
                  editor.setTextCursorPosition(block.id)
                  editor.focus()
                }
              : undefined
          }
          returnToEditor={() => editor.focus()}
          onTogglePreview={
            editor.isEditable
              ? () => toggleFilePreview(editor as unknown as PageEditor, block.id)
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
        const view = reactFile.implementation.render!.call(this, block, editor)
        const nodeView = view as typeof view & { stopEvent?: (event: Event) => boolean }
        const stopEvent = nodeView.stopEvent
        nodeView.stopEvent = (event) =>
          isFileControl(event.target) || stopEvent?.call(nodeView, event) === true
        return nodeView
      }
      return baseImplementation.render!.call(this, block, editor)
    },
  },
}

const cardClasses = 'w-full min-w-0 rounded-lg border border-border bg-surface font-text text-fg'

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
  selected,
  returnToEditor,
  onTogglePreview,
}: {
  url: string
  name: string
  caption: string
  showFilePreview?: boolean
  onSelect?: () => void
  selected?: () => boolean
  returnToEditor?: () => void
  onTogglePreview?: () => void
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
      selected={selected}
      returnToEditor={returnToEditor}
      onTogglePreview={onTogglePreview}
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
  selected,
  returnToEditor,
  onTogglePreview,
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
  selected?: () => boolean
  returnToEditor?: () => void
  onTogglePreview?: () => void
}) {
  const { t, i18n } = useTranslation(['pages', 'files'])
  const [open, setOpen] = useState(false)
  const [origin, setOrigin] = useState<DOMRect>()
  const [page, setPage] = useState(1)
  const [cache] = useState(() => new PdfPageCache())
  const card = useRef<HTMLDivElement>(null)
  const preview = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const wasSelected = useRef(false)
  const restoreEditor = useRef(false)
  const factsId = useId()
  const isPdf = local && kind === 'pdf'
  const inline = isPdf && showPreview
  const visible = useVisible(preview, inline)
  const { width, height } = useElementSize(preview, inline)
  const { document, failed, details } = usePdfDocument(url, isPdf && (open || visible))
  const pageCount = details?.count
  const current = Math.min(page, pageCount ?? 1)
  const [pageRatio, setPageRatio] = useState<{ page: number; ratio: number }>()
  const updateRatio = useCallback(
    (ratio: number) => setPageRatio({ page: current, ratio }),
    [current],
  )
  const ratio = pageRatio?.page === current ? pageRatio.ratio : details?.ratio
  const facts = [
    type,
    size === undefined ? null : formatBytes(size, i18n.language),
    pageCount ? t('files:detail.pages', { count: pageCount }) : null,
  ].filter(Boolean)
  const Wrapper = caption ? 'figure' : 'div'

  function changeOpen(next: boolean) {
    if (next) {
      setOrigin(card.current?.getBoundingClientRect())
      restoreEditor.current = selected?.() === true
    }
    setOpen(next)
  }

  return (
    <Wrapper className="w-full min-w-0" contentEditable={false}>
      <Dialog open={open} onOpenChange={changeOpen}>
        <div
          ref={card}
          data-page-file-card=""
          className={cn(cardClasses, 'overflow-hidden', (local || onSelect) && 'cursor-pointer')}
          onPointerDown={(event) => {
            if (!isFileControl(event.target)) wasSelected.current = selected?.() === true
          }}
          onClick={(event) => {
            if (
              isFileControl(event.target) ||
              !(event.target instanceof Node) ||
              !card.current?.contains(event.target)
            )
              return
            if (onSelect && !wasSelected.current) onSelect()
            else if (local) changeOpen(true)
          }}
        >
          <div className="flex min-w-0 items-center gap-2 p-2">
            <FileBadge kind={kind} />
            <div className="min-w-0 flex-1">
              {local ? (
                <span className="block truncate text-sm leading-tight font-semibold" title={name}>
                  {name}
                </span>
              ) : (
                <a
                  href={url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="block truncate text-sm leading-tight font-semibold"
                  title={name}
                >
                  {name}
                </a>
              )}
              <span
                id={factsId}
                className="mt-0.5 block truncate text-xs leading-tight text-fg-muted"
              >
                {facts.join(' · ')}
              </span>
            </div>
            <div className="flex shrink-0 items-center">
              {local && (
                <DialogTrigger asChild>
                  <IconButton
                    ref={trigger}
                    data-quick-look=""
                    label={t('file.quickLook', { name })}
                    aria-describedby={factsId}
                    icon={<Eye aria-hidden className={iconSm} />}
                    size="md"
                  />
                </DialogTrigger>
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
                <DropdownMenu modal={false}>
                  <DropdownMenuTrigger asChild>
                    <IconButton
                      label={t('file.options')}
                      icon={<Ellipsis aria-hidden className={iconSm} />}
                      size="md"
                    />
                  </DropdownMenuTrigger>
                  <DropdownMenuContent align="end">
                    {isPdf && onTogglePreview && (
                      <DropdownMenuItem
                        icon={
                          showPreview ? (
                            <EyeOff aria-hidden className={iconSm} />
                          ) : (
                            <Eye aria-hidden className={iconSm} />
                          )
                        }
                        onSelect={onTogglePreview}
                      >
                        {t(showPreview ? 'file.hidePreview' : 'file.showPreview')}
                      </DropdownMenuItem>
                    )}
                    {local ? (
                      <DropdownMenuItem
                        icon={<Eye aria-hidden className={iconSm} />}
                        onSelect={() => changeOpen(true)}
                      >
                        {t('file.quickLook', { name })}
                      </DropdownMenuItem>
                    ) : (
                      <DropdownMenuItem
                        icon={<ExternalLink aria-hidden className={iconSm} />}
                        asChild
                      >
                        <a href={url} target="_blank" rel="noopener noreferrer">
                          {t('file.newTab')}
                        </a>
                      </DropdownMenuItem>
                    )}
                  </DropdownMenuContent>
                </DropdownMenu>
              )}
            </div>
          </div>
          {inline && (
            <div
              ref={preview}
              className={cn(
                'syna-inline-pdf group relative overflow-hidden border-t border-border bg-subtle',
                ratio && height > 0 && width * ratio > height + 1 && 'syna-inline-pdf-cropped',
              )}
              aria-busy={!document && !failed}
            >
              {document ? (
                <PdfThumbnail
                  key={current}
                  document={document}
                  cache={cache}
                  page={current}
                  width={width}
                  label={t('file.pdfPage', { page: current })}
                  error={t('file.noViewer')}
                  onAspectRatio={updateRatio}
                />
              ) : (
                <div
                  className={cn('grid place-items-center text-sm text-fg-muted', !ratio && 'h-32')}
                  style={ratio ? { height: width * ratio, maxHeight: 'inherit' } : undefined}
                >
                  {visible && t(failed ? 'file.noViewer' : 'file.loading')}
                </div>
              )}
              {pageCount !== undefined && pageCount > 1 && (
                <div className="absolute right-2 bottom-2 z-10 flex items-center rounded-md border border-border bg-surface px-1 shadow-control">
                  <IconButton
                    label={t('file.previousPage')}
                    icon={<ChevronLeft aria-hidden className={iconSm} />}
                    className="syna-inline-pdf-arrow"
                    disabled={current === 1}
                    onClick={() => setPage(current - 1)}
                  />
                  <output
                    className="px-1 text-xs text-fg-muted tabular-nums"
                    aria-label={t('file.currentPage')}
                  >
                    {t('file.pagePosition', { page: current, count: pageCount })}
                  </output>
                  <IconButton
                    label={t('file.nextPage')}
                    icon={<ChevronRight aria-hidden className={iconSm} />}
                    className="syna-inline-pdf-arrow"
                    disabled={current === pageCount}
                    onClick={() => setPage(current + 1)}
                  />
                </div>
              )}
            </div>
          )}
        </div>
        {local && (
          <FilePreviewDialog
            url={url}
            name={name}
            kind={kind}
            document={document}
            failed={failed}
            cache={cache}
            open={open}
            startPage={current}
            origin={origin}
            close={() => setOpen(false)}
            returnFocus={() => {
              if (restoreEditor.current && returnToEditor) returnToEditor()
              else trigger.current?.focus()
            }}
          />
        )}
      </Dialog>
      {caption && <figcaption className="bn-file-caption">{caption}</figcaption>}
    </Wrapper>
  )
}

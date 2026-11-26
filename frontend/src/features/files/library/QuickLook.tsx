import { ChevronLeft, ChevronRight, X } from 'lucide-react'
import { Dialog as DialogPrimitive } from 'radix-ui'
import type { KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import type { Project } from '@/api/hooks'
import { veilClasses } from '@/components/ui/Dialog'
import { IconButton } from '@/components/ui/Button'
import { ModalLayer } from '@/components/ui/layer'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import type { ProjectFile } from './api'
import { CopyNote, FileSections, PreviewHead } from './PreviewPanel'
import { Thumbnail } from './Thumbnail'

interface QuickLookProps {
  project: Project
  /** The files Quick Look walks through with ← and →, in the order they are listed. */
  files: ProjectFile[]
  file: ProjectFile | undefined
  onShow: (file: ProjectFile) => void
  onClose: () => void
  actions: (file: ProjectFile) => ReactNode
  copyActions: (file: ProjectFile) => ReactNode
  footer?: (file: ProjectFile) => ReactNode
  /** Keys of the file's own actions while Quick Look is open: c, d, i, ⌫. */
  onKey?: (event: KeyboardEvent, file: ProjectFile) => boolean
  /** Where the keyboard goes back as Quick Look closes: it has no trigger of its own. */
  onCloseAutoFocus?: (event: Event) => void
}

/**
 * Quick Look: the file large, its neighbours in a strip below, and what there is
 * to know about it on the side. Space opens it, ← → walk the list, Esc closes it.
 */
export function QuickLook({
  project,
  files,
  file,
  onShow,
  onClose,
  actions,
  copyActions,
  footer,
  onKey,
  onCloseAutoFocus,
}: QuickLookProps) {
  const { t, i18n } = useTranslation('files')
  const index = file ? files.findIndex((item) => item.id === file.id) : -1
  const near = index >= 0 ? files.slice(Math.max(0, index - 5), index + 6) : file ? [file] : []
  const go = (step: number) => {
    const next = files[index + step]
    if (next) onShow(next)
  }
  const pages = file?.extraction?.page_count

  return (
    <DialogPrimitive.Root open={Boolean(file)} onOpenChange={(open) => (open ? null : onClose())}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className={veilClasses} />
        <DialogPrimitive.Content
          aria-describedby={undefined}
          tabIndex={-1}
          // The file is what opens, not its close button: focus stays on the dialog.
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            ;(event.currentTarget as HTMLElement | null)?.focus()
          }}
          onCloseAutoFocus={onCloseAutoFocus}
          onKeyDown={(event) => {
            if (!file) return
            const typing = (event.target as HTMLElement).closest('input, textarea, [role="menu"]')
            if (typing) return
            if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
              event.preventDefault()
              go(event.key === 'ArrowRight' ? 1 : -1)
            } else if (event.key === ' ' && !(event.target as HTMLElement).closest('button, a')) {
              event.preventDefault()
              onClose()
            } else if (onKey?.(event, file)) {
              event.preventDefault()
            }
          }}
          className={cn(
            'glass-modal fixed top-1/2 left-1/2 z-(--z-modal) grid -translate-x-1/2 -translate-y-1/2 overflow-hidden rounded-xl outline-none',
            'h-[min(52rem,calc(100dvh-4rem))] w-[min(76rem,calc(100vw-4rem))] grid-cols-[minmax(0,1fr)_21.25rem]',
            'data-[state=open]:anim-pop data-[state=closed]:anim-exit',
            'max-[820px]:h-dvh max-[820px]:w-screen max-[820px]:grid-cols-1 max-[820px]:grid-rows-[minmax(0,1fr)_auto] max-[820px]:rounded-none',
          )}
        >
          <ModalLayer>
            {file ? (
              <>
                <section
                  aria-label={t('library.quickLook.stage')}
                  className="relative grid min-w-0 grid-rows-[auto_minmax(0,1fr)_auto] bg-panel max-[820px]:min-h-[55dvh]"
                >
                  <div className="flex items-center gap-2 px-3.5 py-3 text-sm text-fg-muted">
                    <span className="tabular-nums">
                      {index >= 0
                        ? t('library.quickLook.position', {
                            index: formatNumber(index + 1, i18n.language),
                            count: files.length,
                            total: formatNumber(files.length, i18n.language),
                          })
                        : null}
                    </span>
                    <span className="flex-1" />
                    {pages ? (
                      <span className="text-xs text-fg-subtle">
                        {t('library.quickLook.pages', { count: pages })}
                      </span>
                    ) : null}
                    <DialogPrimitive.Close asChild>
                      <IconButton
                        label={t('library.quickLook.close')}
                        shortcut="Esc"
                        icon={<X aria-hidden />}
                      />
                    </DialogPrimitive.Close>
                  </div>
                  <div className="grid min-h-0 place-items-center px-16 py-2 max-[820px]:px-4">
                    <div
                      key={file.id}
                      className="anim-fade grid size-full max-h-full place-items-center overflow-hidden rounded-md"
                    >
                      <Thumbnail file={file} size="stage" />
                    </div>
                  </div>
                  <IconButton
                    label={t('library.quickLook.previous')}
                    shortcut="←"
                    icon={<ChevronLeft aria-hidden className="size-5" />}
                    disabled={index <= 0}
                    onClick={() => go(-1)}
                    className="absolute top-1/2 left-3.5 size-9 -translate-y-1/2 rounded-full disabled:invisible max-[820px]:hidden"
                  />
                  <IconButton
                    label={t('library.quickLook.next')}
                    shortcut="→"
                    icon={<ChevronRight aria-hidden className="size-5" />}
                    disabled={index < 0 || index >= files.length - 1}
                    onClick={() => go(1)}
                    className="absolute top-1/2 right-3.5 size-9 -translate-y-1/2 rounded-full disabled:invisible max-[820px]:hidden"
                  />
                  <div className="flex justify-center gap-1.5 overflow-hidden px-3.5 pt-2.5 pb-3.5">
                    {near.map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        tabIndex={-1}
                        aria-label={item.name}
                        onClick={() => onShow(item)}
                        className={cn(
                          'h-8.25 w-11 shrink-0 cursor-pointer overflow-hidden rounded-xs bg-subtle shadow-[inset_0_0_0_1px_var(--color-border)]',
                          'transition-[opacity,transform,box-shadow] duration-(--duration-fast) ease-out',
                          item.id === file.id
                            ? '-translate-y-0.5 shadow-[0_0_0_2px_var(--color-secondary)]'
                            : 'opacity-60 hover:opacity-100',
                        )}
                      >
                        <Thumbnail file={item} size="film" />
                      </button>
                    ))}
                  </div>
                </section>
                <section
                  aria-label={t('library.quickLook.info')}
                  className="min-h-0 overflow-y-auto border-l border-border bg-surface px-5 py-4.5 max-[820px]:max-h-[45dvh] max-[820px]:border-t max-[820px]:border-l-0 max-[820px]:[&_kbd]:hidden"
                >
                  <DialogPrimitive.Title className="sr-only">
                    {t('library.quickLook.title', { name: file.name })}
                  </DialogPrimitive.Title>
                  <PreviewHead file={file} preview={null} className="[&>h2]:mt-0" />
                  <div className="mt-4 grid gap-1.5 [&>*]:justify-start">{actions(file)}</div>
                  <CopyNote file={file} actions={copyActions(file)} />
                  <FileSections project={project} file={file} />
                  {footer ? (
                    <div className="mt-5 border-t border-border pt-3">{footer(file)}</div>
                  ) : null}
                </section>
              </>
            ) : (
              <DialogPrimitive.Title className="sr-only">
                {t('library.quickLook.stage')}
              </DialogPrimitive.Title>
            )}
          </ModalLayer>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}

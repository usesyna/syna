import { Download, ExternalLink } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { DialogBody, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { iconSm } from '@/components/ui/icon'
import type { FileKind } from '@/features/files/limits'

type Preview =
  { type: 'pdf'; url: string } | { type: 'text'; text: string } | { type: 'unavailable' }

const TEXT_KINDS = new Set<FileKind>(['text', 'markdown', 'csv', 'html'])
const TEXT_LIMIT = 64 * 1024

/** Open the original through the same permission-checked URL as Download. */
export function FilePreviewDialog({
  url,
  name,
  kind,
}: {
  url: string
  name: string
  kind: FileKind
}) {
  const { t } = useTranslation(['pages', 'files'])
  const [preview, setPreview] = useState<Preview | null>(null)
  const supported = kind === 'pdf' || TEXT_KINDS.has(kind)

  useEffect(() => {
    if (!supported) return
    const controller = new AbortController()
    let objectUrl: string | undefined

    async function load() {
      const response = await fetch(url, {
        credentials: 'same-origin',
        signal: controller.signal,
      })
      if (!response.ok) throw new Error('File download failed')
      const blob = await response.blob()
      if (controller.signal.aborted) return
      if (kind === 'pdf') {
        // The download is deliberately served as an attachment. Give the native
        // viewer a PDF Blob only after checking the format of the original.
        const header = await blob.slice(0, 1024).text()
        if (controller.signal.aborted) return
        if (!header.startsWith('%PDF-')) throw new Error('Invalid PDF')
        objectUrl = URL.createObjectURL(blob.slice(0, blob.size, 'application/pdf'))
        setPreview({ type: 'pdf', url: objectUrl })
      } else {
        const text = await blob.slice(0, TEXT_LIMIT).text()
        if (!controller.signal.aborted) {
          setPreview({ type: 'text', text: blob.size > TEXT_LIMIT ? `${text}…` : text })
        }
      }
    }

    void load().catch(() => {
      if (!controller.signal.aborted) setPreview({ type: 'unavailable' })
    })
    return () => {
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [kind, supported, url])

  return (
    <DialogContent className={supported ? 'w-4xl' : undefined} aria-describedby={undefined}>
      <DialogHeader
        title={
          <span className="block truncate font-text text-md" title={name}>
            {name}
          </span>
        }
        className="min-w-0 [&>h2]:min-w-0"
      />
      <DialogBody className="pt-2">
        {preview?.type === 'pdf' && (
          <iframe
            src={preview.url}
            title={name}
            tabIndex={-1}
            className="h-[65dvh] w-full rounded-md border border-border bg-surface"
          />
        )}
        {preview?.type === 'text' && (
          <pre className="max-h-[65dvh] overflow-auto rounded-md border border-border bg-surface p-3 text-sm break-words whitespace-pre-wrap text-fg">
            {preview.text}
          </pre>
        )}
        {supported && !preview && <p role="status">{t('file.loading')}</p>}
        {(!supported || preview?.type === 'unavailable') && <p>{t('file.noViewer')}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          {preview?.type === 'pdf' && (
            <Button variant="ghost" size="sm" asChild>
              <a href={preview.url} target="_blank" rel="noopener noreferrer">
                <ExternalLink aria-hidden className={iconSm} />
                {t('file.newTab')}
              </a>
            </Button>
          )}
          <Button size="sm" asChild>
            <a href={url} download={name}>
              <Download aria-hidden className={iconSm} />
              {t('files:detail.download')}
            </a>
          </Button>
        </div>
      </DialogBody>
    </DialogContent>
  )
}

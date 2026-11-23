import { Excalidraw, convertToExcalidrawElements, restoreElements } from '@excalidraw/excalidraw'
import '@excalidraw/excalidraw/index.css'
import type { ExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import type {
  AppState,
  BinaryFileData,
  ExcalidrawImperativeAPI,
  ExcalidrawInitialDataState,
  NormalizedZoomValue,
  UIOptions,
} from '@excalidraw/excalidraw/types'
import { Maximize, Minus, Plus, Scan, X } from 'lucide-react'
import { Dialog } from 'radix-ui'
import { useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
import { Button, IconButton } from '@/components/ui/Button'
import { cn } from '@/lib/cn'
import type { SiteBoardElement } from './api'
import { PrivateContent } from './SiteDatabase'

window.EXCALIDRAW_ASSET_PATH = `${import.meta.env.BASE_URL}excalidraw-assets/`

const controls: Partial<UIOptions> = {
  canvasActions: {
    loadScene: false,
    saveToActiveFile: false,
    export: false,
    saveAsImage: false,
    toggleTheme: false,
    changeViewBackgroundColor: false,
    clearCanvas: false,
  },
}

async function fileOf(item: SiteBoardElement): Promise<BinaryFileData | null> {
  if (typeof item.shape.fileId !== 'string' || !item.attachment) return null
  try {
    const response = await fetch(item.attachment, { credentials: 'omit', cache: 'no-store' })
    if (!response.ok) return null
    const blob = await response.blob()
    return await new Promise((resolve) => {
      const reader = new FileReader()
      reader.onerror = () => resolve(null)
      reader.onload = () =>
        resolve({
          id: item.shape.fileId as BinaryFileData['id'],
          mimeType: blob.type as BinaryFileData['mimeType'],
          dataURL: reader.result as BinaryFileData['dataURL'],
          created: 0,
        })
      reader.readAsDataURL(blob)
    })
  } catch {
    return null
  }
}

async function sceneOf(
  scene: SiteBoardElement[],
  href: (id: string) => string | null,
  label: (id: string) => string | null,
  placeholder: string,
): Promise<ExcalidrawInitialDataState> {
  const rendered = scene.flatMap((item) => {
    if (!item.placeholder && !item.target) return [item.shape as unknown as ExcalidrawElement]
    const { x, y, width, height, angle } = item.shape
    const to = item.target ? href(item.target) : null
    return convertToExcalidrawElements([
      {
        type: 'rectangle',
        x: Number(x) || 0,
        y: Number(y) || 0,
        width: Number(width) || 200,
        height: Number(height) || 80,
        angle: (Number(angle) || 0) as ExcalidrawElement['angle'],
        label: { text: item.target ? (label(item.target) ?? placeholder) : placeholder },
        roughness: 0,
        link: to,
      },
    ])
  })
  const files = (await Promise.all(scene.filter((item) => item.attachment).map(fileOf))).flatMap(
    (file) => (file ? [[file.id, file] as const] : []),
  )
  return {
    elements: restoreElements(rendered, null, { repairBindings: true }),
    files: Object.fromEntries(files),
  }
}

function fitBoard(api: ExcalidrawImperativeAPI | null) {
  api?.scrollToContent(undefined, { fitToViewport: true, viewportZoomFactor: 0.9, maxZoom: 3 })
}

function zoomBoard(api: ExcalidrawImperativeAPI, factor: number, point?: { x: number; y: number }) {
  const state = api.getAppState()
  const value = Math.max(0.1, Math.min(30, state.zoom.value * factor)) as NormalizedZoomValue
  const x = point ? point.x - state.offsetLeft : state.width / 2
  const y = point ? point.y - state.offsetTop : state.height / 2
  // Keep the scene point under the pointer or viewport center in place.
  const offset = 1 / value - 1 / state.zoom.value
  api.updateScene({
    appState: {
      zoom: { value },
      scrollX: state.scrollX + x * offset,
      scrollY: state.scrollY + y * offset,
    },
  })
}

function BoardCanvas({
  theme,
  initialData,
  interactive = false,
  onNavigate,
}: {
  theme: 'light' | 'dark'
  initialData: () => Promise<ExcalidrawInitialDataState>
  interactive?: boolean
  onNavigate?: (path: string) => void
}) {
  const { t, i18n } = useTranslation('sites')
  const region = useRef<HTMLDivElement>(null)
  const api = useRef<ExcalidrawImperativeAPI>(null)
  const fittedSize = useRef('')
  function fitOnLoad(state: AppState) {
    if (!api.current || state.isLoading || !state.width || !state.height) return
    const size = `${state.width}×${state.height}`
    if (fittedSize.current === size || (interactive && fittedSize.current)) return
    fittedSize.current = size
    fitBoard(api.current)
  }

  useEffect(() => {
    if (!interactive || !region.current) return
    const element = region.current
    function wheel(event: WheelEvent) {
      if (!api.current || !event.deltaY || !(event.ctrlKey || event.metaKey)) return
      event.preventDefault()
      event.stopPropagation()
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? element.clientHeight : 1
      const exponent = Math.max(-0.5, Math.min(0.5, -event.deltaY * unit * 0.002))
      zoomBoard(api.current, Math.exp(exponent), { x: event.clientX, y: event.clientY })
    }
    element.addEventListener('wheel', wheel, { passive: false, capture: true })
    return () => element.removeEventListener('wheel', wheel, true)
  }, [interactive])

  function zoom(factor: number) {
    if (api.current) zoomBoard(api.current, factor)
  }

  return (
    <div
      className={cn(
        'relative min-h-0 min-w-0',
        interactive ? 'flex-1' : 'aspect-video w-full min-h-52 max-h-[65dvh]',
      )}
    >
      <div
        ref={region}
        inert={!interactive}
        aria-hidden={interactive ? undefined : true}
        className="syna-site-board-canvas h-full w-full"
      >
        <Excalidraw
          excalidrawAPI={(instance) => {
            api.current = instance
          }}
          viewModeEnabled
          theme={theme}
          UIOptions={controls}
          langCode={i18n.language.startsWith('it') ? 'it-IT' : 'en'}
          initialData={initialData}
          onChange={(_, state) => fitOnLoad(state)}
          onLinkOpen={(element, event) => {
            event.preventDefault()
            if (element.link?.startsWith('/s/')) onNavigate?.(element.link)
          }}
        />
      </div>
      {interactive && (
        <div
          role="group"
          aria-label={t('whiteboardZoom')}
          className="absolute end-3 bottom-3 z-1 flex gap-1 rounded-md border border-border bg-surface p-1"
        >
          <IconButton
            tooltip={false}
            label={t('zoomOut')}
            icon={<Minus aria-hidden />}
            onClick={() => zoom(0.8)}
          />
          <IconButton
            tooltip={false}
            label={t('zoomIn')}
            icon={<Plus aria-hidden />}
            onClick={() => zoom(1.25)}
          />
          <IconButton
            tooltip={false}
            label={t('zoomFit')}
            icon={<Scan aria-hidden />}
            onClick={() => fitBoard(api.current)}
          />
        </div>
      )}
    </div>
  )
}

export function SiteWhiteboard({
  scene,
  theme,
  href,
  label,
}: {
  scene: SiteBoardElement[]
  theme: 'light' | 'dark'
  href: (id: string) => string | null
  label: (id: string) => string | null
}) {
  const { t } = useTranslation('sites')
  const navigate = useNavigate()
  const id = useId()
  const [open, setOpen] = useState(false)
  const placeholder = t('privateContent')
  const linked = Array.from(new Set(scene.flatMap((item) => (item.target ? [item.target] : []))))
  const links = JSON.stringify([placeholder, linked.map((key) => [href(key), label(key)])])
  const [canvas, setCanvas] = useState({ scene, links, key: 0 })
  const loaded = useRef<{ key: number; data: Promise<ExcalidrawInitialDataState> } | undefined>(
    undefined,
  )
  // Excalidraw reads initialData on mount. Replace the canvas when its public scene changes.
  if (canvas.scene !== scene || canvas.links !== links) {
    setCanvas({ scene, links, key: canvas.key + 1 })
  }
  function initialData() {
    if (loaded.current?.key !== canvas.key) {
      loaded.current = { key: canvas.key, data: sceneOf(scene, href, label, placeholder) }
    }
    return loaded.current.data
  }
  return (
    <figure aria-labelledby={id} className="min-w-0">
      <Dialog.Root open={open} onOpenChange={setOpen}>
        <figcaption className="mb-2 flex flex-wrap items-center justify-between gap-2">
          <span id={id} className="text-sm text-fg-muted">
            {t('whiteboard')}
          </span>
          <Dialog.Trigger asChild>
            <Button size="sm" variant="secondary">
              <Maximize aria-hidden />
              {t('openFullScreen')}
            </Button>
          </Dialog.Trigger>
        </figcaption>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-(--z-modal)" />
          <Dialog.Content
            data-theme={theme}
            className="fixed inset-0 z-(--z-modal) flex h-dvh min-w-0 flex-col overflow-hidden bg-surface text-fg outline-none"
          >
            <div className="flex min-h-14 items-center justify-between gap-2 border-b border-border px-4 py-2">
              <Dialog.Title className="min-w-0 text-sm font-semibold">
                {t('whiteboard')}
              </Dialog.Title>
              <Dialog.Description className="sr-only">{t('whiteboardGestures')}</Dialog.Description>
              <Dialog.Close asChild>
                <IconButton tooltip={false} label={t('closeFullScreen')} icon={<X aria-hidden />} />
              </Dialog.Close>
            </div>
            <BoardCanvas
              key={canvas.key}
              theme={theme}
              initialData={initialData}
              interactive
              onNavigate={(path) => {
                setOpen(false)
                void navigate(path)
              }}
            />
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
      <div className="overflow-hidden rounded-md border border-border bg-subtle">
        <BoardCanvas key={canvas.key} theme={theme} initialData={initialData} />
      </div>
      {(linked.length > 0 || scene.some((item) => item.placeholder)) && (
        <ul className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-sm">
          {linked.map((key) => (
            <li key={key}>
              <Link className="text-accent-text hover:underline" to={href(key)!}>
                {label(key)}
              </Link>
            </li>
          ))}
          {scene.some((item) => item.placeholder) && (
            <li>
              <PrivateContent />
            </li>
          )}
        </ul>
      )}
    </figure>
  )
}

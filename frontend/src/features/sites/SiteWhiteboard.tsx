import { Excalidraw, convertToExcalidrawElements, restoreElements } from '@excalidraw/excalidraw'
import '@excalidraw/excalidraw/index.css'
import type { ExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import type {
  BinaryFileData,
  ExcalidrawInitialDataState,
  UIOptions,
} from '@excalidraw/excalidraw/types'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link, useNavigate } from 'react-router'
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
    scrollToContent: true,
  }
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
  const { t, i18n } = useTranslation('sites')
  const navigate = useNavigate()
  const id = useId()
  const placeholder = t('privateContent')
  const linked = Array.from(new Set(scene.flatMap((item) => (item.target ? [item.target] : []))))
  const links = JSON.stringify([placeholder, linked.map((key) => [href(key), label(key)])])
  const [canvas, setCanvas] = useState({ scene, links, key: 0 })
  // Excalidraw reads initialData on mount. Replace the canvas when its public scene changes.
  if (canvas.scene !== scene || canvas.links !== links) {
    setCanvas({ scene, links, key: canvas.key + 1 })
  }
  return (
    <figure aria-labelledby={id} className="min-w-0">
      <figcaption id={id} className="mb-2 text-sm text-fg-muted">
        {t('whiteboard')}
      </figcaption>
      <div className="h-96 overflow-hidden rounded-md border border-border">
        <Excalidraw
          key={canvas.key}
          viewModeEnabled
          theme={theme}
          UIOptions={controls}
          langCode={i18n.language.startsWith('it') ? 'it-IT' : 'en'}
          initialData={() => sceneOf(scene, href, label, placeholder)}
          onLinkOpen={(element, event) => {
            event.preventDefault()
            if (element.link?.startsWith('/s/')) void navigate(element.link)
          }}
        />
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

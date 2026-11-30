import { CaptureUpdateAction, Excalidraw, FONT_FAMILY, MainMenu } from '@excalidraw/excalidraw'
import '@excalidraw/excalidraw/index.css'
import type { OrderedExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import type {
  AppState,
  ExcalidrawImperativeAPI,
  ExcalidrawProps,
  UIOptions,
} from '@excalidraw/excalidraw/types'
import { Download, FileImage, Plus } from 'lucide-react'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  Suspense,
  useState,
  useSyncExternalStore,
} from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { useTranslation } from 'react-i18next'
import { ApiError } from '@/api/client'
import { realtimeSessions } from '@/features/pages/editor/realtimeSession'
import type { RealtimeSession } from '@/features/pages/editor/realtimeSession'
import { watchSync } from '@/features/pages/page/watchSync'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useTheme } from '@/lib/theme'
import { copyImage, fetchScene, uploadImage, uploadPreview } from '../api'
import { attachmentUrl } from './binding'
import type { FileReference } from './binding'
import { bindBoard, dataUrlOf } from './bindBoard'
import type { BoardBinding, BoardImageFile } from './bindBoard'
import { canvasBackground } from './canvasColor'
import { CardsContext } from '../cards/CardView'
import type { CardKind } from '../cards/links'
import { useCardsHost } from '../cards/useCardsHost'
import { exportImage, previewOf } from './images'
import type { WhiteboardCanvasProps } from './types'
import './whiteboard.css'

declare global {
  interface Window {
    EXCALIDRAW_ASSET_PATH?: string | string[]
    /** Development only: the open board, for the end-to-end suite to read its scene. */
    synaWhiteboard?: ExcalidrawImperativeAPI | null
  }
}

// The fonts drawn on the board come from this origin (see vite.config.ts), never from a CDN.
window.EXCALIDRAW_ASSET_PATH = `${import.meta.env.BASE_URL}excalidraw-assets/`

const TargetPicker = lazyWithRecovery(() =>
  import('@/features/embeds/TargetPicker').then(({ TargetPicker }) => ({ default: TargetPicker })),
)

const sessions = realtimeSessions('whiteboards')

// The preview is drawn once edits settle, not on every stroke.
const PREVIEW_DELAY_MS = 4000
const CLOSE_PREVIEW_ATTEMPTS = 3
const CLOSE_PREVIEW_WINDOW_MS = 5000
const CLOSE_PREVIEW_RETRY_MS = 1000

function previewSceneKey(elements: readonly object[], files: object): string {
  // The binding may assign new indexes. The array already records the rendered z-order.
  const ordered = elements.map((element) => {
    const content = { ...element } as { index?: unknown }
    delete content.index
    return content
  })
  return JSON.stringify({ elements: ordered, files }, (_key, value: unknown) =>
    value && typeof value === 'object' && !Array.isArray(value)
      ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => (a < b ? -1 : Number(a > b))))
      : value,
  )
}

// New shapes in the product's hand: straight edges, thin strokes, a sans label.
// What is already drawn keeps its own style.
const NEW_ELEMENTS = {
  appState: {
    currentItemRoughness: 0,
    currentItemFontFamily: FONT_FAMILY.Nunito,
    currentItemStrokeWidth: 1,
  },
}

const UI: Partial<UIOptions> = {
  canvasActions: {
    // The board is shared and saved on its own: no files, no local theme, no background
    // that only this person would see.
    loadScene: false,
    saveToActiveFile: false,
    export: false,
    saveAsImage: false,
    toggleTheme: null,
    changeViewBackgroundColor: false,
    clearCanvas: true,
  },
}

/** The name of a card's kind, which pictures of the board show in place of its title. */
function useKindName() {
  const { t } = useTranslation('embeds')
  return useCallback((kind: CardKind) => t(`cards.kind.${kind}`), [t])
}

/** The board, bound to its shared document through the realtime endpoint. */
export default function WhiteboardCanvas(props: WhiteboardCanvasProps) {
  if (props.snapshot) return <SnapshotCanvas key={props.whiteboardId} {...props} />
  return <LiveCanvas {...props} />
}

function LiveCanvas(props: WhiteboardCanvasProps) {
  const { whiteboardId } = props
  const subscribe = useCallback(
    (listener: () => void) => sessions.holdSession(whiteboardId, listener),
    [whiteboardId],
  )
  const session = useSyncExternalStore(subscribe, () => sessions.getSession(whiteboardId))
  return (
    <BoundCanvas key={`${whiteboardId}:${session.doc.clientID}`} session={session} {...props} />
  )
}

/** Brings what is drawn into view, never closer than its real size. */
function fitContent(excalidraw: ExcalidrawImperativeAPI) {
  const elements = excalidraw.getSceneElements()
  if (elements.length === 0) return
  excalidraw.scrollToContent(elements, {
    fitToViewport: true,
    viewportZoomFactor: 0.85,
    maxZoom: 1,
    animate: false,
  })
}

/** The canvas is the app's surface, in both themes. */
function useCanvasBackground(excalidraw: ExcalidrawImperativeAPI | null, theme: 'light' | 'dark') {
  useEffect(() => {
    if (!excalidraw) return
    // After the theme reached the document, to read its surface.
    const frame = requestAnimationFrame(() => {
      const surface = getComputedStyle(document.documentElement).getPropertyValue('--color-surface')
      excalidraw.updateScene({
        appState: { viewBackgroundColor: canvasBackground(surface, theme) },
        captureUpdate: CaptureUpdateAction.NEVER,
      })
    })
    return () => cancelAnimationFrame(frame)
  }, [excalidraw, theme])
}

/** A board in the trash: its stored scene to look at, without joining the session. */
function SnapshotCanvas({
  whiteboardId,
  onStatus,
  controlsRef,
  onOpenCard,
}: WhiteboardCanvasProps) {
  const { i18n } = useTranslation()
  const { resolvedTheme } = useTheme()
  const kindName = useKindName()
  const [excalidraw, setExcalidraw] = useState<ExcalidrawImperativeAPI | null>(null)
  const cards = useCardsHost({ whiteboardId, excalidraw, editable: false, onOpenCard })
  useCanvasBackground(excalidraw, resolvedTheme)

  useEffect(() => {
    if (!excalidraw) return
    controlsRef.current = {
      reconnect: () => undefined,
      exportImage: (kind) => exportImage(excalidraw, kind, kindName),
    }
    let cancelled = false
    void fetchScene(whiteboardId).then(
      (scene) => {
        if (cancelled) return
        excalidraw.updateScene({
          elements: scene.elements as unknown as OrderedExcalidrawElement[],
          captureUpdate: CaptureUpdateAction.NEVER,
        })
        requestAnimationFrame(() => fitContent(excalidraw))
        for (const [id, reference] of Object.entries(scene.files)) {
          void dataUrlOf(attachmentUrl(reference)).then((dataURL) => {
            if (cancelled) return
            const file: BoardImageFile = {
              id: id as BoardImageFile['id'],
              dataURL,
              mimeType: reference.mimeType as BoardImageFile['mimeType'],
              created: reference.created,
              sourceAttachmentId: reference.attachmentId,
            }
            excalidraw.addFiles([file])
          })
        }
        onStatus({ kind: 'saved' })
      },
      () => onStatus({ kind: 'offline', unsent: false }),
    )
    return () => {
      cancelled = true
      controlsRef.current = null
    }
  }, [excalidraw, whiteboardId, onStatus, controlsRef, kindName])

  return (
    <CardsContext.Provider value={cards.value}>
      <div className="syna-board h-full w-full" {...cards.wrapperProps}>
        <Excalidraw
          excalidrawAPI={setExcalidraw}
          {...cards.excalidrawProps}
          onChange={cards.onChange}
          viewModeEnabled
          theme={resolvedTheme}
          langCode={i18n.resolvedLanguage === 'it' ? 'it-IT' : 'en'}
          UIOptions={UI}
        >
          <MainMenu>
            <MainMenu.DefaultItems.Help />
          </MainMenu>
        </Excalidraw>
      </div>
    </CardsContext.Provider>
  )
}

function BoundCanvas({
  session,
  whiteboardId,
  hasPreview,
  user,
  canEdit,
  editable,
  onStatus,
  onPeople,
  onUploadProgress,
  onUploadFailed,
  onPreviewChanged,
  onDownload,
  controlsRef,
  autoFocus,
  focusFrom,
  onOpenCard,
}: WhiteboardCanvasProps & { session: RealtimeSession }) {
  const { t, i18n } = useTranslation('whiteboards')
  const { t: tEmbeds } = useTranslation('embeds')
  const workspace = useCurrentWorkspace()
  const kindName = useKindName()
  const { resolvedTheme } = useTheme()
  const { doc, provider } = session
  const [excalidraw, setExcalidraw] = useState<ExcalidrawImperativeAPI | null>(null)
  const [ready, setReady] = useState(() => provider.synced)
  const container = useRef<HTMLDivElement>(null)
  const opening = useRef(true)
  useLayoutEffect(() => {
    if (!excalidraw || !ready || !opening.current) return
    opening.current = false
    const active = document.activeElement
    if (autoFocus && (active === document.body || active === focusFrom?.current)) {
      container.current?.querySelector<HTMLElement>('.excalidraw-container, .excalidraw')?.focus()
    }
  }, [excalidraw, ready, autoFocus, focusFrom])
  const binding = useRef<BoardBinding | null>(null)
  const canDraw = ready && editable
  const cards = useCardsHost({ whiteboardId, excalidraw, editable: canDraw, onOpenCard })
  const writable = useRef(editable)
  const needsOpeningPreview = useRef(!hasPreview)
  useEffect(() => {
    writable.current = editable
  }, [editable])

  // Connection and saving, reported to the chrome around the canvas.
  useEffect(() => {
    const sync = watchSync(provider, doc, onStatus)
    controlsRef.current = {
      reconnect: sync.reconnect,
      exportImage: async (kind) => (excalidraw ? exportImage(excalidraw, kind, kindName) : null),
    }
    return () => {
      sync.stop()
      controlsRef.current = null
    }
  }, [provider, doc, onStatus, controlsRef, excalidraw, kindName])

  // Images in flight, each with how far it got.
  const uploads = useRef(new Map<string, number>())
  const reportUploads = useCallback(() => {
    const values = [...uploads.current.values()]
    onUploadProgress(
      values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null,
    )
  }, [onUploadProgress])
  const upload = useCallback(
    async (file: BoardImageFile) => {
      uploads.current.set(file.id, 0)
      reportUploads()
      try {
        if (file.sourceAttachmentId) return await copyImage(whiteboardId, file.sourceAttachmentId)
        const blob = await (await fetch(file.dataURL)).blob()
        const extension = file.mimeType.split('/')[1]?.replace('svg+xml', 'svg') ?? 'png'
        return await uploadImage(whiteboardId, blob, `${file.id}.${extension}`, (fraction) => {
          uploads.current.set(file.id, fraction)
          reportUploads()
        })
      } catch (error) {
        onUploadFailed()
        throw error
      } finally {
        uploads.current.delete(file.id)
        reportUploads()
      }
    },
    [whiteboardId, reportUploads, onUploadFailed],
  )

  // Excalidraw clears its scene when it unmounts, before passive effect cleanup.
  const flushPreview = useRef<(() => void) | null>(null)
  useLayoutEffect(() => () => flushPreview.current?.(), [])

  // The binding lives as long as the canvas and the session.
  useEffect(() => {
    if (!excalidraw) return
    let previewTimer: ReturnType<typeof setTimeout> | null = null
    let previewPending = false
    let previewRequest: AbortController | null = null
    const savePreview = async (attempts: number, signal: AbortSignal) => {
      if (!canEdit || !writable.current || !provider.synced) return
      let sceneStored = false
      try {
        const elements = structuredClone(excalidraw.getSceneElements())
        const files = structuredClone(excalidraw.getFiles())
        const references = new Map<string, FileReference>()
        for (const element of elements) {
          if (element.type !== 'image') continue
          const file = element.fileId ? files[element.fileId] : undefined
          const reference = file && bound.referenceOf(file)
          const { fileId } = bound.toSharedElement(element)
          if (fileId && reference) references.set(fileId, reference)
          else if (element.fileId) delete files[element.fileId]
        }
        const captured = previewSceneKey(
          elements.map(bound.toSharedElement),
          Object.fromEntries(references),
        )
        let image: Blob | null = null
        for (let attempt = 0; attempt < attempts && !signal.aborted; attempt++) {
          if (attempt > 0) {
            await new Promise((resolve) => setTimeout(resolve, CLOSE_PREVIEW_RETRY_MS))
            signal.throwIfAborted()
          }
          const scene = await fetchScene(whiteboardId, signal)
          if (captured !== previewSceneKey(scene.elements, scene.files)) continue
          sceneStored = true
          if (elements.length === 0) return
          image ??= await previewOf(elements, files, kindName)
          signal.throwIfAborted()
          if (!image) return
          try {
            await uploadPreview(whiteboardId, image, scene.version, scene.scene_hash, signal)
          } catch (error) {
            if (error instanceof ApiError && error.status === 409) continue
            throw error
          }
          signal.throwIfAborted()
          previewPending = false
          return
        }
      } catch {
        // The worker provides a preview if the client cannot save one.
      } finally {
        if (sceneStored) onPreviewChanged()
      }
    }
    const schedulePreview = () => {
      previewPending = true
      previewRequest?.abort()
      if (previewTimer) clearTimeout(previewTimer)
      previewTimer = setTimeout(() => {
        previewTimer = null
        previewRequest = new AbortController()
        void savePreview(1, previewRequest.signal)
      }, PREVIEW_DELAY_MS)
    }
    let fitted = false
    const fit = (synced: boolean) => {
      if (!synced || fitted) return
      fitted = true
      setReady(true)
      requestAnimationFrame(() => requestAnimationFrame(() => fitContent(excalidraw)))
      if (canEdit && needsOpeningPreview.current) {
        needsOpeningPreview.current = false
        schedulePreview()
      }
    }
    const bound = bindBoard({
      doc,
      awareness: provider.awareness,
      excalidraw,
      userId: user.id,
      canWrite: () => canEdit && writable.current,
      upload,
      onPeople,
      onLocalChange: schedulePreview,
      // Open on what is drawn, not on an empty corner of the board.
      onReady: () => {
        if (provider.synced) fit(true)
        else provider.on('sync', fit)
      },
    })
    binding.current = bound
    flushPreview.current = () => {
      bound.flush()
      if (previewTimer) clearTimeout(previewTimer)
      previewRequest?.abort()
      if (previewPending) {
        void savePreview(CLOSE_PREVIEW_ATTEMPTS, AbortSignal.timeout(CLOSE_PREVIEW_WINDOW_MS))
      }
    }

    // Leaving with a stroke still waiting sends it first.
    const leave = () => bound.flush()
    window.addEventListener('pagehide', leave)
    return () => {
      window.removeEventListener('pagehide', leave)
      provider.off('sync', fit)
      if (previewTimer) clearTimeout(previewTimer)
      previewRequest?.abort()
      flushPreview.current = null
      bound.destroy()
      binding.current = null
    }
  }, [
    excalidraw,
    doc,
    provider,
    user.id,
    canEdit,
    upload,
    onPeople,
    onPreviewChanged,
    whiteboardId,
    kindName,
  ])

  useEffect(() => {
    if (!import.meta.env.DEV || !excalidraw) return
    window.synaWhiteboard = excalidraw
    return () => {
      if (window.synaWhiteboard === excalidraw) window.synaWhiteboard = null
    }
  }, [excalidraw])

  useCanvasBackground(excalidraw, resolvedTheme)

  const cardsChange = cards.onChange
  const cardsPointer = cards.onPointer
  const onChange = useCallback(
    (elements: readonly OrderedExcalidrawElement[], appState: AppState) => {
      binding.current?.onChange(elements, appState)
      cardsChange(elements, appState)
    },
    [cardsChange],
  )
  const onPointerUpdate = useCallback<NonNullable<ExcalidrawProps['onPointerUpdate']>>(
    (payload) => {
      binding.current?.onPointer(payload)
      cardsPointer(payload)
    },
    [cardsPointer],
  )
  const setPicking = cards.setPicking
  const renderTopRightUI = useCallback(
    () =>
      editable ? (
        <button
          type="button"
          data-board-add-card=""
          aria-label={tEmbeds('cards.add')}
          onClick={() => setPicking(true)}
          className="syna-board-add press inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-lg border border-border bg-raised px-2.5 text-sm sm:px-3 font-medium text-fg shadow-control hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
        >
          <Plus aria-hidden className="size-4 text-fg-subtle" />
          <span className="hidden sm:inline">{tEmbeds('cards.add')}</span>
        </button>
      ) : null,
    [editable, setPicking, tEmbeds],
  )

  return (
    <CardsContext.Provider value={cards.value}>
      <div
        ref={container}
        style={{ visibility: ready ? undefined : 'hidden' }}
        className="syna-board h-full w-full"
        data-card-selected={cards.cardSelected || undefined}
        {...cards.wrapperProps}
      >
        <Excalidraw
          excalidrawAPI={setExcalidraw}
          {...cards.excalidrawProps}
          initialData={NEW_ELEMENTS}
          renderTopRightUI={renderTopRightUI}
          onChange={onChange}
          onPointerUpdate={onPointerUpdate}
          isCollaborating
          viewModeEnabled={!canDraw}
          theme={resolvedTheme}
          langCode={i18n.resolvedLanguage === 'it' ? 'it-IT' : 'en'}
          UIOptions={UI}
          handleKeyboardGlobally={false}
        >
          <MainMenu>
            <MainMenu.DefaultItems.SearchMenu />
            <MainMenu.DefaultItems.Help />
            {editable ? <MainMenu.DefaultItems.ClearCanvas /> : null}
            <MainMenu.Separator />
            <MainMenu.Item icon={<FileImage aria-hidden />} onSelect={() => onDownload('png')}>
              {t('board.exportPng')}
            </MainMenu.Item>
            <MainMenu.Item icon={<Download aria-hidden />} onSelect={() => onDownload('svg')}>
              {t('board.exportSvg')}
            </MainMenu.Item>
          </MainMenu>
        </Excalidraw>
        {cards.picking ? (
          <Suspense fallback={null}>
            <TargetPicker
              workspace={workspace}
              excludeId={whiteboardId}
              onClose={() => setPicking(false)}
              onPick={(target) => {
                setPicking(false)
                cards.addCards([target])
              }}
            />
          </Suspense>
        ) : null}
      </div>
    </CardsContext.Provider>
  )
}

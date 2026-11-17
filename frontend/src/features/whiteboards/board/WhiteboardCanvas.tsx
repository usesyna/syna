import { CaptureUpdateAction, Excalidraw, MainMenu, WelcomeScreen } from '@excalidraw/excalidraw'
import '@excalidraw/excalidraw/index.css'
import type { OrderedExcalidrawElement } from '@excalidraw/excalidraw/element/types'
import type {
  AppState,
  BinaryFileData,
  ExcalidrawImperativeAPI,
  ExcalidrawProps,
  UIOptions,
} from '@excalidraw/excalidraw/types'
import { Download, FileImage } from 'lucide-react'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { realtimeSessions } from '@/features/pages/editor/realtimeSession'
import type { RealtimeSession } from '@/features/pages/editor/realtimeSession'
import { watchSync } from '@/features/pages/page/watchSync'
import { useTheme } from '@/lib/theme'
import { fetchScene, uploadImage, uploadPreview } from '../api'
import { attachmentUrl } from './binding'
import { bindBoard, dataUrlOf } from './bindBoard'
import type { BoardBinding } from './bindBoard'
import { canvasBackground } from './canvasColor'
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

const sessions = realtimeSessions('whiteboards')

// The preview is drawn once edits settle, not on every stroke.
const PREVIEW_DELAY_MS = 4000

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

/** The board, bound to its shared document through the realtime endpoint. */
export default function WhiteboardCanvas(props: WhiteboardCanvasProps) {
  if (props.snapshot) return <SnapshotCanvas key={props.whiteboardId} {...props} />
  return <LiveCanvas {...props} />
}

function LiveCanvas(props: WhiteboardCanvasProps) {
  const { whiteboardId } = props
  const subscribe = useCallback(() => sessions.holdSession(whiteboardId), [whiteboardId])
  const session = useSyncExternalStore(subscribe, () => sessions.getSession(whiteboardId))
  return <BoundCanvas key={whiteboardId} session={session} {...props} />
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
function SnapshotCanvas({ whiteboardId, onStatus, controlsRef }: WhiteboardCanvasProps) {
  const { i18n } = useTranslation()
  const { resolvedTheme } = useTheme()
  const [excalidraw, setExcalidraw] = useState<ExcalidrawImperativeAPI | null>(null)
  useCanvasBackground(excalidraw, resolvedTheme)

  useEffect(() => {
    if (!excalidraw) return
    controlsRef.current = {
      reconnect: () => undefined,
      exportImage: (kind) => exportImage(excalidraw, kind),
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
            excalidraw.addFiles([{ ...reference, id, dataURL } as unknown as BinaryFileData])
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
  }, [excalidraw, whiteboardId, onStatus, controlsRef])

  return (
    <div className="syna-board h-full w-full">
      <Excalidraw
        excalidrawAPI={setExcalidraw}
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
  )
}

function BoundCanvas({
  session,
  whiteboardId,
  user,
  canEdit,
  editable,
  onStatus,
  onPeople,
  onUploadProgress,
  onUploadFailed,
  onPreviewSaved,
  onDownload,
  controlsRef,
  autoFocus,
}: WhiteboardCanvasProps & { session: RealtimeSession }) {
  const { t, i18n } = useTranslation('whiteboards')
  const { resolvedTheme } = useTheme()
  const { doc, provider } = session
  const [excalidraw, setExcalidraw] = useState<ExcalidrawImperativeAPI | null>(null)
  const binding = useRef<BoardBinding | null>(null)
  const writable = useRef(editable)
  useEffect(() => {
    writable.current = editable
  }, [editable])

  // Connection and saving, reported to the chrome around the canvas.
  useEffect(() => {
    const sync = watchSync(provider, doc, onStatus)
    controlsRef.current = {
      reconnect: sync.reconnect,
      exportImage: async (kind) => (excalidraw ? exportImage(excalidraw, kind) : null),
    }
    return () => {
      sync.stop()
      controlsRef.current = null
    }
  }, [provider, doc, onStatus, controlsRef, excalidraw])

  // Images in flight, each with how far it got.
  const uploads = useRef(new Map<string, number>())
  const reportUploads = useCallback(() => {
    const values = [...uploads.current.values()]
    onUploadProgress(
      values.length ? values.reduce((sum, value) => sum + value, 0) / values.length : null,
    )
  }, [onUploadProgress])
  const upload = useCallback(
    async (file: BinaryFileData) => {
      uploads.current.set(file.id, 0)
      reportUploads()
      try {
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

  // The binding lives as long as the canvas and the session.
  useEffect(() => {
    if (!excalidraw) return
    let previewTimer: ReturnType<typeof setTimeout> | null = null
    const savePreview = () => {
      previewTimer = null
      void previewOf(excalidraw)
        .then((image) => (image ? uploadPreview(whiteboardId, image) : undefined))
        .then(onPreviewSaved)
        .catch(() => undefined)
    }
    let fitted = false
    const fit = () => {
      if (fitted) return
      fitted = true
      requestAnimationFrame(() => requestAnimationFrame(() => fitContent(excalidraw)))
    }
    const bound = bindBoard({
      doc,
      awareness: provider.awareness,
      excalidraw,
      userId: user.id,
      canWrite: () => canEdit && writable.current,
      upload,
      onPeople,
      onLocalChange: () => {
        if (previewTimer) clearTimeout(previewTimer)
        previewTimer = setTimeout(savePreview, PREVIEW_DELAY_MS)
      },
      // Open on what is drawn, not on an empty corner of the board.
      onReady: () => {
        if (provider.synced) fit()
        else provider.on('sync', fit)
      },
    })
    binding.current = bound

    // Leaving with a stroke still waiting sends it first.
    const leave = () => bound.flush()
    window.addEventListener('pagehide', leave)
    return () => {
      window.removeEventListener('pagehide', leave)
      provider.off('sync', fit)
      if (previewTimer) {
        clearTimeout(previewTimer)
        savePreview()
      }
      bound.destroy()
      binding.current = null
    }
  }, [excalidraw, doc, provider, user.id, canEdit, upload, onPeople, onPreviewSaved, whiteboardId])

  useEffect(() => {
    if (!import.meta.env.DEV || !excalidraw) return
    window.synaWhiteboard = excalidraw
    return () => {
      if (window.synaWhiteboard === excalidraw) window.synaWhiteboard = null
    }
  }, [excalidraw])

  useCanvasBackground(excalidraw, resolvedTheme)

  const onChange = useCallback(
    (elements: readonly OrderedExcalidrawElement[], appState: AppState) =>
      binding.current?.onChange(elements, appState),
    [],
  )
  const onPointerUpdate = useCallback<NonNullable<ExcalidrawProps['onPointerUpdate']>>(
    (payload) => binding.current?.onPointer(payload),
    [],
  )

  return (
    <div className="syna-board h-full w-full">
      <Excalidraw
        excalidrawAPI={setExcalidraw}
        onChange={onChange}
        onPointerUpdate={onPointerUpdate}
        isCollaborating
        viewModeEnabled={!editable}
        theme={resolvedTheme}
        langCode={i18n.resolvedLanguage === 'it' ? 'it-IT' : 'en'}
        UIOptions={UI}
        autoFocus={autoFocus}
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
        {editable ? (
          <WelcomeScreen>
            <WelcomeScreen.Hints.ToolbarHint />
            <WelcomeScreen.Hints.HelpHint />
          </WelcomeScreen>
        ) : null}
      </Excalidraw>
    </div>
  )
}

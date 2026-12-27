import { CaptureUpdateAction, viewportCoordsToSceneCoords } from '@excalidraw/excalidraw'
import type {
  ExcalidrawEmbeddableElement,
  NonDeleted,
  OrderedExcalidrawElement,
} from '@excalidraw/excalidraw/element/types'
import type {
  AppState,
  ExcalidrawImperativeAPI,
  ExcalidrawProps,
} from '@excalidraw/excalidraw/types'
import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState } from 'react'
import type { DragEvent, MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { useProjects } from '@/api/hooks'
import { pageKeys, useRestorePage } from '@/features/pages/api'
import { pagePaths } from '@/features/pages/paths'
import { draggedRow } from '@/features/pages/tree/ProjectPageTree'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { serverOrigin } from '@/lib/server'
import { useRestoreWhiteboard } from '../api'
import { whiteboardPaths } from '../paths'
import { useBoardCards } from './api'
import { CardView } from './CardView'
import type { CardsValue } from './CardView'
import { newCardElement } from './elements'
import { cardOf, isCardLink, parsePastedLinks } from './links'
import type { CardTarget } from './links'
import { CARD_SIZE } from './state'
import type { BoardCard } from './state'

// A card just drawn by someone is looked up at most this often.
const LOOKUP_MS = 1_500
const GAP = 24

export interface CardsHostOptions {
  whiteboardId: string
  excalidraw: ExcalidrawImperativeAPI | null
  /** Whether this person may add cards and move them now. */
  editable: boolean
  /** Opens a page or a database beside the board; without it, they open as pages. */
  onOpenCard?: (target: CardTarget) => void
}

/** The scene point under a place of the window. */
function scenePoint(appState: AppState, clientX: number, clientY: number) {
  return viewportCoordsToSceneCoords({ clientX, clientY }, appState)
}

function cardAt(excalidraw: ExcalidrawImperativeAPI, x: number, y: number) {
  const elements = excalidraw.getSceneElements()
  for (let index = elements.length - 1; index >= 0; index -= 1) {
    const element = elements[index]!
    const target = cardOf(element as Parameters<typeof cardOf>[0])
    if (
      target &&
      x >= element.x &&
      x <= element.x + element.width &&
      y >= element.y &&
      y <= element.y + element.height
    ) {
      return target
    }
  }
  return null
}

/**
 * Everything the canvas needs for cards: what they show (read for this person),
 * how they are added (picker, paste, drop from the page tree) and opened (the
 * button on a selected card, a double click, the link handle), and the
 * Excalidraw props that keep every other embed out.
 */
export function useCardsHost({ whiteboardId, excalidraw, editable, onOpenCard }: CardsHostOptions) {
  const { t } = useTranslation('embeds')
  const navigate = useNavigate()
  const notify = useToast()
  const queryClient = useQueryClient()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id)
  const cards = useBoardCards(whiteboardId)
  const restorePage = useRestorePage()
  const restoreBoard = useRestoreWhiteboard()
  const [restoring, setRestoring] = useState<string | null>(null)
  const [picking, setPicking] = useState(false)
  const [cardSelected, setCardSelected] = useState(false)
  const lastLookup = useRef(0)
  const pointer = useRef<{ x: number; y: number } | null>(null)

  const byId = useMemo(
    () => new Map((cards.data?.cards ?? []).map((card) => [card.id, card])),
    [cards.data],
  )

  const open = useCallback(
    (target: CardTarget) => {
      const entry = byId.get(target.id)
      if (!entry || entry.state === 'restricted') return
      const slug = projects.data?.find((project) => project.id === entry.project_id)?.slug ?? '-'
      if (target.kind === 'whiteboard' || entry.kind === 'whiteboard') {
        // Another board opens in its place; the browser's back comes back here.
        void navigate(whiteboardPaths.board(workspace.slug, slug, target.id))
      } else if (onOpenCard) {
        onOpenCard({ kind: entry.kind, id: target.id })
      } else {
        void navigate(pagePaths.page(workspace.slug, slug, target.id))
      }
    },
    [byId, projects.data, navigate, workspace.slug, onOpenCard],
  )

  const restore = useCallback(
    (card: BoardCard) => {
      setRestoring(card.id)
      const done = {
        onSettled: () => setRestoring(null),
        onError: (error: unknown) =>
          notify({
            tone: 'error',
            title: t('cards.restoreFailed'),
            description: errorMessage(error),
          }),
      }
      if (card.kind === 'whiteboard') restoreBoard.mutate(card.id, done)
      else restorePage.mutate(card.id, done)
    },
    [restoreBoard, restorePage, notify, t],
  )

  const value: CardsValue = useMemo(
    () => ({
      cards: byId,
      waiting: cards.isPending || cards.isFetching,
      open,
      restore,
      restoring,
      viewOnly: !editable,
    }),
    [byId, cards.isPending, cards.isFetching, open, restore, restoring, editable],
  )

  /** Puts cards on the board, side by side from a point (the centre of the view by default). */
  const addCards = useCallback(
    (targets: CardTarget[], at?: { x: number; y: number }) => {
      if (!excalidraw || targets.length === 0) return
      const appState = excalidraw.getAppState()
      const center =
        at ??
        scenePoint(
          appState,
          appState.offsetLeft + appState.width / 2,
          appState.offsetTop + appState.height / 2,
        )
      const span = targets.length * CARD_SIZE.width + (targets.length - 1) * GAP
      const added = targets.map((target, index) =>
        newCardElement(target, {
          x: center.x - span / 2 + CARD_SIZE.width / 2 + index * (CARD_SIZE.width + GAP),
          y: center.y,
        }),
      )
      excalidraw.updateScene({
        elements: [
          ...excalidraw.getSceneElementsIncludingDeleted(),
          ...added,
        ] as OrderedExcalidrawElement[],
        appState: {
          selectedElementIds: Object.fromEntries(added.map((element) => [element.id, true])),
        },
        captureUpdate: CaptureUpdateAction.IMMEDIATELY,
      })
      void cards.refetch()
    },
    [excalidraw, cards],
  )

  /** A pasted page link is a page: a database is told apart once it is read. */
  const refine = useCallback(
    async (targets: CardTarget[]): Promise<CardTarget[]> =>
      Promise.all(
        targets.map(async (target) => {
          if (target.kind !== 'page') return target
          try {
            const page = await queryClient.fetchQuery({
              queryKey: pageKeys.page(target.id),
              queryFn: () =>
                unwrap(
                  api.GET('/api/v1/pages/{page_id}', { params: { path: { page_id: target.id } } }),
                ),
              staleTime: 60_000,
            })
            return page.kind === 'database' ? { ...target, kind: 'database' as const } : target
          } catch {
            // Unreadable: the card is drawn anyway and shows what this person may see.
            return target
          }
        }),
      ),
    [queryClient],
  )

  const onPaste = useCallback<NonNullable<ExcalidrawProps['onPaste']>>(
    (data) => {
      if (!editable || !data.text) return true
      const targets = parsePastedLinks(data.text, serverOrigin)
      if (!targets) return true
      const at = pointer.current ?? undefined
      void refine(targets).then((refined) => addCards(refined, at))
      return false
    },
    [editable, refine, addCards],
  )

  const onLinkOpen = useCallback<NonNullable<ExcalidrawProps['onLinkOpen']>>(
    (element, event) => {
      const target = cardOf(element as Parameters<typeof cardOf>[0])
      if (!target) return
      event.preventDefault()
      open(target)
    },
    [open],
  )

  const renderEmbeddable = useCallback(
    (element: NonDeleted<ExcalidrawEmbeddableElement>, appState: AppState) => {
      const target = cardOf(element as Parameters<typeof cardOf>[0])
      if (!target) return <span className="block h-full w-full rounded-[inherit] bg-subtle" />
      const selectedIds = Object.keys(appState.selectedElementIds)
      return (
        <CardView
          target={target}
          height={element.height}
          zoom={appState.zoom.value}
          selected={selectedIds.length === 1 && selectedIds[0] === element.id}
        />
      )
    },
    [],
  )

  /** Called with every change of the scene, after the binding. */
  const onChange = useCallback(
    (elements: readonly OrderedExcalidrawElement[], appState: AppState) => {
      // A card is never "interacted with" like a web page: it opens on purpose instead.
      if (appState.activeEmbeddable?.state === 'active' && excalidraw) {
        const id = appState.activeEmbeddable.element.id
        requestAnimationFrame(() => {
          if (excalidraw.getAppState().activeEmbeddable?.element.id === id) {
            excalidraw.updateScene({
              appState: { activeEmbeddable: null },
              captureUpdate: CaptureUpdateAction.NEVER,
            })
          }
        })
      }
      const selected = Object.keys(appState.selectedElementIds)
      const one = selected.length === 1 ? elements.find((el) => el.id === selected[0]) : undefined
      const isCard = Boolean(one && cardOf(one as Parameters<typeof cardOf>[0]))
      setCardSelected((current) => (current === isCard ? current : isCard))
      // A card someone just drew is looked up once the server has it.
      if (!cards.data || cards.isFetching) return
      const now = Date.now()
      if (now - lastLookup.current < LOOKUP_MS) return
      for (const element of elements) {
        const target = cardOf(element as Parameters<typeof cardOf>[0])
        if (target && !byId.has(target.id) && !cards.data.truncated) {
          lastLookup.current = now
          void cards.refetch()
          return
        }
      }
    },
    [excalidraw, cards, byId],
  )

  const onPointer = useCallback((payload: { pointer: { x: number; y: number } }) => {
    pointer.current = { x: payload.pointer.x, y: payload.pointer.y }
  }, [])

  const onDoubleClick = useCallback(
    (event: MouseEvent) => {
      if (!excalidraw) return
      const point = scenePoint(excalidraw.getAppState(), event.clientX, event.clientY)
      const target = cardAt(excalidraw, point.x, point.y)
      if (target) open(target)
    },
    [excalidraw, open],
  )

  const onDragOver = useCallback(
    (event: DragEvent) => {
      if (!editable || !draggedRow()) return
      event.preventDefault()
      event.stopPropagation()
      event.dataTransfer.dropEffect = 'copy'
    },
    [editable],
  )
  const onDrop = useCallback(
    (event: DragEvent) => {
      const row = draggedRow()
      if (!editable || !row || !excalidraw) return
      event.preventDefault()
      event.stopPropagation()
      const kind = row.kind === 'whiteboard' || row.kind === 'database' ? row.kind : 'page'
      if (row.id === whiteboardId) return
      addCards(
        [{ kind, id: row.id }],
        scenePoint(excalidraw.getAppState(), event.clientX, event.clientY),
      )
    },
    [editable, excalidraw, addCards, whiteboardId],
  )

  return {
    value,
    picking,
    setPicking,
    addCards,
    cardSelected,
    excalidrawProps: {
      // Only the app's own cards: any other embed stays a placeholder and loads nothing.
      validateEmbeddable: isCardLink,
      renderEmbeddable,
      onPaste,
      onLinkOpen,
    },
    onChange,
    onPointer,
    wrapperProps: {
      onDoubleClick,
      onDragOverCapture: onDragOver,
      onDropCapture: onDrop,
    },
  }
}

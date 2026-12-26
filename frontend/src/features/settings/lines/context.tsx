import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useLocation, useSearchParams } from 'react-router'
import { useMe } from '@/api/hooks'
import { ProjectScopeContext } from '@/features/projects/scope'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import type { LineId, PageId, Viewer } from './registry'

/** What happened to the last change of a line. */
export type SaveState =
  | { status: 'saving' }
  | { status: 'saved'; undo?: () => void }
  | { status: 'failed'; error: unknown; retry: () => void }

interface SaveOptions {
  /** Puts the previous value back. Only where the server can really take the step back. */
  undo?: () => Promise<unknown>
  /** Keeps the line open, when it holds several fields. */
  keepOpen?: boolean
  /** Failures the line explains by itself, where trying the same again is no use. */
  explained?: (error: unknown) => boolean
}

export interface PageState {
  page: PageId
  viewer: Viewer
  /** The one line open, by its id: `you.theme`, or `person:<id>` for a thing. */
  open: string | null
  setOpen: (id: string | null) => void
  /** The line the address asked for: it comes into view. */
  asked: string | null
  saves: Record<string, SaveState | undefined>
  save: (id: string, run: () => Promise<unknown>, options?: SaveOptions) => Promise<boolean>
  /** In the search: the lines to show, and nothing else of the page. */
  found: ReadonlySet<LineId> | null
}

export const PageStateContext = createContext<PageState | null>(null)

export function usePageState(): PageState {
  const state = useContext(PageStateContext)
  if (!state) throw new Error('A settings line needs its page around it')
  return state
}

/** Whether the page is drawn inside the results of the search. */
export function useSearching(): boolean {
  return useContext(PageStateContext)?.found != null
}

/** True inside the body of an open line: what is drawn there does not repeat its title. */
export const LineBodyContext = createContext(false)

/** The lines the search found, for the pages drawn inside it. */
export const FoundContext = createContext<ReadonlySet<LineId> | null>(null)

/** Who is looking, in the workspace and the project on screen. */
export function useViewer(): Viewer {
  const workspace = useCurrentWorkspace()
  const project = useContext(ProjectScopeContext) ?? undefined
  const instanceAdmin = Boolean(useMe().data?.user.is_instance_admin)
  return useMemo(() => ({ workspace, project, instanceAdmin }), [workspace, project, instanceAdmin])
}

const SAVED_FOR = 7000

function floating(): boolean {
  return Boolean(
    document.querySelector(
      '[role=dialog], [role=alertdialog], [role=menu], [data-radix-popper-content-wrapper]',
    ),
  )
}

/** Holds which line is open and what was just saved, for one page or for the search. */
export function PageStateProvider({
  page,
  start = null,
  children,
}: {
  page: PageId
  /** The line open when the page opens, because it is the reason to come. */
  start?: LineId | null
  children: ReactNode
}) {
  const viewer = useViewer()
  const found = useContext(FoundContext)
  const [params, setParams] = useSearchParams()
  const { key: visit } = useLocation()
  const wanted = found ? null : params.get('open')
  const [open, setOpen] = useState<string | null>(wanted ?? (found ? null : start))
  const [asked, setAsked] = useState({ line: wanted, visit })
  const [saves, setSaves] = useState<PageState['saves']>({})
  const timers = useRef(new Map<string, number>())

  // An address inside the page opens its line; then the address forgets it, so that going
  // back does not open it again.
  if (wanted && visit !== asked.visit) {
    setAsked({ line: wanted, visit })
    setOpen(wanted)
  }
  useEffect(() => {
    if (!wanted) return
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        next.delete('open')
        return next
      },
      { replace: true, preventScrollReset: true },
    )
  }, [wanted, setParams])

  useEffect(() => {
    const running = timers.current
    return () => running.forEach((timer) => window.clearTimeout(timer))
  }, [])

  // Escape closes the open line before it leaves Settings (see `useSettingsKeys`).
  useEffect(() => {
    if (!open) return
    function onKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape' || event.defaultPrevented || floating()) return
      event.preventDefault()
      const line = document.querySelector<HTMLElement>(`[data-line="${CSS.escape(open!)}"]`)
      setOpen(null)
      line?.querySelector<HTMLElement>('button')?.focus()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [open])

  const save = useCallback<PageState['save']>(async (id, run, options = {}) => {
    const set = (state: SaveState | undefined) =>
      setSaves((current) => ({ ...current, [id]: state }))
    const attempt = async (step: () => Promise<unknown>, undo?: () => Promise<unknown>) => {
      window.clearTimeout(timers.current.get(id))
      set({ status: 'saving' })
      try {
        await step()
      } catch (error) {
        set(
          options.explained?.(error)
            ? undefined
            : { status: 'failed', error, retry: () => void attempt(step, undo) },
        )
        return false
      }
      set({ status: 'saved', undo: undo && (() => void attempt(undo)) })
      timers.current.set(
        id,
        window.setTimeout(() => set(undefined), SAVED_FOR),
      )
      return true
    }
    const done = await attempt(run, options.undo)
    if (done && !options.keepOpen) setOpen((current) => (current === id ? null : current))
    return done
  }, [])

  const value = useMemo<PageState>(
    () => ({ page, viewer, open, setOpen, asked: asked.line, saves, save, found }),
    [page, viewer, open, asked.line, saves, save, found],
  )
  return <PageStateContext.Provider value={value}>{children}</PageStateContext.Provider>
}

/**
 * Saves the changes of one line. "Saved" (with "Undo" when `undo` is given) appears beside the
 * line, a failure under its value, and the line closes unless `keepOpen`.
 */
export function useSaveLine(id: string) {
  const { save, saves } = usePageState()
  return {
    save: useCallback(
      (run: () => Promise<unknown>, options?: SaveOptions) => save(id, run, options),
      [id, save],
    ),
    saving: saves[id]?.status === 'saving',
  }
}

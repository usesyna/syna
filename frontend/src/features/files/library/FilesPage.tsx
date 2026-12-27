import { useQueries, useQueryClient } from '@tanstack/react-query'
import type { QueryObserverResult } from '@tanstack/react-query'
import { CornerDownRight, Download, Keyboard, Link2, RotateCcw, Trash2, Upload } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import type { CSSProperties, KeyboardEvent, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate, useParams, useSearchParams } from 'react-router'
import type { Project } from '@/api/hooks'
import { errorMessage } from '@/api/errors'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LoadError } from '@/components/LoadError'
import { Button, IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import { Spinner } from '@/components/ui/Spinner'
import { Tooltip } from '@/components/ui/Tooltip'
import { UploadDialog } from '@/features/files/UploadDialog'
import { ShortcutsDialog } from '@/features/memories/ShortcutsDialog'
import type { ShortcutGroup } from '@/features/memories/ShortcutsDialog'
import { canEditIn } from '@/features/pages/roles'
import { useProjectScope, useScopedTitle } from '@/features/projects/scope'
import { useDebouncedValue } from '@/features/search/api'
import { useShell } from '@/features/shell/ShellContext'
import { TopBarSlot, useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { FILES_ALONE } from '@/lib/layout'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { formatNumber } from '@/lib/format'
import { historyOrder, useHistoryShortcut } from '@/lib/historyShortcut'
import type { HistoryDirection } from '@/lib/historyShortcut'
import { paths } from '@/lib/paths'
import { useToast, useToastHandle } from '@/lib/toast'
import {
  batchFilesQuery,
  outcome,
  trashesWithPage,
  useFileBatches,
  useFileDetail,
  useFileList,
  useFilesSummary,
  useRestoreFiles,
  useTrashFiles,
} from './api'
import { BulkBar, BulkDivider } from './BulkBar'
import type { FileBatch, ProjectFile } from './api'
import { useShareActions } from './details'
import { FilterBar } from './FilterBar'
import { FileTable, FileTableSkeleton } from './FileTable'
import { hasFilters, readFilters, summaryOrigins, toQuery, writeFilters } from './filters'
import { LENSES } from './filters'
import type { FilesFilters, Lens } from './filters'
import { initiallyOpen } from './grouping'
import { HealthStrip, LensLine } from './HealthStrip'
import { batchNav, fileNav, Ledger, LedgerSkeleton } from './Ledger'
import { ChoiceBox, useBytes } from './marks'
import { PreviewPanel, ShowOriginal } from './PreviewPanel'
import { InsertPicker } from './InsertPicker'
import { QuickLook } from './QuickLook'
import { Thumbnail } from './Thumbnail'
import {
  emptySelection,
  extend,
  groupState,
  toggle as toggleOne,
  toggleAll,
  without,
} from './selection'
import type { Selection } from './selection'
import { SelectionSummary } from './SelectionSummary'
import { useFileKeys } from './useFileKeys'

const TYPING_MS = 150
/** The files of each batch's own list, in the order of the batches; stable while none changes. */
const listedFiles = (results: QueryObserverResult<ProjectFile[]>[]) =>
  results.map((result) => result.data)
/** The last move to the trash: what Undo and ⌘Z bring back, until they do. */
interface Trashed {
  at: number
  /** The files still in the trash; one restored by hand leaves the list. */
  files: ProjectFile[]
  /** Imported files that stayed with their page. */
  kept: number
  toast: number
  restoring: boolean
}

/** Where the Files tab takes its phone layout: no side panel, no peek, rows as two lines. */

/** `p/:project/files`: every file of the project the reader can open. */
export function FilesPage() {
  const project = useProjectScope()
  const { t } = useTranslation('projects')
  useScopedTitle(t('tabs.files'))
  // The tab only exists under a project.
  return project ? <ProjectFiles key={project.id} project={project} /> : null
}

function ProjectFiles({ project }: { project: Project }) {
  const { t, i18n } = useTranslation('files')
  const [params, setParams] = useSearchParams()
  const filters = readFilters(params)
  const q = useDebouncedValue(filters.q, TYPING_MS)
  const query = toQuery(filters, q)
  const canEdit = canEditIn(project)
  const scroller = useShell().scrollElement
  const bytes = useBytes()
  const searchRef = useRef<HTMLInputElement>(null)
  const rootRef = useRef<HTMLDivElement>(null)
  const sentinel = useRef<HTMLDivElement>(null)
  const [uploading, setUploading] = useState(false)
  const [opened, setOpened] = useState<Set<string> | null>(null)
  const [focus, setFocus] = useState<string | null>(null)
  const [peek, setPeek] = useState<string | null>(null)
  const [barHeight, setBarHeight] = useState(53)
  const [showKeys, setShowKeys] = useState(false)
  // Bumped when the keyboard moves, so that the row it lands on scrolls into view.
  const [moved, setMoved] = useState(0)
  const [selected, setSelected] = useState<Selection>(emptySelection)
  const [anchor, setAnchor] = useState<string | null>(null)
  const [confirming, setConfirming] = useState<ProjectFile[] | null>(null)
  const [inserting, setInserting] = useState<{ file: ProjectFile; anchor: HTMLElement } | null>(
    null,
  )
  // The last move to the trash, for Undo and ⌘Z.
  const lastTrash = useRef<Trashed | null>(null)
  const share = useShareActions(project)
  const toast = useToast()
  const toasts = useToastHandle()
  const trash = useTrashFiles(project.id)
  const restore = useRestoreFiles(project.id)
  const navigate = useNavigate()
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const { fileId } = useParams()
  // A search lists matching files in the table, whatever the view.
  const table = filters.view === 'all' || q.trim().length > 0

  const summary = useFilesSummary(project.id, summaryOrigins(filters), query.state)
  const batches = useFileBatches(project.id, query, !table)
  const list = useFileList(project.id, query, filters.sort, filters.order, table)
  const loaded = batches.data?.pages.flatMap((page) => page.batches) ?? []
  const rows = list.data?.pages.flatMap((page) => page.files) ?? []
  const open = opened ?? new Set(initiallyOpen(loaded))
  const filtered = hasFilters(filters)
  const current = table ? list : batches
  // The rows of the last filters, still on screen while the new ones load: nothing acts on them.
  const stale = current.isPlaceholderData

  // Other filters may hide what was focused or chosen: none of it stays.
  const scope = JSON.stringify([query, table])
  const [seenScope, setSeenScope] = useState(scope)
  if (seenScope !== scope) {
    setSeenScope(scope)
    setFocus(null)
    setAnchor(null)
    setSelected(emptySelection)
    setPeek(null)
  }
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = batches

  const forceOpen = Boolean(filters.lens || filters.type || filters.by || filters.origin)
  const isOpen = (batch: FileBatch) => forceOpen || open.has(batch.id)
  // A batch with more than 24 files lists them all once its own list has loaded: the ledger
  // draws them and the keyboard walks them from the same lists, loaded when the batch is open.
  const longBatches = table ? [] : loaded.filter((batch) => batch.more)
  const longLists = useQueries({
    queries: longBatches.map((batch) => ({
      ...batchFilesQuery(project.id, batch.id, query),
      enabled: isOpen(batch),
    })),
    combine: listedFiles,
  })
  const listOf = new Map(longBatches.map((batch, index) => [batch.id, longLists[index]]))
  const filesOf = (batch: FileBatch) => listOf.get(batch.id) ?? batch.files
  // Every file of the current results by id, built once per change of the results.
  const batchPages = batches.data?.pages
  const listPages = list.data?.pages
  const known = useMemo(() => {
    const files = new Map<string, ProjectFile>()
    const add = (items: readonly ProjectFile[] | undefined) => {
      for (const file of items ?? []) files.set(file.id, file)
    }
    if (table) {
      for (const page of listPages ?? []) add(page.files)
    } else {
      for (const page of batchPages ?? []) for (const batch of page.batches) add(batch.files)
      for (const items of longLists) add(items)
    }
    return files
  }, [table, listPages, batchPages, longLists])
  // What the keyboard walks through and Quick Look pages through, in the order shown.
  const navs = table
    ? rows.map((file) => fileNav(file.id))
    : loaded.flatMap((batch) => [
        batchNav(batch.id),
        ...(isOpen(batch) ? filesOf(batch).map((file) => fileNav(file.id)) : []),
      ])
  const shown: ProjectFile[] = table
    ? rows
    : loaded.flatMap((batch) => (isOpen(batch) ? filesOf(batch) : []))
  const here = focus ?? (table ? (navs[0] ?? null) : null)
  const focusedId = here?.startsWith('f:') ? here.slice(2) : null
  const focusedFile = focusedId ? known.get(focusedId) : undefined

  // Quick Look is the file's own address: a copied link opens it here.
  const filesPath = paths.projectTab(workspace.slug, project.slug, 'files')
  const detail = useFileDetail(project.id, fileId, query.state)
  const looked = fileId ? (known.get(fileId) ?? detail.data) : undefined
  // Quick Look and the insert picker open from no trigger: what had the keyboard gets it back,
  // or the list when that is gone (a file moved to the trash, a peek closed).
  const lookedFrom = useRef<HTMLElement | null>(null)
  const insertedFrom = useRef<HTMLElement | null>(null)
  const focused = () => {
    const active = document.activeElement
    return active instanceof HTMLElement && active !== document.body ? active : null
  }
  const giveBack = (target: HTMLElement | null, event: Event) => {
    event.preventDefault()
    if (target?.isConnected) target.focus()
    else focusList()
  }
  const openQuickLook = (file: ProjectFile) => {
    if (!fileId) lookedFrom.current = focused()
    setFocus(fileNav(file.id))
    void navigate(
      { pathname: `${filesPath}/${file.id}`, search: params.toString() },
      { replace: true },
    )
  }
  const closeQuickLook = () =>
    void navigate({ pathname: filesPath, search: params.toString() }, { replace: true })
  // A link to a file that went for good, or that this reader cannot open: said, with a way back.
  const missing =
    fileId && !looked && detail.isError ? (
      <div
        role="alert"
        className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-md bg-warning-soft px-3 py-2.5 text-sm text-warning-text"
      >
        <p className="min-w-0 flex-1">
          <b className="font-semibold">{t('library.missing.title')}</b> {t('library.missing.body')}
        </p>
        <Button size="sm" onClick={closeQuickLook}>
          {t('library.missing.back')}
        </Button>
      </div>
    ) : null

  // On a phone there is no room beside or under a row: a tapped file opens full screen.
  const phone = useMediaQuery(FILES_ALONE)
  const focusRow = (nav: string) => {
    setFocus(nav)
    const file = phone ? rows.find((item) => fileNav(item.id) === nav) : undefined
    if (file) openQuickLook(file)
  }
  const peekOrLook = (id: string | null) => {
    const file = phone && id ? shown.find((item) => item.id === id) : undefined
    if (file) openQuickLook(file)
    else setPeek(id)
  }

  const setFilters = (next: FilesFilters) => {
    setParams(writeFilters(params, next), { replace: true })
    setPeek(null)
    setSelected(emptySelection)
  }
  const setLens = (lens: Lens | undefined) => setFilters({ ...filters, lens })

  const toggle = (batchId: string) => {
    const next = new Set(open)
    if (next.has(batchId)) next.delete(batchId)
    else next.add(batchId)
    setOpened(next)
  }

  const moveFocus = (step: number) => {
    if (!navs.length) return
    const at = here ? navs.indexOf(here) : -1
    const next = at < 0 ? navs[0] : navs[Math.max(0, Math.min(navs.length - 1, at + step))]
    if (!next) return
    if (peek && next !== fileNav(peek)) setPeek(null)
    setFocus(next)
    setMoved((count) => count + 1)
  }
  const batchAt = (nav: string | null) => loaded.find((batch) => batchNav(batch.id) === nav)
  const batchOfFile = (id: string) =>
    loaded.find((batch) => filesOf(batch).some((file) => file.id === id))
  const order = shown.map((file) => file.id)
  const chosenFiles = [...selected]
    .map((id) => known.get(id))
    .filter((file): file is ProjectFile => Boolean(file))
  const chosenBytes = chosenFiles.reduce((sum, file) => sum + file.size_bytes, 0)
  // What the trash and Restore act on: imported files go only with their page.
  const chosenMovable = chosenFiles.filter((file) => !trashesWithPage(file))

  const check = (file: ProjectFile, range: boolean) => {
    setSelected(range ? extend(selected, order, anchor, file.id) : toggleOne(selected, file.id))
    setAnchor(file.id)
  }
  // The filters a choice that waits for the server started from: it lands only if they still hold.
  const scopeRef = useRef(scope)
  useLayoutEffect(() => {
    scopeRef.current = scope
  })
  const whileSame = <T,>(work: Promise<T> | T, then: (value: T) => void) => {
    const started = scope
    void Promise.resolve(work).then(
      (value) => {
        if (scopeRef.current === started) then(value)
      },
      (error: unknown) =>
        toast({ tone: 'error', title: t('library.listFailed'), description: errorMessage(error) }),
    )
  }
  // Every file of a batch, also those past the 24 it came with: at once when already listed.
  const allOf = (batch: FileBatch): ProjectFile[] | Promise<ProjectFile[]> =>
    !batch.more
      ? batch.files
      : (listOf.get(batch.id) ??
        queryClient.fetchQuery(batchFilesQuery(project.id, batch.id, query)))
  const checkBatch = (batch: FileBatch) =>
    whileSame(allOf(batch), (files) =>
      setSelected((current) =>
        toggleAll(
          current,
          files.map((file) => file.id),
        ),
      ),
    )
  /** Every file the filters list: past the pages loaded so far, and inside closed uploads. */
  const everyFile = async (): Promise<ProjectFile[]> => {
    if (table) {
      let more = list.hasNextPage
      let pages = list.data?.pages ?? []
      while (more) {
        const next = await list.fetchNextPage()
        if (next.isError) throw next.error
        more = next.hasNextPage
        pages = next.data?.pages ?? pages
      }
      return pages.flatMap((page) => page.files)
    }
    let more = hasNextPage
    let pages = batches.data?.pages ?? []
    while (more) {
      const next = await fetchNextPage()
      if (next.isError) throw next.error
      more = next.hasNextPage
      pages = next.data?.pages ?? pages
    }
    const all = pages.flatMap((page) => page.batches)
    return (await Promise.all(all.map(allOf))).flat()
  }
  const chooseEvery = () =>
    whileSame(everyFile(), (files) => setSelected(new Set(files.map((file) => file.id))))
  // Whether every listed file is here already, so that a count of them is the whole count.
  const allListed =
    !(table ? list.hasNextPage : hasNextPage) &&
    (table || loaded.every((batch) => !batch.more || listOf.get(batch.id)))
  const extendFocus = (step: number) => {
    if (!navs.length) return
    const at = here ? navs.indexOf(here) : -1
    const next = navs[Math.max(0, Math.min(navs.length - 1, at + step))]
    if (!next) return
    const ids = [here, next]
      .filter((nav): nav is string => Boolean(nav?.startsWith('f:')))
      .map((nav) => nav.slice(2))
    setSelected((current) => new Set([...current, ...ids]))
    if (ids.length) setAnchor(ids.at(-1) ?? null)
    setFocus(next)
    setMoved((count) => count + 1)
  }

  const moveToTrash = async (files: ProjectFile[]) => {
    const kept = files.filter(trashesWithPage).length
    let ids: string[]
    try {
      ids = await trash.mutateAsync(
        files.filter((file) => !trashesWithPage(file)).map((file) => file.id),
      )
    } catch (error) {
      // Past 200 files the trash goes in turns: what went before a turn failed stays there.
      const { done, reason } = outcome(error)
      toast({
        tone: 'error',
        title: done.length
          ? t('library.trashing.trashedPartly', { count: done.length })
          : t('library.trashing.failed'),
        description: errorMessage(reason),
      })
      if (!done.length) return
      ids = done
    }
    const gone = new Set(ids)
    const movable = files.filter((file) => gone.has(file.id))
    setConfirming(null)
    setSelected((current) => without(current, ids))
    if (peek && ids.includes(peek)) setPeek(null)
    if (focusedId && ids.includes(focusedId)) {
      // The keyboard stays where the file was: on the next one still listed.
      const rest = navs.filter((nav) => !ids.includes(nav.slice(2)))
      const at = navs.indexOf(here ?? '')
      setFocus(rest[Math.min(Math.max(0, at - ids.length + 1), rest.length - 1)] ?? null)
    }
    if (fileId && ids.includes(fileId)) closeQuickLook()
    const entry: Trashed = { at: historyOrder(), files: movable, kept, toast: 0, restoring: false }
    entry.toast = showTrashed(entry)
    lastTrash.current = entry
  }
  /** The toast of a move to the trash, with its Undo. */
  const showTrashed = (entry: Trashed) => {
    const [only] = entry.files
    return toasts.show({
      title:
        entry.files.length === 1 && only
          ? t('library.trashing.doneOne', { name: only.name })
          : t('library.trashing.done', { count: entry.files.length }),
      description: [
        bytes(entry.files.reduce((sum, file) => sum + file.size_bytes, 0)),
        entry.kept
          ? t('library.trashing.kept', { count: entry.kept })
          : t('library.trashing.restoreHint'),
      ].join(' · '),
      action: { label: t('library.trashing.undo'), onClick: () => void undoTrash(entry) },
    })
  }
  /**
   * Files of a move to the trash are back: Undo keeps only the others, and goes once none is
   * left. `again` shows its toast anew, counting what is still in the trash.
   */
  const forget = (entry: Trashed, ids: readonly string[], again: boolean) => {
    const back = new Set(ids)
    const rest = entry.files.filter((file) => !back.has(file.id))
    if (rest.length === entry.files.length) return
    entry.files = rest
    toasts.dismiss(entry.toast)
    if (!rest.length) {
      if (lastTrash.current === entry) lastTrash.current = null
    } else if (again) {
      entry.toast = showTrashed(entry)
    }
  }
  // Undo stays until it succeeds: a failure keeps it for ⌘Z and offers to try again.
  const undoTrash = async (entry: Trashed) => {
    if (entry.restoring || !entry.files.length) return
    entry.restoring = true
    const ids = entry.files.map((file) => file.id)
    try {
      await restore.mutateAsync(ids)
      forget(entry, ids, false)
      toast({ title: t('library.trashing.back', { count: ids.length }) })
    } catch (error) {
      const { done, reason } = outcome(error)
      forget(entry, done, false)
      toasts.dismiss(entry.toast)
      toast({
        tone: 'error',
        title: done.length
          ? t('library.trashing.restoredPartly', { count: done.length })
          : t('library.trashing.undoFailed'),
        description: errorMessage(reason),
        action: { label: t('library.trashing.retry'), onClick: () => void undoTrash(entry) },
      })
    } finally {
      entry.restoring = false
    }
  }
  /** Asks first when the files show in pages: those pages would show a missing file. */
  const requestTrash = (files: ProjectFile[]) => {
    if (!canEdit || filters.trash || stale || !files.length) return
    const movable = files.filter((file) => !trashesWithPage(file))
    if (!movable.length) return explainWithPage(files.length)
    if (movable.some((file) => file.used_in.count > 0)) setConfirming(files)
    else void moveToTrash(files)
  }
  /** Imported files stay with their page: said, rather than doing nothing. */
  const explainWithPage = (count: number) =>
    toast({
      title: t('library.trashing.withPageTitle', { count }),
      description: t('library.trashing.withPageBody'),
    })
  const restoreFiles = async (files: ProjectFile[]) => {
    if (stale) return
    const movable = files.filter((file) => !trashesWithPage(file))
    if (!movable.length) return explainWithPage(files.length)
    let ids: string[]
    try {
      ids = await restore.mutateAsync(movable.map((file) => file.id))
    } catch (error) {
      const { done, reason } = outcome(error)
      toast({
        tone: 'error',
        title: done.length
          ? t('library.trashing.restoredPartly', { count: done.length })
          : t('library.trashing.restoreFailed'),
        description: errorMessage(reason),
      })
      if (!done.length) return
      ids = done
    }
    setSelected((current) => without(current, ids))
    if (fileId && ids.includes(fileId)) closeQuickLook()
    // Restored by hand: the Undo of their move to the trash no longer asks for them.
    if (lastTrash.current) forget(lastTrash.current, ids, true)
    toast({ title: t('library.trashing.restored', { count: ids.length }) })
  }

  const undoRef = useRef(undoTrash)
  useEffect(() => {
    undoRef.current = undoTrash
  })
  const historyAction = useCallback((direction: HistoryDirection) => {
    const last = lastTrash.current
    if (direction !== 'undo' || !last) return null
    return { at: last.at, run: () => void undoRef.current(last) }
  }, [])
  useHistoryShortcut('files', historyAction, { fallback: true })

  // Inserting writes into a page: for the people who edit, and never from the trash.
  const canInsert = canEdit && !filters.trash
  const startInsert = (file: ProjectFile, anchor?: HTMLElement | null) => {
    if (stale) return
    const at =
      anchor ??
      document.querySelector<HTMLElement>(`[data-insert-anchor="${file.id}"]`) ??
      document.getElementById(`files-${fileNav(file.id)}`)
    if (!at) return
    insertedFrom.current = focused()
    setInserting({ file, anchor: at })
  }

  // The files an action is about: the chosen ones, the focused file, or every file of the
  // focused batch, also those past the 24 it came with.
  const withTargets = (run: (files: ProjectFile[]) => void) => {
    if (chosenFiles.length) return run(chosenFiles)
    if (focusedFile) return run([focusedFile])
    const batch = batchAt(here)
    if (batch) whileSame(allOf(batch), run)
  }

  useLayoutEffect(() => {
    if (!moved || !here || table) return
    document.getElementById(`files-${here}`)?.scrollIntoView({ block: 'nearest' })
  }, [moved, here, table])

  useFileKeys({
    j: () => moveFocus(1),
    ArrowDown: () => moveFocus(1),
    k: () => moveFocus(-1),
    ArrowUp: () => moveFocus(-1),
    ArrowRight: () => {
      if (!here || table) return false
      const batch = batchAt(here)
      if (batch) {
        if (!isOpen(batch)) toggle(batch.id)
        else moveFocus(1)
      } else if (focusedId) setPeek(focusedId)
    },
    Enter: () => {
      if (!here) return false
      if (table) {
        if (focusedFile) openQuickLook(focusedFile)
        return
      }
      const batch = batchAt(here)
      if (batch) {
        if (!isOpen(batch)) toggle(batch.id)
        else moveFocus(1)
      } else if (focusedId) setPeek(peek === focusedId ? null : focusedId)
    },
    ArrowLeft: () => {
      if (!here || table) return false
      const batch = batchAt(here)
      if (batch) {
        if (open.has(batch.id) && !forceOpen) toggle(batch.id)
      } else if (focusedId && peek === focusedId) setPeek(null)
      else if (focusedId) {
        const parent = batchOfFile(focusedId)
        if (parent) {
          setFocus(batchNav(parent.id))
          setMoved((count) => count + 1)
        }
      }
    },
    ' ': () => {
      if (focusedFile) return openQuickLook(focusedFile)
      const batch = batchAt(here)
      if (batch && !forceOpen) toggle(batch.id)
    },
    '/': () => searchRef.current?.focus(),
    c: () => withTargets(share.copyLinks),
    i: () => {
      const file = chosenFiles.length === 1 ? chosenFiles[0] : focusedFile
      if (canInsert && file) startInsert(file)
    },
    d: () => {
      if (focusedFile) share.download(focusedFile)
    },
    '?': () => setShowKeys(true),
    x: () => {
      if (focusedFile) return check(focusedFile, false)
      const batch = batchAt(here)
      if (batch) checkBatch(batch)
    },
    'Shift+ArrowDown': () => extendFocus(1),
    'Shift+ArrowUp': () => extendFocus(-1),
    'Mod+a': chooseEvery,
    Backspace: () => withTargets(requestTrash),
    Delete: () => withTargets(requestTrash),
    '1': () => setLens(undefined),
    '2': () => setLens(LENSES[1]),
    '3': () => setLens(LENSES[2]),
    '4': () => setLens(LENSES[3]),
    '5': () => setLens(LENSES[4]),
    Escape: () => {
      if (peek) setPeek(null)
      else if (selected.size) setSelected(emptySelection)
      else if (filters.lens) setLens(undefined)
      else if (filters.q) setFilters({ ...filters, q: '' })
      else return false
    },
  })
  /** The tree or the grid takes the keyboard, as a click on a row gives it. */
  const focusList = () => rootRef.current?.querySelector<HTMLElement>('[data-files-list]')?.focus()
  // From the search field: ↓ and Enter go to the files, Escape leaves it.
  const leaveSearch = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.nativeEvent.isComposing) return
    if (event.key === 'ArrowDown' || event.key === 'Enter') {
      event.preventDefault()
      focusList()
      moveFocus(0)
    } else if (event.key === 'Escape') {
      event.preventDefault()
      event.currentTarget.blur()
    }
  }

  const shortcutGroups: ShortcutGroup[] = [
    {
      title: t('library.keys.move'),
      keys: [
        { keys: ['↑', '↓'], label: t('library.keys.upDown') },
        { keys: ['→'], label: t('library.keys.open') },
        { keys: ['←'], label: t('library.keys.close') },
        { keys: ['Space'], label: t('library.keys.quickLook') },
        { keys: ['/'], label: t('library.keys.search') },
        { keys: ['1', '2', '3', '4', '5'], label: t('library.keys.lenses') },
        { keys: ['Esc'], label: t('library.keys.escape') },
      ],
    },
    {
      title: t('library.keys.act'),
      keys: [
        { keys: ['X'], label: t('library.keys.choose') },
        { keys: ['⇧', '↑', '↓'], label: t('library.keys.range') },
        { keys: [`${modKeyLabel().trim()}`, 'A'], label: t('library.keys.all') },
        { keys: ['C'], label: t('library.actions.copyLink') },
        { keys: ['D'], label: t('library.actions.download') },
        ...(canEdit ? [{ keys: ['I'], label: t('library.insert.action') }] : []),
        ...(canEdit
          ? [
              { keys: ['⌫'], label: t('library.keys.trash') },
              { keys: [`${modKeyLabel().trim()}`, 'Z'], label: t('library.keys.undo') },
            ]
          : []),
      ],
    },
  ]

  const loadMoreRows = useCallback(() => {
    if (list.hasNextPage && !list.isFetchingNextPage) void list.fetchNextPage()
  }, [list])

  // Earlier uploads load as the end of the ledger comes into view.
  useEffect(() => {
    const target = sentinel.current
    if (!target || !hasNextPage) return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting) && !isFetchingNextPage) {
          void fetchNextPage()
        }
      },
      { rootMargin: '400px' },
    )
    observer.observe(target)
    return () => observer.disconnect()
  }, [hasNextPage, isFetchingNextPage, fetchNextPage])

  /** Trash or restore for an editor; for anyone, why an imported file has neither. */
  const trashAction = (file: ProjectFile, size: 'sm' | 'xs' = 'sm') => {
    if (trashesWithPage(file)) {
      return <p className="text-xs text-fg-subtle">{t('library.actions.withPage')}</p>
    }
    if (!canEdit) return null
    return filters.trash ? (
      <Button size={size} variant="primary" onClick={() => void restoreFiles([file])}>
        <RotateCcw aria-hidden />
        {t('library.actions.restore')}
      </Button>
    ) : (
      <Button
        size={size}
        variant="ghost"
        onClick={() => requestTrash([file])}
        className="text-danger-text hover:not-disabled:bg-danger-soft hover:not-disabled:text-danger-text"
      >
        <Trash2 aria-hidden />
        {t('library.actions.trash')}
        <Kbd>⌫</Kbd>
      </Button>
    )
  }
  /** The first action of a file: it goes into a page. */
  const insertButton = (file: ProjectFile, wide = false) =>
    canInsert ? (
      <Button
        size="sm"
        variant="primary"
        data-insert-anchor={file.id}
        onClick={(event) => startInsert(file, event.currentTarget)}
      >
        <CornerDownRight aria-hidden />
        {t('library.insert.action')}
        <Kbd className={cn('bg-on-secondary/16 text-on-secondary shadow-none', wide && 'ml-auto')}>
          I
        </Kbd>
      </Button>
    ) : null
  const peekActions = (file: ProjectFile) => (
    <>
      {insertButton(file)}
      <Button size="sm" onClick={() => share.copyLinks([file])}>
        <Link2 aria-hidden />
        {t('library.actions.copyLink')}
        <Kbd>C</Kbd>
      </Button>
      {share.canDownload(file) ? (
        <Button size="sm" onClick={() => share.download(file)}>
          <Download aria-hidden />
          {t('library.actions.download')}
        </Button>
      ) : null}
      {trashAction(file)}
    </>
  )
  const panelActions = (file: ProjectFile) => (
    <>
      {insertButton(file)}
      <Button size="sm" onClick={() => share.copyLinks([file])}>
        <Link2 aria-hidden />
        {t('library.actions.copyLink')}
        <Kbd>C</Kbd>
      </Button>
      {share.canDownload(file) ? (
        <IconButton
          variant="secondary"
          label={t('library.actions.download')}
          shortcut="D"
          icon={<Download aria-hidden />}
          onClick={() => share.download(file)}
        />
      ) : null}
    </>
  )
  const rowActions = (file: ProjectFile) => (
    <>
      {canInsert ? (
        <IconButton
          label={t('library.insert.action')}
          shortcut="I"
          icon={<CornerDownRight aria-hidden />}
          onClick={(event) => {
            event.stopPropagation()
            startInsert(file, event.currentTarget)
          }}
        />
      ) : null}
      <IconButton
        label={t('library.actions.copyLink')}
        shortcut="C"
        icon={<Link2 aria-hidden />}
        onClick={(event) => {
          event.stopPropagation()
          share.copyLinks([file])
        }}
      />
      {canEdit && !trashesWithPage(file) ? (
        filters.trash ? (
          <IconButton
            label={t('library.actions.restore')}
            icon={<RotateCcw aria-hidden />}
            onClick={(event) => {
              event.stopPropagation()
              void restoreFiles([file])
            }}
          />
        ) : (
          <IconButton
            label={t('library.actions.trash')}
            shortcut="⌫"
            icon={<Trash2 aria-hidden />}
            onClick={(event) => {
              event.stopPropagation()
              requestTrash([file])
            }}
          />
        )
      ) : null}
    </>
  )
  // The original opens at its own address, whatever lens or trash hides it from this view.
  const copyActions = (file: ProjectFile) =>
    file.copy_of ? (
      <>
        <ShowOriginal
          onShow={() => {
            const original = file.copy_of
            if (!original) return
            setPeek(null)
            setSelected(emptySelection)
            void navigate(paths.projectFile(workspace.slug, project.slug, original.id))
          }}
        />
        {canEdit && !filters.trash && !trashesWithPage(file) ? (
          <Button size="xs" variant="destructive" onClick={() => requestTrash([file])}>
            <Trash2 aria-hidden />
            {t('library.copy.trash')}
          </Button>
        ) : null}
      </>
    ) : null
  const choice = (file: ProjectFile) => (
    <ChoiceBox
      state={selected.has(file.id) ? 'all' : 'none'}
      label={t('library.row.choose', { name: file.name })}
      shown={selected.size > 0 || here === fileNav(file.id)}
      onPick={(range) => check(file, range)}
    />
  )

  const empty = summary.data?.total.count === 0 && !filters.trash && !filtered
  const reset = () =>
    setFilters({
      ...filters,
      q: '',
      lens: undefined,
      type: undefined,
      by: undefined,
      origin: undefined,
    })
  const total = summary.data?.total
  const shownBytes = rows.reduce((sum, file) => sum + file.size_bytes, 0)

  let body: ReactNode
  if (empty) {
    body = (
      <FirstRun
        project={project}
        canEdit={canEdit}
        onUpload={() => setUploading(true)}
        onTrash={() => setFilters({ ...filters, trash: true, lens: undefined })}
      />
    )
  } else if (current.isPending) {
    body = table ? <FileTableSkeleton /> : <LedgerSkeleton />
  } else if (current.isError) {
    body = <LoadError error={current.error} onRetry={() => void current.refetch()} />
  } else if (table ? rows.length : loaded.length) {
    body = table ? (
      <FileTable
        project={project}
        files={rows}
        sort={filters.sort}
        order={filters.order}
        onSort={(sort, order) => setFilters({ ...filters, sort, order })}
        focus={here}
        onFocus={focusRow}
        moved={moved}
        selected={selected}
        onCheck={check}
        check={choice}
        checkAll={
          <ChoiceBox
            state={groupState(selected, order)}
            label={t('library.table.chooseAll')}
            shown
            onPick={() => setSelected(toggleAll(selected, order))}
          />
        }
        onOpen={openQuickLook}
        scrollElement={scroller}
        onEndReached={loadMoreRows}
        footer={
          <p className="px-2 pt-3.5 pl-11 text-xs text-fg-subtle tabular-nums">
            {list.hasNextPage
              ? t('library.table.someShown', { count: rows.length, size: bytes(shownBytes) })
              : !filtered && total
                ? t('library.table.all', { count: total.count, size: bytes(total.bytes) })
                : t('library.table.matches', {
                    count: rows.length,
                    total: formatNumber(total?.count ?? rows.length, i18n.language),
                    size: bytes(shownBytes),
                  })}
          </p>
        }
      />
    ) : (
      <>
        <Ledger
          project={project}
          batches={loaded}
          query={query}
          forceOpen={forceOpen}
          open={open}
          onToggle={toggle}
          focus={focus}
          onFocus={setFocus}
          peek={peek}
          onPeek={peekOrLook}
          peekActions={peekActions}
          rowActions={rowActions}
          onQuickLook={openQuickLook}
          selected={selected}
          onCheck={check}
          onCheckBatch={checkBatch}
          stale={stale}
          onTrashBatch={
            canEdit && !filters.trash ? (batch) => whileSame(allOf(batch), requestTrash) : undefined
          }
        />
        <div
          ref={sentinel}
          className="flex h-14 items-center justify-center text-xs text-fg-subtle"
        >
          {isFetchingNextPage ? (
            <>
              <Spinner /> {t('library.ledger.loadingMore')}
            </>
          ) : hasNextPage ? (
            <Button size="sm" variant="ghost" onClick={() => void fetchNextPage()}>
              {t('library.ledger.loadMore')}
            </Button>
          ) : null}
        </div>
      </>
    )
  } else if (filters.trash && !filtered) {
    body = (
      <div className="pt-9 pl-29 max-[820px]:pl-0">
        <EmptyState
          title={t('library.empty.trashTitle')}
          description={t('library.empty.trashBody')}
        />
      </div>
    )
  } else {
    body = <NoMatch q={filters.q.trim()} onReset={reset} />
  }

  const lensLine =
    filters.lens && !filters.trash ? (
      <LensLine
        lens={filters.lens}
        summary={summary.data}
        onClear={() => setLens(undefined)}
        actions={
          canEdit && filters.lens !== 'used' && shown.length ? (
            <Button size="sm" onClick={chooseEvery}>
              {allListed
                ? t('library.lens.selectAll', { count: known.size })
                : !filters.type && !filters.by && !q.trim() && summary.data
                  ? t('library.lens.selectAll', { count: summary.data[filters.lens].count })
                  : t('library.lens.selectEvery')}
            </Button>
          ) : null
        }
      />
    ) : null
  const busy = stale
  // The dialog counts what will go: imported files stay with their page.
  const confirmingMovable = confirming?.filter((file) => !trashesWithPage(file)) ?? []

  return (
    <div
      ref={rootRef}
      className="relative min-w-0 pb-36"
      style={{ '--files-bar': `${barHeight}px` } as CSSProperties}
    >
      {filters.trash ? (
        <TrashLine />
      ) : empty ? null : (
        <HealthStrip summary={summary.data} lens={filters.lens} onLens={setLens} />
      )}
      {empty ? null : (
        <FilterBar
          filters={filters}
          onChange={setFilters}
          summary={summary.data}
          searchRef={searchRef}
          onSearchKey={leaveSearch}
          canEdit={canEdit}
          onUpload={() => setUploading(true)}
          onHeight={setBarHeight}
        />
      )}
      {table && !empty ? (
        <div className="grid grid-cols-[minmax(0,1fr)_21.25rem] items-start max-[1180px]:grid-cols-[minmax(0,1fr)_18.75rem] max-[820px]:grid-cols-1">
          <section
            aria-busy={busy || undefined}
            className={cn(
              'min-w-0 pl-4 transition-opacity duration-(--duration-fast) max-[820px]:pr-0 max-[820px]:pl-2',
              busy && 'opacity-60',
            )}
          >
            {missing ? <div className="mr-4 ml-2">{missing}</div> : null}
            {lensLine ? <div className="mr-4 mb-2 ml-2">{lensLine}</div> : null}
            {body}
          </section>
          <PreviewPanel
            project={project}
            file={focusedFile}
            loading={list.isPending}
            onPreview={openQuickLook}
            footer={(file) => trashAction(file)}
            multiple={
              chosenFiles.length > 1 ? (
                <SelectionSummary
                  files={chosenFiles}
                  project={project}
                  onCopyLinks={() => share.copyLinks(chosenFiles)}
                />
              ) : undefined
            }
            actions={panelActions}
            copyActions={copyActions}
            preview={(file) => <Thumbnail file={file} size="panel" />}
          />
        </div>
      ) : (
        <div
          aria-busy={busy || undefined}
          className={cn(
            'max-w-270 px-4 pt-1.5 transition-opacity duration-(--duration-fast) sm:px-8',
            busy && 'opacity-60',
          )}
        >
          {missing}
          {lensLine}
          {body}
        </div>
      )}
      <BulkBar
        count={chosenFiles.length}
        bytes={chosenBytes}
        onClear={() => setSelected(emptySelection)}
      >
        <Button variant="ghost" size="sm" onClick={() => share.copyLinks(chosenFiles)}>
          <Link2 aria-hidden />
          {t('library.bulk.copyLinks', { count: chosenFiles.length })}
        </Button>
        {canInsert && chosenFiles.length === 1 && chosenFiles[0] ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={(event) => chosenFiles[0] && startInsert(chosenFiles[0], event.currentTarget)}
          >
            <CornerDownRight aria-hidden />
            {t('library.insert.short')}
          </Button>
        ) : null}
        {chosenFiles.length === 1 && chosenFiles[0] && share.canDownload(chosenFiles[0]) ? (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => chosenFiles[0] && share.download(chosenFiles[0])}
          >
            <Download aria-hidden />
            {t('library.actions.download')}
          </Button>
        ) : null}
        {canEdit && chosenFiles.length ? (
          <>
            <BulkDivider />
            {!chosenMovable.length ? (
              <span className="px-2 text-xs text-fg-subtle">{t('library.actions.withPage')}</span>
            ) : filters.trash ? (
              <Button variant="primary" size="sm" onClick={() => void restoreFiles(chosenFiles)}>
                <RotateCcw aria-hidden />
                {t('library.actions.restore')}
              </Button>
            ) : (
              <Button variant="destructive" size="sm" onClick={() => requestTrash(chosenFiles)}>
                <Trash2 aria-hidden />
                {t('library.bulk.trash')}
                <Kbd className="bg-on-danger/18 text-on-danger shadow-none">⌫</Kbd>
              </Button>
            )}
          </>
        ) : null}
      </BulkBar>
      {canEdit ? (
        <UploadDialog open={uploading} onOpenChange={setUploading} projectId={project.id} />
      ) : null}
      <QuickLook
        onCloseAutoFocus={(event) => giveBack(lookedFrom.current, event)}
        project={project}
        files={shown}
        file={looked}
        onShow={openQuickLook}
        onClose={closeQuickLook}
        actions={(file) => (
          <>
            {insertButton(file, true)}
            <Button size="sm" onClick={() => share.copyLinks([file])}>
              <Link2 aria-hidden />
              {t('library.actions.copyLink')}
              <Kbd className="ml-auto">C</Kbd>
            </Button>
            {share.canDownload(file) ? (
              <Button size="sm" onClick={() => share.download(file)}>
                <Download aria-hidden />
                {t('library.actions.download')}
                <Kbd className="ml-auto">D</Kbd>
              </Button>
            ) : null}
          </>
        )}
        copyActions={copyActions}
        footer={(file) => trashAction(file)}
        onKey={(event, file) => {
          if (event.metaKey || event.ctrlKey || event.altKey) return false
          if (event.key === 'c') share.copyLinks([file])
          else if (event.key === 'd') share.download(file)
          else if (event.key === 'i' && canInsert) {
            // The picker hangs from Quick Look's own button, not from the page behind it.
            startInsert(
              file,
              event.currentTarget.querySelector<HTMLElement>(`[data-insert-anchor="${file.id}"]`),
            )
          } else if (event.key === 'Backspace' || event.key === 'Delete') requestTrash([file])
          else return false
          return true
        }}
      />
      <InsertPicker
        project={project}
        file={inserting?.file ?? null}
        anchor={inserting?.anchor ?? null}
        onClose={() => setInserting(null)}
        onCloseAutoFocus={(event) => giveBack(insertedFrom.current, event)}
      />
      <ConfirmDialog
        open={Boolean(confirming)}
        onOpenChange={(open) => {
          if (!open) setConfirming(null)
        }}
        title={t('library.trashing.confirmTitle', { count: confirmingMovable.length })}
        confirmLabel={t('library.trashing.confirm')}
        destructive
        pending={trash.isPending}
        onConfirm={() => {
          if (confirming) void moveToTrash(confirming)
        }}
      >
        <p>
          {t('library.trashing.confirmBody', {
            count: confirmingMovable.filter((file) => file.used_in.count > 0).length,
          })}
        </p>
      </ConfirmDialog>
      <ShortcutsDialog open={showKeys} onOpenChange={setShowKeys} groups={shortcutGroups} />
      <TopBarSlot slot="actions">
        <Tooltip content={t('library.keys.title')} shortcut="?">
          <IconButton
            tooltip={false}
            label={t('library.keys.title')}
            icon={<Keyboard aria-hidden />}
            onClick={() => setShowKeys(true)}
            className="max-[820px]:hidden"
          />
        </Tooltip>
      </TopBarSlot>
    </div>
  )
}

function TrashLine() {
  const { t } = useTranslation('files')
  return (
    <div className="max-w-270 px-4 pt-5 pb-4 sm:px-8">
      <p className="font-display text-2xl leading-[1.1] font-semibold tracking-heading">
        {t('library.trash.title')}
      </p>
      <p className="mt-1.5 max-w-[62ch] text-sm text-fg-muted">{t('library.trash.lead')}</p>
    </div>
  )
}

function NoMatch({ q, onReset }: { q: string; onReset: () => void }) {
  const { t } = useTranslation('files')
  return (
    <div className="pt-8 pl-29 max-[820px]:pl-0">
      <EmptyState
        title={q ? t('library.empty.noMatchQuery', { q }) : t('library.empty.noMatch')}
        description={t('library.empty.noMatchBody')}
        actions={
          <Button variant="ghost" size="sm" onClick={onReset}>
            {t('library.empty.reset')}
          </Button>
        }
      />
    </div>
  )
}

/** A project without files: what this tab is for and the three ways files arrive. */
function FirstRun({
  project,
  canEdit,
  onUpload,
  onTrash,
}: {
  project: Project
  canEdit: boolean
  onUpload: () => void
  /** The way to what was trashed, kept when nothing else is left. */
  onTrash: () => void
}) {
  const { t } = useTranslation('files')
  return (
    <div className="pt-9">
      <EmptyState
        title={t('library.empty.title', { project: project.name })}
        description={t('library.empty.body')}
        actions={
          canEdit ? (
            <>
              <Button variant="primary" size="sm" onClick={onUpload}>
                <Upload aria-hidden />
                {t('library.empty.upload')}
              </Button>
              <Tooltip content={t('library.bar.trashHint')}>
                <Button variant="ghost" size="sm" onClick={onTrash}>
                  <Trash2 aria-hidden />
                  {t('library.bar.trash')}
                </Button>
              </Tooltip>
            </>
          ) : null
        }
      />
      <div className="mt-9 grid max-w-176 grid-cols-3 gap-7 border-t border-border pt-5 max-[820px]:grid-cols-1 max-[820px]:gap-4">
        {(['here', 'page', 'agent'] as const).map((way) => (
          <div key={way}>
            <h4 className="mb-1 text-sm font-semibold">{t(`library.empty.${way}Title`)}</h4>
            <p className="text-xs leading-normal text-fg-muted">
              {t(`library.empty.${way}Body`)
                .split('`')
                .map((part, index) =>
                  index % 2 ? (
                    <code key={index} className="rounded-xs bg-muted px-1 font-mono text-[0.72rem]">
                      {part}
                    </code>
                  ) : (
                    part
                  ),
                )}
            </p>
          </div>
        ))}
      </div>
    </div>
  )
}

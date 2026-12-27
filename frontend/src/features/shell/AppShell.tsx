import { SIDEBAR_UNDO_SCOPE } from '@/features/sidebar/undo'
import { Dialog as DialogPrimitive } from 'radix-ui'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ComponentType, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { EmbeddedRowProvider } from '@/features/embeds/EmbeddedRowSurface'
import { BesidePane } from '@/features/beside/BesidePane'
import { readShare, useAlone, useBeside, useSplit } from '@/features/beside/store'
import { cn } from '@/lib/cn'
import { useKeyboardInset } from '@/lib/useKeyboardInset'
import { framed } from '@/lib/frame'
import { DOCKED, useLayout, useRoom } from '@/lib/layout'
import { useKept } from '@/lib/useKept'
import { CommandPalette } from './CommandPalette'
import type { PaletteCommand, PaletteSearchProps } from './CommandPalette'
import { overlaySheetClasses, phoneSheetClasses, veilClasses } from './DockedPanel'
import { ShellContext } from './ShellContext'
import type { PanelMode, ShellContextValue } from './ShellContext'
import { SidebarEdge } from './SidebarEdge'
import { useSidebarShortcut } from './sidebarPreference'
import { useSidebarPeek } from './useSidebarPeek'
import { ModalLayer, useLayersAbove } from '@/components/ui/layer'

interface AppShellProps {
  /** Usually a <Sidebar />. */
  sidebar: ReactNode
  /** Usually a <SidebarRail />, where the sidebar has no room. Without it the sidebar stays. */
  rail?: ReactNode
  /** Usually a <TopBar />. */
  topBar: ReactNode
  /** Usually a <BottomBar />, under the page on phones. */
  bottomBar?: ReactNode
  /** A line under the page, for what is true of all of them. */
  notice?: ReactNode
  /** The scrollable page content. */
  children: ReactNode
  /** Whether the sidebar column is collapsed; with the setter, it can be collapsed on wide screens. */
  sidebarCollapsed?: boolean
  onSidebarCollapsedChange?: (collapsed: boolean) => void
  /** Right panel content, such as Ask Syna. Omit for views without a panel. */
  panel?: ReactNode
  /** Accessible name of the right panel. */
  panelLabel?: string
  /** Whether the docked panel starts open on wide screens. */
  defaultPanelOpen?: boolean
  /** Commands listed in the palette (⌘K / Ctrl+K). */
  commands?: PaletteCommand[]
  onPaletteOpenChange?: (open: boolean) => void
  /** Whose halves to bring back after a reload. */
  userId?: string
  /** Looks up what is typed in the palette, such as pages and memories. */
  paletteSearch?: ComponentType<PaletteSearchProps>
}

/**
 * The frame of the signed-in app, in three regions over the ambient canvas: the
 * sidebar as floating glass, the paper sheet with its glass top bar, and an
 * optional docked panel beside the sheet. Pages fill the docked panel with
 * <DockedPanel>; floating layers render in portals so the sheet never clips them.
 */
export function AppShell({
  sidebar,
  rail,
  topBar,
  bottomBar,
  notice,
  children,
  sidebarCollapsed = false,
  onSidebarCollapsedChange,
  panel,
  panelLabel = '',
  defaultPanelOpen = true,
  commands = [],
  onPaletteOpenChange,
  paletteSearch,
  userId,
}: AppShellProps) {
  const { t } = useTranslation()
  const layout = useLayout()
  const phone = layout === 'phone'
  useKeyboardInset()
  const split = useSplit()
  const beside = useBeside()
  const alone = useAlone()
  const [share, setShare] = useState(readShare)
  // Half a window has no room for a column of its own: panels open over it.
  const panelDocked = useRoom(DOCKED) && !split && !alone && !framed
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [dockedPanelOpen, setDockedPanelOpen] = useState(defaultPanelOpen)
  const [overlayPanelOpen, setOverlayPanelOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [sheet, setSheet] = useState<HTMLDivElement | null>(null)
  const [scrollElement, setScrollElement] = useState<HTMLElement | null>(null)
  const [dockTarget, setDockTarget] = useState<HTMLDivElement | null>(null)
  const [rowDockTarget, setRowDockTarget] = useState<HTMLDivElement | null>(null)
  const [rowDocked, setRowDocked] = useState(false)
  const [docked, setDocked] = useState(0)

  const sidebarDocked = !phone && !framed
  const railShown = layout === 'narrow' && sidebarDocked && Boolean(rail)
  const hasDrawer = !framed && (phone || railShown)
  // Closed for good where the sidebar has its room again.
  if (drawerOpen && !hasDrawer) setDrawerOpen(false)
  const hasBottomBar = phone && !framed && Boolean(bottomBar)
  const canCollapseSidebar =
    layout === 'full' && sidebarDocked && onSidebarCollapsedChange !== undefined
  const collapsed = canCollapseSidebar && sidebarCollapsed
  const { peeking, panelRef, reveal } = useSidebarPeek(collapsed)
  // The same sidebar in the column and in the drawer. Put away by a change of layout it stays,
  // with the dialogs it opened, until the person closes the drawer. Without a dialog it rests.
  const [drawerSeen, setDrawerSeen] = useState(false)
  if (drawerSeen !== (hasDrawer && (drawerSeen || drawerOpen))) setDrawerSeen(!drawerSeen)
  const { covered: sidebarCovered, watch: watchSidebar } = useLayersAbove()
  const {
    kept: keptSidebar,
    place: placeSidebar,
    holds: sidebarHolds,
  } = useKept(
    <ModalLayer modal={hasDrawer}>{watchSidebar(sidebar)}</ModalLayer>,
    drawerOpen || !drawerSeen,
    hasDrawer && !drawerOpen && !sidebarCovered,
  )
  // A menu whose button went away with the sidebar would hang from nothing.
  useEffect(() => {
    const menu = document.querySelector('[role="menu"][data-state="open"]')
    const button = menu?.getAttribute('aria-labelledby')
    if (button && !document.getElementById(button))
      menu!.dispatchEvent(
        new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }),
      )
  }, [layout])
  const toggleDrawer = useCallback(() => setDrawerOpen((open) => !open), [])
  useSidebarShortcut(railShown, toggleDrawer)
  const panelMode: PanelMode = panelDocked ? 'docked' : phone ? 'sheet' : 'overlay'
  const panelOpen = panelDocked ? dockedPanelOpen : overlayPanelOpen
  const setPanelOpen = panelDocked ? setDockedPanelOpen : setOverlayPanelOpen
  const changePalette = useCallback(
    (open: boolean) => {
      setPaletteOpen(open)
      onPaletteOpenChange?.(open)
    },
    [onPaletteOpenChange],
  )
  const openCommandPalette = useCallback(() => {
    setDrawerOpen(false)
    changePalette(true)
  }, [changePalette])
  const claimDock = useCallback(() => {
    setDocked((count) => count + 1)
    return () => setDocked((count) => count - 1)
  }, [])

  const claimRowDock = useCallback(() => {
    setRowDocked(true)
    return () => setRowDocked(false)
  }, [])

  // The top bar shows its hairline only while content passes under it. Set as
  // an attribute, so scrolling never re-renders the page.
  useEffect(() => {
    if (!scrollElement || !sheet) return
    const update = () => {
      const scrolled = scrollElement.scrollTop > 0
      if (scrolled !== sheet.hasAttribute('data-scrolled')) {
        sheet.toggleAttribute('data-scrolled', scrolled)
      }
    }
    update()
    scrollElement.addEventListener('scroll', update, { passive: true })
    return () => scrollElement.removeEventListener('scroll', update)
  }, [scrollElement, sheet])

  const context = useMemo<ShellContextValue>(
    () => ({
      sidebarIsDrawer: hasDrawer,
      sidebarOpen: drawerOpen,
      setSidebarOpen: setDrawerOpen,
      hasBottomBar,
      canCollapseSidebar,
      sidebarCollapsed: collapsed,
      setSidebarCollapsed: (next) => onSidebarCollapsedChange?.(next),
      peekSidebar: reveal,
      panelIsOverlay: !panelDocked,
      hasPanel: panel !== undefined,
      panelOpen,
      setPanelOpen,
      panelLabel,
      openCommandPalette,
      scrollElement,
      panelMode,
      dockTarget,
      claimDock,
      rowDockTarget,
      claimRowDock,
    }),
    [
      hasDrawer,
      drawerOpen,
      hasBottomBar,
      canCollapseSidebar,
      collapsed,
      onSidebarCollapsedChange,
      reveal,
      panelDocked,
      panel,
      panelOpen,
      setPanelOpen,
      panelLabel,
      openCommandPalette,
      scrollElement,
      panelMode,
      dockTarget,
      claimDock,
      rowDockTarget,
      claimRowDock,
    ],
  )

  const columns = beside?.first ? [1 - share, share] : [share, 1 - share]
  const showDockedPanel = panel !== undefined && panelDocked && dockedPanelOpen
  const hasDock = panelDocked && (showDockedPanel || docked > 0)

  return (
    <ShellContext.Provider value={context}>
      {keptSidebar}
      <div
        data-shell
        style={
          split
            ? {
                gridTemplateColumns: `var(--app-sidebar) ${columns.map((part) => `minmax(0, ${part}fr)`).join(' ')}`,
              }
            : undefined
        }
        className={cn(
          'canvas-ambient grid h-[calc(100dvh-var(--keyboard))] grid-cols-1 overflow-hidden',
          !sidebarDocked && 'grid-rows-[minmax(0,1fr)_auto] pt-(--safe-top)',
          sidebarDocked &&
            'gap-(--shell-gap) px-(--shell-gap) pt-[max(var(--shell-gap),var(--safe-top))] pb-[max(var(--shell-gap),var(--safe-bottom))]',
          canCollapseSidebar &&
            !rowDocked &&
            !split &&
            'transition-[grid-template-columns] duration-(--duration-slow) ease-out',
          sidebarDocked && 'grid-cols-[var(--app-sidebar)_minmax(0,1fr)]',
          layout === 'narrow' && '[--sidebar-width:216px]',
          sidebarDocked &&
            (collapsed
              ? '[--app-sidebar:0px]'
              : railShown
                ? '[--app-sidebar:var(--rail-width)]'
                : '[--app-sidebar:var(--sidebar-width)]'),
          sidebarDocked &&
            hasDock &&
            !rowDocked &&
            'grid-cols-[var(--app-sidebar)_minmax(0,1fr)_var(--panel-width)]',
          sidebarDocked &&
            rowDocked &&
            (hasDock
              ? 'grid-cols-[var(--app-sidebar)_minmax(0,1fr)_var(--panel-width)_auto] [--app-other-panel:var(--panel-width)]'
              : 'grid-cols-[var(--app-sidebar)_minmax(0,1fr)_auto]'),
        )}
      >
        {railShown ? (
          <aside
            aria-label={t('shell.sidebar')}
            className="-order-2 flex min-h-0 min-w-0 flex-col glass-chrome rounded-lg"
          >
            {rail}
          </aside>
        ) : sidebarDocked ? (
          // The column stays in the grid, empty while collapsed; the sidebar itself
          // slides off to the left, and back in as a floating layer when peeking.
          <div className="-order-2 min-h-0 min-w-0">
            <aside
              ref={panelRef}
              aria-label={t('shell.sidebar')}
              data-undo-scope={SIDEBAR_UNDO_SCOPE}
              inert={collapsed && !peeking}
              className={cn(
                'flex h-full w-(--sidebar-width) flex-col rounded-lg',
                'transition-[translate] duration-(--duration-slow) ease-out',
                collapsed
                  ? 'glass fixed top-(--sheet-top) bottom-(--sheet-bottom) left-(--sheet-left) z-(--z-float) h-auto'
                  : 'glass-chrome',
                collapsed &&
                  !peeking &&
                  '-translate-x-[calc(100%+var(--sheet-left)+var(--shell-gap))]',
              )}
            >
              <div ref={placeSidebar} className="contents" />
            </aside>
            {collapsed && !peeking ? <SidebarEdge onReach={reveal} /> : null}
          </div>
        ) : null}
        {hasDrawer ? (
          <DialogPrimitive.Root open={drawerOpen} onOpenChange={setDrawerOpen}>
            <DialogPrimitive.Portal>
              <DialogPrimitive.Overlay className={veilClasses} />
              <DialogPrimitive.Content
                aria-describedby={undefined}
                data-undo-scope={SIDEBAR_UNDO_SCOPE}
                className={cn(
                  'glass fixed top-(--sheet-top) bottom-(--sheet-bottom) left-(--sheet-left) z-(--z-modal) flex w-76 max-w-[calc(100vw-3.5rem)] flex-col rounded-xl outline-none',
                  'data-[state=open]:anim-sheet-left data-[state=closed]:anim-sheet-left-out',
                )}
                onInteractOutside={(event) => {
                  if (sidebarHolds(event.detail.originalEvent.target)) event.preventDefault()
                }}
              >
                <DialogPrimitive.Title className="sr-only">
                  {t('shell.sidebar')}
                </DialogPrimitive.Title>
                <div ref={placeSidebar} className="contents" />
              </DialogPrimitive.Content>
            </DialogPrimitive.Portal>
          </DialogPrimitive.Root>
        ) : null}

        <div
          ref={setSheet}
          data-shell-sheet
          hidden={alone}
          className={cn(
            // Its own stacking context: editor handles and table controls never draw over the sidebar.
            'group/sheet paper relative isolate min-h-0 min-w-0 flex-col overflow-hidden',
            !alone && 'flex',
            sidebarDocked ? 'rounded-lg' : 'shadow-none',
          )}
        >
          {topBar}
          <main
            ref={setScrollElement}
            tabIndex={-1}
            className="min-h-0 flex-1 outline-none scroll-pt-[calc(var(--topbar-height)+var(--space-3))] overflow-y-auto pt-(--topbar-height)"
          >
            <EmbeddedRowProvider>{alone ? null : children}</EmbeddedRowProvider>
          </main>
          {notice}
        </div>

        {userId && !framed ? (
          <BesidePane userId={userId} share={share} onShare={setShare} visible={split || alone} />
        ) : null}

        {hasBottomBar ? bottomBar : null}

        {/* Docked panels render here, as siblings of the sheet. */}
        <div ref={setDockTarget} className="contents" />
        {showDockedPanel ? (
          <aside
            aria-label={panelLabel}
            className="glass-chrome flex min-h-0 min-w-0 flex-col overflow-hidden rounded-lg"
          >
            {panel}
          </aside>
        ) : null}
        <div ref={setRowDockTarget} className="contents" />
      </div>

      {panel !== undefined && !panelDocked ? (
        <DialogPrimitive.Root open={overlayPanelOpen} onOpenChange={setOverlayPanelOpen}>
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className={veilClasses} />
            <DialogPrimitive.Content
              aria-describedby={undefined}
              className={phone ? phoneSheetClasses : overlaySheetClasses}
            >
              <DialogPrimitive.Title className="sr-only">{panelLabel}</DialogPrimitive.Title>
              {panel}
            </DialogPrimitive.Content>
          </DialogPrimitive.Portal>
        </DialogPrimitive.Root>
      ) : null}

      <CommandPalette
        open={paletteOpen}
        onOpenChange={changePalette}
        commands={commands}
        search={paletteSearch}
      />
    </ShellContext.Provider>
  )
}

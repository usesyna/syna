import { Dialog as DialogPrimitive } from 'radix-ui'
import { useCallback, useEffect, useMemo, useState } from 'react'
import type { ComponentType, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { CommandPalette } from './CommandPalette'
import type { PaletteCommand, PaletteSearchProps } from './CommandPalette'
import { overlaySheetClasses, phoneSheetClasses, veilClasses } from './DockedPanel'
import { ShellContext } from './ShellContext'
import type { PanelMode, ShellContextValue } from './ShellContext'

// Below the phone width the sidebar is a glass sheet; docked panels sit beside
// the sheet from 80rem and float over it as a sheet below that.
const PANEL_DOCKED = '(min-width: 80rem)'

interface AppShellProps {
  /** Usually a <Sidebar />. */
  sidebar: ReactNode
  /** Usually a <TopBar />. */
  topBar: ReactNode
  /** The scrollable page content. */
  children: ReactNode
  /** Right panel content, such as Ask Syna. Omit for views without a panel. */
  panel?: ReactNode
  /** Accessible name of the right panel. */
  panelLabel?: string
  /** Whether the docked panel starts open on wide screens. */
  defaultPanelOpen?: boolean
  /** Commands listed in the palette (⌘K / Ctrl+K). */
  commands?: PaletteCommand[]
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
  topBar,
  children,
  panel,
  panelLabel = '',
  defaultPanelOpen = true,
  commands = [],
  paletteSearch,
}: AppShellProps) {
  const { t } = useTranslation()
  const phone = useMediaQuery(PHONE)
  const panelDocked = useMediaQuery(PANEL_DOCKED)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [dockedPanelOpen, setDockedPanelOpen] = useState(defaultPanelOpen)
  const [overlayPanelOpen, setOverlayPanelOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)
  const [sheet, setSheet] = useState<HTMLDivElement | null>(null)
  const [scrollElement, setScrollElement] = useState<HTMLElement | null>(null)
  const [dockTarget, setDockTarget] = useState<HTMLDivElement | null>(null)
  const [docked, setDocked] = useState(0)

  const sidebarDocked = !phone
  const panelMode: PanelMode = panelDocked ? 'docked' : phone ? 'sheet' : 'overlay'
  const panelOpen = panelDocked ? dockedPanelOpen : overlayPanelOpen
  const setPanelOpen = panelDocked ? setDockedPanelOpen : setOverlayPanelOpen
  const openCommandPalette = useCallback(() => {
    setDrawerOpen(false)
    setPaletteOpen(true)
  }, [])
  const claimDock = useCallback(() => {
    setDocked((count) => count + 1)
    return () => setDocked((count) => count - 1)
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
      sidebarIsDrawer: !sidebarDocked,
      setSidebarOpen: setDrawerOpen,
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
    }),
    [
      sidebarDocked,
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
    ],
  )

  const showDockedPanel = panel !== undefined && panelDocked && dockedPanelOpen
  const hasDock = panelDocked && (showDockedPanel || docked > 0)

  return (
    <ShellContext.Provider value={context}>
      <div
        className={cn(
          'canvas-ambient grid h-dvh grid-cols-1 overflow-hidden',
          sidebarDocked && 'gap-(--shell-gap) p-(--shell-gap)',
          sidebarDocked &&
            (hasDock
              ? 'grid-cols-[var(--sidebar-width)_minmax(0,1fr)_var(--panel-width)]'
              : 'grid-cols-[var(--sidebar-width)_minmax(0,1fr)]'),
        )}
      >
        {sidebarDocked ? (
          <aside
            aria-label={t('shell.sidebar')}
            className="glass-chrome flex min-h-0 flex-col rounded-lg"
          >
            {sidebar}
          </aside>
        ) : (
          <DialogPrimitive.Root open={drawerOpen} onOpenChange={setDrawerOpen}>
            <DialogPrimitive.Portal>
              <DialogPrimitive.Overlay className={veilClasses} />
              <DialogPrimitive.Content
                aria-describedby={undefined}
                className={cn(
                  'glass-modal fixed inset-y-(--shell-gap) left-(--shell-gap) z-(--z-modal) flex w-76 max-w-[calc(100vw-3.5rem)] flex-col rounded-xl outline-none',
                  'data-[state=open]:anim-sheet-left data-[state=closed]:anim-sheet-left-out',
                )}
              >
                <DialogPrimitive.Title className="sr-only">
                  {t('shell.sidebar')}
                </DialogPrimitive.Title>
                {sidebar}
              </DialogPrimitive.Content>
            </DialogPrimitive.Portal>
          </DialogPrimitive.Root>
        )}

        <div
          ref={setSheet}
          className={cn(
            'group/sheet paper relative flex min-h-0 min-w-0 flex-col overflow-hidden',
            sidebarDocked ? 'rounded-lg' : 'shadow-none',
          )}
        >
          {topBar}
          <main
            ref={setScrollElement}
            className="min-h-0 flex-1 scroll-pt-[calc(var(--topbar-height)+var(--space-3))] overflow-y-auto pt-(--topbar-height)"
          >
            {children}
          </main>
        </div>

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
        onOpenChange={setPaletteOpen}
        commands={commands}
        search={paletteSearch}
      />
    </ShellContext.Provider>
  )
}

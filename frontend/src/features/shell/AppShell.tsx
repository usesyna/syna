import { Dialog as DialogPrimitive } from 'radix-ui'
import { useCallback, useMemo, useState } from 'react'
import type { ComponentType, ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { CommandPalette } from './CommandPalette'
import type { PaletteCommand, PaletteSearchProps } from './CommandPalette'
import { ShellContext } from './ShellContext'
import type { ShellContextValue } from './ShellContext'

// Below lg the sidebar becomes a drawer; below xl the right panel floats over the page.
const SIDEBAR_DOCKED = '(min-width: 64rem)'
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
  const sidebarDocked = useMediaQuery(SIDEBAR_DOCKED)
  const panelDocked = useMediaQuery(PANEL_DOCKED)
  const [drawerOpen, setDrawerOpen] = useState(false)
  const [dockedPanelOpen, setDockedPanelOpen] = useState(defaultPanelOpen)
  const [overlayPanelOpen, setOverlayPanelOpen] = useState(false)
  const [paletteOpen, setPaletteOpen] = useState(false)

  const panelOpen = panelDocked ? dockedPanelOpen : overlayPanelOpen
  const setPanelOpen = panelDocked ? setDockedPanelOpen : setOverlayPanelOpen
  const openCommandPalette = useCallback(() => {
    setDrawerOpen(false)
    setPaletteOpen(true)
  }, [])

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
    }),
    [sidebarDocked, panelDocked, panel, panelOpen, setPanelOpen, panelLabel, openCommandPalette],
  )

  const showDockedPanel = panel !== undefined && panelDocked && dockedPanelOpen

  return (
    <ShellContext.Provider value={context}>
      <div className="grid h-dvh grid-cols-1 bg-canvas lg:grid-cols-[var(--sidebar-width)_minmax(0,1fr)]">
        {sidebarDocked ? (
          <aside aria-label={t('shell.sidebar')} className="flex min-h-0 flex-col">
            {sidebar}
          </aside>
        ) : (
          <DialogPrimitive.Root open={drawerOpen} onOpenChange={setDrawerOpen}>
            <DialogPrimitive.Portal>
              <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-overlay" />
              <DialogPrimitive.Content
                aria-describedby={undefined}
                className="fixed inset-y-0 left-0 z-40 flex w-(--sidebar-width) max-w-[calc(100vw-3rem)] flex-col bg-canvas shadow-dialog outline-none"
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
          className={cn(
            'grid min-h-0 overflow-hidden bg-surface',
            'lg:my-2 lg:mr-2 lg:rounded-lg lg:border lg:border-border-canvas',
            showDockedPanel ? 'grid-cols-[minmax(0,1fr)_var(--panel-width)]' : 'grid-cols-1',
          )}
        >
          <div className="flex min-h-0 min-w-0 flex-col">
            {topBar}
            <main className="min-h-0 flex-1 overflow-y-auto">{children}</main>
          </div>

          {showDockedPanel ? (
            <aside
              aria-label={panelLabel}
              className="flex min-h-0 flex-col border-l border-border bg-panel"
            >
              {panel}
            </aside>
          ) : null}
        </div>
      </div>

      {panel !== undefined && !panelDocked ? (
        <DialogPrimitive.Root open={overlayPanelOpen} onOpenChange={setOverlayPanelOpen}>
          <DialogPrimitive.Portal>
            <DialogPrimitive.Overlay className="fixed inset-0 z-40 bg-overlay" />
            <DialogPrimitive.Content
              aria-describedby={undefined}
              className="fixed inset-y-0 right-0 z-40 flex w-(--panel-width) max-w-full flex-col bg-panel shadow-dialog outline-none"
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

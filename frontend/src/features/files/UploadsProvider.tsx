import { useQuery, useQueryClient } from '@tanstack/react-query'
import { queryKeys } from '@/api/hooks'
import { createContext, useContext, useEffect, useState, useSyncExternalStore } from 'react'
import type { ReactNode } from 'react'
import { isActive, UploadManager } from './uploads'
import type { UploadEntry } from './uploads'

const UploadsContext = createContext<UploadManager | null>(null)

/**
 * Keeps the uploads of the signed-in app. Mounted above the routes, so that
 * moving between pages never interrupts a file on its way.
 */
export function UploadsProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [manager] = useState(() => new UploadManager(queryClient))
  const busy = useUploadEntries(manager).some(isActive)
  // Only watches who is signed in: asking here would reach the public pages too.
  const signedOut = useQuery({ queryKey: queryKeys.me, enabled: false }).data === null

  // What one person uploaded is not for the next one to see.
  useEffect(() => {
    if (signedOut) manager.reset()
  }, [signedOut, manager])

  // Closing the tab would lose what is on its way: ask first.
  useEffect(() => {
    if (!busy) return
    const warn = (event: BeforeUnloadEvent) => event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [busy])

  return <UploadsContext.Provider value={manager}>{children}</UploadsContext.Provider>
}

export function useUploadManager(): UploadManager {
  const manager = useContext(UploadsContext)
  if (!manager) throw new Error('useUploadManager must be used inside UploadsProvider')
  return manager
}

function useUploadEntries(manager: UploadManager): readonly UploadEntry[] {
  return useSyncExternalStore(manager.subscribe, manager.getSnapshot)
}

/** Every upload of this session, oldest first, finished ones included until cleared. */
export function useUploads(): readonly UploadEntry[] {
  return useUploadEntries(useUploadManager())
}

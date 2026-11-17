import { createContext, useContext } from 'react'
import type { ReactNode } from 'react'

const ModalLayerContext = createContext(false)

/**
 * Marks a modal layer (a dialog, the phone drawer, a sheet). Menus opened from
 * inside it float above it instead of behind it; elsewhere they keep the float layer.
 */
export function ModalLayer({ children }: { children: ReactNode }) {
  return <ModalLayerContext.Provider value>{children}</ModalLayerContext.Provider>
}

/** Whether the component renders inside a modal layer. */
export function useInModalLayer(): boolean {
  return useContext(ModalLayerContext)
}

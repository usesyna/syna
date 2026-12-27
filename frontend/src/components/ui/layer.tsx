import { createContext, useCallback, useContext, useLayoutEffect, useState } from 'react'
import type { ReactNode } from 'react'

const ModalLayerContext = createContext(false)
/** Tells what surrounds a modal layer that it is open; returns the way to say it closed. */
const LayersAboveContext = createContext<(() => () => void) | null>(null)

/**
 * Marks a modal layer (a dialog, the phone drawer, a sheet). Menus opened from
 * inside it float above it instead of behind it; elsewhere they keep the float layer.
 */
export function ModalLayer({
  modal = true,
  children,
}: {
  /** False while what may be in a modal layer is beside the page instead. */
  modal?: boolean
  children: ReactNode
}) {
  const claim = useContext(LayersAboveContext)
  useLayoutEffect(() => (modal ? claim?.() : undefined), [claim, modal])
  return <ModalLayerContext.Provider value={modal}>{children}</ModalLayerContext.Provider>
}

/** Whether the component renders inside a modal layer. */
export function useInModalLayer(): boolean {
  return useContext(ModalLayerContext)
}

/** Whether a modal layer opened from `children` of the returned provider is over them. */
export function useLayersAbove() {
  const [count, setCount] = useState(0)
  const claim = useCallback(() => {
    setCount((now) => now + 1)
    return () => setCount((now) => now - 1)
  }, [])
  const watch = useCallback(
    (children: ReactNode) => (
      <LayersAboveContext.Provider value={claim}>{children}</LayersAboveContext.Provider>
    ),
    [claim],
  )
  return { covered: count > 0, watch }
}

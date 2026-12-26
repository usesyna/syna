import { framed } from '@/lib/frame'
import { tell } from './store'

/** What a person does with the halves, from the top bar or the palette of either one. */
export type HalfAction = 'swap' | 'closeFirst' | 'closeBeside' | 'cross'

const listeners = new Set<(action: HalfAction) => void>()

export function onHalves(listener: (action: HalfAction) => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function halves(action: 'swap' | 'close' | 'cross'): void {
  if (framed) return tell({ type: action })
  const first = action === 'close' ? 'closeFirst' : action
  for (const listener of listeners) listener(first)
}

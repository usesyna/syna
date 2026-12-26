import { useSyncExternalStore } from 'react'

/** Tracks a CSS media query. Returns false where matchMedia is unavailable. */
export function useMediaQuery(query: string): boolean {
  return useSyncExternalStore(
    (onChange) => {
      if (typeof window.matchMedia !== 'function') return () => {}
      const media = window.matchMedia(query)
      media.addEventListener('change', onChange)
      return () => media.removeEventListener('change', onChange)
    },
    () => typeof window.matchMedia === 'function' && window.matchMedia(query).matches,
    () => false,
  )
}

/** Phone width: tables turn into stacked lists below this. */
export const NARROW_SCREEN = '(max-width: 39.99rem)'

/** Phone layout of the shell: the sidebar and docked panels become glass sheets. */
export const PHONE = '(max-width: 760px)'

/** A screen with no pointer that hovers: what a mouse finds by hovering needs another way in. */
export const TOUCH = '(hover: none)'

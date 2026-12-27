import { useState, useSyncExternalStore } from 'react'
import { TOUCH, useMediaQuery } from './useMediaQuery'
import { takesText } from './takesText'

/**
 * Which layout applies, from the room there is and never from the device:
 *
 * - `phone`: less than 640 px wide or less than 480 px high. The bottom bar, and sheets.
 * - `narrow`: up to 999 px. A strip of icons that opens the sidebar over the page.
 * - `full`: from 1000 px. The whole sidebar.
 *
 * Styles read it from `data-layout` on the page, through the `phone:` and `narrow:` variants.
 */
export type Layout = 'phone' | 'narrow' | 'full'

// All of them "less than": where matchMedia is missing the layout is the full one.
const UNDER_640 = '(max-width: 639.98px)'
const LOW = '(max-height: 479.98px)'
const UNDER_1000 = '(max-width: 999.98px)'

// Room for one thing beside another, whatever the layout. Read them with useRoom or useMediaQuery.

/** Room for a panel in a column of its own beside the page. */
export const DOCKED = '(min-width: 1280px)'
/** Room for two halves of the app and the sidebar. */
export const TWO_HALVES = '(min-width: 1100px)'
/** Room for the list of conversations beside the open one. */
export const LIST_AND_CHAT = '(min-width: 900px)'
/** Room for the comments in the margin of the text. */
export const COMMENT_RAIL = '(min-width: 84rem)'
/** Room for two versions of a page side by side. */
export const TWO_VERSIONS = '(min-width: 1180px)'
/** Room for the last conversation in place of the list, beside the whole sidebar. */
export const LAST_CONVERSATION = '(min-width: 1024px)'
/** No room for the preview of a file beside the list. */
export const FILES_ALONE = '(max-width: 820px)'

const matches = (query: string) =>
  typeof window.matchMedia === 'function' && window.matchMedia(query).matches

let layout: Layout = 'full'
const listeners = new Set<() => void>()

function measure() {
  // Some keyboards shorten the page: the room they take is not a change of layout.
  const keyboard = layout !== 'phone' && matches(TOUCH) && takesText(document.activeElement)
  const next: Layout =
    matches(UNDER_640) || (matches(LOW) && !keyboard)
      ? 'phone'
      : matches(UNDER_1000)
        ? 'narrow'
        : 'full'
  document.documentElement.dataset.layout = next
  if (next === layout) return
  layout = next
  for (const listener of listeners) listener()
}

if (typeof window.matchMedia === 'function') {
  for (const query of [UNDER_640, LOW, UNDER_1000])
    window.matchMedia(query).addEventListener('change', measure)
  // Focus moves in two steps, and the keyboard leaves after it.
  document.addEventListener('focusout', () => {
    if (matches(LOW)) setTimeout(measure, 500)
  })
}
measure()

function subscribe(listener: () => void) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

export function useLayout(): Layout {
  return useSyncExternalStore(subscribe, () => layout)
}

export const usePhone = () => useLayout() === 'phone'

/** Whether there is the room of `query`; a phone never has it, however wide on its side. */
export function useRoom(query: string): boolean {
  const phone = usePhone()
  return useMediaQuery(query) && !phone
}

/** The same, asked once while handling an event. */
export const hasRoom = (query: string) => layout !== 'phone' && matches(query)

/**
 * The layout something opened in, for as long as it is open: a row or a cell being written
 * keeps its form while the screen folds or turns around it.
 */
export function useHeldPhone(open: boolean): boolean {
  const phone = usePhone()
  const [held, setHeld] = useState(phone)
  if (!open && held !== phone) setHeld(phone)
  return open ? held : phone
}

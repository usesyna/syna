import type { Place } from './api'

/** The headings of the review and of the report. */
export const headingClasses = 'font-display text-xl font-semibold tracking-heading'

/** A place whose level is being changed: how many will read it is being counted again. */
export type Shown = Place & { counting?: boolean }

/** How many people with an account here will read it, as it is chosen now. */
export const willRead = (place: Place) =>
  place.choice?.open && place.readers_if_open !== null
    ? place.readers_if_open
    : (place.readers?.with_account ?? 0) - (place.readers?.below_level ?? 0)

/** Whether a space or a project would come in empty: nobody said who read it. */
export const isUntold = (place: Place) => place.untold && !place.choice?.open

/** Past this many there is a field to search them. */
export const SEARCHED = 12

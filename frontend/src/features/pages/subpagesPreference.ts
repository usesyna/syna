import { collapsedPreference } from './collapsedPreference'

const preference = collapsedPreference('syna.subpagesCollapsed')

/** Whether this person folded the "Sub-pages" list away; shown when storage is unavailable. */
export const readSubpagesCollapsed = preference.read
export const rememberSubpagesCollapsed = preference.remember
/** The collapsed state of "Sub-pages" of a person, kept in the browser for every page. */
export const useSubpagesCollapsed = preference.useCollapsed

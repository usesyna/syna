import { collapsedPreference } from './collapsedPreference'

const preference = collapsedPreference('syna.backlinksCollapsed')

/** Whether this person folded the "Linked from" list away; shown when storage is unavailable. */
export const readBacklinksCollapsed = preference.read
export const rememberBacklinksCollapsed = preference.remember
/** The collapsed state of "Linked from" of a person, kept in the browser for every page. */
export const useBacklinksCollapsed = preference.useCollapsed

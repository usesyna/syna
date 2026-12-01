import { createContext } from 'react'

/**
 * Set around a past version of a page. A synced block there is a reference only: the
 * version keeps where it was, never what it said then, and what it says today is not part
 * of that version, nor can it be changed from there.
 */
export const SyncedBlockPreview = createContext(false)

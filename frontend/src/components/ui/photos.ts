import { useSyncExternalStore } from 'react'

/**
 * The profile photos of the people the person sees, by user id: the address of
 * the photo with its version, or null for initials. Filled from what the API
 * already says about people (the member list, a guest's contacts, the account)
 * and from `avatar.changed`, so `Avatar` draws a photo from a user id alone.
 */
const photos = new Map<string, string | null>()
const listeners = new Set<() => void>()

export interface PhotoEntry {
  user_id: string
  avatar_url?: string | null
}

export function rememberPhotos(entries: Iterable<PhotoEntry>): void {
  let changed = false
  for (const entry of entries) {
    const url = entry.avatar_url ?? null
    if (photos.get(entry.user_id) === url) continue
    photos.set(entry.user_id, url)
    changed = true
  }
  if (changed) for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** The photo of a person, or null when they have none or it is not known here. */
export function usePhoto(userId: string | null | undefined): string | null {
  return useSyncExternalStore(subscribe, () => (userId ? (photos.get(userId) ?? null) : null))
}

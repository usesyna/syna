import { useCallback, useState } from 'react'
import { useMe } from '@/api/hooks'

/*
 * Which sections of the sidebar a person folded, per workspace, kept in this browser like the
 * folded groups of the conversations. Storage that is missing or refuses leaves every section open.
 */

const KEY = 'syna.sidebar.collapsed.'

export function collapsedKey(userId: string, workspaceId: string): string {
  return `${KEY}${userId}.${workspaceId}`
}

/** The folded sections stored under `key`; nothing when storage is missing or holds garbage. */
export function readCollapsed(
  storage: Pick<Storage, 'getItem'> | undefined,
  key: string,
): string[] {
  try {
    const value: unknown = JSON.parse(storage?.getItem(key) ?? '[]')
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : []
  } catch {
    return []
  }
}

/** The list with `section` folded or unfolded. */
export function toggled(list: readonly string[], section: string): string[] {
  return list.includes(section) ? list.filter((item) => item !== section) : [...list, section]
}

function browserStorage(): Storage | undefined {
  try {
    return window.localStorage
  } catch {
    return undefined
  }
}

/** Whether a section of the sidebar is folded for this person in this workspace, and the switch. */
export function useSectionCollapsed(workspaceId: string, section: string): [boolean, () => void] {
  const userId = useMe().data?.user.id ?? ''
  const key = collapsedKey(userId, workspaceId)
  const [state, setState] = useState(() => ({
    key,
    collapsed: readCollapsed(browserStorage(), key).includes(section),
  }))
  // Another workspace or person: read again, while rendering.
  if (state.key !== key) {
    setState({ key, collapsed: readCollapsed(browserStorage(), key).includes(section) })
  }
  const toggle = useCallback(() => {
    const storage = browserStorage()
    // Read again: the other sections may have changed meanwhile.
    const next = toggled(readCollapsed(storage, key), section)
    try {
      storage?.setItem(key, JSON.stringify(next))
    } catch {
      // Storage refused: the section still folds until the page is reloaded.
    }
    setState({ key, collapsed: next.includes(section) })
  }, [key, section])
  return [state.collapsed, toggle]
}

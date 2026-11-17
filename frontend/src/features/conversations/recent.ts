import { useCallback, useState } from 'react'

const LAST_KEY = 'syna.conversations.last.'
const SECTIONS_KEY = 'syna.conversations.collapsed.'

/** The conversation opened last in a workspace, to come back to it. */
export function rememberConversation(workspaceId: string, conversationId: string): void {
  try {
    localStorage.setItem(LAST_KEY + workspaceId, conversationId)
  } catch {
    // storage unavailable
  }
}

export function lastConversation(workspaceId: string): string | null {
  try {
    return localStorage.getItem(LAST_KEY + workspaceId)
  } catch {
    return null
  }
}

function readCollapsed(userId: string): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(SECTIONS_KEY + userId) ?? '[]') as unknown
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string') : []
  } catch {
    return []
  }
}

/** Which sections of the conversations list a person folded, kept for them in this browser. */
export function useCollapsedSections(userId: string) {
  const [collapsed, setCollapsed] = useState(() => new Set(readCollapsed(userId)))
  const toggle = useCallback(
    (section: string) => {
      setCollapsed((current) => {
        const next = new Set(current)
        if (next.has(section)) next.delete(section)
        else next.add(section)
        try {
          localStorage.setItem(SECTIONS_KEY + userId, JSON.stringify([...next]))
        } catch {
          // storage unavailable
        }
        return next
      })
    },
    [userId],
  )
  return { isCollapsed: (section: string) => collapsed.has(section), toggle }
}

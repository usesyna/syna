import { BlockNoteContext } from '@blocknote/react'
import type { ReactNode } from 'react'
import { useResolvedTheme } from '@/lib/theme'

/**
 * The editor takes its light or dark look from the theme of the app, not from the system's:
 * without this, a light app on a dark system marks the editor and its menus dark.
 */
export function EditorColorScheme({ children }: { children: ReactNode }) {
  const scheme = useResolvedTheme()
  return (
    <BlockNoteContext.Provider value={{ colorSchemePreference: scheme }}>
      {children}
    </BlockNoteContext.Provider>
  )
}

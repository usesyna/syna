import type { ReactNode } from 'react'

/** An entry of the menu of a message: the same in the menu of its toolbar and in the phone sheet. */
export interface MessageAction {
  label: string
  icon: ReactNode
  shortcut?: string
  /** Goes last, below a separator. */
  danger?: boolean
  run: () => void
}

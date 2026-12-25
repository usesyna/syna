import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { usePageState } from '../lines/context'

/**
 * Saves a line with a change that may ask for a fresh code. Closing the dialog of the code
 * changes nothing and is not a failure of the line.
 */
export function useConfirmedSave() {
  const { save } = usePageState()
  const confirmed = useConfirmed()
  return async (
    line: string,
    run: () => Promise<unknown>,
    options?: { undo?: () => Promise<unknown>; keepOpen?: boolean },
  ): Promise<boolean> => {
    const attempt = () => confirmed(run)
    let first: Promise<unknown> | null = attempt()
    try {
      await first
    } catch (error) {
      if (isCancelled(error)) return false
    }
    // What already happened is told to the line; "Try again" sends the change once more.
    return save(
      line,
      () => {
        const done = first ?? attempt()
        first = null
        return done
      },
      { ...options, undo: options?.undo && (() => confirmed(options.undo!)) },
    )
  }
}

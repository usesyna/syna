import type { OutcomeState } from './api'

/** Told by its shape too, and by the word beside it. */
export function StateDot({ state }: { state: OutcomeState }) {
  return (
    <span
      aria-hidden
      className={
        {
          same: 'size-2 shrink-0 rounded-full bg-success',
          changed: 'size-2 shrink-0 rounded-full border-[1.5px] border-warning',
          missing: 'size-2 shrink-0 rounded-full bg-warning',
        }[state]
      }
    />
  )
}

import type { ComponentProps } from 'react'
import { CopyField } from '@/components/CopyField'

/** A value to copy, as tall as a finger needs on a phone. */
export function Copyable(props: ComponentProps<typeof CopyField>) {
  return (
    <div className="max-[760px]:[&_button]:h-11 max-[760px]:[&_input]:h-11">
      <CopyField {...props} />
    </div>
  )
}

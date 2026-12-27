import type { ComponentProps } from 'react'
import { CopyField } from '@/components/CopyField'

/** A value to copy, as tall as a finger needs on a phone. */
export function Copyable(props: ComponentProps<typeof CopyField>) {
  return (
    <div className="phone:[&_button]:h-11 phone:[&_input]:h-11">
      <CopyField {...props} />
    </div>
  )
}

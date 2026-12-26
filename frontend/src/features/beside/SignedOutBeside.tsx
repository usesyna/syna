import { useEffect } from 'react'
import { BootSkeleton } from '@/components/BootSkeleton'
import { tell } from './store'

/** The session ended in the half beside: the first one checks its own. */
export function SignedOutBeside() {
  useEffect(() => tell({ type: 'signedOut' }), [])
  return <BootSkeleton />
}

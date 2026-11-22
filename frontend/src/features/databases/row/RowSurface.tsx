import { Suspense } from 'react'
import { lazyWithRecovery } from '@/components/LazyLoad'
import { ListLoading } from '@/components/ListLoading'
import { RowHost } from './RowHost'
import { useRowKeys } from './navigation'
import type { RowPosition } from './navigation'

const RowPeek = lazyWithRecovery(() => import('./RowPeek'))

export interface RowSurfaceProps {
  userId: string
  rowId: string
  mode: 'side' | 'center'
  position: RowPosition
  onStep: (direction: -1 | 1) => void
  onClose: () => void
}

export function RowSurface({ userId, ...props }: RowSurfaceProps) {
  const { mode, rowId, onStep, onClose } = props
  useRowKeys({ active: true, step: onStep, close: mode === 'side' ? onClose : undefined })
  return (
    <RowHost mode={mode} userId={userId} onClose={onClose}>
      <Suspense fallback={<ListLoading className="p-6" />}>
        <RowPeek key={rowId} {...props} />
      </Suspense>
    </RowHost>
  )
}

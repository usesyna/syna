import { createContext, useContext, useLayoutEffect, useState } from 'react'
import type { Dispatch, ReactNode, SetStateAction } from 'react'
import { DatabaseContext, useDatabaseContext } from '@/features/databases/context'
import type { DatabaseContextValue } from '@/features/databases/context'
import { RowSurface } from '@/features/databases/row/RowSurface'
import type { RowSurfaceProps } from '@/features/databases/row/RowSurface'
import { useBlockUi } from './state'

type Preview = { blockId: string; database: DatabaseContextValue; props: RowSurfaceProps }

const PreviewContext = createContext<Dispatch<SetStateAction<Preview | null>> | null>(null)

export function EmbeddedRowProvider({ children }: { children: ReactNode }) {
  const [preview, setPreview] = useState<Preview | null>(null)
  const [ui] = useBlockUi(preview?.blockId ?? '')
  return (
    <PreviewContext.Provider value={setPreview}>
      {children}
      {/* Remove the dialog in the same update that restores focus to the view. */}
      {preview && ui.rowId ? (
        <DatabaseContext.Provider value={preview.database}>
          <RowSurface {...preview.props} />
        </DatabaseContext.Provider>
      ) : null}
    </PreviewContext.Provider>
  )
}

/** A shell-owned preview keeps the row editor out of the host editor's React tree. */
export function EmbeddedRowSurface({
  blockId,
  rowId,
  mode,
  userId,
  position,
  onStep,
  onClose,
}: RowSurfaceProps & { blockId: string }) {
  const setPreview = useContext(PreviewContext)
  const database = useDatabaseContext()
  useLayoutEffect(() => {
    if (!setPreview) return
    const preview = { blockId, database, props: { rowId, mode, userId, position, onStep, onClose } }
    setPreview(preview)
    return () => setPreview((current) => (current === preview ? null : current))
  }, [setPreview, blockId, database, rowId, mode, userId, position, onStep, onClose])
  return null
}

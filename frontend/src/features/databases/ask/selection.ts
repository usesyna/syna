import { createContext, useContext, useEffect } from 'react'

/** As many as a question takes with it. */
export const MAX_SELECTED_ROWS = 50

/** Tells the screen of the database which rows are selected in its table. */
export const SelectedRowsContext = createContext<((ids: string[]) => void) | null>(null)

export function useReportSelection(ids: string[]) {
  const report = useContext(SelectedRowsContext)
  const key = ids.join(',')
  useEffect(() => {
    report?.(key ? key.split(',') : [])
  }, [report, key])
  useEffect(() => () => report?.([]), [report])
}
